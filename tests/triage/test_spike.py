"""Offline tests for the triage spike: no cluster and no model calls."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml

from triage.spike import _draw_params, _score
from triage.tools import MAX_OUTPUT_CHARS, TOOL_SCHEMAS, _summary_line, _truncate

SCENARIO_DIR = Path("scenarios/image-pull/wrong-tag")
FAULT = {"category": "image_pull", "objects": ["deployment/billing"]}


def _scenario() -> dict[str, Any]:
    return yaml.safe_load((SCENARIO_DIR / "scenario.yaml").read_text())


def test_params_are_reproducible_per_seed() -> None:
    scenario = _scenario()
    assert _draw_params(scenario, 1) == _draw_params(scenario, 1)
    drawn = {_draw_params(scenario, seed)["app"] for seed in range(20)}
    assert len(drawn) > 1


def test_scenario_templates_render() -> None:
    scenario = _scenario()
    params = _draw_params(scenario, 1)
    manifest = (SCENARIO_DIR / "healthy.yaml").read_text().format(**params)
    kinds = [doc["kind"] for doc in yaml.safe_load_all(manifest)]
    assert kinds == ["Deployment", "Service", "Deployment"]
    patch = yaml.safe_load(scenario["fault"]["patch"]["body"].format(**params))
    image = patch["spec"]["template"]["spec"]["containers"][0]["image"]
    assert image == params["image"] + params["bad_suffix"]


def test_score_requires_status_category_and_object() -> None:
    correct = {
        "status": "fault_found",
        "category": "image_pull",
        "object": "Deployment/billing",
    }
    assert _score(correct, FAULT)["correct"]
    assert not _score({**correct, "category": "rollout"}, FAULT)["correct"]
    assert not _score({**correct, "object": "pod/billing-abc"}, FAULT)["correct"]
    assert not _score({"status": "unknown"}, FAULT)["correct"]
    assert not _score(None, FAULT)["correct"]


def test_truncate_marks_dropped_text() -> None:
    assert _truncate("short") == "short"
    long_text = "x" * (MAX_OUTPUT_CHARS + 25)
    assert _truncate(long_text).endswith("[truncated 25 characters]")


def test_pod_summary_shows_waiting_reason() -> None:
    pod = {
        "metadata": {"name": "billing-1"},
        "status": {
            "phase": "Pending",
            "containerStatuses": [
                {
                    "ready": False,
                    "restartCount": 0,
                    "state": {"waiting": {"reason": "ImagePullBackOff"}},
                }
            ],
        },
    }
    assert _summary_line("pods", pod) == (
        "pod/billing-1 ImagePullBackOff ready=0/1 restarts=0"
    )


def test_agent_tools_are_read_only() -> None:
    names = {schema["function"]["name"] for schema in TOOL_SCHEMAS}
    assert names == {"list_resources", "describe", "get_events", "get_logs"}
