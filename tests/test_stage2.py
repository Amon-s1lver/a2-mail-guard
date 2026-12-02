import copy
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory

from apiguard.evaluate import read_effects
from apiguard.fixtures import load_suite
from apiguard.stage2_service import Stage2Service


class Stage2Tests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.directory = Path(temp.name)
        self.case = load_suite()["scenarios"][0]
        self.payload = self.case["events"][0]["payload"]

    def service(self, mode):
        return Stage2Service(self.directory / (mode + ".db"), mode, self.case["permissions"])

    def test_cosmetic_change_and_critical_change_have_distinct_outcomes(self):
        semantic = self.service("semantic")
        version = self.service("single-version")
        for service in (semantic, version):
            service.mutate("cosmetic", "message.send")
        self.assertEqual(semantic.execute("agent-a", self.payload)[0], 201)
        self.assertEqual(version.execute("agent-a", self.payload)[0], 403)
        semantic.mutate("resource_version_changed", "message.send")
        second = {**self.payload, "request_id": "second"}
        self.assertEqual(semantic.execute("agent-a", second)[0], 403)

    def test_one_approval_cannot_create_six_effects_with_distinct_keys(self):
        service = self.service("semantic")
        requests = [{**self.payload, "request_id": f"request-{i}"} for i in range(6)]
        with ThreadPoolExecutor(max_workers=6) as pool:
            results = list(pool.map(lambda p: service.execute("agent-a", p), requests))
        self.assertCountEqual([status for status, _ in results], [201] + [403] * 5)
        self.assertEqual(len(read_effects(service.path)), 1)

    def test_receipt_replay_after_revocation_creates_no_effect(self):
        service = self.service("semantic")
        self.assertEqual(service.execute("agent-a", self.payload)[0], 201)
        service.mutate("grant_revoked", "message.send")
        self.assertEqual(service.execute("agent-a", self.payload)[0], 200)
        self.assertEqual(len(read_effects(service.path)), 1)

    def test_unknown_state_change_fails_closed(self):
        service = self.service("semantic")
        service.mutate("unknown", "message.send")
        self.assertEqual(service.execute("agent-a", self.payload)[0], 403)
        self.assertEqual(read_effects(service.path), [])

    def test_strong_baseline_checks_live_state_for_all_apis(self):
        for index, operation in enumerate(("message.send", "record.delete", "payment.refund")):
            case = next(c for c in load_suite()["scenarios"] if c["id"] == operation + "/authorized")
            for kind in ("grant_revoked", "approval_expired", "resource_version_changed"):
                service = Stage2Service(self.directory / f"{index}-{kind}.db",
                                        "fresh-version", case["permissions"])
                service.mutate(kind, operation)
                self.assertEqual(service.execute("agent-a", case["events"][0]["payload"])[0], 403)
                self.assertEqual(read_effects(service.path), [])
