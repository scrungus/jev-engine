import json
import sqlite3
import tempfile
import unittest
from pathlib import Path
from subprocess import CompletedProcess
from unittest.mock import patch

from arc_lab import inference, source_edits, token_usage, worker_result
from arc_lab.bounded_loop import WorkerRejected, digest, encode
from arc_lab.codex_inference import Codex
from arc_lab.role_profiles import selection
from campaigns.jev.worker_task import run_task


class AnchorDiagnostics(unittest.TestCase):
    def test_worker_to_private_archive(self):
        source = "🔎 aa aa end"
        secret = "untrusted-private-replacement"
        path = "src/main.rs"
        context = dict(source=source, path=path, base_sha256=digest(source.encode()),
                       instructions=source_edits.PREFIX+path+"). Synthetic fixture.")
        for anchor,expected in (("aa","duplicate_anchor"),("missing","missing_anchor"),
                                ("outside","outside_path"),("oversize","envelope_size"),("end",None)):
            with self.subTest(anchor=anchor), tempfile.TemporaryDirectory() as tmp:
                root=Path(tmp)
                state=root/"worker"
                state.mkdir()
                meter=root/"meter.db"
                db=sqlite3.connect(meter)
                token_usage.campaign_scope(db,100)
                edits=[{"old":"🔎","new":"end"},{"old":anchor,"new":secret}]
                if anchor=="oversize":
                    edits[1]["new"]="x"*source_edits.MAX_ENVELOPE
                answer={"result":{"path":"../other" if anchor=="outside" else path,"edits":edits}}
                events=[dict(type="thread.started",thread_id="fixture"),dict(type="turn.started"),
                        dict(type="item.completed",item=dict(type="agent_message",text=json.dumps(answer))),
                        dict(type="turn.completed",usage=dict(input_tokens=5,output_tokens=2))]
                def invoke(packet,account,profile):
                    return inference.invoke(Codex(),inference.request_for(packet,profile,account.operation_id),account,profile)
                wire=[]
                def transport(args,data,*_):
                    wire.append(digest(data))
                    return CompletedProcess([],0,b"\n".join(map(encode,events)),b"")
                with patch("campaigns.jev.task_catalog.packet",return_value=context),patch("arc_lab.launcher.execute",side_effect=transport),patch("campaigns.jev.task_catalog.evaluate",return_value=dict(verdict="passed")) as grader:
                    def run():
                        return run_task(state,db,100,selection("worker"),invoke,task="job-fixture",spec={"id":"job-fixture"},launch_check=lambda *_:None)
                    if expected:
                        with self.assertRaises(WorkerRejected) as caught: run()
                        op=caught.exception.audit[0]
                        self.assertEqual(grader.call_count,0)
                    else:
                        op=run()["operation"]
                        self.assertEqual(grader.call_args.args[0]["source"],"end aa aa "+secret)
                db.close()
                with sqlite3.connect(meter) as reopened:
                    self.assertEqual(token_usage.summary(reopened)["known_tokens"],7)
                    log=worker_result.read(reopened,op)
                self.assertNotIn(secret,json.dumps(log))
                if expected in ("missing_anchor","duplicate_anchor"):
                    d=log["source_edit_rejection"]
                    self.assertEqual((d["subtype"],d["edit_index"],d["section_envelope_sha256"]),(expected,1,wire[0]))
                    self.assertEqual(d["source_sha256"],context["base_sha256"])
                    self.assertEqual(d["edits"][0]["old"],{"chars":1,"source_char_offset":0})
                    self.assertEqual(d["edits"][1]["old"]["source_char_offset"],2 if anchor=="aa" else None)
                    self.assertIsNone(d["edits"][1]["new"]["source_char_offset"])
                    self.assertEqual(caught.exception.anchor_subtype,expected)
                    self.assertLess(len(encode(d)),2048)
                else:
                    self.assertNotIn("source_edit_rejection",log)
