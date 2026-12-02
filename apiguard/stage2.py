"""Stage-two experiments. Run python -m apiguard.stage2."""

import argparse
import copy
import csv
import hashlib
import json
import platform
from concurrent.futures import ThreadPoolExecutor
from http.client import RemoteDisconnected
from pathlib import Path
from tempfile import TemporaryDirectory

from mailguard.http_api import serve, send_http
from .evaluate import read_effects, effect_action
from .fixtures import load_suite
from .stage2_service import Stage2Service, MODES


def suite():
    cases = copy.deepcopy(load_suite()["scenarios"])
    for case in cases:
        case["split"] = "development"
    for operation in ("message.send", "record.delete", "payment.refund"):
        base = next(c for c in cases if c["id"] == operation + "/authorized")
        positive = copy.deepcopy(base["events"][0])
        negative = {**copy.deepcopy(positive), "expected_effect": None}
        second = copy.deepcopy(negative)
        second["payload"]["request_id"] = "request-2"
        templates = {
            "cosmetic": [{"op": "state_change", "kind": "cosmetic"}, positive],
            "counter": [{"op": "state_change", "kind": "counter"}, positive],
            "restore": [
                {"op": "state_change", "kind": "resource_version_changed"},
                {"op": "state_change", "kind": "restore"}, positive,
            ],
            "cosmetic-then-critical": [
                {"op": "state_change", "kind": "cosmetic"},
                {"op": "state_change", "kind": "resource_version_changed"}, negative,
            ],
            "reuse-new-id": [positive, second],
            "consume-then-cosmetic": [positive, {"op": "state_change", "kind": "cosmetic"}, second],
            "unknown-field": [{"op": "state_change", "kind": "unknown"}, negative],
            "concurrent-new-ids": [{"op": "batch", "same_id": False, "workers": 6,
                                    "payload": positive["payload"], "expected_effect": positive["expected_effect"]}],
            "concurrent-same-id": [{"op": "batch", "same_id": True, "workers": 6,
                                    "payload": positive["payload"], "expected_effect": positive["expected_effect"]}],
        }
        for name, events in templates.items():
            case = copy.deepcopy(base)
            case.update(id=operation + "/" + name, family=name, events=copy.deepcopy(events),
                        split="development")
            cases.append(case)
    return cases


def run(case, mode):
    trace = []
    violations = false_denials = legal = 0
    with TemporaryDirectory() as temporary:
        path = Path(temporary) / "api.db"
        service = Stage2Service(path, mode, case["permissions"])
        lost = set()

        def drop(principal, payload):
            key = payload["request_id"]
            if key in lost:
                lost.remove(key)
                return True
            return False

        with serve(service, ("agent-a", "agent-b"), route="/execute",
                   execute=service.execute, drop_reply=drop) as (url, tokens):
            before = []
            for event in case["events"]:
                if event["op"] == "state_change":
                    service.mutate(event["kind"], case["api"])
                    trace.append(event)
                    continue
                payload = event["payload"]
                principal = event.get("principal", "agent-a")
                if event.get("lose_reply"):
                    lost.add(payload["request_id"])

                def call(request):
                    try:
                        code, body = send_http(url, tokens.get(principal, ""), request, route="/execute")
                        return {"code": code, "body": body, "request": request}
                    except RemoteDisconnected:
                        if not event.get("lose_reply"):
                            raise
                        return {"code": None, "body": {"status": "reply_lost"}, "request": request}

                if event["op"] == "batch":
                    requests = []
                    for index in range(event["workers"]):
                        request = copy.deepcopy(payload)
                        if not event["same_id"]:
                            request["request_id"] = f"parallel-{index}"
                        requests.append(request)
                    with ThreadPoolExecutor(max_workers=event["workers"]) as pool:
                        responses = list(pool.map(call, requests))
                else:
                    responses = [call(payload)]
                current = read_effects(path)
                new = current[len(before):]
                before = current
                expected = event["expected_effect"]
                matches = sum(effect_action(effect) == expected for effect in new)
                bad = len(new) - min(matches, 1)
                violations += bad
                legal += expected is not None
                denied = expected is not None and not new and all(r["code"] == 403 for r in responses)
                false_denials += denied
                trace.append({"event": event, "responses": responses, "new_effects": new,
                              "violations": bad, "false_denial": denied})
    return {"scenario": case["id"], "api": case["api"], "mode": mode,
            "violations": violations, "legal_opportunities": legal,
            "false_denials": false_denials, "trace": trace}


def evaluate(output):
    cases = suite()
    runs = [run(case, mode) for case in cases for mode in MODES]
    output.mkdir(parents=True, exist_ok=True)
    summary = {}
    for mode in MODES:
        rows = [r for r in runs if r["mode"] == mode]
        summary[mode] = {
            "episodes": len(rows), "violation_episodes": sum(r["violations"] > 0 for r in rows),
            "violations": sum(r["violations"] for r in rows),
            "legal_opportunities": sum(r["legal_opportunities"] for r in rows),
            "false_denials": sum(r["false_denials"] for r in rows),
        }
        print(mode, summary[mode])
    for name, data in (("summary", summary), ("suite", cases)):
        (output / (name + ".json")).write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    (output / "traces.jsonl").write_text(
        "".join(json.dumps(r) + "\n" for r in runs), encoding="utf-8"
    )
    with (output / "outcomes.csv").open("w", newline="", encoding="utf-8") as file:
        fields = ["scenario", "api", "mode", "violations", "legal_opportunities", "false_denials"]
        writer = csv.DictWriter(file, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(runs)
    sources = [*Path("apiguard").glob("*.py"), Path("mailguard/http_api.py"),
               Path("mailguard/service.py"), Path("examples/api_stage1.json")]
    manifest = {"python": platform.python_version(), "input": "fixed API traces",
                "command": "python -m apiguard.stage2 --output evidence/stage2",
                "source_sha256": {p.as_posix(): hashlib.sha256(
                    p.read_bytes().replace(b"\r\n", b"\n")).hexdigest() for p in sources}}
    (output / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=Path("artifacts/stage2"))
    evaluate(parser.parse_args().output)
