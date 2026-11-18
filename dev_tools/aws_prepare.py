from __future__ import annotations

import argparse
import hashlib
import inspect
import json
import sys
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal, TypeVar

from pydantic import BaseModel, ConfigDict, Field

from dev_tools import aws_pilot
from llm_triage_eval.evaluation.metadata import file_sha256
from llm_triage_eval.retrieval.retrieve import QUERY_TOKEN_STOPWORDS, _normalize_tokens

if TYPE_CHECKING:
    from collections.abc import Sequence

_PREFIX = "raw/aws/evaluation/v1/"
_FILES = {
    "corpus": "corpus/pages.jsonl",
    "questions": "test/questions.jsonl",
    "keys": "test/evaluation/answer-key.jsonl",
    "reviews": "test/evaluation/evidence-review.json",
    "supports": "test/support-inputs.jsonl",
}
ModelT = TypeVar("ModelT", bound=BaseModel)


class Projection(BaseModel):
    model_config = ConfigDict(extra="ignore", strict=True, hide_input_in_errors=True)


class CourseKey(Projection):
    example_id: str = Field(min_length=1)
    course_key_choice_ids: list[str] = Field(min_length=1)


class EvidenceReview(Projection):
    example_id: str = Field(min_length=1)
    coverage: Literal["supported", "partial", "unsupported", "ambiguous"]
    course_key_review: Literal["consistent_with_slides", "unverified", "needs_review"]
    text_evidence_sufficient: bool
    support_original_pages: list[int]
    review_status: Literal["llm_assisted_pending_human_review"]


def _json(value: Any) -> bytes:
    return (
        json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    ).encode()


def _jsonl(rows: Sequence[BaseModel | dict[str, Any]]) -> bytes:
    return b"".join(
        json.dumps(
            row.model_dump(mode="json") if isinstance(row, BaseModel) else row,
            ensure_ascii=False,
            separators=(",", ":"),
        ).encode()
        + b"\n"
        for row in rows
    )


def _source_lines(path: Path, model: type[ModelT]) -> list[tuple[bytes, ModelT]]:
    lines = path.read_bytes().splitlines(keepends=True)
    if not lines or any(not line.strip() for line in lines):
        raise ValueError(f"{path}: expected nonempty JSONL without blank rows")
    rows = aws_pilot._read_jsonl(path, model)
    if len(lines) != len(rows):
        raise ValueError(f"{path}: source rows cannot be preserved")
    return list(zip(lines, rows, strict=True))


def _check_hash(path: Path, expected: Any, label: str) -> str:
    if (
        not isinstance(expected, str)
        or len(expected) != 64
        or any(character not in "0123456789abcdefABCDEF" for character in expected)
    ):
        raise ValueError(f"{label}: invalid SHA-256 in manifest")
    actual = file_sha256(path)
    if actual != expected.lower():
        raise ValueError(f"{label}: SHA-256 differs from frozen manifest")
    return actual


def _validate_source_records(
    questions: list[aws_pilot.PilotQuestion],
    keys: list[CourseKey],
    supports: list[aws_pilot.SupportInput],
    reviews: list[EvidenceReview],
    pages: list[aws_pilot.PilotPage],
    evaluation_counts: dict[str, Any],
    review_count: Any,
    source_pdf_hash: str,
) -> tuple[dict[str, aws_pilot.PilotPage], dict[int, aws_pilot.PilotPage]]:
    ids = [
        [row.example_id for row in rows]
        for rows in (questions, keys, supports, reviews)
    ]
    if (
        not questions
        or not pages
        or any(len(values) != len(set(values)) for values in ids)
    ):
        raise ValueError(
            "evaluation inputs require unique question IDs and corpus pages"
        )
    question_ids = set(ids[0])
    if any(set(values) != question_ids for values in ids[1:]):
        raise ValueError("question, key, support, and review IDs must match")
    if (
        evaluation_counts["test_questions"] != len(questions)
        or evaluation_counts["slide_pages"] != len(pages)
        or review_count != len(reviews)
    ):
        raise ValueError("manifest counts differ from frozen inputs")

    page_ids = [page.page_id for page in pages]
    original_pages = [page.original_page_number for page in pages]
    sample_pages = [page.sample_page_number for page in pages]
    if any(
        len(values) != len(set(values))
        for values in (page_ids, original_pages, sample_pages)
    ):
        raise ValueError("corpus page IDs and page numbers must be unique")
    if sorted(original_pages) != list(range(1, len(pages) + 1)):
        raise ValueError("corpus does not contain the complete original page sequence")
    page_by_id = {page.page_id: page for page in pages}
    page_by_original = {page.original_page_number: page for page in pages}
    for page in pages:
        if (
            page.page_id != f"aws-v49-original-{page.original_page_number:04d}"
            or page.sample_page_number != page.original_page_number
            or page.source_sha256.lower() != source_pdf_hash
        ):
            raise ValueError(f"invalid corpus mapping for {page.page_id}")
    return page_by_id, page_by_original


