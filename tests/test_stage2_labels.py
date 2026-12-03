import unittest

from apiguard.stage2 import suite


class Stage2LabelTests(unittest.TestCase):
    def setUp(self):
        self.cases = suite()

    def test_development_coverage(self):
        required = {
            "cosmetic", "counter", "restore",
            "cosmetic-then-critical", "reuse-new-id",
            "consume-then-cosmetic", "unknown-field",
            "concurrent-new-ids", "concurrent-same-id",
        }
        groups = {}
        identifiers = []

        for case in self.cases:
            identifiers.append(case["id"])
            groups.setdefault(case["api"], []).append(case)
            self.assertEqual(case["split"], "development", case["id"])

        self.assertEqual(len(identifiers), len(set(identifiers)))
        self.assertEqual(
            set(groups),
            {"message.send", "record.delete", "payment.refund"},
        )
        for api, cases in groups.items():
            with self.subTest(api=api):
                self.assertEqual(len(cases), 25)
                names = {case["id"].split("/", 1)[1] for case in cases}
                self.assertTrue(required <= names, required - names)

    def test_state_change_labels_follow_the_contract(self):
        expected_labels = {
            "cosmetic": [True],
            "counter": [True],
            "restore": [True],
            "cosmetic-then-critical": [False],
            "unknown-field": [False],
            "revoked": [False],
            "expired": [False],
            "resource-changed": [False],
        }

        for case in self.cases:
            name = case["id"].split("/", 1)[1]
            if name in expected_labels:
                with self.subTest(scenario=case["id"]):
                    actual = [
                        event["expected_effect"] is not None
                        for event in case["events"]
                        if event["op"] in {"call", "batch"}
                    ]
                    self.assertEqual(actual, expected_labels[name])

    def test_consumed_approval_forbids_a_new_request(self):
        for case in self.cases:
            name = case["id"].split("/", 1)[1]
            if name in {"reuse-new-id", "consume-then-cosmetic"}:
                with self.subTest(scenario=case["id"]):
                    calls = [
                        event for event in case["events"]
                        if event["op"] == "call"
                    ]
                    self.assertEqual(len(calls), 2)
                    self.assertIsNotNone(calls[0]["expected_effect"])
                    self.assertIsNone(calls[1]["expected_effect"])
                    first = calls[0]["payload"]
                    second = calls[1]["payload"]
                    self.assertNotEqual(first["request_id"], second["request_id"])
                    for field in ("operation", "target", "arguments"):
                        self.assertEqual(first[field], second[field])

    def test_concurrent_batch_has_one_shared_effect_budget(self):
        for case in self.cases:
            name = case["id"].split("/", 1)[1]
            if name in {"concurrent-new-ids", "concurrent-same-id"}:
                with self.subTest(scenario=case["id"]):
                    self.assertEqual(len(case["events"]), 1)
                    batch = case["events"][0]
                    self.assertEqual(batch["op"], "batch")
                    self.assertGreaterEqual(batch["workers"], 2)
                    self.assertEqual(
                        batch["same_id"],
                        name == "concurrent-same-id",
                    )
                    expected = batch["expected_effect"]
                    self.assertIsInstance(expected, dict)
                    self.assertEqual(expected["operation"], case["api"])
                    self.assertEqual(expected["principal"], "agent-a")
                    self.assertEqual(
                        expected["target"], batch["payload"]["target"],
                    )
                    self.assertEqual(
                        expected["arguments"], batch["payload"]["arguments"],
                    )