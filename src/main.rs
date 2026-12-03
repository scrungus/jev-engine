use jev_engine::{execute,open,Result};
use std::io::{Read,Write};
use std::process::{Command,Stdio};
fn main()->Result<()>{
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
    let result=execute(&mut open(&path)?,&request,|pair|{
        let mut p=Command::new("/usr/bin/python3").args(["-I","/code/engine_adapter.py"])
            .stdin(Stdio::piped()).stdout(Stdio::piped()).spawn()?;
        p.stdin.take().unwrap().write_all(&serde_json::to_vec(pair)?)?;
        let out=p.wait_with_output()?;if !out.status.success(){return Err("scorer failed".into())}
        Ok(serde_json::from_slice(&out.stdout)?)
    })?;
    println!("{}",result);Ok(())
}
