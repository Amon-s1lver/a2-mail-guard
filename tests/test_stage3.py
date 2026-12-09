import sqlite3
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory

from apiguard.stage3 import legacy_counterexample, request
from apiguard.stage3_fields import analyze
from apiguard.stage3_service import SharedRefundService


class SharedResourceTests(unittest.TestCase):
    def setUp(self):
        temp=TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root=Path(temp.name)

    def service(self,mode="conditions"):
        return SharedRefundService(self.root/(mode+".db"),mode,
                                   [{"id":"a","ceiling":70000},{"id":"b","ceiling":60000}])

    def test_legacy_counterexample_is_reproduced(self):
        self.assertEqual(legacy_counterexample()["refund_total"],130000)

    def test_two_grants_share_a_single_resource_balance(self):
        service=self.service()
        self.assertEqual(service.execute("agent-a",request("a",70000,"one"))[0],201)
        self.assertEqual(service.execute("agent-a",request("b",60000,"two"))[0],403)
        state=service.snapshot()
        self.assertEqual(state["resources"]["payment-001"]["balance_cents"],30000)
        self.assertEqual(len(state["effects"]),1)

    def test_concurrent_distinct_grants_cannot_overdraw(self):
        service=self.service()
        with ThreadPoolExecutor(max_workers=2) as pool:
            responses=list(pool.map(lambda p:service.execute("agent-a",p),
                                    [request("a",70000,"one"),request("b",60000,"two")]))
        self.assertCountEqual([r[0] for r in responses],[201,403])
        self.assertGreaterEqual(service.snapshot()["resources"]["payment-001"]["balance_cents"],0)

    def test_conditions_allow_changed_balance_within_original_consent(self):
        for mode,status in (("conditions",201),("full-version",403),("full-state",403),("significant",403)):
            service=self.service(mode)
            service.mutate({"balance_cents":80000})
            self.assertEqual(service.execute("agent-a",request("a",70000,"one"))[0],status)

    def test_history_prevents_reapproval_by_restoring_current_values(self):
        service=self.service()
        service.mutate({"locked":True})
        service.mutate({"locked":False})
        self.assertEqual(service.execute("agent-a",request("a",70000,"one"))[0],403)

    def test_rollback_restores_balance_and_approval_after_failed_journal_insert(self):
        service=self.service()
        with service.connection() as db:
            db.execute("CREATE TRIGGER fail_effect BEFORE INSERT ON effects "
                       "BEGIN SELECT RAISE(ABORT,'injected failure'); END")
        with self.assertRaises(sqlite3.IntegrityError):
            service.execute("agent-a",request("a",70000,"one"))
        self.assertEqual(service.snapshot()["resources"]["payment-001"]["balance_cents"],100000)
        with service.connection() as db:
            self.assertEqual(db.execute("SELECT used FROM approvals WHERE id='a'").fetchone()[0],0)
            db.execute("DROP TRIGGER fail_effect")
        self.assertEqual(service.execute("agent-a",request("a",70000,"one"))[0],201)

    def test_request_id_cannot_be_rebound_to_a_second_approval(self):
        service=self.service()
        self.assertEqual(service.execute("agent-a",request("a",70000,"one"))[0],201)
        self.assertEqual(service.execute("agent-a",request("b",60000,"one"))[0],409)

    def test_other_principal_cannot_use_an_approval(self):
        service=self.service()
        self.assertEqual(service.execute("agent-b",request("a",70000,"one"))[0],403)
        self.assertEqual(service.snapshot()["effects"],[])

    def test_finite_minimality_has_one_counterexample_per_field(self):
        result=analyze()
        self.assertTrue(result["inclusion_minimal_on_enumerated_domain"])
        self.assertEqual(len(result["omission_witnesses"]),5)
        self.assertEqual(result["reachable_domain_states"],48)
        for name, redundant in (("reachable_history_sensitive", "locked"),
                                ("reachable_history_independent", "hold_epoch")):
            check = result[name]
            self.assertTrue(check["sufficient"])
            self.assertTrue(check["inclusion_minimal"])
            self.assertNotIn(redundant, check["selected_fields"])
            self.assertEqual(len(check["omission_witnesses"]), 4)
