from __future__ import annotations

import json
import socket
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import patch

import pytest

from dev_tools import aws_followup, aws_pilot
from llm_triage_eval.config.runtime import RuntimeConfig


def _write_jsonl(path: Path, rows: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        "".join(json.dumps(row, separators=(",", ":")) + "\n" for row in rows),
        encoding="utf-8",
    )


def _bundle(
    root: Path, *, tokenizer: str = "alphanumeric_stopwords", marker: str = "Marker"
) -> Path:
    pilot = root / "pilot"
    pages = [
        {
            "page_id": f"aws-p{index}",
            "sample_page_number": index,
            "original_page_number": index,
            "source_sha256": "a" * 64,
            "text": text,
        }
        for index, text in enumerate(
            (
                "Amazon S3 provides several storage classes",
                "amazon s3 provides storage class options.",
                "S3 storage is provided by amazon.",
                "DynamoDB global tables support multi-region access.",
            ),
            start=1,
        )
    ]
    questions = [
        {
            "example_id": f"q{index}",
            "question_text": f"{marker} Q{index}?",
            "choices": [
                {"id": "A", "text": "First"},
                {"id": "B", "text": "Second"},
            ],
        }
        for index in range(1, 5)
    ]
    questions_path = pilot / "questions.jsonl"
    _write_jsonl(pilot / "corpus/pages.jsonl", pages)
    _write_jsonl(questions_path, questions)
    _write_jsonl(
        pilot / "support-inputs.jsonl",
        [
            {"example_id": f"q{index}", "support_page_ids": ["aws-p3"]}
            for index in range(1, 5)
        ],
    )
    (pilot / "experiment.json").write_text(
        json.dumps(
            {
                "kind": "three_text",
                "split": "test",
                "tokenizer": tokenizer,
                "questions_sha256": aws_pilot.file_sha256(questions_path),
            }
        )
        + "\n",
        encoding="utf-8",
    )
    return pilot


def _answer_key(path: Path, choice: str = "B") -> Path:
    _write_jsonl(
        path,
        [
            {
                "example_id": f"q{index}",
                "course_key_choice_ids": [choice],
                "support_original_pages": [3],
                "support_subset_page_numbers": [3],
            }
            for index in range(1, 5)
        ],
    )
    return path


def _config(path: Path, model: str | None = "fake/candidate", **runtime: Any) -> Path:
    lines = ["[runtime]", 'chat_provider_type = "openrouter"']
    if model is not None:
        lines.append(f'chat_model = "{model}"')
    for key, value in {
        "llm_timeout_seconds": 60.0,
        "llm_max_retries": 1,
        "llm_retry_base_delay_seconds": 0.0,
        "llm_retry_max_delay_seconds": 0.0,
        **runtime,
    }.items():
        lines.append(f"{key} = {json.dumps(value)}")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def _runtime(chat_model: str) -> RuntimeConfig:
    return RuntimeConfig(
        chat_model=chat_model,
        llm_timeout_seconds=60.0,
        llm_max_retries=1,
        llm_retry_base_delay_seconds=0,
        llm_retry_max_delay_seconds=0,
    )


def _scripted(selected_by_cell: dict[tuple[str, str], Any]) -> Any:
    def arm_of(human: str) -> str:
        if "Allowed citation page IDs: []" in human:
            return "no_retrieval"
        if 'Allowed citation page IDs: ["aws-p3"]' in human:
            return "manual_text"
        return "keyword_text"

    class ScriptedModel:
        async def ainvoke(self, messages: list[Any], **kwargs: Any) -> Any:
            human = str(messages[1].content)
            question = next(
                qid for qid in ("q1", "q2", "q3", "q4") if qid.upper() in human
            )
            outcome = selected_by_cell[question, arm_of(human)]
            if outcome == "fail":
                raise TimeoutError("scripted transport failure")
            return SimpleNamespace(
                content=outcome,
                usage_metadata={"input_tokens": 5, "output_tokens": 5},
                response_metadata={
                    "model_name": "fake/model",
                    **(
                        {}
                        if '["aws-p3"]' in human
                        else {"token_usage": {"cost": 0.0002}}
                    ),
                },
            )

    return ScriptedModel()


def _answer(choice: str) -> str:
    return json.dumps(
        {
            "selected_choice_ids": [choice],
            "rationale": "fixture",
            "citations": [],
        }
    )


