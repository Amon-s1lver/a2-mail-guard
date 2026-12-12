import sqlite3
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory

from apiguard.stage3 import legacy_counterexample, request
from apiguard.stage3_fields import analyze
from apiguard.stage3_service import FIELDS, SharedRefundService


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

    def test_expanded_sufficiency_covers_new_epoch_amount_and_boundaries(self):
        result = analyze()
        self.assertEqual(result["reachable_domain_states"], 48)
        self.assertTrue(result["all_omission_witnesses_reachable"])
        initial_epoch = result["reachable_history_sensitive"]
        no_history = result["reachable_history_independent"]
        new_epoch = result["issued_after_new_epoch_history_sensitive"]
        self.assertEqual(initial_epoch["selected_fields"],
                         ["balance_cents", "currency", "account", "hold_epoch"])
        self.assertEqual(no_history["selected_fields"],
                         ["balance_cents", "currency", "account", "locked"])
        self.assertEqual(new_epoch["selected_fields"],
                         ["balance_cents", "currency", "account", "hold_epoch"])
        self.assertNotIn("locked", new_epoch["selected_fields"])
        self.assertEqual(result["issued_after_new_epoch_reachable_states"], 60)
        for check in (initial_epoch, no_history, new_epoch):
            self.assertTrue(check["sufficient"])
            self.assertTrue(check["inclusion_minimal"])
        for path_group in ("reachable_history_sensitive_witness_paths",
                           "reachable_history_independent_witness_paths",
                           "issued_after_new_epoch_witness_paths"):
            for witness_paths in result[path_group].values():
                self.assertIsNotNone(witness_paths["state_a"])
                self.assertIsNotNone(witness_paths["state_b"])
        for scenario in (result["reachable_history_sensitive"],
                         result["reachable_history_independent"],
                         result["issued_after_new_epoch_history_sensitive"]):
            self.assertEqual(len(scenario["omission_witnesses"]),
                             len(scenario["selected_fields"]))
        self.assertTrue(all(row["check"]["sufficient"] and row["check"]["inclusion_minimal"]
                            for row in result["other_amount_checks"]))
        self.assertEqual(result["post_consent_epoch_abstraction"]["representatives"],
                         {"equal_to_approval": 1, "greater_than_approval": 2})
        boundaries = {row["case"]: row["decision"] for row in result["boundary_cases"]}
        self.assertEqual(boundaries, {
            "exact_amount_minus_1": False,
            "exact_amount": True,
            "exact_amount_plus_1": False,
            "variable_amount_minus_1": True,
            "variable_amount": True,
            "variable_amount_plus_1": False,
            "expires_at_now": False,
            "revoked": False,
            "already_used": False,
        })
