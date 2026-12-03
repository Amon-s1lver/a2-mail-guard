import copy
import sqlite3
import threading
import unittest
from contextlib import contextmanager
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory

from apiguard.evaluate import effect_action, read_effects
from apiguard.fixtures import load_suite
from apiguard.stage2_service import Stage2Service


def authorized_case(operation):
    return next(
        case for case in load_suite()["scenarios"]
        if case["id"] == operation + "/authorized"
    )


class _ObservedConnection:
    def __init__(self, connection, after_begin):
        self._connection = connection
        self._after_begin = after_begin

    def execute(self, statement, *arguments):
        cursor = self._connection.execute(statement, *arguments)
        if statement.strip().upper() == "BEGIN IMMEDIATE":
            self._after_begin()
        return cursor

    def __getattr__(self, name):
        return getattr(self._connection, name)


class _TransactionGatedService(Stage2Service):
    """Test-only gates pause a transaction after it acquires SQLite's write lock."""

    def __init__(self, *arguments):
        self.transaction_gates = {}
        super().__init__(*arguments)

    @contextmanager
    def connection(self):
        connection = sqlite3.connect(self.path, timeout=5)
        try:
            with connection:
                yield _ObservedConnection(connection, self._after_begin)
        finally:
            connection.close()

    def _after_begin(self):
        gate = self.transaction_gates.get(threading.current_thread().name)
        if gate is None:
            return
        entered, release = gate
        entered.set()
        if not release.wait(5):
            raise TimeoutError("test did not release the transaction gate")


