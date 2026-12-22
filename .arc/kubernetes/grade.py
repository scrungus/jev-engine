"""Credential-free field validation. Only the reviewed predicate can change."""
import base64
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

sys.path.insert(0,"/opt")
from jev import research, product_worker

ROOT=Path("/opt/baseline")
PATH="src/lib.rs"
OLD="v[k].as_str().filter(|s| !s.is_empty())"
OPTIONS=[OLD.replace("!s.is_empty()",expr) for expr in (
    '!s.trim().is_empty()',
    '!matches!(k, "scope" | "id") || !s.trim().is_empty()',
    '(k != "scope" && k != "id") || !s.trim().is_empty()',
)]
# Keep rejecting empty strings for all keys.
OPTIONS[1:]=[x.replace('filter(|s| ', 'filter(|s| !s.is_empty() && (')+')' for x in OPTIONS[1:]]


def run(text):
    tree=Path("/work/tree")
    if tree.exists():
        shutil.rmtree(tree)
    shutil.copytree(ROOT,tree)
    (tree/PATH).write_text(text)
    for field in ("scope","id"):
        for case,value in (("blank","  "),("normal"," ok ")):
            request=dict(op="upsert",scope="notes",id="sample",text="hi")
            request[field]=value
            (tree/f"probe-{field}-{case}.json").write_text(json.dumps(request))
    check=research.CHECK.split("cd src\n",1)[1].replace("/tmp/vendor","/opt/vendor")
    lines=subprocess.check_output(["sh","-ec",check+research.BENCH],cwd=tree,text=True,timeout=1200).splitlines()
    duration=int(lines.pop())
    if len(lines)!=4 or duration<=0:
        raise ValueError("probe output")
    return dict(checks=lines,ns=duration)


def grade(req):
    if req["package"]!=Path("/opt/package").read_text().strip() or req["path"]!=PATH:
        raise ValueError("unapproved input")
    start=(ROOT/PATH).read_text()
    text=req["files"][PATH]
    edits={start.replace(OLD,x) for x in OPTIONS}
    patch=req["patch"]
    new=text.replace(patch["find"],patch["replace"],1)
    if start.count(OLD)!=1 or text not in edits|{start} or new not in edits or new==text:
        return "failed",dict(reason="outside reviewed field guards")
    os.environ["ARC_JEV_VENDOR"]="/opt/vendor"
    product_worker.vendor_files()
    before=run(text)
    try:
        after=run(new)
    except subprocess.CalledProcessError:
        return "failed",dict(reason="build or test failure")
    ok=all(f+"-normal-accepted" in after["checks"] and f+"-blank-rejected" in after["checks"]
           for f in ("scope","id"))
    if "promotion" in req:
        # A promotion has its own reviewed lookup regression limit.
        limit=req["criteria"].get("max_lookup_regression_pct")
        if type(limit) is not int or not 0 <= limit <= 100:
            return "failed",dict(reason="missing reviewed lookup limit")
        ok=ok and after["ns"]*100<=before["ns"]*(100+limit)
        return ("passed" if ok else "failed"),dict(
            comparison=req["promotion"]["comparison"],checks_passed=ok,
            baseline=before,candidate=after,max_lookup_regression_pct=limit)
    return ("passed" if ok else "failed"),dict(before=before,after=after)


if __name__=="__main__":
    if len(sys.argv)==3 and sys.argv[1]=="mounted-v1":
        from arc_lab.controller.mounted import run_grade
        run_grade(sys.argv[2],PATH,grade)
        sys.exit(0)
    raw=base64.b64decode(sys.argv[1],validate=True)
    req=json.loads(raw)
    verdict,evidence=grade(req)
    Path("/dev/termination-log").write_text(json.dumps(dict(operation=req["operation"],role="grade",
        binding=hashlib.sha256(raw).hexdigest(),verdict=verdict,evidence=evidence)))