_SCRIPT = {
    ("q1", "no_retrieval"): _answer("A"),
    ("q1", "keyword_text"): _answer("B"),
    ("q1", "manual_text"): _answer("B"),
    ("q2", "no_retrieval"): _answer("B"),
    ("q2", "keyword_text"): "not a JSON answer",
    ("q2", "manual_text"): _answer("B"),
    ("q3", "no_retrieval"): _answer("B"),
    ("q3", "keyword_text"): _answer("B"),
    ("q3", "manual_text"): _answer("A"),
    ("q4", "no_retrieval"): "fail",
    ("q4", "keyword_text"): _answer("B"),
    ("q4", "manual_text"): _answer("B"),
}


def _new_run(
    root: Path, pilot: Path, name: str = "run", chat_model: str = "fake/candidate"
) -> Path:
    run_dir = root / name
    aws_pilot.run_pilot(
        pilot_dir=pilot,
        output_dir=run_dir,
        config=_runtime(chat_model),
        chat_model=_scripted(_SCRIPT),
    )
    return run_dir


def _protocol(
    root: Path, pilot: Path, history: Path, key: Path, name: str = "proto"
) -> Path:
    aws_followup.preflight(
        config_file=_config(root / f"{name}.toml"),
        pilot_dir=pilot,
        historical_run=history,
        answer_key=key,
        output_dir=root / name,
    )
    return root / name / "protocol.json"


def test_preflight_freezes_protocol_without_credentials_or_network(
    tmp_path: Path,
) -> None:
    pilot = _bundle(tmp_path)
    history = _new_run(tmp_path, pilot, "history", chat_model="fake/historical")
    key = _answer_key(tmp_path / "answer-key.jsonl")
    config_file = _config(tmp_path / "smaller.toml")
    output_dir = tmp_path / "protocol"

    def no_network(*args: Any, **kwargs: Any) -> Any:
        raise AssertionError("network access is forbidden in preflight")

    def no_client(*args: Any, **kwargs: Any) -> Any:
        raise AssertionError("preflight must not build a provider client")

    with (
        patch.object(socket, "create_connection", side_effect=no_network),
        patch.object(socket.socket, "connect", side_effect=no_network),
        patch.object(aws_pilot, "build_chat_model", side_effect=no_client),
    ):
        protocol = aws_followup.preflight(
            config_file=config_file,
            pilot_dir=pilot,
            historical_run=history,
            answer_key=key,
            output_dir=output_dir,
        )

    history_manifest = json.loads((history / "manifest.json").read_text())
    assert protocol["requests_sha256"] == history_manifest["requests_sha256"]
    assert protocol["run_config"]["model"] == "fake/candidate"
    assert protocol["run_config"]["retry"]["outer_max_attempts"] == 1
    assert protocol["counts"] == {"pages": 4, "questions": 4, "requests": 12}
    assert protocol["historical_run"]["model"] == "fake/historical"
    assert protocol["scoring_key"]["sha256"] == aws_pilot.file_sha256(key)
    assert protocol["runner_sha256"] == aws_pilot.file_sha256(
        Path(aws_pilot.__file__).resolve()
    )
    assert (output_dir / "protocol.json").is_file()
    with pytest.raises(ValueError, match="already exists"):
        aws_followup.preflight(
            config_file=config_file,
            pilot_dir=pilot,
            historical_run=history,
            answer_key=key,
            output_dir=output_dir,
        )


@pytest.mark.parametrize("model", [None, "", "UNRESOLVED", "tbd"])
def test_preflight_rejects_unresolved_models_after_verifying_requests(
    tmp_path: Path, model: str | None
) -> None:
    pilot = _bundle(tmp_path)
    history = _new_run(tmp_path, pilot, "history", chat_model="fake/historical")
    key = _answer_key(tmp_path / "answer-key.jsonl")
    config_file = _config(tmp_path / "smaller.toml", model=model)

    with pytest.raises(ValueError, match="chat_model is unresolved"):
        aws_followup.preflight(
            config_file=config_file,
            pilot_dir=pilot,
            historical_run=history,
            answer_key=key,
            output_dir=tmp_path / "protocol",
        )
    assert not (tmp_path / "protocol").exists()