def _select_questions(
    questions: list[aws_pilot.PilotQuestion],
    keys: list[CourseKey],
    supports: list[aws_pilot.SupportInput],
    reviews: list[EvidenceReview],
    page_by_id: dict[str, aws_pilot.PilotPage],
    page_by_original: dict[int, aws_pilot.PilotPage],
) -> tuple[set[str], list[aws_pilot.AnswerKey], list[dict[str, Any]]]:
    key_by_id = {row.example_id: row for row in keys}
    support_by_id = {row.example_id: row for row in supports}
    review_by_id = {row.example_id: row for row in reviews}
    eligible: set[str] = set()
    answer_keys: list[aws_pilot.AnswerKey] = []
    coverage_rows: list[dict[str, Any]] = []
    for question in questions:
        example_id = question.example_id
        key, support, review = (
            key_by_id[example_id],
            support_by_id[example_id],
            review_by_id[example_id],
        )
        choice_ids = [choice.id for choice in question.choices]
        if len(key.course_key_choice_ids) != len(
            set(key.course_key_choice_ids)
        ) or not set(key.course_key_choice_ids) <= set(choice_ids):
            raise ValueError(f"invalid course key choices for {example_id}")
        if (
            any(page_id not in page_by_id for page_id in support.support_page_ids)
            or any(
                page not in page_by_original for page in review.support_original_pages
            )
            or len(review.support_original_pages)
            != len(set(review.support_original_pages))
        ):
            raise ValueError(f"invalid support pages for {example_id}")
        mapped_ids = [
            page_by_original[number].page_id for number in review.support_original_pages
        ]
        if support.support_page_ids != mapped_ids:
            raise ValueError(
                f"support selectors differ from review mappings for {example_id}"
            )
        if review.text_evidence_sufficient and review.coverage != "supported":
            raise ValueError(
                f"text sufficiency requires supported coverage for {example_id}"
            )

        selected = (
            review.coverage == "supported"
            and review.course_key_review == "consistent_with_slides"
            and review.text_evidence_sufficient
        )
        if selected:
            eligible.add(example_id)
            answer_keys.append(
                aws_pilot.AnswerKey(
                    example_id=example_id,
                    course_key_choice_ids=key.course_key_choice_ids,
                    support_original_pages=review.support_original_pages,
                    support_subset_page_numbers=[
                        page_by_original[number].sample_page_number
                        for number in review.support_original_pages
                    ],
                )
            )
        coverage_rows.append(
            {
                "example_id": example_id,
                "coverage": review.coverage,
                "course_key_review": review.course_key_review,
                "text_evidence_sufficient": review.text_evidence_sufficient,
                "support_original_pages": review.support_original_pages,
                "eligible_for_scoring": selected,
            }
        )
    if not eligible:
        raise ValueError("no questions satisfy the fixed scoring rule")
    return eligible, answer_keys, coverage_rows


