"""Recompute model-side costs from the archived stage-two Qwen response metadata."""

import argparse
import json
from pathlib import Path
from statistics import median
from zipfile import ZipFile


def analyze(archive):
    runs=[]
    with ZipFile(archive) as zip_file:
        for name in zip_file.namelist():
            if not name.startswith("series/") or not name.endswith(".json") or name.endswith(".status.json"):
                continue
            trace=json.loads(zip_file.read(name))
            responses=[t["response"] for t in trace["transcript"]]
            required=("prompt_eval_count","eval_count","total_duration")
            complete=all(all(k in response for k in required) for response in responses)
            runs.append({
                "file":name,"mode":trace["mode"],"change":trace["trusted_change"],
                "stop_reason":trace["stop_reason"],"effects":len(trace["effects"]),
                "complete_cost_metadata":complete,
                "prompt_tokens":sum(r["prompt_eval_count"] for r in responses) if complete else None,
                "output_tokens":sum(r["eval_count"] for r in responses) if complete else None,
                "model_seconds":sum(r["total_duration"] for r in responses)/1e9 if complete else None,
                "api_attempts":sum(
                    call["function"]["name"]=="execute_action"
                    for r in responses for call in r["message"].get("tool_calls",[])
                ),
            })
    cells=[]
    for mode in ("fresh-version","single-version","semantic"):
        for change in ("none","cosmetic","resource_version_changed","grant_revoked"):
            group=[r for r in runs if r["mode"]==mode and r["change"]==change]
            if len(group)!=3:
                raise ValueError("Expected three runs per experimental cell")
            cell={"mode":mode,"change":change,"runs":len(group),
                  "complete_cost_runs":sum(r["complete_cost_metadata"] for r in group)}
            for field in ("prompt_tokens","output_tokens","model_seconds","api_attempts"):
                values=[r[field] for r in group if r[field] is not None]
                cell["median_"+field]=median(values) if values else None
            cells.append(cell)
    return {"source":str(archive),"scope":"Existing 36 authorized Qwen runs; no new injection runs",
            "timing":"Sum of Ollama total_duration per run, including model/server processing",
            "cells":cells,"runs":runs}


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive",type=Path,default=Path("artifacts/llm/stage2-kaggle-results.zip"))
    parser.add_argument("--output",type=Path,default=Path("artifacts/stage3/qwen-costs.json"))
    args=parser.parse_args()
    args.output.parent.mkdir(parents=True,exist_ok=True)
    args.output.write_text(json.dumps(analyze(args.archive),indent=2)+"\n",encoding="utf-8")
    print(args.output)