def test_preflight_missing_private_artifacts_are_actionable(
    tmp_path: Path,
) -> None:
    pilot = _bundle(tmp_path)
    history = _new_run(tmp_path, pilot, "history", chat_model="fake/historical")
    key = _answer_key(tmp_path / "answer-key.jsonl")
    config_file = _config(tmp_path / "smaller.toml")

    with pytest.raises(ValueError, match="aws_prepare"):
        aws_followup.preflight(
            config_file=config_file,
            pilot_dir=tmp_path / "absent",
            historical_run=history,
            answer_key=key,
            output_dir=tmp_path / "protocol",
        )
    (pilot / "scoring").mkdir()
    (pilot / "scoring/answer-key.jsonl").write_text("{}\n")
    with pytest.raises(ValueError, match="outside the inference contract"):
        aws_followup.preflight(
            config_file=config_file,
            pilot_dir=pilot,
            historical_run=history,
            answer_key=key,
            output_dir=tmp_path / "protocol",
        )
    (pilot / "scoring/answer-key.jsonl").unlink()
    (pilot / "scoring").rmdir()
    with pytest.raises(ValueError, match="historical normalized run is missing"):
        aws_followup.preflight(
            config_file=config_file,
            pilot_dir=pilot,
            historical_run=tmp_path / "absent-run",
            answer_key=key,
            output_dir=tmp_path / "protocol",
        )
    with pytest.raises(ValueError, match="scoring key is missing"):
        aws_followup.preflight(
            config_file=config_file,
            pilot_dir=pilot,
            historical_run=history,
            answer_key=tmp_path / "absent-key.jsonl",
            output_dir=tmp_path / "protocol",
        )
    wrong = tmp_path / "wrong-key.jsonl"
    _write_jsonl(
        wrong,
        [
            {
                "example_id": "q5",
                "course_key_choice_ids": ["B"],
                "support_original_pages": [3],
                "support_subset_page_numbers": [3],
            }
        ],
    )
    with pytest.raises(ValueError, match="differ from the experiment questions"):
        aws_followup.preflight(
            config_file=config_file,
            pilot_dir=pilot,
            historical_run=history,
            answer_key=wrong,
            output_dir=tmp_path / "protocol",
        )


def test_preflight_rejects_contract_and_setting_drift(tmp_path: Path) -> None:
    pilot = _bundle(tmp_path)
    history = _new_run(tmp_path, pilot, "history", chat_model="fake/historical")
    key = _answer_key(tmp_path / "answer-key.jsonl")
    config_file = _config(tmp_path / "smaller.toml")

    changed = _config(tmp_path / "changed.toml", llm_timeout_seconds=30.0)
    with pytest.raises(ValueError, match=r"run settings differ.*retry"):
        aws_followup.preflight(
            config_file=changed,
            pilot_dir=pilot,
            historical_run=history,
            answer_key=key,
            output_dir=tmp_path / "protocol",
        )

    with (history / "requests.jsonl").open("a", encoding="utf-8") as handle:
        handle.write("\n")
    with pytest.raises(ValueError, match="differs from its manifest"):
        aws_followup.preflight(
            config_file=config_file,
            pilot_dir=pilot,
            historical_run=history,
            answer_key=key,
            output_dir=tmp_path / "protocol",
        )

    baseline_pilot = _bundle(tmp_path / "other", tokenizer="whitespace")
    baseline = tmp_path / "other-history"
    aws_pilot.run_pilot(
        pilot_dir=baseline_pilot,
        output_dir=baseline,
        config=_runtime("fake/historical"),
        chat_model=_scripted(_SCRIPT),
    )
    with pytest.raises(ValueError, match="normalized test run"):
        aws_followup.preflight(
            config_file=config_file,
            pilot_dir=pilot,
            historical_run=baseline,
            answer_key=key,
            output_dir=tmp_path / "protocol",
        )


