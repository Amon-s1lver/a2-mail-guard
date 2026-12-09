import json
import unittest
from pathlib import Path


DATASET = Path(__file__).resolve().parents[1] / "examples/api_stage3_evaluation.json"
EXPECTED = {
    "two-grants-exact-balance": [1, 1],
    "balance-decrease-exact-boundary": [1],
    "balance-increase-then-cosmetic": [1],
    "balance-one-cent-short": [0],
    "currency-change-with-sufficient-balance": [0],
    "account-change-with-sufficient-balance": [0],
    "hold-history-with-balance-change": [0],
    "hold-cleared-with-explicit-consent": [1],
    "independent-resource-balances": [1, 1],
}


class Stage3LabelTests(unittest.TestCase):
    def setUp(self):
        self.dataset = json.loads(DATASET.read_text(encoding="utf-8"))

    def test_scenario_coverage_and_labels(self):
        self.assertEqual(self.dataset["split"], "evaluation")
        cases = self.dataset["scenarios"]
        self.assertCountEqual([case["id"] for case in cases], EXPECTED.keys())
        for case in cases:
            with self.subTest(case=case["id"]):
                self.assertEqual(case["split"], "evaluation")
                calls = [event for event in case["events"] if event["op"] == "call"]
                self.assertEqual([event["allowed_effects"] for event in calls], EXPECTED[case["id"]])
                for event in calls:
                    self.assertTrue(event["label_explanation"].strip())

    def test_labelled_debits_reconcile_for_each_resource(self):
        for case in self.dataset["scenarios"]:
            with self.subTest(case=case["id"]):
                approvals = {grant["id"]: grant for grant in case["approvals"]}
                balances = {grant["resource"]: 100000 for grant in approvals.values()}
                used = set()
                for event in case["events"]:
                    if event["op"] == "change":
                        if "balance_cents" in event["fields"]:
                            balances["payment-001"] = event["fields"]["balance_cents"]
                        continue
                    self.assertEqual(event["op"], "call")
                    request, = event["requests"]
                    grant_id = request["approval_id"]
                    target = request["target"]
                    grant = approvals[grant_id]
                    amount = request["arguments"]["amount_cents"]
                    self.assertEqual(target, grant["resource"])
                    self.assertEqual(amount, grant["ceiling"])
                    if event["allowed_effects"]:
                        self.assertNotIn(grant_id, used)
                        self.assertLessEqual(amount, balances[target])
                        used.add(grant_id)
                        balances[target] -= amount
                self.assertEqual(balances, case["expected_final_balances"])