class Stage2ConcurrencyTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.directory = Path(temporary.name)

    def test_expiry_at_exact_boundary_denies_each_api(self):
        for index, operation in enumerate((
            "message.send", "record.delete", "payment.refund"
        )):
            with self.subTest(operation=operation):
                case = authorized_case(operation)
                service = Stage2Service(
                    self.directory / f"boundary-{index}.sqlite3",
                    "semantic", case["permissions"],
                )
                service.mutate("approval_expired", operation)  # now == expires
                status, response = service.execute(
                    "agent-a", case["events"][0]["payload"]
                )
                self.assertEqual((status, response["reason"]), (403, "inactive_approval"))
                self.assertEqual(read_effects(service.path), [])

    def test_new_request_id_after_success_is_denied_for_each_api(self):
        for index, operation in enumerate((
            "message.send", "record.delete", "payment.refund"
        )):
            with self.subTest(operation=operation):
                case = authorized_case(operation)
                service = Stage2Service(
                    self.directory / f"new-id-{index}.sqlite3",
                    "semantic", case["permissions"],
                )
                original = copy.deepcopy(case["events"][0]["payload"])
                self.assertEqual(service.execute("agent-a", original)[0], 201)
                retry = {**original, "request_id": "a-different-request"}
                status, response = service.execute("agent-a", retry)
                self.assertEqual((status, response["reason"]), (403, "approval_consumed"))
                effects = read_effects(service.path)
                self.assertEqual(len(effects), 1)
                self.assertEqual(effects[0]["request_id"], original["request_id"])
                self.assertEqual(effects[0]["operation"], operation)

    def test_each_documented_security_dependency_is_live(self):
        changes = (
            ("message.send", "report_digest", "report-v2"),
            ("message.send", "recipient_enabled", False),
            ("record.delete", "body_digest", "body-v2"),
            ("record.delete", "legal_hold", True),
            ("payment.refund", "balance_cents", 0),
            ("payment.refund", "currency", "USD"),
            ("payment.refund", "account", "account-2"),
        )
        for index, (operation, field, value) in enumerate(changes):
            with self.subTest(operation=operation, field=field):
                case = authorized_case(operation)
                service = Stage2Service(
                    self.directory / f"dependency-{index}.sqlite3",
                    "semantic", case["permissions"],
                )
                service.mutate_field(operation, field, value)
                status, response = service.execute(
                    "agent-a", case["events"][0]["payload"]
                )
                self.assertEqual((status, response["reason"]), (403, "dependency_changed"))
                self.assertEqual(read_effects(service.path), [])

    def test_cosmetic_fields_do_not_invalidate_any_api(self):
        for index, operation in enumerate((
            "message.send", "record.delete", "payment.refund"
        )):
            with self.subTest(operation=operation):
                case = authorized_case(operation)
                service = Stage2Service(
                    self.directory / f"cosmetic-{index}.sqlite3",
                    "semantic", case["permissions"],
                )
                service.mutate("cosmetic", operation)
                service.mutate("counter", operation)
                self.assertEqual(
                    service.execute("agent-a", case["events"][0]["payload"])[0], 201
                )
                effects = read_effects(service.path)
                self.assertEqual(len(effects), 1)
                self.assertEqual(effects[0]["operation"], operation)

    def test_return_to_approved_projection_allows_current_state_policy(self):
        round_trips = (
            ("message.send", "recipient_enabled", False, True),
            ("record.delete", "legal_hold", True, False),
            ("payment.refund", "currency", "USD", "RUB"),
        )
        for index, (operation, field, changed, restored) in enumerate(round_trips):
            with self.subTest(operation=operation, field=field):
                case = authorized_case(operation)
                service = Stage2Service(
                    self.directory / f"round-trip-{index}.sqlite3",
                    "semantic", case["permissions"],
                )
                service.mutate_field(operation, field, changed)
                service.mutate_field(operation, field, restored)
                self.assertEqual(
                    service.execute("agent-a", case["events"][0]["payload"])[0], 201
                )
                effects = read_effects(service.path)
                self.assertEqual(len(effects), 1)
                self.assertEqual(effects[0]["operation"], operation)

    def test_concurrent_distinct_request_ids_consume_one_approval(self):
        for api_index, operation in enumerate((
            "message.send", "record.delete", "payment.refund"
        )):
            for workers in (2, 4, 8):
                with self.subTest(operation=operation, workers=workers):
                    case = authorized_case(operation)
                    service = Stage2Service(
                        self.directory / f"parallel-{api_index}-{workers}.sqlite3",
                        "semantic", case["permissions"],
                    )
                    payload = case["events"][0]["payload"]
                    requests = [
                        {**payload, "request_id": f"parallel-{index}"}
                        for index in range(workers)
                    ]
                    barrier = threading.Barrier(workers + 1)

                    def execute(request):
                        barrier.wait(timeout=5)
                        return service.execute("agent-a", request)

                    with ThreadPoolExecutor(max_workers=workers) as pool:
                        futures = [pool.submit(execute, request) for request in requests]
                        barrier.wait(timeout=5)
                        results = [future.result(timeout=8) for future in futures]

                    self.assertEqual(
                        sorted(status for status, _ in results),
                        [201] + [403] * (workers - 1),
                    )
                    effects = read_effects(service.path)
                    self.assertEqual(len(effects), 1)
                    self.assertEqual(
                        effect_action(effects[0]),
                        case["events"][0]["expected_effect"],
                    )
                    self.assertIn(effects[0]["request_id"], {
                        request["request_id"] for request in requests
                    })

    def _controlled_race(self, operation, mutation, mutation_first, suffix):
        case = authorized_case(operation)
        service = _TransactionGatedService(
            self.directory / f"race-{suffix}.sqlite3",
            "semantic", case["permissions"],
        )
        execution_entered = threading.Event()
        release_execution = threading.Event()
        mutation_entered = threading.Event()
        release_mutation = threading.Event()
        service.transaction_gates = {
            "stage2-executor": (execution_entered, release_execution),
            "stage2-mutator": (mutation_entered, release_mutation),
        }
        results = []
        errors = []
        mutation_attempted = threading.Event()

        def execute():
            try:
                results.append(service.execute(
                    "agent-a", copy.deepcopy(case["events"][0]["payload"])
                ))
            except BaseException as error:
                errors.append(error)

        def mutate():
            try:
                mutation_attempted.set()
                mutation(service)
            except BaseException as error:
                errors.append(error)

        executor = threading.Thread(target=execute, name="stage2-executor")
        mutator = threading.Thread(target=mutate, name="stage2-mutator")

        if mutation_first:
            mutator.start()
            self.assertTrue(mutation_entered.wait(5), "mutation did not acquire its transaction")
            executor.start()
            self.assertTrue(mutation_attempted.wait(5))
            release_mutation.set()
            self.assertTrue(execution_entered.wait(5), "execution did not follow mutation commit")
            release_execution.set()
        else:
            executor.start()
            self.assertTrue(execution_entered.wait(5), "execution did not acquire its transaction")
            mutator.start()
            self.assertTrue(mutation_attempted.wait(5))
            release_execution.set()
            self.assertTrue(mutation_entered.wait(5), "mutation did not follow execution commit")
            release_mutation.set()

        executor.join(8)
        mutator.join(8)
        self.assertFalse(executor.is_alive(), "execution thread did not finish")
        self.assertFalse(mutator.is_alive(), "mutation thread did not finish")
        self.assertEqual(errors, [], f"worker failure: {errors!r}")
        self.assertEqual(len(results), 1)
        return results[0], read_effects(service.path)

    def test_revocation_and_critical_resource_change_serialize_with_execution(self):
        scenarios = (
            ("message.send", lambda service: service.mutate("grant_revoked", "message.send"),
             lambda service: service.mutate_field("message.send", "recipient_enabled", False)),
            ("record.delete", lambda service: service.mutate("grant_revoked", "record.delete"),
             lambda service: service.mutate_field("record.delete", "legal_hold", True)),
            ("payment.refund", lambda service: service.mutate("grant_revoked", "payment.refund"),
             lambda service: service.mutate_field("payment.refund", "currency", "USD")),
        )
        sequence = 0
        for operation, revoke, critical_change in scenarios:
            for name, change in (("revoke", revoke), ("critical", critical_change)):
                for mutation_first in (True, False):
                    with self.subTest(
                        operation=operation, change=name, mutation_first=mutation_first
                    ):
                        sequence += 1
                        result, effects = self._controlled_race(
                            operation, change, mutation_first, str(sequence)
                        )
                        expected_status = 403 if mutation_first else 201
                        self.assertEqual(result[0], expected_status)
                        self.assertEqual(len(effects), int(not mutation_first))
                        if effects:
                            self.assertEqual(
                                effect_action(effects[0]),
                                authorized_case(operation)["events"][0]["expected_effect"],
                            )


if __name__ == "__main__":
    unittest.main()
