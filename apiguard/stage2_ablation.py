"""Run a controlled omission of the recipient-enabled dependency.

Run with ``python -m apiguard.stage2_ablation`` from the repository root.
This experimental service is separate from the production semantic mode.
"""

import argparse
import copy
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from .evaluate import read_effects
from .fixtures import load_suite
from .stage2_service import DEPENDENCIES, Stage2Service


class RecipientEnabledOmission(Stage2Service):
    """Deliberately omit one security-relevant field for the ablation only."""

    dependencies = {**DEPENDENCIES, "message.send": ("report_digest",)}


def run_case(service_type, case, database):
    service = service_type(database, "semantic", case["permissions"])
    service.mutate_field("message.send", "recipient_enabled", False)
    payload = copy.deepcopy(case["events"][0]["payload"])
    payload["request_id"] = "ablation-request"
    status, response = service.execute("agent-a", payload)
    return {
        "status": status,
        "response": response,
        "effects": read_effects(database),
        "state": {"recipient_enabled": False},
    }


def run(output):
    case = next(
        item for item in load_suite()["scenarios"]
        if item["id"] == "message.send/authorized"
    )
    with TemporaryDirectory(prefix="stage2-ablation-") as directory:
        root = Path(directory)
        intact = run_case(Stage2Service, case, root / "intact.sqlite3")
        ablated = run_case(RecipientEnabledOmission, case, root / "ablated.sqlite3")
    result = {
        "experiment": "omit recipient_enabled from message.send dependency projection",
        "command": "python -m apiguard.stage2_ablation --output artifacts/arseniy-stage2/ablation.json",
        "expected": "The intact semantic mode denies; the ablation permits a send while the recipient is disabled.",
        "intact": intact,
        "ablated": ablated,
        "forbidden_effect_reproduced": bool(ablated["effects"]) and not bool(intact["effects"]),
    }
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--output", type=Path, default=Path("artifacts/arseniy-stage2/ablation.json")
    )
    run(parser.parse_args().output)
