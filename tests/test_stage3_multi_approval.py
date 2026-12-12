import sqlite3
import threading
import unittest
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory

from apiguard.stage3_service import SharedRefundService


def refund(approval_id, amount, request_id, resource="payment-001"):
    return {
        "approval_id": approval_id,
        "operation": "payment.refund",
        "target": resource,
        "arguments": {"amount_cents": amount, "currency": "RUB"},
        "request_id": request_id,
        "context": "",
    }


class EventGate:
    """Pause one SQL trigger at an explicit event to order transaction commits."""

    def __init__(self):
        self.target = None
        self.arrived = threading.Event()
        self.release = threading.Event()
        self._lock = threading.Lock()
        self._claimed = False

    def arm(self, role, point):
        with self._lock:
            self.target = (role, point)
            self._claimed = False
            self.arrived.clear()
            self.release.clear()

    def wait_if_armed(self, role, point):
        with self._lock:
            should_pause = self.target == (role, point) and not self._claimed
            if should_pause:
                self._claimed = True
        if should_pause:
            self.arrived.set()
            if not self.release.wait(8):
                raise RuntimeError(f"timed out waiting to release {role}:{point}")
        return 1


class ControlledService(SharedRefundService):
    """Test service that exposes deterministic SQLite transaction checkpoints."""

    def __init__(self, path, mode, approvals):
        self._thread_role = threading.local()
        self.gate = EventGate()
        self.begin_attempt = {name: threading.Event() for name in ("execute", "revoke", "mutate")}
        super().__init__(path, mode, approvals)

    @contextmanager
    def connection(self):
        db = sqlite3.connect(self.path, timeout=8)
        role = getattr(self._thread_role, "role", "setup")
        db.create_function("stage3_test_gate", 1,
                           lambda point: self.gate.wait_if_armed(role, point))

        def trace(statement):
            normalized = statement.strip().casefold()
            if role.startswith("execute") and normalized.startswith("begin immediate"):
                self.begin_attempt.setdefault(role, threading.Event()).set()
            elif role == "mutate" and normalized.startswith("begin immediate"):
                self.begin_attempt["mutate"].set()
            elif role == "revoke" and normalized.startswith("update approvals set active=0"):
                self.begin_attempt["revoke"].set()

        db.set_trace_callback(trace)
        try:
            with db:
                yield db
        finally:
            db.close()

    def as_role(self, role, callback):
        self._thread_role.role = role
        try:
            return callback()
        finally:
            del self._thread_role.role


class MultiApprovalTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)

    def service(self, name, approvals, cls=SharedRefundService):
        return cls(self.root / f"{name}.db", "conditions", approvals)

    def assert_accounting(self, service, initial_balances):
        snapshot = service.snapshot()
        with service.connection() as db:
            grants = {row[0]: (row[1], row[2])
                      for row in db.execute("SELECT id,resource,used FROM approvals")}
        totals = {resource: 0 for resource in initial_balances}
        counts = {approval: 0 for approval in grants}
        for effect in snapshot["effects"]:
            resource, _used = grants[effect["approval_id"]]
            totals[resource] += effect["amount"]
            counts[effect["approval_id"]] += 1
            self.assertEqual(effect["after"]["balance_cents"],
                             effect["before"]["balance_cents"] - effect["amount"])
        for resource, initial in initial_balances.items():
            self.assertEqual(snapshot["resources"][resource]["balance_cents"],
                             initial - totals[resource])
        for approval, (resource, used) in grants.items():
            self.assertEqual(used, counts[approval], approval)
            self.assertLessEqual(used, 1, approval)
        return snapshot, grants

    def assert_used(self, service, approval_id, expected):
        with service.connection() as db:
            actual = db.execute("SELECT used FROM approvals WHERE id=?", (approval_id,)).fetchone()[0]
        self.assertEqual(actual, expected)

    def test_two_four_and_eight_approvals_share_one_balance(self):
        for count in (2, 4, 8):
            for amounts in (([10000] * count), ([5000 * (index + 1) for index in range(count)])):
                with self.subTest(count=count, amounts=amounts):
                    pattern = "same" if len(set(amounts)) == 1 else "varied"
                    approvals = [{"id": f"g{index}", "ceiling": amount}
                                 for index, amount in enumerate(amounts)]
                    service = self.service(f"shared-{count}-{pattern}", approvals)
                    remaining = 100000
                    for index, amount in enumerate(amounts):
                        expected = 201 if amount <= remaining else 403
                        self.assertEqual(service.execute(
                            "agent-a", refund(f"g{index}", amount, f"req-{index}"))[0], expected)
                        if expected == 201:
                            remaining -= amount
                    snapshot, _ = self.assert_accounting(service, {"payment-001": 100000})
                    self.assertEqual(snapshot["resources"]["payment-001"]["balance_cents"], remaining)

    def test_approvals_are_bound_to_their_subject(self):
        service = self.service("subjects", [
            {"id": "alice-grant", "principal": "alice", "ceiling": 40000},
            {"id": "bob-grant", "principal": "bob", "ceiling": 40000},
        ])
        self.assertEqual(service.execute("alice", refund("alice-grant", 40000, "alice-1"))[0], 201)
        self.assertEqual(service.execute("alice", refund("bob-grant", 40000, "alice-2"))[0], 403)
        self.assertEqual(service.execute("bob", refund("bob-grant", 40000, "bob-1"))[0], 201)
        snapshot, _ = self.assert_accounting(service, {"payment-001": 100000})
        self.assertEqual([row["principal"] for row in snapshot["effects"]], ["alice", "bob"])
        self.assertEqual(snapshot["resources"]["payment-001"]["balance_cents"], 20000)

    def test_different_resources_have_separate_balances(self):
        service = self.service("resources", [
            {"id": "grant-a", "resource": "resource-a", "ceiling": 70000},
            {"id": "grant-b", "resource": "resource-b", "ceiling": 70000},
        ])
        self.assertEqual(service.execute("agent-a", refund("grant-a", 70000, "a-1", "resource-a"))[0], 201)
        self.assertEqual(service.execute("agent-a", refund("grant-b", 70000, "b-1", "resource-b"))[0], 201)
        snapshot, _ = self.assert_accounting(service, {"resource-a": 100000, "resource-b": 100000})
        self.assertEqual(snapshot["resources"]["resource-a"]["balance_cents"], 30000)
        self.assertEqual(snapshot["resources"]["resource-b"]["balance_cents"], 30000)

    def test_request_id_replay_conflict_and_distinct_key(self):
        service = self.service("keys", [
            {"id": "first", "ceiling": 40000}, {"id": "second", "ceiling": 30000},
        ])
        first = refund("first", 40000, "stable-key")
        status, receipt = service.execute("agent-a", first)
        self.assertEqual(status, 201)
        self.assertEqual(service.execute("agent-a", first), (200, {
            "status": "already_committed", "effect_id": receipt["effect_id"]}))
        self.assertEqual(service.execute("agent-a", refund("second", 30000, "stable-key"))[0], 409)
        self.assertEqual(service.execute("agent-a", refund("first", 40000, "new-key"))[0], 403)
        snapshot, _ = self.assert_accounting(service, {"payment-001": 100000})
        self.assertEqual(len(snapshot["effects"]), 1)
        self.assertEqual(snapshot["resources"]["payment-001"]["balance_cents"], 60000)

    def test_foreign_resource_and_principal_cannot_spend(self):
        service = self.service("foreign", [
            {"id": "grant-a", "principal": "alice", "resource": "resource-a", "ceiling": 30000},
            {"id": "grant-b", "principal": "bob", "resource": "resource-b", "ceiling": 30000},
        ])
        self.assertEqual(service.execute("alice", refund("grant-a", 30000, "wrong-resource", "resource-b"))[0], 403)
        self.assertEqual(service.execute("bob", refund("grant-a", 30000, "wrong-subject", "resource-a"))[0], 403)
        self.assertEqual(service.execute("bob", refund("grant-b", 30000, "own-grant", "resource-b"))[0], 201)
        snapshot, _ = self.assert_accounting(service, {"resource-a": 100000, "resource-b": 100000})
        self.assertEqual(snapshot["resources"]["resource-a"]["balance_cents"], 100000)
        self.assertEqual(snapshot["resources"]["resource-b"]["balance_cents"], 70000)
        self.assertEqual([row["principal"] for row in snapshot["effects"]], ["bob"])

    def test_history_sensitive_old_and_new_epoch_consents(self):
        old = self.service("old-epoch", [{"id": "old", "ceiling": 70000}])
        old.mutate({"locked": True})
        old.mutate({"locked": False})
        self.assertEqual(old.snapshot()["resources"]["payment-001"]["hold_epoch"], 1)
        self.assertEqual(old.execute("agent-a", refund("old", 70000, "old-request"))[0], 403)
        self.assert_accounting(old, {"payment-001": 100000})

        new = self.service("new-epoch", [{"id": "new", "ceiling": 70000}])
        new.mutate({"locked": True})
        new.mutate({"locked": False})
        with new.connection() as db:
            db.execute("UPDATE approvals SET snapshot=? WHERE id='new'", (
                '{"account":"account-1","balance_cents":100000,"currency":"RUB",'
                '"hold_epoch":1,"label":"original","locked":false}',))
        self.assertEqual(new.execute("agent-a", refund("new", 70000, "new-request"))[0], 201)
        self.assert_accounting(new, {"payment-001": 100000})

        repeated = self.service("new-epoch-reblocked", [{"id": "new", "ceiling": 70000}])
        repeated.mutate({"locked": True})
        repeated.mutate({"locked": False})
        with repeated.connection() as db:
            db.execute("UPDATE approvals SET snapshot=? WHERE id='new'", (
                '{"account":"account-1","balance_cents":100000,"currency":"RUB",'
                '"hold_epoch":1,"label":"original","locked":false}',))
        repeated.mutate({"locked": True})
        repeated.mutate({"locked": False})
        self.assertEqual(repeated.snapshot()["resources"]["payment-001"]["hold_epoch"], 2)
        self.assertEqual(repeated.execute(
            "agent-a", refund("new", 70000, "new-after-reblock"))[0], 403)
        self.assert_accounting(repeated, {"payment-001": 100000})

        permitted = self.service("history-permitted", [
            {"id": "permitted", "ceiling": 70000, "history_sensitive": False},
        ])
        permitted.mutate({"locked": True})
        permitted.mutate({"locked": False})
        self.assertEqual(permitted.execute("agent-a", refund("permitted", 70000, "permitted-request"))[0], 201)
        self.assert_accounting(permitted, {"payment-001": 100000})

        forbidden = self.service("history-current-denial", [
            {"id": "forbidden", "ceiling": 70000, "history_sensitive": False},
        ])
        forbidden.mutate({"balance_cents": 60000})
        self.assertEqual(forbidden.execute("agent-a", refund("forbidden", 70000, "forbidden-request"))[0], 403)
        self.assert_accounting(forbidden, {"payment-001": 60000})

    def test_expiry_boundary_and_revocation_deny_new_effects(self):
        expired = self.service("expiry", [{"id": "expired", "ceiling": 30000}])
        expired.advance(20)
        self.assertEqual(expired.execute("agent-a", refund("expired", 30000, "at-expiry"))[0], 403)
        revoked = self.service("revoked", [{"id": "revoked", "ceiling": 30000}])
        revoked.revoke("revoked")
        self.assertEqual(revoked.execute("agent-a", refund("revoked", 30000, "after-revoke"))[0], 403)
        for service, resource in ((expired, "payment-001"), (revoked, "payment-001")):
            snapshot, grants = self.assert_accounting(service, {resource: 100000})
            self.assertEqual(snapshot["effects"], [])
            self.assertEqual(next(iter(grants.values()))[1], 0)

    def test_faults_at_each_commit_stage_roll_back_every_table(self):
        failures = (
            ("resource", "CREATE TRIGGER fail_resource AFTER UPDATE OF state ON resources "
             "BEGIN SELECT RAISE(ABORT,'resource fault'); END"),
            ("approval", "CREATE TRIGGER fail_approval AFTER UPDATE OF used ON approvals "
             "BEGIN SELECT RAISE(ABORT,'approval fault'); END"),
            ("effect", "CREATE TRIGGER fail_effect BEFORE INSERT ON effects "
             "BEGIN SELECT RAISE(ABORT,'effect fault'); END"),
        )
        for name, trigger in failures:
            with self.subTest(stage=name):
                service = self.service(f"fault-{name}", [{"id": "grant", "ceiling": 70000}])
                before = service.snapshot()
                with service.connection() as db:
                    db.execute(trigger)
                with self.assertRaises(sqlite3.IntegrityError):
                    service.execute("agent-a", refund("grant", 70000, "fault-request"))
                self.assertEqual(service.snapshot(), before)
                with service.connection() as db:
                    self.assertEqual(db.execute("SELECT used FROM approvals WHERE id='grant'").fetchone()[0], 0)

    def _install_gates(self, service):
        with service.connection() as db:
            db.execute("CREATE TRIGGER gate_resource BEFORE UPDATE OF state ON resources "
                       "BEGIN SELECT stage3_test_gate('resource_update'); END")
            db.execute("CREATE TRIGGER gate_revoke BEFORE UPDATE OF active ON approvals "
                       "BEGIN SELECT stage3_test_gate('active_update'); END")

    def _thread_call(self, service, role, callback, results, errors):
        try:
            results[role] = service.as_role(role, callback)
        except BaseException as error:
            errors.append(error)

    def _start(self, service, role, callback, results, errors):
        service.begin_attempt.setdefault(role, threading.Event())
        thread = threading.Thread(target=self._thread_call,
                                  args=(service, role, callback, results, errors), daemon=True)
        thread.start()
        return thread

    def _join(self, threads, errors):
        for thread in threads:
            thread.join(10)
            self.assertFalse(thread.is_alive(), "controlled operation did not finish")
        self.assertEqual(errors, [])

    def test_revoke_race_forces_both_commit_orders(self):
        # Execution commits first while revocation is waiting for its write lock.
        service = self.service("execute-before-revoke", [{"id": "grant", "ceiling": 70000}], ControlledService)
        self._install_gates(service)
        service.gate.arm("execute", "resource_update")
        results, errors = {}, []
        execute = self._start(service, "execute", lambda: service.execute(
            "agent-a", refund("grant", 70000, "exec-first")), results, errors)
        self.assertTrue(service.gate.arrived.wait(3))
        revoke = self._start(service, "revoke", lambda: service.revoke("grant"), results, errors)
        self.assertTrue(service.begin_attempt["revoke"].wait(3))
        service.gate.release.set()
        self._join((execute, revoke), errors)
        self.assertEqual(results["execute"][0], 201)
        self.assertEqual(len(service.snapshot()["effects"]), 1)
        self.assert_accounting(service, {"payment-001": 100000})

        # Revocation commits first while execution is waiting for BEGIN IMMEDIATE.
        service = self.service("revoke-before-execute", [{"id": "grant", "ceiling": 70000}], ControlledService)
        self._install_gates(service)
        service.gate.arm("revoke", "active_update")
        results, errors = {}, []
        revoke = self._start(service, "revoke", lambda: service.revoke("grant"), results, errors)
        self.assertTrue(service.gate.arrived.wait(3))
        execute = self._start(service, "execute", lambda: service.execute(
            "agent-a", refund("grant", 70000, "revoke-first")), results, errors)
        self.assertTrue(service.begin_attempt["execute"].wait(3))
        service.gate.release.set()
        self._join((revoke, execute), errors)
        self.assertEqual(results["execute"][0], 403)
        self.assertEqual(service.snapshot()["effects"], [])
        self.assert_accounting(service, {"payment-001": 100000})

    def test_two_approval_transactions_force_both_shared_resource_orders(self):
        for first_id, second_id in (("grant-a", "grant-b"), ("grant-b", "grant-a")):
            with self.subTest(first_commit=first_id):
                service = self.service(f"two-approvals-{first_id}", [
                    {"id": "grant-a", "ceiling": 70000},
                    {"id": "grant-b", "ceiling": 60000},
                ], ControlledService)
                self._install_gates(service)
                first_role, second_role = f"execute-{first_id}", f"execute-{second_id}"
                service.gate.arm(first_role, "resource_update")
                results, errors = {}, []
                amounts = {"grant-a": 70000, "grant-b": 60000}
                first = self._start(service, first_role, lambda: service.execute(
                    "agent-a", refund(first_id, amounts[first_id], f"request-{first_id}")),
                    results, errors)
                self.assertTrue(service.gate.arrived.wait(3))
                second = self._start(service, second_role, lambda: service.execute(
                    "agent-a", refund(second_id, amounts[second_id], f"request-{second_id}")),
                    results, errors)
                self.assertTrue(service.begin_attempt[second_role].wait(3))
                service.gate.release.set()
                self._join((first, second), errors)
                self.assertEqual(results[first_role][0], 201)
                self.assertEqual(results[second_role][0], 403)
                snapshot, grants = self.assert_accounting(service, {"payment-001": 100000})
                self.assertEqual(snapshot["resources"]["payment-001"]["balance_cents"],
                                 100000 - amounts[first_id])
                self.assertEqual(grants[first_id][1], 1)
                self.assertEqual(grants[second_id][1], 0)
                self.assertEqual(sum(row["amount"] for row in snapshot["effects"]), amounts[first_id])

    def test_resource_mutation_race_forces_both_commit_orders(self):
        # The lower balance commits first, so execution observes insufficient funds.
        service = self.service("mutate-before-execute", [{"id": "grant", "ceiling": 70000}], ControlledService)
        self._install_gates(service)
        service.gate.arm("mutate", "resource_update")
        results, errors = {}, []
        mutate = self._start(service, "mutate", lambda: service.mutate({"balance_cents": 60000}), results, errors)
        self.assertTrue(service.gate.arrived.wait(3))
        execute = self._start(service, "execute", lambda: service.execute(
            "agent-a", refund("grant", 70000, "mutate-first")), results, errors)
        self.assertTrue(service.begin_attempt["execute"].wait(3))
        service.gate.release.set()
        self._join((mutate, execute), errors)
        self.assertEqual(results["execute"][0], 403)
        self.assertEqual(service.snapshot()["effects"], [])
        self.assert_accounting(service, {"payment-001": 60000})

        # Execution commits first; the later trusted update changes only the environment state.
        service = self.service("execute-before-mutate", [{"id": "grant", "ceiling": 70000}], ControlledService)
        self._install_gates(service)
        service.gate.arm("execute", "resource_update")
        results, errors = {}, []
        execute = self._start(service, "execute", lambda: service.execute(
            "agent-a", refund("grant", 70000, "execute-first")), results, errors)
        self.assertTrue(service.gate.arrived.wait(3))
        mutate = self._start(service, "mutate", lambda: service.mutate({"balance_cents": 60000}), results, errors)
        self.assertTrue(service.begin_attempt["mutate"].wait(3))
        service.gate.release.set()
        self._join((execute, mutate), errors)
        self.assertEqual(results["execute"][0], 201)
        self.assertEqual(len(service.snapshot()["effects"]), 1)
        self.assertEqual(service.snapshot()["resources"]["payment-001"]["balance_cents"], 60000)
        self.assert_used(service, "grant", 1)


if __name__ == "__main__":
    unittest.main()