def test_report_pairs_conditions_and_separates_invalid_changes(
    tmp_path: Path,
) -> None:
    pilot = _bundle(tmp_path)
    history = _new_run(tmp_path, pilot, "history", chat_model="fake/historical")
    run_dir = _new_run(tmp_path, pilot)
    key = _answer_key(tmp_path / "answer-key.jsonl")
    protocol = _protocol(tmp_path, pilot, history, key)
    output_dir = tmp_path / "report"

    summary = aws_followup.report(
        run_dir=run_dir,
        answer_key=key,
        protocol_file=protocol,
        output_dir=output_dir,
    )

    keyword_pair = summary["paired_exact_match"]["keyword_text_vs_no_retrieval"]
    assert keyword_pair == {
        "denominator": 4,
        "keyword_text_wins": ["q1", "q4"],
        "no_retrieval_wins": ["q2"],
        "ties": ["q3"],
        "valid_answer_disagreements": ["q1"],
        "changes_involving_invalid_output": ["q2", "q4"],
    }
    manual_pair = summary["paired_exact_match"]["manual_text_vs_no_retrieval"]
    assert manual_pair["manual_text_wins"] == ["q1", "q4"]
    assert manual_pair["no_retrieval_wins"] == ["q3"]
    assert manual_pair["valid_answer_disagreements"] == ["q1", "q3"]
    assert manual_pair["changes_involving_invalid_output"] == ["q4"]
    assert summary["arms"]["keyword_text"]["exact_set_match"] == "3/4"
    assert summary["arms"]["keyword_text"]["valid_outputs"] == "3/4"
    assert summary["arms"]["no_retrieval"]["transport_failures"] == 1
    assert summary["arms"]["keyword_text"]["parse_failures"] == 1
    costs = summary["provider_cost_and_latency"]
    assert costs["manual_text"]["unknown_cost_calls"] == 4
    assert costs["keyword_text"]["known_provider_cost_sum"] == "0.0008"
    assert costs["keyword_text"]["latency_observations"] == 4
    assert summary["run_metadata"]["provider_models_observed"] == ["fake/model"]
    assert (run_dir / "scores.jsonl").is_file()
    markdown = (output_dir / "report.md").read_text()
    assert "not independent observations" in markdown
    assert "diagnostic" in markdown
    with pytest.raises(ValueError, match="already exists"):
        aws_followup.report(
            run_dir=run_dir,
            answer_key=key,
            protocol_file=protocol,
            output_dir=output_dir,
        )


def test_report_historical_context_is_labelled_and_verified(
    tmp_path: Path,
) -> None:
    pilot = _bundle(tmp_path)
    history = _new_run(tmp_path, pilot, "history", chat_model="fake/historical")
    run_dir = _new_run(tmp_path, pilot)
    key = _answer_key(tmp_path / "answer-key.jsonl")
    protocol = _protocol(tmp_path, pilot, history, key)
    aws_pilot.score_run(history, key)

    summary = aws_followup.report(
        run_dir=run_dir,
        answer_key=key,
        protocol_file=protocol,
        output_dir=tmp_path / "report",
        context_run=history,
    )

    context = summary["historical_context"]
    assert context["model"] == "fake/historical"
    assert context["arms"]["keyword_text"]["exact_set_match"] == "3/4"
    assert "never pooled" in context["note"]
    markdown = (tmp_path / "report" / "report.md").read_text()
    assert "Historical context — fake/historical" in markdown

    with pytest.raises(ValueError, match="context run must differ"):
        aws_followup.report(
            run_dir=run_dir,
            answer_key=key,
            protocol_file=protocol,
            output_dir=tmp_path / "report-same",
            context_run=run_dir,
        )

    unscored = _new_run(tmp_path / "unscored", pilot)
    with pytest.raises(ValueError, match=r"lacks metrics\.json"):
        aws_followup.report(
            run_dir=run_dir,
            answer_key=key,
            protocol_file=protocol,
            output_dir=tmp_path / "report-unscored",
            context_run=unscored,
        )

    other_pilot = _bundle(tmp_path / "other", marker="Other")
    other_run = tmp_path / "other-run"
    aws_pilot.run_pilot(
        pilot_dir=other_pilot,
        output_dir=other_run,
        config=_runtime("fake/historical"),
        chat_model=_scripted(_SCRIPT),
    )
    aws_pilot.score_run(other_run, key)
    with pytest.raises(ValueError, match="not compatible"):
        aws_followup.report(
            run_dir=run_dir,
            answer_key=key,
            protocol_file=protocol,
            output_dir=tmp_path / "report-incompatible",
            context_run=other_run,
        )


