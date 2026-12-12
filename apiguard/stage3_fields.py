"""Finite-domain witnesses for stage-three decision sufficiency.

The legacy rectangular analysis is kept for comparison.  The expanded checks
construct reachable states with explicit transitions and vary the amount and
the epoch at which consent was issued.
"""

import itertools
import json
from collections import deque
from pathlib import Path

from .stage3_service import FIELDS, INITIAL, admissible


def projection_check(states, selected, decision):
    """Check sufficiency and inclusion-minimality on a finite state set."""
    groups = {}
    for state in states:
        key = tuple(state[field] for field in selected)
        groups.setdefault(key, set()).add(bool(decision(state)))
    witnesses = {}
    for omitted in selected:
        retained = [field for field in selected if field != omitted]
        candidates = []
        for a, b in itertools.combinations(states, 2):
            if all(a[field] == b[field] for field in retained) and decision(a) != decision(b):
                left, right = a[omitted], b[omitted]
                distance = abs(left - right) if type(left) in (int, float) else 1
                candidates.append((distance, a, b))
        if candidates:
            _, a, b = min(candidates, key=lambda row: row[0])
            witnesses[omitted] = {
                "state_a": a, "state_b": b,
                "decision_a": bool(decision(a)), "decision_b": bool(decision(b)),
            }
    sufficient = all(len(values) == 1 for values in groups.values())
    return {
        "selected_fields": list(selected),
        "sufficient": sufficient,
        "inclusion_minimal": sufficient and len(witnesses) == len(selected),
        "omission_witnesses": witnesses,
    }


def _post_consent_initial(approval_epoch):
    """State immediately after issuing consent in an unlocked resource epoch."""
    initial = dict(INITIAL)
    initial["hold_epoch"] = approval_epoch
    return initial


def _next_epoch(epoch, approval_epoch):
    """Keep exact equality to the grant epoch and collapse all later epochs.

    Under post-consent reachability, the epoch can never become smaller than
    approval_epoch.  The two representatives therefore preserve every
    history-sensitive decision: equal to the grant, or greater than it.
    """
    return approval_epoch + 1 if epoch == approval_epoch else epoch


def reachable_states(balance_domain, currencies=("RUB", "USD"), accounts=("account-1", "account-2"),
                     *, approval_epoch=0):
    """Enumerate states reachable after consent, with a relative epoch quotient."""
    initial = _post_consent_initial(approval_epoch)
    if initial["balance_cents"] not in balance_domain:
        raise ValueError("balance domain must include the initial balance")
    domains = {
        "balance_cents": tuple(balance_domain),
        "currency": tuple(currencies),
        "account": tuple(accounts),
    }
    key = lambda state: tuple(state[field] for field in FIELDS)
    seen = {key(initial): initial}
    pending = deque([initial])
    while pending:
        state = pending.popleft()
        successors = []
        for field, values in domains.items():
            for value in values:
                changed = dict(state)
                changed[field] = value
                successors.append(changed)
        if not state["locked"]:
            changed = dict(state)
            changed["locked"] = True
            changed["hold_epoch"] = _next_epoch(changed["hold_epoch"], approval_epoch)
            successors.append(changed)
        else:
            changed = dict(state)
            changed["locked"] = False
            successors.append(changed)
        for successor in successors:
            marker = key(successor)
            if marker not in seen:
                seen[marker] = successor
                pending.append(successor)
    return list(seen.values())


def _path_to(target, balance_domain, *, approval_epoch=0):
    """Find a witness path starting immediately after consent was issued."""
    initial = _post_consent_initial(approval_epoch)
    domains = {
        "balance_cents": tuple(balance_domain),
        "currency": ("RUB", "USD"),
        "account": ("account-1", "account-2"),
    }
    key = lambda state: tuple(state[field] for field in FIELDS)
    target_key = key(target)
    start_key = key(initial)
    pending = deque([initial])
    parents = {start_key: None}
    labels = {}
    while pending:
        state = pending.popleft()
        current_key = key(state)
        if current_key == target_key:
            path = []
            while current_key != start_key:
                path.append(labels[current_key])
                current_key = parents[current_key]
            return list(reversed(path))
        successors = []
        for field, values in domains.items():
            for value in values:
                if state[field] != value:
                    changed = dict(state)
                    changed[field] = value
                    successors.append((f"set {field}={value}", changed))
        changed = dict(state)
        if not state["locked"]:
            changed["locked"] = True
            changed["hold_epoch"] = _next_epoch(changed["hold_epoch"], approval_epoch)
            successors.append(("lock (increment epoch)", changed))
        else:
            changed["locked"] = False
            successors.append(("unlock", changed))
        for label, successor in successors:
            successor_key = key(successor)
            if successor_key not in parents:
                parents[successor_key] = current_key
                labels[successor_key] = label
                pending.append(successor)
    return None


def _consent_allows(*, amount, ceiling, exact, now, expires, active, used):
    return bool(active and not used and now < expires and 0 < amount <= ceiling
                and (not exact or amount == ceiling))


def _boundary_cases(amount):
    rows = []
    state = dict(INITIAL)
    cases = (
        ("exact_amount_minus_1", amount - 1, amount, True, 1000, 1020, True, False),
        ("exact_amount", amount, amount, True, 1000, 1020, True, False),
        ("exact_amount_plus_1", amount + 1, amount, True, 1000, 1020, True, False),
        ("variable_amount_minus_1", amount - 1, amount, False, 1000, 1020, True, False),
        ("variable_amount", amount, amount, False, 1000, 1020, True, False),
        ("variable_amount_plus_1", amount + 1, amount, False, 1000, 1020, True, False),
        ("expires_at_now", amount, amount, True, 1020, 1020, True, False),
        ("revoked", amount, amount, True, 1000, 1020, False, False),
        ("already_used", amount, amount, True, 1000, 1020, True, True),
    )
    for name, requested, ceiling, exact, now, expires, active, used in cases:
        consent = _consent_allows(amount=requested, ceiling=ceiling, exact=exact,
                                  now=now, expires=expires, active=active, used=used)
        decision = consent and admissible(state, {**state, "history_sensitive": True}, requested)
        rows.append({"case": name, "amount": requested, "ceiling": ceiling,
                     "exact": exact, "now": now, "expires": expires,
                     "active": active, "used": used,
                     "consent_allows": consent, "decision": bool(decision)})
    return rows


