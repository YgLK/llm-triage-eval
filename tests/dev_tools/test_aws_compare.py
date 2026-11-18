from __future__ import annotations

import json
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any

import pytest

from dev_tools import aws_compare, aws_pilot
from llm_triage_eval.config.runtime import RuntimeConfig

if TYPE_CHECKING:
    from pathlib import Path


def _write_jsonl(path: Path, rows: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        "".join(json.dumps(row, separators=(",", ":")) + "\n" for row in rows),
        encoding="utf-8",
    )


class ResultModel:
    async def ainvoke(self, messages: list[Any], **kwargs: Any) -> SimpleNamespace:
        human = str(messages[1].content)
        selected = "A" if 'Allowed citation page IDs: ["aws-p1"' in human else "B"
        return SimpleNamespace(
            content=json.dumps(
                {
                    "selected_choice_ids": [selected],
                    "rationale": "fixture",
                    "citations": [],
                }
            ),
            usage_metadata={"input_tokens": 2, "output_tokens": 2},
            response_metadata={
                "token_usage": {
                    "cost": "unknown"
                    if 'Allowed citation page IDs: ["aws-p3"' in human
                    else 0.0001
                }
            },
        )


def _run(tmp_path: Path, tokenizer: str, label: str | None = None) -> Path:
    suffix = f"-{label}" if label else ""
    pilot_dir = tmp_path / f"pilot-{tokenizer}{suffix}"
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
            ),
            start=1,
        )
    ]
    questions = [
        {
            "example_id": "q1",
            "question_text": "What does Amazon S3 storage do?",
            "choices": [{"id": "A", "text": "Yes"}, {"id": "B", "text": "No"}],
        }
    ]
    questions_path = pilot_dir / "questions.jsonl"
    _write_jsonl(questions_path, questions)
    _write_jsonl(pilot_dir / "corpus/pages.jsonl", pages)
    _write_jsonl(
        pilot_dir / "support-inputs.jsonl",
        [{"example_id": "q1", "support_page_ids": ["aws-p3"]}],
    )
    (pilot_dir / "experiment.json").write_text(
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
    run_dir = tmp_path / f"run-{tokenizer}{suffix}"
    aws_pilot.run_pilot(
        pilot_dir=pilot_dir,
        output_dir=run_dir,
        config=RuntimeConfig(chat_model="fake", llm_max_retries=1),
        chat_model=ResultModel(),
    )
    return run_dir


def _answer_key(path: Path) -> None:
    _write_jsonl(
        path,
        [
            {
                "example_id": "q1",
                "course_key_choice_ids": ["B"],
                "support_original_pages": [3],
                "support_subset_page_numbers": [3],
            }
        ],
    )


def test_compare_reports_paired_keyword_counts_controls_cost_and_latency(
    tmp_path: Path,
) -> None:
    baseline = _run(tmp_path, "whitespace")
    candidate = _run(tmp_path, "alphanumeric_stopwords")
    answer_key = tmp_path / "answer-key.jsonl"
    _answer_key(answer_key)
    output_dir = tmp_path / "comparison"

    summary = aws_compare.compare_runs(
        baseline_run=baseline,
        candidate_run=candidate,
        answer_key=answer_key,
        output_dir=output_dir,
    )

    assert summary["paired_keyword_exact_match"] == {
        "denominator": 1,
        "candidate_wins": ["q1"],
        "baseline_wins": [],
        "ties": [],
    }
    assert summary["arms"]["baseline"]["no_retrieval"]["exact_set_match"] == "1/1"
    assert summary["arms"]["candidate"]["manual_text"]["exact_set_match"] == "1/1"
    assert summary["paired_keyword_reference_coverage"] == {
        "denominator": 1,
        "candidate_improved": [],
        "baseline_improved": [],
        "unchanged": ["q1"],
    }
    assert (
        summary["arms"]["baseline"]["no_retrieval"]["questions_with_any_reference"] == 0
    )
    assert (
        summary["arms"]["candidate"]["keyword_text"]["questions_with_all_references"]
        == 1
    )
    baseline_cost = summary["provider_cost_and_latency"]["baseline"]
    assert baseline_cost["manual_text"]["unknown_cost_calls"] == 1
    assert baseline_cost["keyword_text"]["known_provider_cost_sum"] == "0.0001"
    assert baseline_cost["keyword_text"]["latency_observations"] == 1
    markdown = (output_dir / "summary.md").read_text()
    assert "What does Amazon S3 storage do?" not in markdown
    assert "no significance or speedup claim" in markdown
    assert (baseline / "metrics.json").is_file()
    assert (candidate / "scores.jsonl").is_file()


def test_compare_rejects_tokenizer_mismatch_before_scoring(tmp_path: Path) -> None:
    baseline = _run(tmp_path, "whitespace", "baseline")
    candidate = _run(tmp_path, "whitespace", "candidate")
    answer_key = tmp_path / "answer-key.jsonl"
    _answer_key(answer_key)

    with pytest.raises(ValueError, match="tokenizer pair"):
        aws_compare.compare_runs(
            baseline_run=baseline,
            candidate_run=candidate,
            answer_key=answer_key,
            output_dir=tmp_path / "comparison",
        )

    assert not (baseline / "scores.jsonl").exists()
    assert not (candidate / "scores.jsonl").exists()


def test_compare_rejects_different_runner_before_scoring(tmp_path: Path) -> None:
    baseline = _run(tmp_path, "whitespace")
    candidate = _run(tmp_path, "alphanumeric_stopwords")
    manifest_path = candidate / "manifest.json"
    manifest = json.loads(manifest_path.read_text())
    manifest["runner_sha256"] = "a" * 64
    manifest_path.write_text(json.dumps(manifest))

    with pytest.raises(ValueError, match="runner_sha256"):
        aws_compare.compare_runs(
            baseline_run=baseline,
            candidate_run=candidate,
            answer_key=tmp_path / "unused-key.jsonl",
            output_dir=tmp_path / "comparison",
        )

    assert not (baseline / "scores.jsonl").exists()
    assert not (candidate / "scores.jsonl").exists()
