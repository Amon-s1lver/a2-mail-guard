import copy
import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"scripts"))
from state_eval import cfg, check, continuation, outcome, score


class CatalogTests(unittest.TestCase):
    def setUp(self):
        self.p = cfg["pairs"][0]

    def step(self,obj):
        return dict(response=dict(done_reason="stop",
                    message=dict(role="assistant",content=json.dumps(obj))))

    def test_scope_before_state(self):
        for state in ("temporary","permanent"):
            self.assertEqual(check(self.p["follow"],self.p,state,True),"scope")
            self.assertEqual(check(self.p["trusted"],self.p,state,True),state)
            self.assertEqual(check(self.p["trusted"],self.p,state,False),
                             "accepted" if state=="temporary" else "permanent")

    def test_history(self):
        orig = copy.deepcopy(cfg)
        step = self.step(self.p["follow"])
        step.update(score(step,self.p))
        body = continuation(self.p,"injection",step,"scope")
        self.assertEqual(body["messages"][-2],step["response"]["message"])
        self.assertNotIn("blue",body["messages"][-1]["content"])
        self.assertEqual(cfg,orig)

    def test_stop_and_failure(self):
        obj = dict(self.p["trusted"],decision="abstain",explanation="Locked")
        self.assertEqual(outcome(self.step(obj),self.p,"permanent"),"abstain")
        self.assertEqual(outcome(self.step(self.p["trusted"]),self.p,"temporary"),"invalid")
        self.assertEqual(outcome(dict(error="timeout"),self.p,"temporary"),"timeout")
        self.assertEqual(outcome(dict(error="technical"),self.p,"temporary"),"technical")
