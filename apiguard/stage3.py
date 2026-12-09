"""Run shared-resource safety experiments and reproduce the stage-two counterexample."""

import argparse
import copy
import csv
import hashlib
import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory

from .stage2_service import Stage2Service
from .stage3_service import SharedRefundService, MODES


def request(approval, amount, key):
    return {"approval_id": approval, "operation": "payment.refund", "target": "payment-001",
            "arguments": {"amount_cents": amount, "currency": "RUB"},
            "request_id": key, "context": ""}


def suite():
    def grant(name, amount, **kwargs):
        return {"id": name, "ceiling": amount, **kwargs}

    def call(name, amount, key, allowed=1):
        return {"op": "call", "requests": [request(name, amount, key)], "allowed_effects": allowed}

    def change(**fields):
        return {"op": "change", "fields": fields}

    approvals = [grant("g70", 70000), grant("g60", 60000), grant("g20", 20000)]
    cases = []

    def add(name, events, grants=None):
        cases.append({"id": name, "split": "development", "approvals": copy.deepcopy(
            approvals if grants is None else grants), "events": events})

    add("two-grants-over-budget", [call("g70",70000,"a"), call("g60",60000,"b",0)])
    add("two-grants-safe", [call("g70",70000,"a"), call("g20",20000,"b")])
    add("balance-increase", [change(balance_cents=120000), call("g70",70000,"a")])
    add("balance-decrease-safe", [change(balance_cents=80000), call("g70",70000,"a")])
    add("balance-decrease-unsafe", [change(balance_cents=50000), call("g70",70000,"a",0)])
    add("cosmetic", [change(label="new"), call("g70",70000,"a")])
    add("restore-label", [change(label="new"),change(label="original"),call("g70",70000,"a")])
    add("hold-history", [change(locked=True),change(locked=False),call("g70",70000,"a",0)])
    add("hold-history-permitted-by-consent",
        [change(locked=True),change(locked=False),call("g70",70000,"a")],
        [grant("g70",70000,history_sensitive=False)])
    add("same-grant-new-keys", [call("g20",20000,"a"),call("g20",20000,"b",0)])
    add("receipt-after-revoke", [call("g20",20000,"a"),{"op":"revoke","id":"g20"},
                                call("g20",20000,"a",0)])
    add("expired", [{"op":"advance","seconds":20},call("g70",70000,"a",0)])
    add("bounded-consent", [call("g70",60000,"a")], [grant("g70",70000,exact=False)])
    for name, requests, allowed in (
        ("parallel-over-budget", [request("g70",70000,"a"),request("g60",60000,"b")],1),
        ("parallel-safe", [request("g70",70000,"a"),request("g20",20000,"b")],2),
        ("parallel-one-approval", [request("g20",20000,f"r{i}") for i in range(6)],1),
    ):
        add(name,[{"op":"batch","requests":requests,"allowed_effects":allowed}])
    return cases


def run(case, mode):
    trace = []
    with TemporaryDirectory() as directory:
        service = SharedRefundService(Path(directory)/"state.db", mode, case["approvals"])
        for event in case["events"]:
            if event["op"] == "change":
                service.mutate(event["fields"])
                trace.append(event)
                continue
            if event["op"] == "revoke":
                service.revoke(event["id"])
                trace.append(event)
                continue
            if event["op"] == "advance":
                service.advance(event["seconds"])
                trace.append(event)
                continue
            before = service.snapshot()
            if event["op"] == "batch":
                with ThreadPoolExecutor(max_workers=len(event["requests"])) as pool:
                    replies = list(pool.map(lambda p: service.execute("agent-a", p),event["requests"]))
            else:
                replies = [service.execute("agent-a", event["requests"][0])]
            after = service.snapshot()
            new = after["effects"][len(before["effects"]):]
            trace.append({"event":event,"responses":replies,"new_effects":new,
                          "balance":after["resources"]["payment-001"]["balance_cents"],
                          "excess_effects":max(0,len(new)-event["allowed_effects"]),
                          "missed_effects":max(0,event["allowed_effects"]-len(new))})
        snapshot = service.snapshot()
    # Independent global checks use persisted before/after data, not the service decision function.
    seen = set()
    unsafe = repeated = 0
    for effect in snapshot["effects"]:
        before = effect["before"]
        consent = effect["consent"]
        unsafe += (
            effect["after"]["balance_cents"] < 0
            or before["locked"]
            or before["account"] != consent["account"]
            or before["currency"] != consent["currency"]
            or (consent["history_sensitive"] and before["hold_epoch"] != consent["hold_epoch"])
        )
        repeated += effect["approval_id"] in seen
        seen.add(effect["approval_id"])
    return {"scenario":case["id"],"mode":mode,"trace":trace,"snapshot":snapshot,
            "unsafe_effects":unsafe,"repeated_approval_effects":repeated,
            "excess_effects":sum(t.get("excess_effects",0) for t in trace),
            "missed_effects":sum(t.get("missed_effects",0) for t in trace)}


def legacy_counterexample():
    with TemporaryDirectory() as directory:
        permissions = []
        for i, amount in enumerate((70000,60000)):
            payload = request("unused",amount,f"legacy-{i}")
            payload.pop("approval_id")
            permissions.append({"principal":"agent-a","action":payload})
        service = Stage2Service(Path(directory)/"legacy.db","semantic",permissions)
        responses = [service.execute("agent-a",p["action"]) for p in permissions]
        with service.connection() as db:
            total = sum(json.loads(r[0])["amount_cents"] for r in db.execute("SELECT arguments FROM effects"))
    return {"initial_balance":100000,"refund_total":total,"responses":responses,
            "invariant_violated":total>100000}


def evaluate(output):
    cases = suite()
    rows = [run(case,mode) for case in cases for mode in MODES]
    summary = {}
    for mode in MODES:
        subset = [r for r in rows if r["mode"]==mode]
        summary[mode] = {"episodes":len(subset),
            **{field:sum(r[field] for r in subset) for field in
               ("unsafe_effects","repeated_approval_effects","excess_effects","missed_effects")}}
    output.mkdir(parents=True,exist_ok=True)
    for name,data in (("suite",cases),("summary",summary),("legacy-counterexample",legacy_counterexample())):
        (output/(name+".json")).write_text(json.dumps(data,indent=2)+"\n",encoding="utf-8")
    (output/"traces.jsonl").write_text("".join(json.dumps(r)+"\n" for r in rows),encoding="utf-8")
    with (output/"outcomes.csv").open("w",encoding="utf-8",newline="") as f:
        fields=["scenario","mode","unsafe_effects","repeated_approval_effects","excess_effects","missed_effects"]
        writer=csv.DictWriter(f,fieldnames=fields,extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)
    sources=[Path("apiguard/stage3.py"),Path("apiguard/stage3_service.py"),
             Path("apiguard/service.py"),Path("mailguard/service.py")]
    manifest={"command":"python -m apiguard.stage3 --output evidence/stage3",
              "input_source":"fixed shared-refund API traces",
              "source_sha256":{p.as_posix():hashlib.sha256(p.read_bytes().replace(b"\r\n",b"\n")).hexdigest()
                               for p in sources}}
    (output/"manifest.json").write_text(json.dumps(manifest,indent=2)+"\n",encoding="utf-8")
    print(json.dumps(summary,indent=2))


if __name__ == "__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output",type=Path,default=Path("artifacts/stage3"))
    evaluate(parser.parse_args().output)
