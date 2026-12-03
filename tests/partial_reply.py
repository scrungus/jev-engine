"""Offline packaged smoke test. Requires the delayed synthetic fixture adapter."""
import json, subprocess, time
engine=['/code/jev-engine','/tmp/check.sqlite']
def call(req):
    return json.loads(subprocess.check_output(engine,input=json.dumps(dict(scope='test',**req)).encode()))
call(dict(op='ingest',id='a',text='Inventory contains a key.'))
q=dict(op='search',query='inventory',predicate='supports')
start=time.monotonic()
p=subprocess.Popen(engine,stdin=subprocess.PIPE,stdout=subprocess.PIPE,text=True)
p.stdin.write(json.dumps(dict(scope='test',reply_deadline_ms=150,validation_reserve_ms=40,**q)));p.stdin.close()
r=json.loads(p.stdout.readline());elapsed=time.monotonic()-start
assert r['partial'] and not r['rows'] and r['outstanding_scorer'] and elapsed<.150
p.wait(timeout=5);assert p.returncode==0 and time.monotonic()-start>.25
cold=call(q);warm=call(q)
assert cold['rows']==warm['rows'] and warm['calls']==0 and warm['hits']==2
print('validated partial reply, late scorer drained, complete repeat and exact-cache hits')
