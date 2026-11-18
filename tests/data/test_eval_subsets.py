from pathlib import Path

import pytest

from llm_triage_eval.data.eval_subsets import (
    build_subset,
    load_subset_jsonl,
    write_subset_jsonl,
)
from llm_triage_eval.evaluation.eval_examples import (
    build_chunk_index,
    validate_examples,
)
from llm_triage_eval.evaluation.evaluate import required_point_coverage

REPO_ROOT = Path(__file__).resolve().parent.parent.parent


def test_build_subset_sizes_and_target_mode_filter() -> None:
    examples = [
        {"example_id": f"kubernetes::{index}", "target_mode": "answer"}
        for index in range(30)
    ] + [{"example_id": "kubernetes::follow-up", "target_mode": "follow_up"}]

    smoke = build_subset(examples, size=25, target_mode="answer", salt="smoke")

    assert len(smoke) == 25
    assert all(example["target_mode"] == "answer" for example in smoke)


def test_build_subset_is_deterministic() -> None:
    examples = [
        {"example_id": f"kubernetes::{index}", "target_mode": "answer"}
        for index in range(30)
    ]

    first = build_subset(examples, size=25, target_mode="answer", salt="smoke")
    second = build_subset(examples, size=25, target_mode="answer", salt="smoke")

    assert first == second


def test_kubernetes_smoke10_uses_existing_chunk_spans() -> None:
    chunks_path = REPO_ROOT / "data/derived/chunks/kubernetes.jsonl"
    if not chunks_path.exists():
        pytest.skip("needs generated chunks: run `grounded-support-rag build-chunks`")
    subset = load_subset_jsonl(REPO_ROOT / "data/eval_subsets/kubernetes/smoke.jsonl")
    chunk_records = load_subset_jsonl(chunks_path)
    report = validate_examples(subset, build_chunk_index(chunk_records))
    assert report.ok, report.issue_lines()
    chunk_doc_ids = {record["doc_id"] for record in chunk_records}
    chunk_span_ids = {
        span_id for record in chunk_records for span_id in record.get("span_ids", [])
    }

    assert len(subset) == 10
    assert all(example["domain"] == "kubernetes" for example in subset)
    assert all(example["target_mode"] == "answer" for example in subset)
    assert sum(1 for example in subset if example["answer_type"] == "diagnosis") == 7

    for example in subset:
        declared_doc_ids = [
            *example.get("gold_doc_ids", []),
            *example.get("expected_sources", []),
            *example.get("acceptable_sources", []),
        ]
        declared_span_ids = [
            *example.get("gold_span_ids", []),
            *example.get("acceptable_span_ids", []),
        ]
        assert set(declared_doc_ids) <= chunk_doc_ids
        assert set(declared_span_ids) <= chunk_span_ids


@pytest.mark.parametrize(
    ("dial_id", "point_index", "source_wording", "omitted_point"),
    [
        (
            "pods",
            0,
            "Pods are the smallest deployable units of computing that you can create "
            "and manage in Kubernetes.",
            "A Pod groups one or more containers with shared storage and network resources.",
        ),
        (
            "services",
            0,
            "You use a Service to make that set of Pods available on the network "
            "so that clients can interact with it.",
            "Pods are ephemeral resources.",
        ),
        (
            "services",
            2,
            "The backend Pods may change and frontend clients should not need to "
            "keep track of the set of backends themselves.",
            "A Service exposes groups of Pods over a network.",
        ),
        (
            "troubleshooting-deployment-rollout",
            2,
            "To fix this, you need to rollback to a previous revision of Deployment "
            "that is stable.",
            "Check rollout status and readiness probe failures.",
        ),
        (
            "troubleshooting-kubectl-connectivity",
            3,
            "Validate the Kubernetes authentication token and authentication server "
            "address are configured properly.",
            "Verify kubectl version and kubeconfig.",
        ),
    ],
)
def test_smoke_point_accepts_source_wording_and_rejects_omission(
    dial_id: str, point_index: int, source_wording: str, omitted_point: str
) -> None:
    subset = load_subset_jsonl(REPO_ROOT / "data/eval_subsets/kubernetes/smoke.jsonl")
    example = next(example for example in subset if example["dial_id"] == dial_id)
    points = [example["required_points"][point_index]]

    assert required_point_coverage(points, source_wording) == 1.0
    assert required_point_coverage(points, omitted_point) == 0.0


@pytest.mark.parametrize(
    ("dial_id", "span_id"),
    [
        ("services", "concepts/services-networking/service#services-in-kubernetes"),
        (
            "troubleshooting-kubectl-connectivity",
            "tasks/debug/debug-cluster/troubleshoot-kubectl#authentication-and-authorization",
        ),
    ],
)
def test_smoke_declares_required_concept_evidence(dial_id: str, span_id: str) -> None:
    subset = load_subset_jsonl(REPO_ROOT / "data/eval_subsets/kubernetes/smoke.jsonl")
    example = next(example for example in subset if example["dial_id"] == dial_id)

    assert span_id in [
        *example["gold_span_ids"],
        *example.get("acceptable_span_ids", []),
    ]


def test_subset_jsonl_round_trip(tmp_path: Path) -> None:
    examples = [
        {"example_id": "kubernetes::one::turn_2", "target_mode": "answer"},
        {"example_id": "kubernetes::two::turn_4", "target_mode": "answer"},
    ]
    path = tmp_path / "smoke.jsonl"

    write_subset_jsonl(examples, path)

    assert load_subset_jsonl(path) == examples
