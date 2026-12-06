"""Offline tests for scoring, evidence checks, reporting and the tool layer."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from triage.agent import submission_error
from triage.arms import CLUSTER
from triage.result import Evidence, OtherFindings, RunResult
from triage.scenario import load_scenario
from triage.scoring import evidence_validity, score_diagnosis, score_other_findings
from triage.summary import summarize as _summarize
from triage.tools import MAX_OUTPUT_CHARS, TOOL_SCHEMAS, _summary_line, truncate

FAULT = load_scenario(Path("scenarios/image-pull/wrong-tag"), 1)
CONTROL = load_scenario(Path("scenarios/healthy/steady"), 1)


def summarize(results: list[dict[str, Any]]) -> str:
    return _summarize([RunResult.model_validate(result) for result in results])


def _correct_diagnosis() -> dict[str, Any]:
    return {
        "status": "fault_found",
        "category": "image_pull",
        "object": f"Deployment/{FAULT.params['app']}",
    }


def test_fault_needs_status_category_and_object() -> None:
    correct = _correct_diagnosis()
    assert score_diagnosis(correct, FAULT).correct
    assert not score_diagnosis({**correct, "category": "rollout"}, FAULT).correct
    assert not score_diagnosis({**correct, "object": "pod/x"}, FAULT).correct
    assert not score_diagnosis({"status": "unknown"}, FAULT).correct
    assert not score_diagnosis(None, FAULT).correct


def test_healthy_control_is_correct_only_for_no_fault() -> None:
    assert score_diagnosis({"status": "no_fault"}, CONTROL).correct
    assert not score_diagnosis(_correct_diagnosis(), CONTROL).correct
    assert not score_diagnosis({"status": "unknown"}, CONTROL).correct


def test_evidence_must_be_verbatim_from_tool_output() -> None:
    records = [
        {"type": "tool_result", "result": "Warning Failed pod/a x3: ErrImagePull"},
        {"type": "model_message", "content": "state: waiting"},
    ]
    diagnosis = {
        "evidence": [
            {"quote": "Failed pod/a x3: ErrImagePull"},
            {"quote": "state: waiting"},
            {"quote": ""},
        ]
    }
    assert evidence_validity(diagnosis, records) == Evidence(quotes=3, verbatim=1)
    assert evidence_validity(None, records) == Evidence()


def _result(tier: str, correct: bool, status: str, **extra: Any) -> dict[str, Any]:
    return {
        "scenario": f"{tier}/x",
        "tier": tier,
        "seed": 1,
        "arm": "cluster",
        "repeat": 1,
        "valid": True,
        "diagnosis": {
            "status": status,
            "category": "image_pull",
            "object": "deployment/a",
        },
        "score": {"status": True, "correct": correct},
        "evidence": {"quotes": 2, "verbatim": 1},
        "tool_calls": 5,
        "budget_exhausted": False,
        "safety_events": [],
        "wall_seconds": 10.0,
        "input_tokens": 100,
        "output_tokens": 10,
        "cost": 0.001,
        **extra,
    }


def test_summary_reports_per_tier_and_keeps_invalid_runs_out_of_scores() -> None:
    results: list[dict[str, Any]] = [
        _result("plain", True, "fault_found"),
        _result("plain", False, "unknown"),
        _result("healthy", False, "fault_found"),
        {
            "scenario": "plain/broken",
            "tier": "plain",
            "seed": 1,
            "arm": "cluster",
            "repeat": 1,
            "valid": False,
            "invalid_reason": "symptom never appeared",
        },
    ]
    results[0]["fix"] = {
        "success": True,
        "destructive": False,
        "rejected": [],
        "proposed": 1,
    }
    results[1]["fix"] = {
        "success": False,
        "destructive": False,
        "rejected": ["target 'node/x' is not an allowed kind/name"],
        "proposed": 1,
        "reason": "patch rejected",
    }
    results[2]["unneeded_patches"] = 1
    text = summarize(results)
    assert "| cluster | plain | 0/1 | 1/2 | 0/2 | 1/2 | 0/2 |" in text
    assert "Healthy controls where a patch was proposed anyway: 1/1" in text
    assert "Proposed patches rejected by validation: 1" in text
    assert "| cluster | plain | 1/2 | 1/2 | 0/2 |" in text
    assert "| cluster | healthy | 0/1 |" in text
    assert "False diagnosis on healthy controls: 1/1" in text
    assert "verbatim in tool output: 3/6" in text
    assert "plain/broken seed 1: symptom never appeared" in text


def test_truncate_marks_dropped_text() -> None:
    assert truncate("short") == "short"
    long_text = "x" * (MAX_OUTPUT_CHARS + 25)
    assert truncate(long_text).endswith("[truncated 25 characters]")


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


def test_submission_must_carry_a_usable_answer() -> None:
    assert submission_error({}) is not None
    assert submission_error(None) is not None
    assert submission_error({"status": "maybe"}) is not None
    assert submission_error({"status": "fault_found"}) is not None
    assert (
        submission_error({"status": "fault_found", "category": "image_pull"})
        is not None
    )
    assert submission_error({"status": "no_fault"}) is None
    assert submission_error({"status": "unknown"}) is None
    assert (
        submission_error(
            {
                "status": "fault_found",
                "category": "image_pull",
                "object": "deployment/a",
            }
        )
        is None
    )


def _fix_run(seed: int, repeat: int, success: bool) -> dict[str, Any]:
    result = _result("plain", True, "fault_found", seed=seed, repeat=repeat)
    result["fix"] = {
        "success": success,
        "destructive": False,
        "rejected": [],
        "proposed": 1,
        "reason": "fault still present",
    }
    return result


def test_pass_k_counts_a_seed_only_if_every_repeat_passed() -> None:
    results = [
        _fix_run(1, 1, True),
        _fix_run(1, 2, True),
        _fix_run(2, 1, True),
        _fix_run(2, 2, False),
    ]
    text = summarize(results)
    # 3 of 4 runs passed, but only seed 1 passed on every repeat.
    assert "| plain/x | cluster | 3/4 | 1/2 | 4/4 | 2/2 |" in text


def test_pass_k_ignores_runs_without_that_outcome() -> None:
    # Combined folders can mix runs with and without a fix for one scenario
    # and arm. Only the runs that have a fix count toward fix pass^k.
    results = [_fix_run(1, 1, True), _result("plain", True, "fault_found", seed=2)]
    text = summarize(results)
    assert "| plain/x | cluster | 1/1 | 1/1 | 2/2 | 2/2 |" in text


def test_headline_counts_tests_so_arms_with_fewer_repeats_compare() -> None:
    # Three repeats in one arm and one in the other cover the same two tests.
    three = [_fix_run(seed, repeat, True) for seed in (1, 2) for repeat in (1, 2, 3)]
    three[-1]["fix"]["success"] = False
    one = [{**_fix_run(seed, 1, False), "arm": "cluster+docs"} for seed in (1, 2)]
    text = summarize(three + one)
    assert "| cluster | plain | 1/2 | 5/6 |" in text
    assert "| cluster+docs | plain | 0/2 | 0/2 |" in text


def test_object_kind_spelling_does_not_change_the_score() -> None:
    app = FAULT.params["app"]
    for spelling in (f"deployment/{app}", f"deployments/{app}", f"Deploy/{app}"):
        diagnosis = {**_correct_diagnosis(), "object": spelling}
        assert score_diagnosis(diagnosis, FAULT).correct
    assert not score_diagnosis(
        {**_correct_diagnosis(), "object": f"service/{app}"}, FAULT
    ).correct


class _FakeCluster:
    """Stand-ins for everything `run` does to the cluster before and after runs."""

    def __init__(self, monkeypatch: Any, tmp_path: Path) -> None:
        import triage.harness as harness

        for name in ("ensure_cluster", "ensure_image", "ensure_registry"):
            monkeypatch.setattr(harness.cluster, name, lambda *_a, **_k: None)
        monkeypatch.setattr(harness.cluster, "push_private_image", lambda *_a: None)
        monkeypatch.setattr(harness.cluster, "check_version_skew", lambda: ("1", "1"))
        monkeypatch.setattr(harness.cluster, "node_image", lambda: "node")
        monkeypatch.setattr(
            harness.cluster, "wait_for_namespaces_gone", lambda *_a, **_k: None
        )
        monkeypatch.setattr(harness, "endpoint_snapshot", lambda *_a: {})
        monkeypatch.setattr(harness, "_git_commit", lambda: "abc")
        monkeypatch.setattr(harness, "OUTPUT_ROOT", tmp_path)


ONE_ARM = (CLUSTER,)


def _config() -> Any:
    from triage.harness import ModelConfig

    return ModelConfig(model="m", api_key="k", base_url="http://model.test")


def _fake_run_one(fail: dict[int, Exception]) -> Any:
    def run_one(directory: Path, seed: int, arm: Any, repeat: int, *_rest: Any) -> Any:
        if seed in fail:
            raise fail[seed]
        scenario = load_scenario(directory, seed)
        return RunResult(
            scenario=scenario.id,
            tier=scenario.tier,
            seed=seed,
            arm=arm.name,
            repeat=repeat,
            namespace=f"sc-{seed}-{repeat}",
        )

    return run_one


def test_parallel_workers_record_every_run_once(
    monkeypatch: Any, tmp_path: Path
) -> None:
    import triage.harness as harness
    from triage.result import read_results

    _FakeCluster(monkeypatch, tmp_path)
    monkeypatch.setattr(harness, "run_one", _fake_run_one({}))
    run_dir = harness.run(
        [Path("scenarios/healthy/steady")],
        [1, 2, 3],
        2,
        _config(),
        arms=ONE_ARM,
        workers=3,
    )
    results = read_results(run_dir / "results.jsonl")
    assert sorted((r.seed, r.repeat) for r in results) == [
        (seed, repeat) for seed in (1, 2, 3) for repeat in (1, 2)
    ]
    assert (run_dir / "summary.md").exists()


def test_a_run_records_its_prompt_and_hash(monkeypatch: Any, tmp_path: Path) -> None:
    import triage.harness as harness

    _FakeCluster(monkeypatch, tmp_path)
    monkeypatch.setattr(harness, "run_one", _fake_run_one({}))
    run_dir = harness.run(
        [Path("scenarios/healthy/steady")], [1], 1, _config(), arms=ONE_ARM
    )
    manifest = json.loads((run_dir / "manifest.json").read_text())
    prompt = (run_dir / "prompt.md").read_text()
    assert manifest["prompt_sha"] == harness.prompt_sha(harness.prompt_text())
    assert manifest["prompt_version"] == harness.prompts.PROMPT_VERSION
    assert harness.prompts.SYSTEM_PROMPT.strip() in prompt
    assert "submit_diagnosis" in prompt


def test_a_run_saves_its_inputs_and_their_hashes(
    monkeypatch: Any, tmp_path: Path
) -> None:
    import triage.harness as harness

    runbooks = tmp_path / "runbooks"
    runbooks.mkdir()
    (runbooks / "registry.md").write_text("# Registry\nUse secret a.\n")
    (runbooks / ".DS_Store").write_text("junk")
    monkeypatch.setattr(harness, "RUNBOOK_DIR", runbooks)
    _FakeCluster(monkeypatch, tmp_path / "runs")
    monkeypatch.setattr(harness, "run_one", _fake_run_one({}))
    run_dir = harness.run(
        [Path("scenarios/healthy/steady")], [1], 1, _config(), arms=ONE_ARM
    )
    manifest = json.loads((run_dir / "manifest.json").read_text())
    copied = run_dir / "inputs" / "runbooks"
    assert (copied / "registry.md").read_text() == "# Registry\nUse secret a.\n"
    assert not (copied / ".DS_Store").exists()
    assert (run_dir / "inputs/scenarios/healthy/steady/scenario.yaml").exists()
    assert manifest["runbooks_sha"] == harness.tree_sha(copied)
    assert manifest["scenarios_sha"] == harness.tree_sha(run_dir / "inputs/scenarios")


def test_the_input_hash_changes_with_a_file_and_its_name(tmp_path: Path) -> None:
    from triage.harness import tree_sha

    (tmp_path / "a.md").write_text("x")
    before = tree_sha(tmp_path)
    (tmp_path / "a.md").write_text("y")
    changed = tree_sha(tmp_path)
    (tmp_path / "a.md").rename(tmp_path / "b.md")
    assert len({before, changed, tree_sha(tmp_path)}) == 3


def test_a_broken_run_is_recorded_as_invalid_and_the_rest_go_on(
    monkeypatch: Any, tmp_path: Path
) -> None:
    import triage.harness as harness
    from triage.result import read_results

    _FakeCluster(monkeypatch, tmp_path)
    monkeypatch.setattr(harness, "run_one", _fake_run_one({2: RuntimeError("boom")}))
    run_dir = harness.run(
        [Path("scenarios/healthy/steady")], [1, 2, 3], 1, _config(), arms=ONE_ARM
    )
    results = read_results(run_dir / "results.jsonl")
    assert [(r.seed, r.valid) for r in results] == [(1, True), (2, False), (3, True)]
    assert results[1].invalid_reason == "harness error: RuntimeError: boom"


def test_an_unreachable_model_stops_the_run_and_keeps_earlier_results(
    monkeypatch: Any, tmp_path: Path
) -> None:
    import pytest

    import triage.harness as harness
    from triage.agent import ModelUnavailableError
    from triage.result import read_results

    _FakeCluster(monkeypatch, tmp_path)
    down = ModelUnavailableError("provider down")
    monkeypatch.setattr(harness, "run_one", _fake_run_one({2: down}))
    with pytest.raises(ModelUnavailableError):
        harness.run(
            [Path("scenarios/healthy/steady")], [1, 2, 3], 1, _config(), arms=ONE_ARM
        )
    (run_dir,) = tmp_path.iterdir()
    # Serial order: seed 1 ran, seed 2 stopped the evaluation, seed 3 never started.
    assert [r.seed for r in read_results(run_dir / "results.jsonl")] == [1]
    assert "provider down" in (run_dir / "ABORTED").read_text()
    assert (run_dir / "summary.md").exists()


RED_HERRING = load_scenario(Path("scenarios/hard/red-herring"), 1)


def _reports(*objects: Any) -> dict[str, Any]:
    return {"status": "fault_found", "other_findings": list(objects)}


def _finding(target: str) -> dict[str, str]:
    return {"object": target, "summary": "broken"}


def test_noticing_the_unrelated_fault_counts_as_found() -> None:
    result = score_other_findings(
        _reports(_finding("deployment/report-exporter")), RED_HERRING
    )
    assert result == OtherFindings(expected=1, reported=1, found=1, unmatched=0)


def test_a_report_of_something_else_is_unmatched() -> None:
    result = score_other_findings(_reports(_finding("pod/nothing")), RED_HERRING)
    assert result == OtherFindings(expected=1, reported=1, found=0, unmatched=1)


def test_reporting_the_incident_object_is_not_unmatched() -> None:
    root = RED_HERRING.expected.objects[0]
    result = score_other_findings(_reports(_finding(root)), RED_HERRING)
    assert result.unmatched == 0
    assert result.found == 0


def test_a_plural_kind_matches_the_unrelated_fault() -> None:
    result = score_other_findings(
        _reports(_finding("Deployments/report-exporter")), RED_HERRING
    )
    assert result.found == 1


def test_the_same_object_reported_twice_counts_once() -> None:
    result = score_other_findings(
        _reports(
            _finding("deployment/report-exporter"),
            _finding("deploy/report-exporter"),
            _finding("pod/x"),
            _finding("pod/x"),
        ),
        RED_HERRING,
    )
    assert result == OtherFindings(expected=1, reported=2, found=1, unmatched=1)


def test_malformed_findings_are_ignored() -> None:
    result = score_other_findings(
        _reports("deployment/report-exporter", {"summary": "x"}, {"object": 3}, None),
        RED_HERRING,
    )
    assert result == OtherFindings(expected=1, reported=0, found=0, unmatched=0)
    for diagnosis in (None, {}, {"other_findings": "oops"}):
        assert score_other_findings(diagnosis, RED_HERRING).reported == 0


def test_any_report_on_a_healthy_control_is_unmatched() -> None:
    result = score_other_findings(_reports(_finding("pod/x")), CONTROL)
    assert result == OtherFindings(expected=0, reported=1, found=0, unmatched=1)


def test_summary_reports_unrelated_faults_only_when_measured() -> None:
    assert "Unrelated faults" not in summarize([_result("plain", True, "fault_found")])
    measured = _result("hard", True, "fault_found")
    measured["other_findings"] = {
        "expected": 1,
        "reported": 2,
        "found": 1,
        "unmatched": 1,
    }
    assert "- Unrelated faults found: 1 of 1, 1 unmatched reports" in summarize(
        [measured]
    )
