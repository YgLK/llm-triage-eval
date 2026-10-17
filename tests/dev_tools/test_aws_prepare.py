from __future__ import annotations

import hashlib
import json
from typing import TYPE_CHECKING, Any

import pytest

from dev_tools import aws_prepare

if TYPE_CHECKING:
    from pathlib import Path


def _digest(content: bytes) -> str:
    return hashlib.sha256(content).hexdigest()


def _json_bytes(value: Any) -> bytes:
    return (
        json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    ).encode()


def _jsonl(rows: list[dict[str, Any]]) -> bytes:
    return b"".join(
        json.dumps(row, ensure_ascii=False, separators=(",", ":")).encode() + b"\n"
        for row in rows
    )


def _write_bundle(root: Path) -> dict[str, bytes]:
    corpus_rows = [
        {
            "page_id": f"aws-v49-original-{number:04d}",
            "sample_page_number": number,
            "original_page_number": number,
            "source_sha256": "a" * 64,
            "text": f"Slide text {number}.",
        }
        for number in range(1, 5)
    ]
    question_rows = [
        {
            "example_id": f"q{number}",
            "question_text": f"Question {number}?",
            "choices": [{"id": "A", "text": "First"}, {"id": "B", "text": "Second"}],
        }
        for number in range(1, 4)
    ]
    question_lines = [
        b'{"example_id": "q1", "question_text": "Question 1?", "choices": [{"id": "A", "text": "First"}, {"id": "B", "text": "Second"}]}\n',
        _jsonl([question_rows[1]]),
        _jsonl([question_rows[2]]),
    ]
    key_rows = [
        {
            "example_id": f"q{number}",
            "course_key_choice_ids": ["A"],
            "course_key_explanation_text": "private explanation",
        }
        for number in range(1, 4)
    ]
    review_rows = [
        {
            "example_id": "q1",
            "coverage": "supported",
            "course_key_review": "consistent_with_slides",
            "text_evidence_sufficient": True,
            "support_original_pages": [1, 2],
            "review_status": "llm_assisted_pending_human_review",
            "evidence": [{"quote": "private review text"}],
        },
        {
            "example_id": "q2",
            "coverage": "partial",
            "course_key_review": "consistent_with_slides",
            "text_evidence_sufficient": False,
            "support_original_pages": [3],
            "review_status": "llm_assisted_pending_human_review",
            "evidence": [],
        },
        {
            "example_id": "q3",
            "coverage": "supported",
            "course_key_review": "needs_review",
            "text_evidence_sufficient": True,
            "support_original_pages": [4],
            "review_status": "llm_assisted_pending_human_review",
            "evidence": [],
        },
    ]
    support_rows = [
        {
            "example_id": "q1",
            "support_page_ids": ["aws-v49-original-0001", "aws-v49-original-0002"],
        },
        {"example_id": "q2", "support_page_ids": ["aws-v49-original-0003"]},
        {"example_id": "q3", "support_page_ids": ["aws-v49-original-0004"]},
    ]
    payloads = {
        "corpus/pages.jsonl": _jsonl(corpus_rows),
        "test/questions.jsonl": b"".join(question_lines),
        "test/evaluation/answer-key.jsonl": _jsonl(key_rows),
        "test/evaluation/evidence-review.json": _json_bytes(review_rows),
        "test/support-inputs.jsonl": _jsonl(support_rows),
    }
    for relative, content in payloads.items():
        path = root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)

    evaluation_manifest = {
        "schema_version": 1,
        "counts": {
            "test_questions": len(question_rows),
            "slide_pages": len(corpus_rows),
        },
        "generated_artifact_sha256": {
            relative: _digest(payloads[relative])
            for relative in (
                "corpus/pages.jsonl",
                "test/questions.jsonl",
                "test/evaluation/answer-key.jsonl",
            )
        },
        "sources": {"slide_pages": {"source_pdf_sha256": "a" * 64}},
    }
    manifest_bytes = _json_bytes(evaluation_manifest)
    (root / "manifest.json").write_bytes(manifest_bytes)
    review_manifest = {
        "schema_version": 1,
        "diagnostics": {"questions": len(review_rows)},
        "input_sha256": {
            "raw/aws/evaluation/v1/manifest.json": _digest(manifest_bytes),
            **{
                f"raw/aws/evaluation/v1/{relative}": _digest(payloads[relative])
                for relative in (
                    "corpus/pages.jsonl",
                    "test/questions.jsonl",
                    "test/evaluation/answer-key.jsonl",
                    "test/evaluation/evidence-review.json",
                )
            },
        },
        "generated_artifact_sha256": {
            "test/support-inputs.jsonl": _digest(payloads["test/support-inputs.jsonl"])
        },
    }
    review_path = root / "review/manifest.json"
    review_path.parent.mkdir(parents=True, exist_ok=True)
    review_path.write_bytes(_json_bytes(review_manifest))
    return payloads


