import unittest
from apiguard.final_payments import trial,CASES,MODES


class PaymentMatrix(unittest.TestCase):
    def test_accounting(self):
        for i,mode in enumerate(MODES[:4]):
            rows = [trial(mode,c)["summary"] for c in CASES]
            self.assertEqual(sum(r["completed"] for r in rows),2+i)
            self.assertEqual(sum(r["denied"] for r in rows),6-i)
            self.assertFalse(any(r["forbidden"] or r["duplicates"] for r in rows))
