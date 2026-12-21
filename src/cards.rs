use super::*;
use rusqlite::Transaction;

pub(super) fn store(tx: &Transaction, row: i64, body: &str, card: &Value) -> Result<()> {
    let revision = format!("{:x}", Sha256::digest(body.as_bytes()));
    if card["version"] != 1 || card["source_sha256"] != revision {
        return Err("card version or source digest mismatch".into());
    }
    let mut terms = Vec::new();
    for key in ["topics", "entities"] {
        for term in card[key].as_array().ok_or("missing topics/entities array")? {
            terms.push(term.as_str().ok_or("invalid metadata term")?);
        }
    }
    let mut passages = 0;
    for key in ["claims", "sections"] {
        for entry in card[key].as_array().ok_or("missing claims/sections array")? {
            let start = entry["start"].as_u64().ok_or("missing byte start")? as usize;
            let end = entry["end"].as_u64().ok_or("missing byte end")? as usize;
            if start >= end || body.get(start..end).is_none() {
                return Err("invalid UTF-8 source span".into());
            }
            terms.push(field(entry,"label")?);
            passages += 1;
        }
    }
    if passages == 0 { return Err("at least one source passage required".into()); }
    tx.execute("INSERT OR REPLACE INTO cards(doc,card) VALUES(?,?)",params![row,card.to_string()])?;
    tx.execute("DELETE FROM card_terms WHERE rowid=?",[row])?;
    tx.execute("INSERT INTO card_terms(rowid,metadata) VALUES(?,?)",params![row,terms.join(" ")])?;
    Ok(())
}
pub(super) fn lookup(tx: &Transaction, req: &Value) -> Result<Value> {
    let scope=field(req,"scope")?;
    let limit=bound(req,"max_docs",8)?;
    let query=field(req,"query")?.split(|c:char| !c.is_alphanumeric()).filter(|s| !s.is_empty())
        .map(|s|format!("\"{s}\"")).collect::<Vec<_>>().join(" OR ");
    let mut docs=Vec::new();
    if !query.is_empty() {
        let mut stmt=tx.prepare("SELECT d.id,c.card FROM card_terms JOIN docs d ON d.row=card_terms.rowid JOIN cards c ON c.doc=d.row WHERE card_terms MATCH ?1 AND d.scope=?2 AND (?3 IS NULL OR d.tag=?3) ORDER BY bm25(card_terms),d.id LIMIT ?4")?;
        let rows=stmt.query_map(params![query,scope,req["tag"].as_str(),limit as i64],|r|Ok((r.get::<_,String>(0)?,r.get::<_,String>(1)?)))?;
        for row in rows {
            let (id,raw)=row?;
            docs.push(json!({"id":id,"card":serde_json::from_str::<Value>(&raw)?}));
        }
    }
    Ok(json!({"candidates":docs,"max_docs":limit,"calls":0}))
}

fn decision(tx:&Transaction, row:i64, scope:&str, pair:Value, bypass:bool, infer:&mut impl FnMut(&Value)->Result<Value>, calls:&mut usize,hits:&mut usize)->Result<Value>{
    let key=format!("{:x}",Sha256::digest(serde_json::to_vec(&json!([scope,row,pair]))?));
    use rusqlite::OptionalExtension;
    if !bypass {
        if let Some(raw)=tx.query_row("SELECT answer FROM relations WHERE scope=? AND k=?",params![scope,key],|r|r.get::<_,String>(0)).optional()? {
            *hits+=1;return Ok(serde_json::from_str(&raw)?);
        }
    }
    let output=infer(&pair)?;
    let a=&output["answer"];
    if a["type"]!="choice" || !matches!(a["choice"].as_str(),Some("yes"|"no")) ||
       !["yes","no"].iter().all(|k|a["probabilities"][k].as_f64().is_some_and(|x|(0.0..=1.0).contains(&x))){
        return Err("invalid scorer answer".into());
    }
    if !bypass {
        tx.execute("INSERT INTO relations VALUES(?,?,?,?)",params![scope,key,row,a.to_string()])?;
    }
    *calls+=1;Ok(a.clone())
}

