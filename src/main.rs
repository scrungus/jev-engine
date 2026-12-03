use jev_engine::{execute,open,Result};
use std::io::{Read,Write};
use std::process::{Command,Stdio};
fn main()->Result<()>{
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
        let mut p=Command::new("/usr/bin/python3").args(["-I","/code/engine_adapter.py"])
            .stdin(Stdio::piped()).stdout(Stdio::piped()).spawn()?;
        p.stdin.take().unwrap().write_all(&serde_json::to_vec(pair)?)?;
        let out=p.wait_with_output()?;if !out.status.success(){return Err("scorer failed".into())}
        Ok(serde_json::from_slice(&out.stdout)?)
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
