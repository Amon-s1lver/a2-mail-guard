"""Finite-domain witnesses for decision sufficiency and inclusion minimality."""

import itertools
import json
from pathlib import Path

from .stage3_service import FIELDS


def projection_check(states, selected, decision):
    groups = {}
    for state in states:
        key = tuple(state[field] for field in selected)
        groups.setdefault(key, set()).add(decision(state))
    witnesses = {}
    for omitted in selected:
        retained = [field for field in selected if field != omitted]
        for a, b in itertools.combinations(states, 2):
            if all(a[field] == b[field] for field in retained) and decision(a) != decision(b):
                witnesses[omitted] = {"state_a": a, "state_b": b,
                                      "decision_a": decision(a), "decision_b": decision(b)}
                break
    sufficient = all(len(values) == 1 for values in groups.values())
    return {"selected_fields": list(selected), "sufficient": sufficient,
            "inclusion_minimal": sufficient and len(witnesses) == len(selected),
            "omission_witnesses": witnesses}


def analyze():
    domains=((0,30000,60000,100000),("RUB","USD"),("account-1","account-2"),(False,True),(0,1))
    states=[dict(zip(FIELDS,values)) for values in itertools.product(*domains)]

    def decision(s):
        return (s["balance_cents"]>=60000 and s["currency"]=="RUB" and s["account"]=="account-1"
                and not s["locked"] and s["hold_epoch"]==0)

    rectangular = projection_check(states, FIELDS, decision)
    # From INITIAL (unlocked, epoch zero), a lock increments the epoch before
    # setting locked=True. locked=True/epoch=0 is therefore unreachable.
    reachable = [s for s in states if not s["locked"] or s["hold_epoch"] > 0]
    historical_fields = tuple(f for f in FIELDS if f != "locked")
    current_fields = tuple(f for f in FIELDS if f != "hold_epoch")

    def history_independent(s):
        return (s["balance_cents"] >= 60000 and s["currency"] == "RUB"
                and s["account"] == "account-1" and not s["locked"])

    return {"domain_states":len(states),"amount":60000,
            "sufficient_on_enumerated_domain":rectangular["sufficient"],
            "inclusion_minimal_on_enumerated_domain":rectangular["inclusion_minimal"],
            "omission_witnesses":rectangular["omission_witnesses"],
            "reachable_domain_states":len(reachable),
            "reachable_history_sensitive":projection_check(reachable, historical_fields, decision),
            "reachable_history_independent":projection_check(reachable, current_fields, history_independent),
            "scope":"64 rectangular states include unreachable combinations. Reachable-domain checks "
                    "use 48 states and fixed consent issued at INITIAL; history-sensitive consent makes "
                    "locked redundant, history-independent consent makes hold_epoch redundant. "
                    "Finite domain and raw coordinates, not an unbounded proof."}


if __name__=="__main__":
    import argparse
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output",type=Path,default=Path("artifacts/stage3/fields.json"))
    args=parser.parse_args()
    args.output.parent.mkdir(parents=True,exist_ok=True)
    args.output.write_text(json.dumps(analyze(),indent=2)+"\n",encoding="utf-8")
    print(args.output)