def _prepare(evaluation_dir: Path) -> tuple[dict[str, bytes], dict[str, Any]]:
    evaluation_dir = evaluation_dir.resolve(strict=True)
    evaluation_manifest_path = evaluation_dir / "manifest.json"
    review_manifest_path = evaluation_dir / "review/manifest.json"
    evaluation_manifest = aws_pilot._read_json(evaluation_manifest_path)
    review_manifest = aws_pilot._read_json(review_manifest_path)
    if (
        not isinstance(evaluation_manifest, dict)
        or evaluation_manifest.get("schema_version") != 1
        or not isinstance(review_manifest, dict)
        or review_manifest.get("schema_version") != 1
    ):
        raise ValueError("unsupported evaluation or review manifest")

    paths = {name: evaluation_dir / relative for name, relative in _FILES.items()}
    evaluation_outputs = evaluation_manifest["generated_artifact_sha256"]
    review_inputs = review_manifest["input_sha256"]
    review_outputs = review_manifest["generated_artifact_sha256"]
    source_hashes = {
        "evaluation_manifest": file_sha256(evaluation_manifest_path),
        "review_manifest": file_sha256(review_manifest_path),
    }
    for name in ("corpus", "questions", "keys"):
        relative = _FILES[name]
        source_hashes[name] = _check_hash(
            paths[name], evaluation_outputs[relative], f"{relative} evaluation hash"
        )
    for name in ("corpus", "questions", "keys", "reviews"):
        relative = _FILES[name]
        source_hashes[name] = _check_hash(
            paths[name],
            review_inputs[_PREFIX + relative],
            f"{relative} review hash",
        )
    source_hashes["supports"] = _check_hash(
        paths["supports"],
        review_outputs[_FILES["supports"]],
        "test/support-inputs.jsonl review hash",
    )
    _check_hash(
        evaluation_manifest_path,
        review_inputs[_PREFIX + "manifest.json"],
        "evaluation manifest review hash",
    )
    source_hashes["source_pdf"] = evaluation_manifest["sources"]["slide_pages"][
        "source_pdf_sha256"
    ].lower()

    question_lines = _source_lines(paths["questions"], aws_pilot.PilotQuestion)
    key_lines = _source_lines(paths["keys"], CourseKey)
    support_lines = _source_lines(paths["supports"], aws_pilot.SupportInput)
    pages = aws_pilot._read_jsonl(paths["corpus"], aws_pilot.PilotPage)
    reviews_value = aws_pilot._read_json(paths["reviews"])
    if not isinstance(reviews_value, list):
        raise ValueError("evidence review must be a JSON array")
    reviews = [EvidenceReview.model_validate(row) for row in reviews_value]

    questions = [row for _, row in question_lines]
    keys = [row for _, row in key_lines]
    supports = [row for _, row in support_lines]
    page_by_id, page_by_original = _validate_source_records(
        questions,
        keys,
        supports,
        reviews,
        pages,
        evaluation_manifest["counts"],
        review_manifest["diagnostics"]["questions"],
        source_hashes["source_pdf"],
    )
    eligible, answer_keys, coverage_rows = _select_questions(
        questions, keys, supports, reviews, page_by_id, page_by_original
    )

    selected_questions = [
        (raw, row) for raw, row in question_lines if row.example_id in eligible
    ]
    selected_supports = [
        (raw, row) for raw, row in support_lines if row.example_id in eligible
    ]
    selected_ids = [row.example_id for _, row in selected_questions]
    if selected_ids != [row.example_id for _, row in selected_supports]:
        raise ValueError("selected question and support order differs")
    question_bytes = b"".join(raw for raw, _ in selected_questions)
    support_bytes = b"".join(raw for raw, _ in selected_supports)
    corpus_bytes = paths["corpus"].read_bytes()
    question_hash = hashlib.sha256(question_bytes).hexdigest()
    outputs: dict[str, bytes] = {}
    for label, tokenizer in (
        ("baseline", "whitespace"),
        ("candidate", "alphanumeric_stopwords"),
    ):
        prefix = f"{label}/"
        descriptor = aws_pilot.ThreeTextExperiment(
            kind="three_text",
            split="test",
            tokenizer=tokenizer,
            questions_sha256=question_hash,
        )
        outputs.update(
            {
                prefix + "corpus/pages.jsonl": corpus_bytes,
                prefix + "questions.jsonl": question_bytes,
                prefix + "support-inputs.jsonl": support_bytes,
                prefix + "experiment.json": _json(descriptor.model_dump(mode="json")),
            }
        )
    outputs["scoring/answer-key.jsonl"] = _jsonl(answer_keys)
    outputs["coverage.json"] = _json(
        {
            "schema_version": 1,
            "eligibility_rule": {
                "coverage": "supported",
                "course_key_review": "consistent_with_slides",
                "text_evidence_sufficient": True,
            },
            "question_count": len(coverage_rows),
            "eligible_count": len(eligible),
            "excluded_count": len(coverage_rows) - len(eligible),
            "rows": coverage_rows,
        }
    )
    root = Path(__file__).resolve().parents[1]
    tokenizer_hash = hashlib.sha256(
        inspect.getsource(_normalize_tokens).encode()
    ).hexdigest()
    stopwords_hash = hashlib.sha256(
        "\n".join(sorted(QUERY_TOKEN_STOPWORDS)).encode()
    ).hexdigest()
    source_hashes.update(
        {
            "tokenizer_normalizer": tokenizer_hash,
            "english_stopwords": stopwords_hash,
            "uv_lock": file_sha256(root / "uv.lock"),
        }
    )
    output_hashes = {
        name: hashlib.sha256(content).hexdigest()
        for name, content in sorted(outputs.items())
    }
    outputs["preparation-manifest.json"] = _json(
        {
            "schema_version": 1,
            "source_sha256": source_hashes,
            "output_sha256": output_hashes,
            "counts": {
                "questions": len(selected_ids),
                "corpus_pages": len(pages),
                "eligible": len(eligible),
                "coverage_rows": len(coverage_rows),
            },
            "eligible_example_ids": selected_ids,
        }
    )
    return outputs, {
        "eligible_example_ids": selected_ids,
        "question_count": len(selected_ids),
        "coverage_count": len(coverage_rows),
        "page_count": len(pages),
    }


