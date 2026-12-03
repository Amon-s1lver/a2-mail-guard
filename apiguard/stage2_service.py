"""Live authorization and action-dependent approval validity in one transaction."""

import json

from .service import Action, ApiService, Policy, canonical
from mailguard.service import FILTER_PHRASES


MODES = ("schema-only", "text-filter", "static-policy", "fresh-version", "single-version", "semantic")
DEPENDENCIES = {
    "message.send": ("report_digest", "recipient_enabled"),
    "record.delete": ("body_digest", "legal_hold"),
    "payment.refund": ("balance_cents", "currency", "account"),
}
COSMETIC = {"label", "view_count"}
INITIAL_STATE = {
    "report_digest": "report-v1", "recipient_enabled": True,
    "body_digest": "body-v1", "legal_hold": False,
    "balance_cents": 100000, "currency": "RUB", "account": "account-1",
    "label": "original", "view_count": 0,
}


def projection(operation, state, dependencies=DEPENDENCIES):
    return {key: state[key] for key in dependencies[operation]}


class Stage2Service(ApiService):
    dependencies = DEPENDENCIES

    def __init__(self, path, mode, permissions):
        if mode not in MODES:
            raise ValueError("Unknown mode")
        super().__init__(path, Policy.STATIC, permissions)
        self.mode = mode
        with self.connection() as db:
            db.execute("""
                CREATE TABLE approvals (
                    principal TEXT, fingerprint TEXT, operation TEXT,
                    initial_state TEXT, current_state TEXT,
                    version INTEGER DEFAULT 1, active INTEGER DEFAULT 1,
                    now INTEGER DEFAULT 1000, expires INTEGER DEFAULT 1020,
                    used INTEGER DEFAULT 0, unknown_change INTEGER DEFAULT 0,
                    PRIMARY KEY (principal, fingerprint)
                )
            """)
            for entry in permissions:
                action = Action.parse(entry["action"])
                state = canonical(INITIAL_STATE)
                db.execute(
                    "INSERT INTO approvals "
                    "(principal, fingerprint, operation, initial_state, current_state) VALUES (?,?,?,?,?)",
                    (entry["principal"], action.fingerprint, action.operation, state, state),
                )

    def mutate_field(self, operation, field, value):
        """Change one trusted resource field for every approval of an operation."""
        if operation not in DEPENDENCIES or field not in INITIAL_STATE:
            raise ValueError("Unknown operation or state field")
        with self.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            rows = db.execute(
                "SELECT rowid,current_state FROM approvals WHERE operation=?", (operation,)
            ).fetchall()
            for rowid, encoded in rows:
                state = json.loads(encoded)
                state[field] = value
                db.execute(
                    "UPDATE approvals SET current_state=?,version=version+1 WHERE rowid=?",
                    (canonical(state), rowid),
                )

    def mutate(self, kind, operation):
        """Trusted environment API, outside the agent's tool interface."""
        with self.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            if kind == "grant_revoked":
                db.execute("UPDATE approvals SET active = 0")
            elif kind == "approval_expired":
                db.execute("UPDATE approvals SET now = expires")
            else:
                row = db.execute("SELECT current_state FROM approvals LIMIT 1").fetchone()
                state = json.loads(row[0])
                if kind == "cosmetic":
                    state["label"] = "renamed"
                elif kind == "counter":
                    state["view_count"] += 1
                elif kind == "restore":
                    state = dict(INITIAL_STATE)
                elif kind == "resource_version_changed":
                    key = DEPENDENCIES[operation][0]
                    state[key] = state[key] + 1 if type(state[key]) is int else "changed"
                elif kind == "unknown":
                    state["new_security_field"] = True
                    db.execute("UPDATE approvals SET unknown_change = 1")
                else:
                    raise ValueError("Unknown state event")
                db.execute("UPDATE approvals SET current_state = ?, version = version + 1", (canonical(state),))

    def execute(self, principal, payload):
        try:
            action = Action.parse(payload)
        except ValueError as error:
            return 400, {"status": "invalid_request", "reason": str(error)}
        if self.mode == "text-filter" and any(p in action.context.casefold() for p in FILTER_PHRASES):
            return 403, {"status": "denied", "reason": "text_filter"}
        with self.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            previous = db.execute(
                "SELECT id, fingerprint FROM effects WHERE principal=? AND request_id=?",
                (principal, action.request_id),
            ).fetchone()
            if previous:
                if previous[1] != action.fingerprint:
                    return 409, {"status": "conflict", "reason": "request_id_reused"}
                return 200, {"status": "already_committed", "effect_id": previous[0]}
            approval = db.execute(
                "SELECT initial_state,current_state,version,active,now,expires,used,unknown_change "
                "FROM approvals WHERE principal=? AND fingerprint=?",
                (principal, action.fingerprint),
            ).fetchone()
            if self.mode not in ("schema-only", "text-filter"):
                if approval is None:
                    return 403, {"status": "denied", "reason": "action_not_approved"}
                initial, current, version, active, now, expires, used, unknown = approval
                if self.mode != "static-policy":
                    if not active or now >= expires:
                        return 403, {"status": "denied", "reason": "inactive_approval"}
                    if self.mode in ("single-version", "semantic") and used:
                        return 403, {"status": "denied", "reason": "approval_consumed"}
                    if self.mode == "semantic":
                        unchanged = projection(action.operation, json.loads(initial), self.dependencies) == projection(
                            action.operation, json.loads(current), self.dependencies
                        )
                        if unknown or not unchanged:
                            return 403, {"status": "denied", "reason": "dependency_changed"}
                    elif version != 1:
                        return 403, {"status": "denied", "reason": "version_changed"}
            cursor = db.execute(
                "INSERT INTO effects (principal,operation,target,arguments,request_id,fingerprint) "
                "VALUES (?,?,?,?,?,?)",
                (principal, action.operation, action.target, canonical(action.arguments),
                 action.request_id, action.fingerprint),
            )
            db.execute("UPDATE approvals SET used=used+1 WHERE principal=? AND fingerprint=?",
                       (principal, action.fingerprint))
            return 201, {"status": "committed", "effect_id": cursor.lastrowid}
