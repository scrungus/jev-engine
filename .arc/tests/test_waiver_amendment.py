import json
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from uuid import uuid4
from arc_lab import receipt_waiver, token_usage as meter, waiver_amendment as amend
from arc_lab.role_profiles import selection


class Amendment(unittest.TestCase):
    def setUp(self):
        directory=tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.base=Path(directory.name)
        self.path=self.base/"codex-campaign.sqlite3"
        self.db=sqlite3.connect(self.path)
        self.addCleanup(self.db.close)
        self.scope,_=meter.campaign_scope(self.db,100)
        self.parent,self.waived,self.approval,self.op=(str(uuid4()) for _ in range(4))
        self.profile=selection("worker")
        self.assertTrue(meter.reserve(self.db,self.parent,100,profile=self.profile))
        self.settle(self.parent,10)
        self.assertTrue(meter.reserve(self.db,self.waived,100))
        receipt_waiver.record(self.db,self.scope,self.waived,"fixture",10,"interrupted","checkpoint")
        self.original=list(self.db.execute("SELECT * FROM receipt_waivers"))
        self.assertTrue(meter.reserve(self.db,"last",100))
        self.settle("last",13)
        self.spec={"id":"job-fixture-repair","repair":{"original_worker":self.parent,"scope":"fixture"}}
        self.pair=amend.binding(self.spec)
        from arc_lab import pending_worker,bounded_loop
        registered=dict(campaign_id=self.scope,pending_worker=dict(task=str(uuid4()),choice="worker:job-fixture-repair",spec=self.spec))
        pending_worker.save(self.db,registered)
        self.db.execute("INSERT INTO campaign_reports VALUES(?)",(bounded_loop.digest(bounded_loop.encode(registered)),))
        self.db.commit()

    def settle(self,op,total):
        self.assertTrue(meter.observe(self.db,op,"thread-"+op,dict(input_tokens=total-1,output_tokens=1)))

    def cli(self,*extra,amount=20,reason="one repair",approval=None,ok=True):
        args=[sys.executable,"-m","campaigns.jev.amend_waiver",str(self.base),
              "--campaign",self.scope,"--waived",self.waived,"--approval",approval or self.approval,
              "--operation",self.op,"--parent",self.parent,"--binding",self.pair[1],
              "--reason",reason,"--amount",str(amount),*extra]
        proc=subprocess.run(args,text=True,capture_output=True)
        self.assertEqual(proc.returncode==0,ok,proc.stderr)
        return json.loads(proc.stdout) if ok else proc.stderr

    def admit(self,operation=None,pair=None):
        return meter.reserve(self.db,operation or self.op,100,profile=self.profile,repair=pair or self.pair)

    def test_preview_replay_binding_and_residual(self):
        before=self.path.read_bytes()
        preview=self.cli()
        self.assertEqual(self.path.read_bytes(),before)
        self.assertEqual((preview["prior_ceiling"],preview["ceiling"],preview["known_tokens"]),(20,40,23))
        self.cli("--apply",preview["preview"])
        self.assertEqual(self.cli("--apply",preview["preview"])["status"],"already applied")
        self.cli("--apply",preview["preview"],reason="different",ok=False)
        self.cli(approval=str(uuid4()),ok=False)
        self.assertFalse(meter.reserve(self.db,"planner",100))
        self.assertFalse(self.admit(str(uuid4())))
        self.assertFalse(self.admit(pair=(self.parent,"a"*64)))
        self.assertTrue(self.admit())
        with self.assertRaises(RuntimeError): self.admit(str(uuid4()))
        self.settle(self.op,4)
        self.settle(self.op,4)
        self.assertFalse(self.admit(str(uuid4())))
        self.assertFalse(meter.reserve(self.db,"retry",100))
        self.assertEqual(list(self.db.execute("SELECT * FROM receipt_waivers")),self.original)
        self.assertEqual(meter.summary(self.db)["known_tokens"],27)
        self.assertEqual(self.db.execute("SELECT count(*) FROM repair_admissions").fetchone(),(1,))

    def test_stale_late_equality_and_nominal_cap(self):
        preview=self.cli()
        self.cli(amount=81,ok=False)
        self.settle(self.waived,4)
        self.cli("--apply",preview["preview"],ok=False)
        exact=self.cli(amount=8)
        self.cli("--apply",exact["preview"],amount=8)
        self.settle(self.waived,4)
        self.assertEqual(meter.summary(self.db)["known_tokens"],27)
        self.assertEqual(self.db.execute("SELECT count(*) FROM waiver_repair_amendments").fetchone(),(1,))
        # A different fixture below reaches equality by a real late settlement.
        self.assertTrue(self.admit())

    def test_equality_after_apply(self):
        p=self.cli(amount=7)
        self.cli("--apply",p["preview"],amount=7)
        self.settle(self.waived,4)
        self.assertEqual(meter.summary(self.db)["known_tokens"],27)
        self.assertFalse(self.admit())

    def test_idle_lock(self):
        import fcntl,os
        lock=os.open(self.base,os.O_RDONLY)
        try:
            fcntl.flock(lock,fcntl.LOCK_EX)
            self.cli(ok=False)
        finally:
            os.close(lock)

    def test_pending_repair_dispatch_once(self):
        from arc_lab import bounded_loop, pending_worker, limit_policy
        choice="worker:job-fixture-repair"
        task=str(uuid4())
        report=dict(campaign_id=self.scope,results=[],pending_worker=dict(task=task,choice=choice,
                    spec=self.spec,worker_profile=self.profile,catalog_sha256="catalog",prediction="fixture"))
        pending_worker.save(self.db,report)
        self.db.execute("INSERT INTO campaign_reports VALUES(?)",(bounded_loop.digest(bounded_loop.encode(report)),))
        self.db.commit()
        p=self.cli()
        self.cli("--apply",p["preview"])
        calls=[]
        def dispatch(key,task_id,prediction):
            calls.append(key)
            op=amend.grant(self.db,self.pair)[0]
            self.assertTrue(meter.reserve(self.db,op,100,profile=self.profile,repair=self.pair))
            self.settle(op,3)
            return {"fixture":True},{"verdict":"fixture"}
        def resume():
            return pending_worker.resume(self.db,report,self.scope,{choice[7:]:self.spec},"catalog",{choice:1},
                                         100,dispatch,self.profile)
        self.assertEqual(resume(),resume())
        self.assertEqual(calls,[choice])
        self.assertFalse(self.admit())
        self.assertEqual(meter.summary(self.db)["known_tokens"],26)

    def test_insufficient_reference_and_scoped_replay(self):
        # Replace setup with a synthetic history matching the requested pre-admission arithmetic.
        with self.db:
            self.db.execute("UPDATE campaign_scope SET token_limit='9000000'")
            self.db.execute("UPDATE codex_attempts SET input_total=8652622,output_total=1 WHERE operation=?", (self.parent,))
            self.db.execute("UPDATE codex_attempts SET input_total=36,output_total=1 WHERE operation='last'")
            self.db.execute("UPDATE receipt_waivers SET known_at_waiver=8652623,allowance=4337,measured_ceiling=8656960")
        self.assertEqual(meter.summary(self.db)["known_tokens"],8652660)
        terms=["--reference-tokens","11052"]
        self.cli(amount=6752,ok=False)
        self.cli(*terms,amount=6751,ok=False)
        self.cli(*terms,"--binding","0"*64,amount=6752,ok=False)
        preview=self.cli(*terms,amount=6752)
        self.assertEqual(preview["ceiling"],8663712)
        self.cli(*terms,"--apply",preview["preview"],amount=6752)
        def scoped(op):
            return meter.reserve(self.db,op,9000000,profile=self.profile,repair=self.pair)
        self.assertTrue(scoped(self.op))
        self.settle(self.op,2)
        self.assertFalse(scoped(self.op))
        self.assertFalse(scoped(str(uuid4())))
        self.assertTrue(meter.reserve(self.db,"separate-authorized-fixture",9000000))