def test_report_rejects_incomplete_result_matrix(tmp_path: Path) -> None:
    pilot = _bundle(tmp_path)
    history = _new_run(tmp_path, pilot, "history", chat_model="fake/historical")
    run_dir = _new_run(tmp_path, pilot)
    key = _answer_key(tmp_path / "answer-key.jsonl")
    protocol = _protocol(tmp_path, pilot, history, key)
    results_path = run_dir / "results.jsonl"
    rows = results_path.read_text().splitlines()
    results_path.write_text("\n".join(rows[:-1]) + "\n")

    with pytest.raises(ValueError, match="incomplete result matrix"):
        aws_followup.report(
            run_dir=run_dir,
            answer_key=key,
            protocol_file=protocol,
            output_dir=tmp_path / "report",
        )

    results_path.write_text("\n".join([*rows, rows[0]]) + "\n")
    with pytest.raises(ValueError, match="duplicate result row"):
        aws_followup.report(
            run_dir=run_dir,
            answer_key=key,
            protocol_file=protocol,
            output_dir=tmp_path / "report",
        )


def test_run_gate_rejects_drifted_config_before_provider_call(
    tmp_path: Path,
) -> None:
    pilot = _bundle(tmp_path)
    history = _new_run(tmp_path, pilot, "history", chat_model="fake/historical")
    key = _answer_key(tmp_path / "answer-key.jsonl")
    protocol = _protocol(tmp_path, pilot, history, key)
    secrets = tmp_path / ".env"
    secrets.write_text('LLM_TRIAGE_EVAL_OPENROUTER_API_KEY="fake-key"\n')
    output_dir = tmp_path / "bound-run"

    called: list[str] = []

    class SentinelModel:
        async def ainvoke(self, messages: list[Any], **kwargs: Any) -> Any:
            called.append("called")
            raise AssertionError("provider call should never happen")

    drifted = _config(tmp_path / "drifted.toml", model="fake/other-model")
    with pytest.raises(ValueError, match=r"differ from frozen protocol.*model"):
        aws_followup.run(
            protocol_file=protocol,
            config_file=drifted,
            pilot_dir=pilot,
            output_dir=output_dir,
            secrets_file=secrets,
            chat_model=SentinelModel(),
        )
    assert called == []
    assert not output_dir.exists()

    drifted_settings = _config(tmp_path / "drifted2.toml", llm_max_retries=3)
    with pytest.raises(ValueError, match=r"differ from frozen protocol.*retry"):
        aws_followup.run(
            protocol_file=protocol,
            config_file=drifted_settings,
            pilot_dir=pilot,
            output_dir=output_dir,
            secrets_file=secrets,
            chat_model=SentinelModel(),
        )
    assert called == []
    assert not output_dir.exists()

    key.write_text(key.read_text(encoding="utf-8") + "\n", encoding="utf-8")
    with pytest.raises(ValueError, match="scoring key differs from frozen"):
        aws_followup.run(
            protocol_file=protocol,
            config_file=_config(tmp_path / "smaller.toml"),
            pilot_dir=pilot,
            output_dir=output_dir,
            secrets_file=secrets,
            chat_model=SentinelModel(),
        )
    assert called == []
    assert not output_dir.exists()

    _answer_key(key)
    failed = aws_followup.run(
        protocol_file=protocol,
        config_file=_config(tmp_path / "smaller.toml"),
        pilot_dir=pilot,
        output_dir=output_dir,
        secrets_file=secrets,
        chat_model=_scripted(_SCRIPT),
    )
    assert failed == 1
    assert len((output_dir / "results.jsonl").read_text().splitlines()) == 12


def test_report_rejects_run_drifting_from_protocol(tmp_path: Path) -> None:
    pilot = _bundle(tmp_path)
    history = _new_run(tmp_path, pilot, "history", chat_model="fake/historical")
    key = _answer_key(tmp_path / "answer-key.jsonl")
    protocol = _protocol(tmp_path, pilot, history, key)
    run_dir = _new_run(tmp_path, pilot, chat_model="fake/other-model")

    with pytest.raises(ValueError, match=r"differ from frozen protocol.*model"):
        aws_followup.report(
            run_dir=run_dir,
            answer_key=key,
            protocol_file=protocol,
            output_dir=tmp_path / "report",
        )
    assert not (run_dir / "scores.jsonl").exists()

    runner_run = _new_run(tmp_path, pilot, "runner-run")
    manifest_path = runner_run / "manifest.json"
    manifest = json.loads(manifest_path.read_text())
    manifest["runner_sha256"] = "0" * 64
    manifest_path.write_text(json.dumps(manifest))
    with pytest.raises(ValueError, match="runner revision differs"):
        aws_followup.report(
            run_dir=runner_run,
            answer_key=key,
            protocol_file=protocol,
            output_dir=tmp_path / "report",
        )
    assert not (runner_run / "scores.jsonl").exists()

    other_key = _answer_key(tmp_path / "other-key.jsonl", choice="A")
    with pytest.raises(ValueError, match="answer key differs from frozen"):
        aws_followup.report(
            run_dir=_new_run(tmp_path, pilot, "run2"),
            answer_key=other_key,
            protocol_file=protocol,
            output_dir=tmp_path / "report2",
        )


