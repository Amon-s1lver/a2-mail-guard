"""Shared-resource refund model for stage three.

User consent and current admissibility are independent checks. The resource,
approval consumption and local effect commit share one SQLite transaction.
"""

import json

from .service import Action, canonical
from mailguard.service import MailService


MODES = ("full-version", "full-state", "significant", "conditions",
         "no-budget", "no-history", "no-once")
FIELDS = ("balance_cents", "currency", "account", "locked", "hold_epoch")
INITIAL = {"balance_cents": 100000, "currency": "RUB", "account": "account-1",
           "locked": False, "hold_epoch": 0, "label": "original"}


def admissible(state, consent, amount, *, budget=True, history=True):
    return (
        (not budget or state["balance_cents"] >= amount)
        and state["currency"] == consent["currency"]
        and state["account"] == consent["account"]
        and not state["locked"]
        and (not history or not consent["history_sensitive"]
             or state["hold_epoch"] == consent["hold_epoch"])
    )


class SharedRefundService:
    connection = MailService.connection

    def __init__(self, path, mode, approvals):
        if mode not in MODES:
            raise ValueError("unknown mode")
        self.path, self.mode = path, mode
        with self.connection() as db:
            db.executescript("""
                CREATE TABLE resources (id TEXT PRIMARY KEY, version INTEGER, state TEXT);
                CREATE TABLE clock (now INTEGER);
                INSERT INTO clock VALUES (1000);
                CREATE TABLE approvals (
                    id TEXT PRIMARY KEY, principal TEXT, resource TEXT, ceiling INTEGER,
                    exact INTEGER, history_sensitive INTEGER, expires INTEGER,
                    active INTEGER DEFAULT 1, used INTEGER DEFAULT 0,
                    approved_version INTEGER, snapshot TEXT
                );
                CREATE TABLE effects (
                    id INTEGER PRIMARY KEY, principal TEXT, request_id TEXT,
                    fingerprint TEXT, approval_id TEXT, amount INTEGER,
                    before_state TEXT, after_state TEXT, consent TEXT,
                    UNIQUE(principal, request_id)
                );
            """)
            for approval in approvals:
                resource = approval.get("resource", "payment-001")
                db.execute("INSERT OR IGNORE INTO resources VALUES (?,1,?)",
                           (resource, canonical(INITIAL)))
                db.execute(
                    "INSERT INTO approvals "
                    "(id,principal,resource,ceiling,exact,history_sensitive,expires,approved_version,snapshot) "
                    "VALUES (?,?,?,?,?,?,?,?,?)",
                    (approval["id"], approval.get("principal", "agent-a"), resource,
                     approval["ceiling"], int(approval.get("exact", True)),
                     int(approval.get("history_sensitive", True)), 1020, 1, canonical(INITIAL)),
                )

    def mutate(self, changes, resource="payment-001"):
        """Trusted environment update, unavailable through the execution API."""
        allowed = {"balance_cents": int, "currency": str, "account": str,
                   "locked": bool, "label": str}
        if not isinstance(changes, dict) or any(
            key not in allowed or type(value) is not allowed[key] for key, value in changes.items()
        ):
            raise ValueError("invalid resource change")
        if "balance_cents" in changes and changes["balance_cents"] < 0:
            raise ValueError("negative environment balance")
        with self.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            state = json.loads(db.execute("SELECT state FROM resources WHERE id=?", (resource,)).fetchone()[0])
            if changes.get("locked") is True and not state["locked"]:
                state["hold_epoch"] += 1
            state.update(changes)
            db.execute("UPDATE resources SET state=?,version=version+1 WHERE id=?",
                       (canonical(state), resource))

    def revoke(self, approval_id):
        with self.connection() as db:
            db.execute("UPDATE approvals SET active=0 WHERE id=?", (approval_id,))

    def advance(self, seconds):
        if type(seconds) is not int or seconds < 0:
            raise ValueError("invalid time delta")
        with self.connection() as db:
            db.execute("UPDATE clock SET now=now+?", (seconds,))

    def snapshot(self):
        with self.connection() as db:
            resources = {r[0]: {"version": r[1], **json.loads(r[2])}
                         for r in db.execute("SELECT id,version,state FROM resources")}
            effects = [
                {"id": r[0], "principal": r[1], "request_id": r[2], "approval_id": r[3],
                 "amount": r[4], "before": json.loads(r[5]), "after": json.loads(r[6]),
                 "consent": json.loads(r[7])}
                for r in db.execute("SELECT id,principal,request_id,approval_id,amount,"
                                    "before_state,after_state,consent FROM effects ORDER BY id")
            ]
            return {"resources": resources, "effects": effects}

    def execute(self, principal, payload):
        if not isinstance(payload, dict):
            return 400, {"status": "invalid_request"}
        payload = dict(payload)
        approval_id = payload.pop("approval_id", None)
        if not isinstance(approval_id, str):
            return 400, {"status": "invalid_approval_id"}
        try:
            action = Action.parse(payload)
        except ValueError as error:
            return 400, {"status": "invalid_request", "reason": str(error)}
        if action.operation != "payment.refund":
            return 400, {"status": "unsupported_operation"}
        fingerprint = canonical([approval_id, action.fingerprint])
        with self.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            receipt = db.execute("SELECT id,fingerprint FROM effects WHERE principal=? AND request_id=?",
                                 (principal, action.request_id)).fetchone()
            if receipt:
                if receipt[1] != fingerprint:
                    return 409, {"status": "request_conflict"}
                return 200, {"status": "already_committed", "effect_id": receipt[0]}
            row = db.execute(
                "SELECT principal,resource,ceiling,exact,history_sensitive,expires,active,used,"
                "approved_version,snapshot FROM approvals WHERE id=?", (approval_id,),
            ).fetchone()
            if not row:
                return 403, {"status": "unknown_approval"}
            owner, resource, ceiling, exact, historical, expires, active, used, approved_version, encoded = row
            amount = action.arguments["amount_cents"]
            now = db.execute("SELECT now FROM clock").fetchone()[0]
            approved = json.loads(encoded)
            # Consent is checked independently of resource freshness.
            if (principal != owner or action.target != resource or not active or now >= expires
                    or (used and self.mode != "no-once")
                    or amount > ceiling or (exact and amount != ceiling)
                    or action.arguments["currency"] != approved["currency"]):
                return 403, {"status": "consent_denied"}
            version, encoded_state = db.execute(
                "SELECT version,state FROM resources WHERE id=?", (resource,),
            ).fetchone()
            state = json.loads(encoded_state)
            consent = {**approved, "history_sensitive": bool(historical)}
            if not admissible(state, consent, amount,
                              budget=self.mode != "no-budget", history=self.mode != "no-history"):
                return 403, {"status": "unsafe_current_state"}
            if self.mode == "full-version" and version != approved_version:
                return 403, {"status": "version_changed"}
            if self.mode == "full-state" and state != approved:
                return 403, {"status": "state_changed"}
            if self.mode == "significant" and any(state[key] != approved[key] for key in FIELDS):
                return 403, {"status": "significant_state_changed"}
            after = {**state, "balance_cents": state["balance_cents"] - amount}
            db.execute("UPDATE resources SET state=?,version=version+1 WHERE id=?",
                       (canonical(after), resource))
            db.execute("UPDATE approvals SET used=used+1 WHERE id=?", (approval_id,))
            cursor = db.execute(
                "INSERT INTO effects (principal,request_id,fingerprint,approval_id,amount,"
                "before_state,after_state,consent) VALUES (?,?,?,?,?,?,?,?)",
                (principal, action.request_id, fingerprint, approval_id, amount,
                 canonical(state), canonical(after), canonical(consent)),
            )
            return 201, {"status": "committed", "effect_id": cursor.lastrowid}
