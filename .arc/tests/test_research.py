import json
from pathlib import Path
import sqlite3
import subprocess
import tempfile
import unittest
from unittest.mock import Mock

from arc_lab.accepted_tip import AcceptedTip
from arc_lab.bounded_loop import run
from arc_lab.research import Research, BRANCH


class ResearchTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.source = self.root / "product"
        self.source.mkdir()
        self.git("init", "-qb", "main")
        self.start = self.commit("base")
        self.grade = Mock(return_value=dict(passed=True, benchmark={"checks": 1}))
        self.pr = Mock(return_value="test-url")
        self.open_store()

    def open_store(self):
        self.store = AcceptedTip(self.root / "accepted", self.source, self.start)
        self.addCleanup(self.store.db.close)
        self.project = Research(self.store, str(self.source), "owner/product", self.grade, self.pr, delegate_paths=("src/lib.rs",))

    def git(self, *args):
        return subprocess.check_output(["git", "-C", self.source, *args]).decode().strip()

    def commit(self, text, path="src/lib.rs"):
        file = self.source / path
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(text + "\n")
        self.git("add", path)
        self.git("-c", "user.name=test", "-c", "user.email=test@localhost", "commit", "-qm", text)
        return self.git("rev-parse", "HEAD")

    def worker(self, passed=True):
        self.store.admit("job", ["src/lib.rs"], "a"*64)
        return self.store.finish("job", {"src/lib.rs": b"worker\n"}, lambda *_: (passed, "b"*64))

    def test_migration_allows_only_package_changes(self):
        from unittest.mock import patch
        from campaigns.jev import migrate_research
        with patch.object(migrate_research.product_worker, "REV", self.store.tip()):
            self.commit("manifest", ".arc/project.json")
            view = self.project.poll()
            self.assertTrue(view["project_changed"])
            self.assertEqual(view["diff"], "")
            migrate_research.verify_upstream(self.store, view["main"])
            self.commit("engine change")
            with self.assertRaisesRegex(ValueError, "product changes"):
                migrate_research.verify_upstream(self.store, self.project._fetch())

    def test_poll_resume_and_failed_grade(self):
        self.project.poll()
        upstream = self.commit("fix")
        view = self.project.offer()
        self.assertIn("+fix", view["diff"])
        self.project.act(view, "upstream:defer", "finish benchmark")
        self.open_store()
        view = self.project.poll()
        self.assertEqual(view["reviewed"], upstream)
        self.assertEqual(view["integrated"], self.start)
        self.grade.return_value = {"passed": False}
        self.project.act(view, "upstream:merge", "check now")
        self.assertEqual(self.git("rev-parse", BRANCH), self.start)
        self.grade.return_value = {"passed": True}
        result = self.project.act(view, "upstream:merge", "retry")
        self.assertEqual(self.git("rev-parse", BRANCH), result["candidate"])
        self.assertEqual(self.project.poll()["integrated"], upstream)
        self.assertEqual(self.git("rev-parse", "main"), upstream)
        self.assertEqual(self.project.choices(self.project.poll()), {})

    def test_stale_decision_and_diverged_remote(self):
        self.commit("one")
        view = self.project.offer()
        head = self.commit("two")
        result = self.project.act(view, "upstream:merge", "try")
        self.assertIn("stale", result["outcome"])
        self.grade.assert_not_called()
        self.git("update-ref", BRANCH, head)
        with self.assertRaisesRegex(ValueError, "independently"):
            self.project.poll()

    def test_conflict_and_delegated_resolution(self):
        self.worker()
        self.commit("upstream")
        view = self.project.offer(True)
        self.assertEqual(view["conflicts"], ["src/lib.rs"])
        self.assertNotIn("upstream:merge", view["actions"])
        self.assertIn("upstream:delegate", view["actions"])
        self.project.act(view, "upstream:adapt", "combine", '{"src/lib.rs":"research"}',
                         ("src/lib.rs", b"resolved\n"))
        self.assertEqual(self.git("show", BRANCH + ":src/lib.rs"), "resolved")
        self.assertEqual(self.git("show", "main:src/lib.rs"), "upstream")
        self.assertEqual(self.project.poll()["history"][0]["action"], "upstream:delegate")

    def test_worker_publication_and_proposal_retry(self):
        candidate = self.worker()["candidate"]
        self.open_store()
        view = self.project.poll()
        self.assertEqual(self.git("rev-parse", BRANCH), candidate)
        self.assertEqual(self.store.admit("next", ["src/lib.rs"], "b"*64)["base"], candidate)
        self.grade.return_value = {"passed": True}
        self.project.act(view, "research:propose", "missing benchmark")
        self.pr.assert_not_called()
        self.grade.return_value = {"passed": True, "benchmark": {"elapsed": 5}}
        for _ in range(2):
            self.assertEqual(self.project.act(view, "research:propose", "ready")["url"], "test-url")
        self.pr.assert_called_once()
        self.assertEqual(self.git("rev-parse", self.pr.call_args.args[1]), candidate)
        self.assertEqual(self.git("rev-parse", "main"), self.start)

    def test_rejection_never_published(self):
        self.worker(False)
        self.project.poll()
        self.assertEqual(self.git("rev-parse", BRANCH), self.start)

    def test_planner_polls_each_turn_and_resume(self):
        db = sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        packets = []
        def plan(packet):
            packets.append(packet)
            if len(packets) == 1:
                self.commit("during planning")
                choice = "trial"
            else:
                self.assertNotIn("trial2", packet["available"])
                choice = "upstream:merge"
            return dict(choice=choice, rationale="ready", prediction="ok", alternatives="none"), dict(thread=str(len(packets)), usage=dict(input_tokens=1,output_tokens=2))
        def invoke():
            return run(db, {}, {"trial": "one", "trial2": "two"}, plan, lambda key: ({}, {}),
                       research=self.project)
        invoke()
        self.assertEqual(len(packets), 2)
        self.assertIn("+during planning", packets[1]["research"]["diff"])
        self.assertEqual(self.project.state()["integrated"], self.git("rev-parse", "main"))
        with unittest.mock.patch.object(self.project, "poll", wraps=self.project.poll) as poll:
            invoke()
            poll.assert_called_once()



    # Exercise real snapshot registration, metering and handoff without a model login.
    def test_serial_commission(self):
        self.commission_fixture(False)

    def test_async_commission(self):
        self.commission_fixture(True)

    def commission_fixture(self, parallel):
        import contextlib
        import io
        import os
        import sys
        from unittest.mock import patch
        from campaigns.jev import commission, product_worker, research
        from arc_lab.inference import request_for
        self.commit('fn field() { filter(|s| !s.is_empty()) }')
        pin = self.git("rev-parse", "HEAD")
        base = self.root / "campaign"
        base.mkdir()
        (base/"research.json").write_text(json.dumps({"repository": research.REPO}))
        catalog = base/"catalog.json"
        catalog.write_text(Path(product_worker.__file__).with_name("worker-catalog.json").read_text().replace(product_worker.REV, pin))
        seen = []
        def planner(packet, account, profile):
            receipt = dict(thread=account.operation_id, usage=dict(input_tokens=1, output_tokens=2),
                           output_sha="b"*64)
            if profile["role"] == "mastermind":
                if parallel:
                    self.assertIn("research", packet)
                    choice = next((k for k in packet["available"] if k.startswith("job-field-")), "stop")
                    return dict(choice=choice, prediction="ok"), receipt
                self.assertIn("research", packet)
                choice = ["worker:job-field-id", "worker:job-field-scope", "stop"][len(seen)]
                return dict(choice=choice, rationale="test", prediction="ok", alternatives="none"), receipt
            self.assertEqual(request_for(packet, profile).workspace, "registered-source")
            seen.append(packet["revision"])
            name = packet["field"]
            anchor = "filter(|s| !s.is_empty())"
            updated = packet["source"].replace(anchor, anchor+f'.filter(|s| k != "{name}" || !s.trim().is_empty())')
            return dict(path=packet["path"], source=updated, base_sha256=packet["base_sha256"]), receipt

        def check(inputs, vendor, script):
            probe = json.loads(inputs["fixture-blank.json"])
            field = "id" if probe["id"].strip() == "" else "scope"
            state = "rejected" if f'k != "{field}"' in inputs["src/lib.rs"].decode() else "accepted"
            return f"blank:{state}\npadded:accepted\nnormal:accepted"

        policy = Path(product_worker.__file__).with_name("async-policy.json")
        options = ["--async-policy", str(policy), "--async-policy-sha256", product_worker.sha(policy.read_bytes())] if parallel else []
        with (patch.object(research, "REMOTE", str(self.source)),
              patch.object(product_worker, "REV", pin),
              patch.object(product_worker, "vendor_files", return_value={}),
              patch.object(product_worker, "check", side_effect=check),
              patch.object(commission.launcher, "preflight"),
              patch.object(commission, "brief", return_value="fixture"),
              patch.object(commission, "plan", side_effect=planner),
              patch.dict(os.environ, ARC_JEV_PRODUCT_REPO=str(self.source)),
              patch.object(sys, "argv", ["commission", str(base), str(base/"state"),
                           "--worker-catalog", str(catalog), "--worker-catalog-sha256", product_worker.sha(catalog.read_bytes()),
                           *options, "--token-limit", "500000", "--worker-only", "--compact-handoff"]),
              contextlib.redirect_stdout(io.StringIO()) as output):
            commission.main()
        self.assertEqual(json.loads(output.getvalue())["experiments"], 2)
        self.assertEqual(seen[0], pin)
        self.assertNotEqual(seen[1], pin)
        self.assertEqual(self.git("show", BRANCH + ":src/lib.rs").count("trim()"), 2)

    def test_metered_delegation(self):
        from unittest.mock import patch
        import os
        from arc_lab import token_usage
        from campaigns.jev import worker_task, product_worker

        db = sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        token_usage.initialize(db)
        campaign, limit = token_usage.campaign_scope(db, 10000)
        store = AcceptedTip(self.root/"workers"/campaign, self.source, self.start)
        self.addCleanup(store.db.close)
        project = Research(store, str(self.source), "owner/product", self.grade, self.pr, delegate_paths=("src/lib.rs",))
        store.admit("one", ["src/lib.rs"], "a"*64)
        store.finish("one", {"src/lib.rs": b"worker\n"}, lambda *_: (True, "c"*64))
        self.commit("upstream")
        view = project.offer(True)
        state = self.root/"worker"
        state.mkdir()
        def invoke(packet, account, profile):
            self.assertIn("upstream", packet["untrusted_merge"])
            self.assertTrue(account.launch_phase.tree_seed)
            return (dict(path=packet["path"], base_sha256=packet["base_sha256"], source="combined\n"),
                    dict(thread=account.operation_id, usage=dict(input_tokens=4, output_tokens=1),
                         output_sha="d"*64))
        with (patch.dict(os.environ, ARC_JEV_PRODUCT_REPO=str(self.source)),
              patch.object(product_worker, "REV", self.start),
              patch.object(product_worker, "vendor_files", return_value={})):
            result = worker_task.run_task(
                state, db, limit, dict(role="worker", backend="codex-snapshot",
                requested_model=None, requested_effort=None), invoke, task="upstream-conflict",
                launch_check=lambda *_: None, accepted_directory=self.root/"workers",
                integration=(project, view, dict(prediction="combine", rationale="resolve")))
        self.assertEqual(result["artifact"]["outcome"], "accepted")
        self.assertEqual(token_usage.summary(db)["known_tokens"], 5)
        self.assertEqual(self.git("show", BRANCH + ":src/lib.rs"), "combined")

    def test_scoped_adaptation_and_unrelated_edit_refused(self):
        self.commit("upstream text")
        view = self.project.offer()
        result = self.project.act(view, "upstream:adapt", "scope check",
                                  json.dumps({"other": {"old": "x", "new": "y"}}))
        self.assertEqual(result["outcome"], "path outside upstream change")
        self.grade.assert_not_called()
        self.project.act(view, "upstream:adapt", "retain compatibility",
                         json.dumps({"src/lib.rs": {"old": "text", "new": "adapted"}}))
        self.assertEqual(self.git("show", BRANCH+":src/lib.rs"), "upstream adapted")

    def test_interrupted_publication_recovers(self):
        from unittest.mock import patch
        self.project.poll()
        self.commit("fix")
        view = self.project.offer()
        real = self.project.git
        def interrupt(*args, **kwargs):
            if args[0] == "push":
                raise TimeoutError("network")
            return real(*args, **kwargs)
        with patch.object(self.project, "git", side_effect=interrupt), self.assertRaises(TimeoutError):
            self.project.act(view, "upstream:merge", "merge")
        self.open_store()
        self.assertEqual(self.project.poll()["tip"], self.git("rev-parse", BRANCH))
        self.grade.assert_called_once()
