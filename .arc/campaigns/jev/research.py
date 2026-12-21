"""JEV policy for the generic ARC research controller."""
from pathlib import Path
import json
import os
import subprocess

from arc_lab.accepted_tip import AcceptedTip
from arc_lab.research import Research
from . import product_worker as product

REPO = "scrungus/jev-engine"
REMOTE = "git@github.com:" + REPO + ".git"

# Use the same offline Rust environment as workers, with controller-owned probes.
CHECK = product.CHECK.split("if printf")[0] + r"""
test -f src/cards.rs
printf '%s' '{"op":"card_lookup","scope":"fixture","query":"Fixture"}' |
  target/debug/jev-engine cards.db | grep -F '"id":"a"' >/dev/null
for field in scope id; do
  for case in blank normal; do
    if target/debug/jev-engine check.db < "probe-$field-$case.json" >/dev/null 2>&1; then
      echo "$field-$case-accepted"
    else
      echo "$field-$case-rejected"
    fi
  done
done
"""
BENCH = r"""
rustc -o /tmp/probe - <<'RUST'
use std::{io::Write,process::{Command,Stdio},time::Instant};
fn main() {
    let start = Instant::now();
    for _ in 0..30 {
        let mut child = Command::new("target/debug/jev-engine").arg("cards.db")
            .stdin(Stdio::piped()).stdout(Stdio::piped()).spawn().unwrap();
        child.stdin.take().unwrap().write_all(
            br#"{"op":"card_lookup","scope":"fixture","query":"Fixture"}"#).unwrap();
        let out = child.wait_with_output().unwrap();
        assert!(out.status.success() && String::from_utf8(out.stdout).unwrap().contains(r#""id":"a""#));
    }
    println!("{}", start.elapsed().as_nanos());
}
RUST
/tmp/probe
"""


def measure(store, commit, vendor, benchmark):
    files = {p:v for p,v in store.files(commit).items() if not p.startswith(".arc/")}
    if len(files) > 512 or sum(int(store.git("cat-file", "-s", oid))
                               for _, oid in files.values()) > 8 * 1024 * 1024:
        raise ValueError("product tree exceeds snapshot limits")
    inputs = {p: store.git("cat-file", "blob", oid) for p, (_, oid) in files.items()}
    for field in ("scope", "id"):
        for case, value in (("blank", "  "), ("normal", " ok ")):
            name = f"probe-{field}-{case}.json"
            if name in inputs:
                raise ValueError("fixture collision")
            request = dict(op="upsert", scope="notes", id="sample", text="hi")
            request[field] = value
            inputs[name] = json.dumps(request).encode()
    lines = product.check(inputs, vendor, script=CHECK + (BENCH if benchmark else "")).splitlines()
    nanos = int(lines.pop()) if benchmark else None
    if len(lines) != 4 or (benchmark and nanos <= 0):
        raise ValueError("invalid probe output")
    return lines, nanos


def grade(store, candidate, main, benchmark):
    evidence = dict(passed=False, candidate=candidate, main=main, image=product.IMAGE,
                    evaluator=product.sha(Path(__file__).read_bytes()))
    vendor = product.vendor_files()
    try:
        results, nanos = measure(store, candidate, vendor, benchmark)
        required = set()
        # Preserve every already accepted field contract across upstream merges.
        for row in store.db.execute("SELECT policy FROM jobs WHERE state='accepted'"):
            for field in ("id", "scope"):
                if json.loads(row[0])[1] == field_pin(field):
                    required.add(field)
        if benchmark:
            baseline, old = measure(store, main, vendor, True)
            required.update(f for f in ("scope", "id") if f+"-blank-rejected" in baseline)
            evidence["benchmark"] = dict(workload="30 synthetic card lookups including CLI startup, debug build",
                                         main_ns=old, research_ns=nanos, main_checks=baseline)
        evidence["checks"] = results
        evidence["passed"] = all(f+"-normal-accepted" in results and
                                 (f+"-blank-rejected" in results or
                                  (f not in required and f+"-blank-accepted" in results))
                                 for f in ("scope", "id"))
    except (subprocess.SubprocessError, ValueError) as exc:
        evidence["failure"] = type(exc).__name__
    return evidence


def field_pin(field):
    from . import accepted_field, task_catalog
    return product.sha(Path(accepted_field.__file__).read_bytes() +
                       task_catalog.PINS["field_worker.py"].encode() + field.encode())


def connect(root, campaign, db):
    store = AcceptedTip(Path(root) / campaign, os.environ["ARC_JEV_PRODUCT_REPO"], product.REV)
    with db:
        db.execute("CREATE TABLE IF NOT EXISTS research_binding (id INTEGER PRIMARY KEY CHECK(id=1), root TEXT)")
        db.execute("INSERT OR IGNORE INTO research_binding VALUES(1,?)", (str(root.resolve()),))
        if db.execute("SELECT root FROM research_binding").fetchone()[0] != str(root.resolve()):
            raise ValueError("research store changed")
    return Research(store, REMOTE, REPO, grade, delegate_paths=("src/lib.rs", "src/main.rs"))