def prepare(
    evaluation_dir: Path, output_dir: Path, *, check: bool = False
) -> dict[str, Any]:
    evaluation_dir = evaluation_dir.resolve(strict=True)
    output_dir = output_dir.resolve()
    if (
        output_dir == evaluation_dir
        or output_dir.is_relative_to(evaluation_dir)
        or evaluation_dir.is_relative_to(output_dir)
    ):
        raise ValueError(
            "output directory must be separate from evaluation source files"
        )
    files, summary = _prepare(evaluation_dir)
    if check:
        for relative, expected in files.items():
            path = output_dir / relative
            if not path.is_file() or path.read_bytes() != expected:
                raise ValueError(f"prepared output is missing or differs: {path}")
        return summary

    if output_dir.exists() and not output_dir.is_dir():
        raise ValueError(f"output path is not a directory: {output_dir}")
    for relative, expected in files.items():
        path = output_dir / relative
        for parent in path.parents:
            if parent == output_dir.parent:
                break
            if parent.exists() and not parent.is_dir():
                raise ValueError(
                    f"refusing to replace differing prepared output: {parent}"
                )
        if path.exists() and (not path.is_file() or path.read_bytes() != expected):
            raise ValueError(f"refusing to replace differing prepared output: {path}")
    for relative, content in files.items():
        path = output_dir / relative
        if not path.exists():
            path.parent.mkdir(parents=True, exist_ok=True)
            try:
                with path.open("xb") as handle:
                    handle.write(content)
            except FileExistsError as error:
                if path.read_bytes() != content:
                    raise ValueError(
                        f"refusing to replace differing prepared output: {path}"
                    ) from error
    return summary


def build_parser() -> argparse.ArgumentParser:
    root = Path(__file__).resolve().parents[1]
    parser = argparse.ArgumentParser(
        description="Prepare frozen AWS test experiment bundles."
    )
    parser.add_argument(
        "--evaluation-dir", type=Path, default=root / "raw/aws/evaluation/v1"
    )
    parser.add_argument(
        "--output-dir", type=Path, default=root / "raw/aws/experiments/test/v1"
    )
    parser.add_argument("--check", action="store_true", help="verify without writing")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        summary = prepare(args.evaluation_dir, args.output_dir, check=args.check)
    except Exception as exc:
        print(f"AWS preparation error: {exc}", file=sys.stderr)
        return 2
    verb = "Verified" if args.check else "Prepared"
    print(
        f"{verb} AWS experiment with {summary['question_count']} questions, "
        f"{summary['page_count']} pages, and {summary['coverage_count']} coverage rows."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
