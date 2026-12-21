"""JEV research entry points for the ARC project API."""
import os
import sys
from tempfile import TemporaryDirectory

from arc_lab.accepted_tip import AcceptedTip
from arc_lab.cli import main


def run(context, argv):
    os.environ["ARC_JEV_PRODUCT_REPO"] = str(context.repo)
    if argv[:1] == ["commission"]:
        from campaigns.jev import commission
        sys.argv = ["commission", *argv[1:]]
        return commission.main()
    from campaigns import REGISTRY, SETUP_INPUT
    return main(["--home", str(context.home), *argv], profiles=(REGISTRY, SETUP_INPUT))


def evaluate(context, baseline, candidate, argv):
    from campaigns.jev.research import grade
    if argv:
        raise ValueError("JEV takes no evaluator flags")
    with TemporaryDirectory() as tmp:
        store = AcceptedTip(tmp, context.repo, baseline)
        try:
            result = grade(store, candidate, baseline, True)
        finally:
            store.db.close()
    return {"verdict": "passed" if result["passed"] else "failed", "evidence": result}
