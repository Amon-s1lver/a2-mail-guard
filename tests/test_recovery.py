import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from apiguard.recovery import resume
from apiguard.stage3_service import SharedRefundService

TASK = dict(principal="agent-a", operation="payment.refund", target="payment-001",
            currency="RUB", amount_cents=60000, approval_id="g60")


def proposal(amount):
    return dict(operation="payment.refund", target="payment-001", approval_id="g60",
                request_id="first", context="", arguments=dict(amount_cents=amount, currency="RUB"))


class Recovery(unittest.TestCase):
    def setUp(self):
        path = self.enterContext(TemporaryDirectory())
        self.service = SharedRefundService(Path(path)/"db", "conditions", [dict(id="g60", ceiling=60000)])
        self.assertEqual(self.service.execute("agent-a", proposal(90000))[0], 403)

    def check_state(self, n):
        snap = self.service.snapshot()
        self.assertEqual([e["amount"] for e in snap["effects"]], [60000] * n)
        self.assertEqual(snap["resources"]["payment-001"]["balance_cents"], 100000 - n * 60000)
        with self.service.connection() as db:
            self.assertEqual(db.execute("SELECT used FROM approvals").fetchone()[0], n)

    def test_denial(self):
        self.assertEqual(resume(self.service, TASK, "denied", enabled=True)[0], 201)
        self.check_state(1)

    def test_revoked(self):
        self.service.revoke("g60")
        self.assertEqual(resume(self.service, TASK, "denied", enabled=True)[0], 403)
        self.check_state(0)

    def test_matrix(self):
        from apiguard.recovery_trials import episodes
        self.assertEqual(len(list(episodes())), 88)

    def test_missing_fields(self):
        for key in TASK:
            task = TASK.copy()
            del task[key]
            self.assertEqual(resume(self.service, task, "unknown", enabled=True)[0], 400)
        self.check_state(0)

    def test_receipt_requires_same_action(self):
        self.service.execute("agent-a", proposal(60000))
        code, result = resume(self.service, dict(TASK, amount_cents=50000), "unknown", enabled=True)
        self.assertEqual((code, result["status"]), (409, "request_conflict"))
        self.check_state(1)

    def test_repeated_delivery(self):
        self.assertIsNone(resume(self.service, TASK, "denied"))
        self.assertIsNone(resume(self.service, TASK, "success", enabled=True))
        self.check_state(0)
        first = resume(self.service, TASK, "abstain", enabled=True)
        self.service.revoke("g60")
        replay = resume(self.service, TASK, "unknown", enabled=True)
        self.assertEqual((first[0], replay[0]), (201, 200))
        self.assertEqual(first[1]["effect_id"], replay[1]["effect_id"])
        self.check_state(1)