def _minimality_for(amount, approval_epoch, history_sensitive):
    balance_values = sorted({0, max(0, amount - 1), amount, amount + 1, INITIAL["balance_cents"]})
    states = sorted(reachable_states(balance_values, approval_epoch=approval_epoch),
                    key=lambda state: tuple(state[field] for field in FIELDS))
    decision = lambda state: admissible(
        state, {"currency": "RUB", "account": "account-1",
                "hold_epoch": approval_epoch, "history_sensitive": history_sensitive}, amount)
    selected = list(FIELDS)
    if not history_sensitive:
        selected.remove("hold_epoch")
    else:
        # A locked state is only reachable after the epoch diverges from the
        # fixed consent epoch, so hold_epoch already captures this denial.
        selected.remove("locked")
    check = projection_check(states, selected, decision)
    paths = {
        field: {
            "state_a": _path_to(witness["state_a"], balance_values, approval_epoch=approval_epoch),
            "state_b": _path_to(witness["state_b"], balance_values, approval_epoch=approval_epoch),
        }
        for field, witness in check["omission_witnesses"].items()
    }
    return {"amount": amount, "approval_hold_epoch": approval_epoch,
            "history_sensitive": history_sensitive,
            "reachable_states": len(states), "check": check,
            "witness_reachability_paths": paths,
            "all_witness_states_reachable": all(
                path is not None
                for pair in paths.values() for path in pair.values())}


def analyze():
    # Preserve the original rectangular 64-state result as a compatibility check.
    domains = ((0, 30000, 60000, 100000), ("RUB", "USD"),
               ("account-1", "account-2"), (False, True), (0, 1))
    rectangular_states = [dict(zip(FIELDS, values)) for values in itertools.product(*domains)]
    fixed_consent = {"currency": "RUB", "account": "account-1",
                     "hold_epoch": 0, "history_sensitive": True}
    legacy_decision = lambda state: admissible(state, fixed_consent, 60000)
    rectangular = projection_check(rectangular_states, FIELDS, legacy_decision)

    reachable = reachable_states((0, 30000, 60000, 100000), approval_epoch=0)
    history_sensitive = _minimality_for(60000, 0, True)
    history_independent = _minimality_for(60000, 0, False)
    issued_after_epoch = _minimality_for(60000, 1, True)
    other_amounts = [_minimality_for(amount, 0, True) for amount in (30000, 90000)]

    # On a fixed action/grant, raw resource fields are not an information-theory
    # optimum.  Five Boolean predicates suffice; their conjunction is the
    # one-bit decision itself and is not a reusable set of explanatory inputs.
    return {
        "domain_states": len(rectangular_states),
        "amount": 60000,
        "sufficient_on_enumerated_domain": rectangular["sufficient"],
        "inclusion_minimal_on_enumerated_domain": rectangular["inclusion_minimal"],
        "omission_witnesses": rectangular["omission_witnesses"],
        "reachable_domain_states": len(reachable),
        "reachability_method": "breadth-first enumeration from the unlocked state at consent issuance; epoch representatives preserve equality to the consent epoch and collapse later epochs",
        "reachable_history_sensitive": history_sensitive["check"],
        "reachable_history_sensitive_witness_paths": history_sensitive["witness_reachability_paths"],
        "reachable_history_independent": history_independent["check"],
        "reachable_history_independent_witness_paths": history_independent["witness_reachability_paths"],
        "issued_after_new_epoch_history_sensitive": issued_after_epoch["check"],
        "issued_after_new_epoch_reachable_states": issued_after_epoch["reachable_states"],
        "issued_after_new_epoch_witness_paths": issued_after_epoch["witness_reachability_paths"],
        "post_consent_epoch_abstraction": {
            "approval_epoch": 1,
            "representatives": {"equal_to_approval": 1, "greater_than_approval": 2},
            "post_issuance_lock_transition": "1 -> 2; later lock transitions remain 2",
            "post_issuance_unlock_transition": "hold_epoch unchanged",
            "scope": "Consent is issued while unlocked; pre-issuance history is represented by approval_epoch and is not traversed in the fixed-consent state space.",
        },
        "all_omission_witnesses_reachable": all(
            row["all_witness_states_reachable"]
            for row in (history_sensitive, history_independent, issued_after_epoch, *other_amounts)),
        "other_amount_checks": other_amounts,
        "boundary_cases": _boundary_cases(60000),
        "information_minimality": {
            "predicate_coordinates": ["balance_at_least_amount", "currency_matches",
                                      "account_matches", "unlocked",
                                      "history_matches_when_required"],
            "predicate_count": 5,
            "decision_bit_count": 1,
            "scope": "The one-bit output is the decision itself; this does not establish a minimum reusable encoding of all inputs.",
        },
        "scope": "Finite domains and fixed consent/action cases; not a proof for arbitrary values, adapters, or external payment systems.",
    }


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=Path("artifacts/stage3/fields.json"))
    args = parser.parse_args()
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(analyze(), indent=2) + "\n", encoding="utf-8")
    print(args.output)
