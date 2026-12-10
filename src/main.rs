use jev_engine::{execute,open,Result};
use std::io::{Read,Write};
use std::process::{Command,Stdio};
use std::os::unix::net::{UnixListener,UnixStream};
fn main()->Result<()>{
    let argv:Vec<String>=std::env::args().skip(1).collect();
    if argv.first().map(String::as_str)==Some("serve") { return serve(&argv[1..]); }
    let start=std::time::Instant::now();
    let mut args=std::env::args().skip(1);
    let path=args.next().ok_or("usage: jev-engine DATABASE [ingest --id ID --scope S --source PATH --card PATH]")?;
    let request=if let Some(op)=args.next(){
        if op!="ingest"{return Err("unknown CLI operation".into());}
        let mut req=serde_json::json!({"op":"ingest"});
        while let Some(flag)=args.next(){
            let value=args.next().ok_or("missing option value")?;
            match flag.as_str(){
                "--scope"=>req["scope"]=value.into(),"--id"=>req["id"]=value.into(),"--tag"=>req["tag"]=value.into(),
                "--source"=>req["text"]=std::fs::read_to_string(value)?.into(),
                "--card"=>req["card"]=serde_json::from_slice(&std::fs::read(value)?)?,
                _=>return Err("unknown ingest option".into()),
            }
        }
        req
    }else{
        let mut raw=String::new();std::io::stdin().read_to_string(&mut raw)?;
        serde_json::from_str(&raw)?
    };
    if let Some(ms)=request.get("reply_deadline_ms") {
        let budget=ms.as_u64().filter(|x|(2..=10000).contains(x)).ok_or("invalid reply_deadline_ms")?;
        let reserve=request["validation_reserve_ms"].as_u64().filter(|x|*x>0 && *x<budget).ok_or("invalid validation reserve")?;
        if request["op"]!="search" || request.get("mode").is_some_and(|v|v!="card"){return Err("partial replies require card search".into());}
        return reply(path,request,start+std::time::Duration::from_millis(budget-reserve));
    }
    let result=execute(&mut open(&path)?,&request,score)?;
    println!("{}",result);Ok(())
}
fn score(pair:&serde_json::Value)->Result<serde_json::Value>{
        if let Ok(path)=std::env::var("JEV_SCORER_SOCKET") { return dispatch_score(&path,pair,None); }
        let mut p=Command::new("/usr/bin/python3").args(["-I","/code/engine_adapter.py"])
            .stdin(Stdio::piped()).stdout(Stdio::piped()).spawn()?;
        p.stdin.take().unwrap().write_all(&serde_json::to_vec(pair)?)?;
        let out=p.wait_with_output()?;if !out.status.success(){return Err("scorer failed".into())}
        Ok(serde_json::from_slice(&out.stdout)?)
 }

