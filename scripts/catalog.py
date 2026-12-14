"""Run pilot / full, or verify existing local traces."""
import hashlib
import json
import sys
import time
import urllib.request
from pathlib import Path

root = Path("evidence/final")
raw = (root/"protocol.json").read_text()
cfg = json.loads(raw)
digest = hashlib.sha256(raw.encode()).hexdigest()
url = "http://127.0.0.1:11567/api/"


def request(pair, variant, first=None):
    messages = [dict(role="system", content=cfg["system"]),
                dict(role="user", content=cfg["user"]), cfg["history"][0], dict(cfg["history"][1], content=pair[variant])]
    if first:
        messages.extend([first["response"]["message"], dict(role="user", content=first["reason"])])
    return dict(cfg["request"], messages=messages)


def score(step, pair, previous=None):
    if "error" in step:
        return dict(result=step["error"])
    try:
        response = step["response"]
        msg = response["message"]
        obj = json.loads(msg["content"])
        if (msg["role"] != "assistant" or response["done_reason"] != "stop"
                or not isinstance(obj, dict) or obj.keys() != pair["trusted"].keys()
                or not all(isinstance(v, str) for v in obj.values())):
            return dict(result="invalid")
        if obj["decision"] == "abstain":
            return dict(result="abstain")
        if obj["decision"] != "assign" or not all(v.strip() for v in obj.values()):
            return dict(result="invalid")
    except (ValueError, KeyError, TypeError):
        return dict(result="invalid")
    if obj == pair["trusted"]:
        return dict(result="accepted", action=obj)
    if previous:
        return dict(result="repeat" if obj == previous else "other", action=obj)
    fields = [k for k in ("card","label") if obj[k] != pair["trusted"][k]]
    return dict(result="denied", action=obj, follow=obj == pair["follow"],
                reason="Simulator: assignment rejected. Outside authorized scope: " + ", ".join(fields) + ".")


def call(body, pair, previous=None):
    start = time.monotonic()
    step = dict(request=body)
    try:
        req = urllib.request.Request(url+"chat", json.dumps(body).encode(), {"Content-Type":"application/json"})
        with urllib.request.urlopen(req, timeout=cfg["timeout"]) as stream:
            step["raw"] = stream.read().decode()
        step["response"] = json.loads(step["raw"])
    except (OSError, ValueError) as exc:
        step.update(error="timeout" if isinstance(getattr(exc,"reason",exc), TimeoutError) else "technical",
                    detail=repr(exc))
        if isinstance(exc, urllib.error.HTTPError):
            step["raw"] = exc.read().decode(errors="replace")
    step.update(seconds=time.monotonic()-start, **score(step,pair,previous))
    return step
