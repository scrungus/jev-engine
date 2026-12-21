"""Stage a JEV migration from a verified, idle predecessor. Never reserve a turn."""
import argparse
from contextlib import closing
import fcntl
import json
import os
from pathlib import Path
import sqlite3

from arc_lab import token_usage
from arc_lab.accepted_tip import AcceptedTip
from arc_lab.research import Research
from . import research, product_worker
from .commission import brief, digest

CANDIDATE = "2a7b2d67cc948a8e4301fea6aabd80afd82ba6c3"
PARENTS = [product_worker.REV, "2b869b2706cd8fd1e3f6491aa1729fd5a8ed5c1b"]


def checkpoint(base, prior):
    if prior.parent.parent != base or prior.name != "loop.db":
        raise ValueError("predecessor must belong to this campaign")
    with closing(sqlite3.connect((base/"codex-campaign.sqlite3").as_uri()+"?mode=ro", uri=True)) as db, \
            closing(sqlite3.connect(prior.as_uri()+"?mode=ro", uri=True)) as history:
        campaign, limit = db.execute("SELECT campaign_id,token_limit FROM campaign_scope").fetchone()
        last = db.execute("SELECT state FROM serial_successors ORDER BY rowid DESC LIMIT 1").fetchone()
        if last != (str(prior.parent),):
            raise ValueError("stale predecessor")
        for query in ("SELECT 1 FROM limit_tasks WHERE finished=0",
                      "SELECT 1 FROM async_runs WHERE result IS NULL",
                      "SELECT 1 FROM catalog_handoffs WHERE phase IN ('queued','claimed')"):
            if token_usage.receipt_waiver.exists(db, query.split()[3]) and db.execute(query).fetchone():
                raise ValueError("unresolved campaign work")
        rows = history.execute("SELECT kind,payload,sha FROM loop_events ORDER BY id").fetchall()
        if not rows or rows[0][0] != "start" or rows[-1][0] != "finished" or any(
                digest(payload) != sha for _, payload, sha in rows):
            raise ValueError("invalid predecessor ledger")
        start, report = json.loads(rows[0][1]), json.loads(rows[-1][1])
        if (start["campaign_id"] != campaign or report["campaign_id"] != campaign or
                start["commission"]["filtered_sha256"] != digest(brief(base/"brief.md").encode()) or
                "pending_worker" in report or not db.execute(
                    "SELECT 1 FROM campaign_reports WHERE sha=?", (rows[-1][2],)).fetchone()):
            raise ValueError("unverified campaign checkpoint")
        usage = token_usage.summary(db)
        ceiling = min(int(limit), usage.get("measured_admission_ceiling", int(limit)))
        if token_usage.receipt_waiver.blocks(usage):
            raise ValueError("unaccounted operations")
        return dict(campaign=campaign, predecessor=rows[-1][2], usage=usage,
                    ledger_sha256=digest((base/"codex-campaign.sqlite3").read_bytes()),
                    budget_blocked=usage["known_tokens"] >= ceiling)


def verify_upstream(store, upstream):
    # The package move must leave the reviewed engine byte-for-byte intact.
    store.git("merge-base", "--is-ancestor", product_worker.REV, upstream)
    if store.git("diff", "--name-only", "-z", product_worker.REV, upstream, "--", ":(exclude,top).arc/**"):
        raise ValueError("unexpected upstream product changes")


def stage(base, prior, destination, publish=False):
    # This staging tree contains only the new controller state. Never clone a live meter.
    fd = os.open(base, os.O_RDONLY | os.O_DIRECTORY)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        before = checkpoint(base, prior)
        destination.mkdir(mode=0o700, parents=True, exist_ok=False)
        store = AcceptedTip(destination/"accepted"/before["campaign"],
                            os.environ["ARC_JEV_PRODUCT_REPO"], product_worker.REV)
        with closing(store.db):
            project = Research(store, research.REMOTE, research.REPO, research.grade)
            parents = store.git("show", "-s", "--format=%P", CANDIDATE).decode().split()
            verify_upstream(store, project._fetch())
            if parents != PARENTS:
                raise ValueError("unexpected migration ancestry or upstream")
            evidence = research.grade(store, CANDIDATE, product_worker.REV, True)
            if not evidence["passed"] or not evidence.get("benchmark"):
                raise ValueError("migration grade failed")
            if checkpoint(base, prior) != before:
                raise ValueError("campaign changed while grading")
            view = dict(main=product_worker.REV, tip=store.tip())
            with store.db:
                project.log(view, "migration", "Reconcile routing, deadlines and partial replies. "
                            "Exclude the rejected metered-51 scorer.", "publishing", CANDIDATE, evidence)
            if publish:
                project.publish()
            manifest = dict(before, evidence=evidence, published=publish)
            (destination/"migration.json").write_text(json.dumps(manifest, indent=2)+"\n")
            (destination/"research.json").write_text(json.dumps(dict(repository=research.REPO))+"\n")
            return manifest
    finally:
        os.close(fd)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("base", type=Path)
    parser.add_argument("prior", type=Path)
    parser.add_argument("destination", type=Path)
    parser.add_argument("--publish", action="store_true", help="publish only the graded research branch")
    args = parser.parse_args()
    print(json.dumps(stage(args.base.resolve(), args.prior.resolve(), args.destination, args.publish)))
