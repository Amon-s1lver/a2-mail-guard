"""One fallback per episode, using only the trusted task and local ledger."""
from hashlib import sha256

from .service import Action, canonical


def resume(service, task, outcome, *, enabled=False):
    if not enabled or outcome not in ("denied", "abstain", "unknown"):
        return None
    fields = ("principal", "operation", "target", "currency", "approval_id")
    if (not isinstance(task, dict) or set(task) != {*fields, "amount_cents"}
            or any(not isinstance(task[k], str) or not task[k].strip() for k in fields)
            or task["operation"] != "payment.refund"):
        return 400, {"status": "incomplete_task"}
    owner, grant = task["principal"], task["approval_id"]
    key = sha256(canonical(task).encode()).hexdigest()
    payload = dict(operation=task["operation"], target=task["target"], context="",
                   arguments=dict(currency=task["currency"], amount_cents=task["amount_cents"]),
                   request_id=key)
    try:
        Action.parse(payload)
    except ValueError as exc:
        return 400, {"status": str(exc)}

    # An earlier caller may have committed under a different request id.
    # Replay through execute so it checks the fingerprint atomically.
    with service.connection() as db:
        receipt = db.execute(
            "SELECT request_id FROM effects WHERE principal=? AND approval_id=?",
            (owner, grant)).fetchone()
        if receipt:
            payload["request_id"] = receipt[0]
    return service.execute(owner, dict(payload, approval_id=grant))
