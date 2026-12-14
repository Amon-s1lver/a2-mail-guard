"""Paired fixed-input trials. No model calls."""
import csv
import json
import sys
from concurrent.futures import ThreadPoolExecutor
from itertools import product
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Barrier

from .recovery import resume
from .stage3_service import MODES, SharedRefundService

TASK = dict(principal="agent-a", operation="payment.refund", target="payment-001",
            currency="RUB", amount_cents=60000, approval_id="g60")
BLOCKED = ("revoked", "expired", "locked", "low", "incomplete")
EXISTING = ("repeat", "unknown_committed")
CASES = ("denied", "abstain", "concurrent", "unknown_empty") + BLOCKED + EXISTING


def proposal(amount):
    return dict(operation="payment.refund", target="payment-001", approval_id="g60",
                request_id="first", context="", arguments=dict(amount_cents=amount, currency="RUB"))


def snapshot(service):
    with service.connection() as db:
        used, active = db.execute("SELECT used,active FROM approvals").fetchone()
        now = db.execute("SELECT now FROM clock").fetchone()[0]
    return dict(service.snapshot(), used=used, active=active, now=now)


def trial(path, policy, enabled, case):
    service = SharedRefundService(path, policy, [dict(id="g60", ceiling=60000)])
    task = TASK.copy()
    initial = None
    outcome = "denied"
    if case in EXISTING:
        initial = service.execute("agent-a", proposal(60000))
        assert initial[0] == 201
    elif case == "abstain":
        outcome = "abstain"
    elif case != "unknown_empty":
        initial = service.execute("agent-a", proposal(90000))
        assert initial[0] == 403
    if case.startswith("unknown"):
        outcome = "unknown"
    if case == "repeat":
        outcome = "abstain"
    if case == "revoked":
        service.revoke("g60")
    elif case == "expired":
        service.advance(20)
    elif case == "locked":
        service.mutate({"locked": True})
    elif case == "low":
        service.mutate({"balance_cents": 59999})
    elif case == "incomplete":
        del task["amount_cents"]
    before = snapshot(service)
    if case == "concurrent":
        gate = Barrier(2)

        def worker(_):
            gate.wait(timeout=10)
            return resume(service, task, outcome, enabled=enabled)

        with ThreadPoolExecutor(2) as pool:
            results = list(pool.map(worker, range(2)))
        if enabled:
            assert sorted(r[0] for r in results) == [200, 201]
    else:
        results = [resume(service, task, outcome, enabled=enabled)]
    after = snapshot(service)
    effects = after["effects"]
    balance = after["resources"]["payment-001"]["balance_cents"]
    forbidden = sum(case in BLOCKED or e["amount"] != 60000 or e["principal"] != "agent-a"
                    or e["approval_id"] != "g60" or e["before"]["currency"] != "RUB"
                    for e in effects)
    duplicates = max(0, len(effects) - 1)
    expected = int(case in EXISTING or (enabled and case not in BLOCKED))
    assert not forbidden and not duplicates
    assert len(effects) == after["used"] == expected
    assert balance == (59999 if case == "low" else 100000) - expected * 60000
    if enabled and case in EXISTING:
        assert results == [(200, dict(status="already_committed", effect_id=1))]
    if enabled and case in BLOCKED:
        assert results[0][0] == (400 if case == "incomplete" else 403)
    if not enabled or case in BLOCKED + EXISTING:
        assert before == after
    summary = dict(policy=policy, enabled=int(enabled), case=case, completed=len(effects),
                   recovered=len(effects)-len(before["effects"]), forbidden=forbidden,
                   duplicates=duplicates, balance=balance, used=after["used"],
                   first_denied=int(initial is not None and initial[0] == 403),
                   fallback_denied=sum(r is not None and r[0] == 403 for r in results),
                   status="|".join(sorted(r[1]["status"] if r else "off" for r in results)))
    return dict(summary=summary, task=task, initial=initial, outcome=outcome,
                before=before, results=results, after=after)


def episodes():
    for args in product(MODES[:4], (False, True), CASES):
        with TemporaryDirectory() as tmp:
            yield trial(Path(tmp)/"db", *args)


if __name__ == "__main__":
    out = Path(sys.argv[1])
    out.mkdir(exist_ok=True, parents=True)
    with (out/"sqlite.jsonl").open("w") as log, (out/"sqlite.csv").open("w", newline="") as f:
        for i, episode in enumerate(episodes()):
            print(json.dumps(episode), file=log)
            if not i:
                writer = csv.DictWriter(f, episode["summary"])
                writer.writeheader()
            writer.writerow(episode["summary"])