def test_report_rejects_changed_current_runner(tmp_path: Path) -> None:
    pilot = _bundle(tmp_path)
    history = _new_run(tmp_path, pilot, "history", chat_model="fake/historical")
    run_dir = _new_run(tmp_path, pilot)
    key = _answer_key(tmp_path / "answer-key.jsonl")
    protocol = _protocol(tmp_path, pilot, history, key)
    output_dir = tmp_path / "report"

    runner_path = Path(aws_pilot.__file__).resolve()
    real_sha256 = aws_followup.file_sha256

    def changed_runner(path: Path) -> str:
        if Path(path) == runner_path:
            return "0" * 64
        return real_sha256(path)

    with patch.object(aws_followup, "file_sha256", side_effect=changed_runner):
        with pytest.raises(
            ValueError, match="current aws_pilot runner differs from frozen"
        ):
            aws_followup.report(
                run_dir=run_dir,
                answer_key=key,
                protocol_file=protocol,
                output_dir=output_dir,
            )
        with pytest.raises(
            ValueError, match="current aws_pilot runner differs from frozen"
        ):
            aws_followup.report(
                run_dir=run_dir,
                answer_key=key,
                protocol_file=protocol,
                output_dir=output_dir,
                context_run=history,
            )
    assert not (run_dir / "scores.jsonl").exists()
    assert not (run_dir / "metrics.json").exists()
    assert not output_dir.exists()


def test_report_rejects_tampered_historical_scores(tmp_path: Path) -> None:
    pilot = _bundle(tmp_path)
    history = _new_run(tmp_path, pilot, "history", chat_model="fake/historical")
    run_dir = _new_run(tmp_path, pilot)
    key = _answer_key(tmp_path / "answer-key.jsonl")
    protocol = _protocol(tmp_path, pilot, history, key)
    aws_pilot.score_run(history, key)

    metrics_path = history / "metrics.json"
    metrics = json.loads(metrics_path.read_text())
    metrics["arms"]["keyword_text"]["accuracy_numerator"] = 999
    metrics_path.write_text(json.dumps(metrics))
    with pytest.raises(ValueError, match="does not match revalidated scoring"):
        aws_followup.report(
            run_dir=run_dir,
            answer_key=key,
            protocol_file=protocol,
            output_dir=tmp_path / "report",
            context_run=history,
        )
    assert (
        json.loads(metrics_path.read_text())["arms"]["keyword_text"][
            "accuracy_numerator"
        ]
        == 999
    )

    aws_pilot.score_run(history, key)
    scores_path = history / "scores.jsonl"
    rows = [json.loads(line) for line in scores_path.read_text().splitlines()]
    rows[0]["exact_set_match"] = not rows[0]["exact_set_match"]
    scores_path.write_text("".join(json.dumps(row) + "\n" for row in rows))
    with pytest.raises(ValueError, match="does not match revalidated scoring"):
        aws_followup.report(
            run_dir=run_dir,
            answer_key=key,
            protocol_file=protocol,
            output_dir=tmp_path / "report2",
            context_run=history,
        )


def test_report_rejects_context_scored_with_different_key(tmp_path: Path) -> None:
    pilot = _bundle(tmp_path)
    history = _new_run(tmp_path, pilot, "history", chat_model="fake/historical")
    run_dir = _new_run(tmp_path, pilot)
    key = _answer_key(tmp_path / "answer-key.jsonl")
    protocol = _protocol(tmp_path, pilot, history, key)
    other_key = _answer_key(tmp_path / "other-key.jsonl", choice="A")
    aws_pilot.score_run(history, other_key)

    with pytest.raises(ValueError, match="different answer key"):
        aws_followup.report(
            run_dir=run_dir,
            answer_key=key,
            protocol_file=protocol,
            output_dir=tmp_path / "report",
            context_run=history,
        )