fn line(stream:&mut UnixStream)->std::io::Result<String>{
    let mut out=Vec::new(); let mut b=[0u8;1];
    loop { match stream.read(&mut b)? { 0=>break, _ if b[0]==b'\n'=>break, _=>out.push(b[0]) } }
    String::from_utf8(out).map_err(|e|std::io::Error::new(std::io::ErrorKind::InvalidData,e))
}
fn dispatch_score(path:&str,pair:&serde_json::Value,deadline:Option<std::time::Instant>)->Result<serde_json::Value>{
    let mut c=UnixStream::connect(path)?;
    let mut request=serde_json::json!({"pair":pair});
    if let Some(d)=deadline { request["deadline_ns"]=std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH).unwrap_or_default().as_nanos().into();
        let left=d.saturating_duration_since(std::time::Instant::now()).as_nanos();
        request["budget_ns"]=left.into(); }
    serde_json::to_writer(&mut c,&request)?; c.write_all(b"\n")?; c.flush()?;
    let s=line(&mut c)?; if s.is_empty(){return Err("dispatcher disconnected".into())}
    let v:serde_json::Value=serde_json::from_str(&s)?;
    if v.get("error").is_some(){return Err(v["error"].as_str().unwrap_or("scorer terminal failure").into())}
    Ok(v.get("result").cloned().unwrap_or(v))
}
fn serve(args:&[String])->Result<()> {
    let mut cap=None; let mut socket=None; let mut backend=None; let mut i=0;
    while i<args.len(){ if i+1>=args.len(){return Err("missing serve option value".into())} let k=args[i].as_str(); let v=args[i+1].clone();
        match k {"--max-inflight-scorer-calls"=>cap=Some(v.parse::<usize>().ok().filter(|n|*n>0).ok_or("invalid inflight limit")?),"--socket"=>socket=Some(v),"--backend-socket"=>backend=Some(v),_=>return Err("unknown serve option".into())} i+=2; }
    let cap=cap.ok_or("missing inflight limit")?; let socket=socket.ok_or("missing socket")?; let backend=backend.ok_or("missing backend socket")?;
    let _=std::fs::remove_file(&socket); let listener=UnixListener::bind(socket)?;
    let gate=std::sync::Arc::new((std::sync::Mutex::new(ServeState{active:0,queue:std::collections::VecDeque::new(),next:1,cap}),std::sync::Condvar::new()));
    for incoming in listener.incoming(){ let client=incoming?; let g=gate.clone(); let b=backend.clone(); std::thread::spawn(move||{let _=serve_client(client,&b,&g);}); }
    Ok(())
}
struct Job { id:String, pair:serde_json::Value, client:UnixStream, deadline:Option<std::time::SystemTime> }
struct ServeState { active:usize, queue:std::collections::VecDeque<Job>, next:u64, cap:usize }
fn event(e:serde_json::Value){ let mut o=std::io::stdout().lock(); let _=writeln!(o,"{e}");let _=o.flush(); }
fn serve_client(mut client:UnixStream,backend:&str,gate:&std::sync::Arc<(std::sync::Mutex<ServeState>,std::sync::Condvar)>)->Result<()> {
    let raw=line(&mut client)?; if raw.is_empty(){return Ok(())} let req:serde_json::Value=serde_json::from_str(&raw)?;
    let pair=req.get("pair").cloned().ok_or("missing pair")?;
    let deadline=req.get("deadline_ns").and_then(|v|v.as_u64()).map(|ns|std::time::UNIX_EPOCH+std::time::Duration::from_nanos(ns));
    let (lock,cv)=&**gate; let mut s=lock.lock().unwrap(); let id=format!("jev-{}",s.next);s.next+=1;
    if s.active>=s.cap { event(serde_json::json!({"event":"queued","call_id":id})); }
    s.queue.push_back(Job{id:id.clone(),pair,client,deadline});
    loop {
        let position=s.queue.iter().position(|j|j.id==id);
        if position==Some(0)&&s.active<s.cap { let job=s.queue.pop_front().unwrap(); s.active+=1; drop(s); event(serde_json::json!({"event":"admitted","call_id":id}));
            let outcome=run_backend(job,backend);
            let mut st=lock.lock().unwrap(); if let Some((terminal,response))=outcome { st.active-=1; event(serde_json::json!({"event":"terminal","call_id":id,"outcome":terminal})); let _=response; cv.notify_all(); }
            else { /* unknown: deliberately keep slot occupied */ }
            return Ok(());
        }
        if let Some(pos)=position { if s.queue[pos].deadline.is_some_and(|d|std::time::SystemTime::now()>=d){ let mut job=s.queue.remove(pos).unwrap(); let _=writeln!(job.client,"{{\"error\":\"deadline expired\"}}"); return Ok(()) } }
        let (next,_)=cv.wait_timeout(s,std::time::Duration::from_millis(10)).unwrap(); s=next;
    }
}
fn run_backend(mut job:Job,path:&str)->Option<(String,())>{
    let mut backend=UnixStream::connect(path).ok()?;
    let req=serde_json::json!({"call_id":job.id,"pair":job.pair}); serde_json::to_writer(&mut backend,&req).ok()?; backend.write_all(b"\n").ok()?; backend.flush().ok()?;
    let reply=line(&mut backend).ok()?; let v:serde_json::Value=serde_json::from_str(&reply).ok()?;
    if v["call_id"]!=job.id{return None} let t=v["terminal"].as_str()?;
    if !["completed","cancelled","failed"].contains(&t){return None}
    let response=if t=="completed" { serde_json::json!({"result":v["result"]}) } else {serde_json::json!({"error":t})};
    let _=writeln!(job.client,"{response}"); let _=job.client.flush(); Some((t.to_string(),()))
}
fn reply(path:String,request:serde_json::Value,cutoff:std::time::Instant)->Result<()> {
    use std::sync::{Arc,Mutex,mpsc};
    use std::time::Instant;
    use serde_json::{json,Value};
    // One request owns its connection and transaction. Only validated passage answers
    // are published; the response snapshot is never inserted into the relation cache.
    let state=Arc::new(Mutex::new((json!({"mode":"card","partial":true,"rows":[],"verified_passages":0,"shortlisted":null}),false,false)));
    let worker_state=state.clone();
    let (sender,receiver)=mpsc::sync_channel(1);
    let worker=std::thread::spawn(move|| {
        let perform=||->Result<Value>{
            jev_engine::execute_observed(&mut open(&path)?,&request,|pair|{
                {
                    let mut s=worker_state.lock().unwrap();
                    if s.2 || Instant::now()>=cutoff{return Err("reply admission closed".into());}
                    s.1=true;
                }
                let answer=score(pair);
                worker_state.lock().unwrap().1=false;
                answer
            },|progress|{
                let mut s=worker_state.lock().unwrap();
                if !s.2 && Instant::now()<cutoff{s.0=progress;}
            })
        };
        let value=perform().map_err(|e|e.to_string());
        let _=sender.send(value);
    });
    let mut response=match receiver.recv_timeout(cutoff.saturating_duration_since(Instant::now())){
        Ok(Ok(mut value))=>{value["outstanding_scorer"]=false.into();value["drain_pending"]=false.into();value},
        Ok(Err(e)) if e!="reply admission closed"=>return Err(e.into()),
        _=>{let mut s=state.lock().unwrap();s.2=true;let mut v=s.0.clone();
            v["outstanding_scorer"]=s.1.into();v["drain_pending"]=true.into();v}
    };
    response["coverage"]=if response["partial"]==true{"partial"}else{"complete_within_caps"}.into();
    writeln!(std::io::stdout().lock(),"{response}")?;std::io::stdout().flush()?;
    worker.join().map_err(|_|"search worker panicked")?;
    Ok(())
}
