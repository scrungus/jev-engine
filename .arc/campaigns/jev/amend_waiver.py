"""Preview a one-repair measured allowance. Apply only with the exact returned preview digest."""
import argparse
from contextlib import closing
import fcntl
import json
import os
from pathlib import Path
import sqlite3
from arc_lab.waiver_amendment import prepare


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("base",type=Path)
    for name in ("campaign","waived","approval","operation","parent","binding","reason"):
        parser.add_argument("--"+name,required=True)
    parser.add_argument("--amount",required=True,type=int)
    parser.add_argument("--reference-tokens",type=int,help="planned measured reference; required when positive room remains")
    parser.add_argument("--apply",metavar="PREVIEW_SHA256")
    a=parser.parse_args()
    base=a.base.resolve(strict=True)
    lock=os.open(base, os.O_RDONLY|os.O_DIRECTORY)
    try:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        uri=(base/"codex-campaign.sqlite3").as_uri()+"?mode="+("rw" if a.apply is not None else "ro")
        with closing(sqlite3.connect(uri,uri=True)) as db:
            print(json.dumps(prepare(db,a.campaign,a.waived,a.approval,a.operation,a.parent,
                                     a.binding,a.amount,a.reason,a.apply,a.reference_tokens)))
    finally:
        os.close(lock)


if __name__=="__main__":
    main()
