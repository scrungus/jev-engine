"""Standalone acceptance runner for a provisioned local Winnow scorer."""
import argparse
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import time


def sha(data):
    return hashlib.sha256(data).hexdigest()


def run(engine, manifest, fixture, out):
    config = json.loads(Path(manifest).read_text())
    spec = json.loads(Path(fixture).read_text())
    engine = Path(engine).resolve()
    adapter = Path(config["adapter"]).resolve()
    assert sha(engine.read_bytes()) == config["engine_sha256"]
    assert sha(adapter.read_bytes()) == config["adapter_sha256"]
    output = Path(out)
    output.mkdir(exist_ok=False)
    query = spec["query"]
    cases = []

    def invoke(cmd, payload):
        data = subprocess.run(cmd, input=json.dumps(payload), text=True, capture_output=True,
                              timeout=120, check=True)
        return json.loads(data.stdout)

    for n in spec["sizes"]:
        db = output / f"scope-{n}.sqlite"
        def call(op, scope="main", **fields):
            return invoke([str(engine), str(db)], dict(op=op, scope=scope, **fields))

        docs = {str(i): spec["decoy"].format(i=i) for i in range(n-1)}
        docs["winner"] = spec["winner"]
        def write(key, text):
            call("upsert", id=key, text=text, tag="eligible")
        for key, text in docs.items():
            write(key, text)
        call("upsert", scope="outside", id="outside", text=spec["winner"], tag="eligible")
        call("upsert", id="excluded", text=spec["winner"], tag="hidden")
        def direct(text):
            return invoke([sys.executable, "-I", str(adapter)],
                          dict(left=query, right=text, predicate="is supported by", context=None,
                               model=config["model"], schema="choice-v1"))["answer"]
        reference = {key:direct(text) for key,text in docs.items()}
        def check(stage, count, misses, top=None, **opts):
            t = time.perf_counter_ns()
            result = call("search", query=query, predicate="is supported by", tag="eligible",
                          top_k=top or count, **opts)
            wall = time.perf_counter_ns()-t
            ids = sorted(reference, key=lambda k:(-reference[k]["probabilities"]["yes"],k))
            assert set(result["candidate_ids"]) == set(reference) and len(result["candidate_ids"]) == count
            assert result["mode"]=="exhaustive" and result["evaluated"]==count
            assert result["calls"]==misses and result["hits"]==count-misses
            assert [r["id"] for r in result["rows"]]==ids[:top]
            for row in result["rows"]:
                answer=row["answer"]; want=reference[row["id"]]
                assert answer["choice"]==want["choice"]
                assert all(abs(answer["probabilities"][k]-want["probabilities"][k])<=1e-4 for k in ("yes","no"))
            return dict(stage=stage,calls=misses,hits=count-misses,eligible=count,mode=result["mode"],
                        client_ms=wall/1e6,backend_ms=result["backend_eval_ns"]/1e6,
                        cache_file_bytes=db.stat().st_size,first=ids[0])
        stages=[check("cold",n,n),check("bypass",n,n,bypass=True),check("reopen_top3",n,0,top=3)]
        lexical=call("search",query=query,predicate="is supported by",tag="eligible",mode="bm25",candidate_budget=3)
        winner_outside=stages[0]["first"] not in lexical["candidate_ids"]
        assert winner_outside, "synthetic fixture did not distinguish the exact winner from the lexical shortlist"
        for key,text in [("0",spec["update"]),("new",spec["insert"])]:
            write(key,text);reference[key]=direct(text)
        call("delete",id="1");del reference["1"]
        stages.append(check("mutate",n,2))
        cases.append(dict(size=n,stages=stages,exact_winner_outside_bm25_top3=winner_outside,direct_reference_calls=n+2))
    result=dict(cases=cases,engine_sha256=config["engine_sha256"],adapter_sha256=config["adapter_sha256"],
                fixture_sha256=sha(Path(fixture).read_bytes()),runner_sha256=sha(Path(__file__).read_bytes()))
    (output/"report.json").write_text(json.dumps(result,indent=2))
    return result

if __name__=="__main__":
    if not __debug__: raise SystemExit("Run without Python optimization for verification")
    p=argparse.ArgumentParser()
    for k in ("engine","adapter-manifest","fixture","out"):p.add_argument("--"+k,required=True)
    a=p.parse_args()
    print(json.dumps(run(a.engine,a.adapter_manifest,a.fixture,a.out)))