pub(super) fn search(tx:&Transaction,req:&Value,infer:&mut impl FnMut(&Value)->Result<Value>,observe:&mut impl FnMut(Value))->Result<Value>{
    let started=Instant::now();
    let budget=req.get("deadline_ms").map(|_|bound(req,"deadline_ms",1000)).transpose()?;
    let expired=||budget.is_some_and(|ms|started.elapsed()>=Duration::from_millis(ms as u64));
    let mut interrupted=false;
    let scope=field(req,"scope")?;let query=field(req,"query")?;let predicate=field(req,"predicate")?;
    let routing=bound(req,"max_routes",8)?;let verification=bound(req,"max_passages",4)?;
    let bypass=req["bypass"].as_bool().unwrap_or(false);
    let shortlist=lookup(tx,req)?;
    if req["op"]=="explain" {return Ok(json!({"mode":"card","plan":shortlist,"max_routes":routing,"max_passages":verification,"calls":0}));}
    let(mut routes,mut opened,mut calls,mut hits)=(0,0,0,0);
    let report=|rows:&Vec<Value>,routes:usize,opened:usize| {
        let mut ranked=rows.clone();
        ranked.sort_by(|a,b|b["answer"]["probabilities"]["yes"].as_f64().partial_cmp(&a["answer"]["probabilities"]["yes"].as_f64()).unwrap());
        ranked.truncate(req["top_k"].as_u64().unwrap_or(verification as u64) as usize);
        json!({"mode":"card","partial":true,"rows":ranked,"routes":routes,"verified_passages":opened,"shortlisted":shortlist["candidates"].as_array().unwrap().len()})
    };
    bound(req,"top_k",verification)?;
    let mut results=Vec::new();
    observe(report(&results,0,0));
    let lexical=match req.get("router").and_then(Value::as_str) {
        None|Some("winnow")=>false,Some("lexical")=>true,_=>return Err("unsupported router".into())
    };
    fn terms(text:&str)->std::collections::BTreeSet<String>{
        text.split(|c:char|!c.is_alphanumeric()).filter(|s|!s.is_empty()).map(str::to_lowercase).collect()
    }
    let query_terms=terms(query);
    let mut pointers=Vec::new();
    for doc in shortlist["candidates"].as_array().ok_or("invalid shortlist")?{
        let id=field(doc,"id")?;let card=&doc["card"];
        let row:i64=tx.query_row("SELECT row FROM docs WHERE scope=? AND id=?",params![scope,id],|r|r.get(0))?;
        let mut routed=std::collections::HashSet::new();
        for item in card["claims"].as_array().unwrap().iter().chain(card["sections"].as_array().unwrap()){
            let a=item["start"].as_u64().ok_or("invalid start")?;let b=item["end"].as_u64().ok_or("invalid end")?;
            if !routed.insert((a,b,field(item,"label")?)){continue;}
            let similarity=if lexical {
                let label=terms(field(item,"label")?);
                query_terms.intersection(&label).count() as f64 / query_terms.union(&label).count().max(1) as f64
            }else{0.0};
            pointers.push((similarity,id,card,row,item,a,b));
        }
    }
    if lexical {pointers.sort_by(|a,b|b.0.total_cmp(&a.0).then(a.1.cmp(b.1)).then(a.5.cmp(&b.5)));}
    // Distinct labels may route a rejected range. A verified passage is shared
    // across labels of the same document, including after lexical sorting.
    let mut verified=std::collections::HashSet::new();
    for (_,id,card,row,item,a,b) in pointers{
            if verified.contains(&(row,a,b)){continue;}
            if routes==routing || opened==verification {break;}
            if expired(){interrupted=true;break;}
            let context=json!({"user":req["context"],"version":card["source_sha256"],"start":a,"end":b});
            let pair=|right:&str,rel:&str|json!({"left":query,"right":right,"predicate":rel,"context":context,"model":MODEL,"schema":"choice-v1"});
            routes+=1;
            if !lexical {let route=decision(tx,row,scope,pair(field(item,"label")?,"is relevant to the topic described by"),bypass,infer,&mut calls,&mut hits)?;
            if route["choice"]!="yes"{continue;}}
            if expired(){interrupted=true;break;}
            let bytes:Vec<u8>=tx.query_row("SELECT substr(CAST(body AS BLOB),?,?) FROM docs WHERE row=?",params![a+1,b-a,row],|r|r.get(0))?;
            verified.insert((row,a,b));
            opened+=1;
            let ans=decision(tx,row,scope,pair(std::str::from_utf8(&bytes)?,predicate),bypass,infer,&mut calls,&mut hits)?;
            if expired(){interrupted=true;break;}
            results.push(json!({"id":id,"answer":ans,"source_sha256":card["source_sha256"],"start":a,"end":b}));
            observe(report(&results,routes,opened));
    }
    results.sort_by(|a,b|b["answer"]["probabilities"]["yes"].as_f64().partial_cmp(&a["answer"]["probabilities"]["yes"].as_f64()).unwrap());
    results.truncate(bound(req,"top_k",verification)?);
    Ok(json!({"mode":"card","partial":interrupted,"deadline_elapsed":expired(),"rows":results,"calls":calls,"hits":hits,"shortlisted":shortlist["candidates"].as_array().unwrap().len(),"routes":routes,"opened":opened,"route_limit_reached":routes==routing,"passage_limit_reached":opened==verification}))
}

pub(super) fn derived(body:&str)->Value {
    let mut offset=0;let mut sections=Vec::new();let mut claims=Vec::new();
    let mut topics=std::collections::BTreeMap::<String,usize>::new();
    let mut entities=std::collections::BTreeSet::new();
    for line in body.split_inclusive('\n') {
        let trimmed=line.trim();
        if !trimmed.is_empty(){
            let start=offset+line.find(trimmed).unwrap();
            let label=trimmed.split_whitespace().take(16).collect::<Vec<_>>().join(" ");
            let entry=json!({"label":label,"start":start,"end":start+trimmed.len()});
            if trimmed.starts_with('#') { sections.push(entry); }else{ claims.push(entry); }
            for w in trimmed.split(|c:char|!c.is_alphanumeric()).filter(|w|w.len()>2){
                *topics.entry(w.to_lowercase()).or_default()+=1;
                if w.starts_with(char::is_uppercase){entities.insert(w.to_owned());}
            }
        }
        offset+=line.len();
    }
    let mut ordered=topics.into_iter().collect::<Vec<_>>();
    ordered.sort_by(|a,b|b.1.cmp(&a.1).then(a.0.cmp(&b.0)));
    json!({"version":1,"source_sha256":format!("{:x}",Sha256::digest(body.as_bytes())),
        "topics":ordered.into_iter().take(12).map(|p|p.0).collect::<Vec<_>>(),"entities":entities.into_iter().take(12).collect::<Vec<_>>(),"claims":claims,"sections":sections})
}