def test_prepare_preserves_inference_sources_and_separates_scoring_and_coverage(
    tmp_path: Path,
) -> None:
    evaluation_dir = tmp_path / "evaluation"
    output_dir = tmp_path / "prepared"
    source = _write_bundle(evaluation_dir)

    summary = aws_prepare.prepare(evaluation_dir, output_dir)

    assert summary["eligible_example_ids"] == ["q1"]
    assert summary["coverage_count"] == 3
    for label in ("baseline", "candidate"):
        bundle = output_dir / label
        assert (bundle / "questions.jsonl").read_bytes() == source[
            "test/questions.jsonl"
        ].splitlines(keepends=True)[0]
        assert (bundle / "corpus/pages.jsonl").read_bytes() == source[
            "corpus/pages.jsonl"
        ]
        assert (bundle / "support-inputs.jsonl").read_bytes() == source[
            "test/support-inputs.jsonl"
        ].splitlines(keepends=True)[0]
        descriptor = json.loads((bundle / "experiment.json").read_text())
        assert descriptor["split"] == "test"
        assert descriptor["tokenizer"] == (
            "whitespace" if label == "baseline" else "alphanumeric_stopwords"
        )
        assert {path.name for path in bundle.rglob("*") if path.is_file()} == {
            "pages.jsonl",
            "questions.jsonl",
            "support-inputs.jsonl",
            "experiment.json",
        }

    answer_key = (output_dir / "scoring/answer-key.jsonl").read_text().splitlines()
    key = json.loads(answer_key[0])
    assert key["support_original_pages"] == [1, 2]
    assert key["support_subset_page_numbers"] == [1, 2]
    assert "course_key_explanation_text" not in key
    coverage = json.loads((output_dir / "coverage.json").read_text())
    assert coverage["question_count"] == 3
    assert coverage["eligible_count"] == 1
    assert [row["eligible_for_scoring"] for row in coverage["rows"]] == [
        True,
        False,
        False,
    ]
    assert "private review text" not in (output_dir / "coverage.json").read_text()
    manifest = json.loads((output_dir / "preparation-manifest.json").read_text())
    assert manifest["source_sha256"]["tokenizer_normalizer"]
    assert manifest["source_sha256"]["english_stopwords"]
    assert manifest["output_sha256"]["baseline/questions.jsonl"]
    assert aws_prepare.prepare(evaluation_dir, output_dir, check=True) == summary


@pytest.mark.parametrize(
    "conflict_path", ["candidate/questions.jsonl", "candidate/corpus"]
)
def test_prepare_preflights_all_output_conflicts_before_writing(
    tmp_path: Path, conflict_path: str
) -> None:
    evaluation_dir = tmp_path / "evaluation"
    output_dir = tmp_path / "prepared"
    _write_bundle(evaluation_dir)
    conflict = output_dir / conflict_path
    conflict.parent.mkdir(parents=True)
    conflict.write_text("different\n")

    with pytest.raises(ValueError, match="refusing to replace differing"):
        aws_prepare.prepare(evaluation_dir, output_dir)

    assert not (output_dir / "baseline/corpus/pages.jsonl").exists()
    assert conflict.read_text() == "different\n"


def test_prepare_rejects_changed_frozen_input_and_output_inside_source(
    tmp_path: Path,
) -> None:
    evaluation_dir = tmp_path / "evaluation"
    source = _write_bundle(evaluation_dir)
    (evaluation_dir / "test/questions.jsonl").write_bytes(
        source["test/questions.jsonl"] + b"\n"
    )

    with pytest.raises(ValueError, match="frozen manifest"):
        aws_prepare.prepare(evaluation_dir, tmp_path / "prepared")
    with pytest.raises(ValueError, match="separate from evaluation"):
        aws_prepare.prepare(evaluation_dir, evaluation_dir / "experiments")


def test_prepare_cli_accepts_explicit_paths(tmp_path: Path) -> None:
    evaluation_dir = tmp_path / "evaluation"
    output_dir = tmp_path / "prepared"
    _write_bundle(evaluation_dir)
    arguments = [
        "--evaluation-dir",
        str(evaluation_dir),
        "--output-dir",
        str(output_dir),
    ]

    assert aws_prepare.main(arguments) == 0
    assert aws_prepare.main([*arguments, "--check"]) == 0
    assert (output_dir / "baseline/questions.jsonl").is_file()
