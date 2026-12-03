use super::*;
#[test]
fn retry_error_negative_and_reopen() -> Result<()> {
    let path=std::env::temp_dir().join(format!("jev-engine-{}.sqlite",std::process::id()));
    let tmp=path.to_str().unwrap();
    let mut db=open(tmp)?;
    execute(&mut db,&json!({"scope":"a","op":"upsert","id":"d","text":"x"}),|_| unreachable!())?;
    let q=json!({"scope":"a","op":"decide","id":"d","query":"claim","predicate":"supports"});
    assert!(execute(&mut db,&q,|_|Err("offline".into())).is_err());
    assert!(execute(&mut db,&q,|_|Ok(json!({"answer":null}))).is_err());
    let r=execute(&mut db,&q,|_|Ok(json!({"answer":{"type":"choice","choice":"no","probabilities":{"yes":0.02,"no":0.98}},"eval_ns":5})))?;
    assert_eq!(r["calls"],1);drop(db);
    let mut db=open(tmp)?;
    let r=execute(&mut db,&q,|_|unreachable!())?;
    assert_eq!(r["rows"][0]["answer"]["choice"],"no"); assert_eq!(r["hits"],1);
    db.execute_batch("BEGIN IMMEDIATE; DELETE FROM relations;")?;drop(db);
    let mut db=open(tmp)?;
    assert_eq!(execute(&mut db,&q,|_|unreachable!())?["hits"],1);
    drop(db);std::fs::remove_file(path)?;Ok(())
}
#[test]
fn bounded_card_path_cites_and_reuses() -> Result<()> {
    let mut db=open(":memory:")?;
    let body="Raven stores keys.";
    let mut card=cards::derived(body);
    card["topics"]=json!(["corvid"]);
    let ingest=json!({"op":"ingest","scope":"a","id":"1","text":body,"card":card});
    execute(&mut db,&ingest,|_|unreachable!())?;
    let q=json!({"op":"search","scope":"a","query":"corvid","predicate":"is supported by","max_docs":1,"max_routes":1,"max_passages":1});
    let cold=execute(&mut db,&q,|_|Ok(json!({"answer":{"type":"choice","choice":"yes","probabilities":{"yes":1.0,"no":0.0}}})))?;
    assert_eq!(cold["calls"],2);assert_eq!(cold["opened"],1);assert_eq!(cold["rows"][0]["source_sha256"],card["source_sha256"]);
    assert_eq!(execute(&mut db,&q,|_|unreachable!())?["hits"],2);
    let mut bad=ingest.clone();bad["card"]["claims"][0]["end"]=json!(999);
    assert!(execute(&mut db,&bad,|_|unreachable!()).is_err());
    assert_eq!(execute(&mut db,&q,|_|unreachable!())?["hits"],2);
    let mut exact=q.clone();exact["mode"]=json!("exhaustive");
    assert!(execute(&mut db,&exact,|_|unreachable!()).is_err());
    Ok(())
}
#[test]
fn deadline_does_not_start_verifier_after_slow_route() -> Result<()> {
    let mut db=open(":memory:")?;
    execute(&mut db,&json!({"op":"ingest","id":"1","scope":"s","text":"Inventory for the red box."}),|_|unreachable!())?;
    let mut calls=0;
    let r=execute(&mut db,&json!({"op":"search","scope":"s","query":"inventory","predicate":"supports","deadline_ms":10}),|_|{
        calls+=1;std::thread::sleep(Duration::from_millis(25));
        Ok(json!({"answer":{"type":"choice","choice":"yes","probabilities":{"yes":1.0,"no":0.0}}}))
    })?;
    assert_eq!(calls,1);assert_eq!(r["opened"],0);assert_eq!(r["partial"],true);
    Ok(())
}
