from __future__ import annotations

import argparse
import base64
import hashlib
import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from langchain_core.messages import HumanMessage

from dev_tools import aws_pilot
from llm_triage_eval.config.runtime import RuntimeConfig
from llm_triage_eval.providers import Provider, build_chat_model

_FROZEN_SCHEMA12_SYSTEM_PROMPT = """You answer AWS certification practice questions. Select the best answer using AWS knowledge even when the supplied evidence is incomplete. For multi-select questions, select every applicable choice. Cite only supplied evidence. Return exactly one JSON object, with no prose or code fences, using this schema:
{"selected_choice_ids":["A"],"rationale":"string","citations":[{"page_id":"string","quote":"verbatim text from that page"}]}
Use an empty citations array when no supplied text supports a citation. Do not invent page IDs or quotes."""


def _write_jsonl(path: Path, rows: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")


def _frozen_schema12_user_prompt(
    question: aws_pilot.PilotQuestion,
    pages: list[aws_pilot.ContextPage],
) -> str:
    choices = "\n".join(f"{choice.id}: {choice.text}" for choice in question.choices)
    evidence = "\n\n".join(
        f"[page_id={page['page_id']}; original_page={page['original_page_number']}]\n{page['text']}"
        for page in pages
    )
    return (
        f"Example ID: {question.example_id}\n\n"
        f"Question:\n{question.question_text}\n\n"
        f"Choices:\n{choices}\n\nEvidence:\n{evidence}"
    )


def _write_experiment(
    pilot_dir: Path,
    *,
    kind: str,
    support_rows: list[dict[str, Any]],
    split: str = "development",
    tokenizer: str | None = None,
    verified_image_model: str | None = None,
    capability_evidence: str = "https://openrouter.ai/api/v1/models#sha256=" + "a" * 64,
) -> None:
    question_path = pilot_dir / "questions.jsonl"
    descriptor: dict[str, Any] = {
        "kind": kind,
        "split": split,
        "questions_sha256": aws_pilot.file_sha256(question_path),
    }
    if tokenizer is not None:
        descriptor["tokenizer"] = tokenizer
    if kind == "source_image_pair":
        descriptor["verified_image_model"] = verified_image_model
        descriptor["capability_evidence"] = capability_evidence
    (pilot_dir / "experiment.json").write_text(
        json.dumps(descriptor) + "\n", encoding="utf-8"
    )
    _write_jsonl(pilot_dir / "support-inputs.jsonl", support_rows)


_PNG_BYTES = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO5Z7AAAAABJRU5ErkJggg=="
)


def _pilot_inputs(tmp_path: Path) -> tuple[Path, list[dict[str, Any]]]:
    pilot_dir = tmp_path / "pilot"
    pages = [
        {
            "page_id": "aws-p1",
            "sample_page_number": 1,
            "original_page_number": 101,
            "source_sha256": "source",
            "text": "DynamoDB global tables support low-latency access across AWS Regions.",
        },
        {
            "page_id": "aws-p2",
            "sample_page_number": 2,
            "original_page_number": 202,
            "source_sha256": "source",
            "text": "Amazon SQS FIFO queues provide message ordering and deduplication.",
        },
    ]
    questions = [
        {
            "example_id": "q1",
            "question_text": "Which database supports global DynamoDB access?",
            "choices": [
                {"id": "A", "text": "Amazon SQS"},
                {"id": "B", "text": "DynamoDB global tables"},
                {"id": "C", "text": "Amazon Aurora"},
            ],
        },
        {
            "example_id": "q2",
            "question_text": "Which queue provides deduplication?",
            "choices": [
                {"id": "A", "text": "Amazon S3"},
                {"id": "B", "text": "Amazon SQS FIFO"},
                {"id": "C", "text": "Amazon SNS"},
            ],
        },
    ]
    _write_jsonl(pilot_dir / "corpus/pages.jsonl", pages)
    _write_jsonl(pilot_dir / "questions.jsonl", questions)
    key = [
        {
            "example_id": "q1",
            "course_key_choice_ids": ["B"],
            "course_key_explanation_text": "ignored by scoring",
            "support_original_pages": [101],
            "support_subset_page_numbers": [1],
        },
        {
            "example_id": "q2",
            "course_key_choice_ids": ["B"],
            "course_key_explanation_text": "ignored by scoring",
            "support_original_pages": [202],
            "support_subset_page_numbers": [2],
        },
    ]
    return pilot_dir, key


class FakeChatModel:
    def __init__(self) -> None:
        self.calls: list[str] = []
        self.call_options: list[dict[str, Any]] = []

    async def ainvoke(self, messages: list[Any], **kwargs: Any) -> SimpleNamespace:
        human = str(messages[1].content)
        self.calls.append(human)
        self.call_options.append(kwargs)
        is_q2 = "Question:\nWhich queue provides deduplication?" in human
        has_source = "\nSOURCE page_id=" in human
        if is_q2 and not has_source:
            raise ValueError(
                "scripted provider failure for scripted-secret at "
                "https://openrouter.ai/workspaces/default/keys/scripted-id"
            )
        if is_q2:
            content = '```json\n{"selected_choice_ids":["B"]}\n```'
        elif has_source:
            content = json.dumps(
                {
                    "selected_choice_ids": ["B"],
                    "rationale": "The page describes global tables.",
                    "citations": [
                        {
                            "page_id": "aws-p1",
                            "quote": "DynamoDB global tables support low-latency access across AWS Regions.",
                        }
                    ],
                }
            )
        else:
            content = json.dumps(
                {
                    "selected_choice_ids": ["B"],
                    "rationale": "AWS knowledge.",
                    "citations": [],
                }
            )
        return SimpleNamespace(
            content=content,
            usage_metadata={"input_tokens": 10, "output_tokens": 5},
            response_metadata={
                "model_name": "deepseek/actual-model",
                "provider": "DeepSeek",
                "finish_reason": "stop",
                "token_usage": {"cost": 0.0001},
            },
        )


class FakeImageChatModel:
    def __init__(self) -> None:
        self.calls: list[list[Any]] = []
        self.call_options: list[dict[str, Any]] = []

    async def ainvoke(self, messages: list[Any], **kwargs: Any) -> SimpleNamespace:
        self.calls.append(messages)
        self.call_options.append(kwargs)
        return SimpleNamespace(
            content=json.dumps(
                {
                    "selected_choice_ids": ["B"],
                    "rationale": "The supplied page supports this choice.",
                    "citations": [],
                }
            ),
            usage_metadata={"input_tokens": 10, "output_tokens": 5},
            response_metadata={"model_name": "vision/model", "provider": "fake"},
        )


def _image_bundle(tmp_path: Path) -> tuple[Path, dict[str, bytes]]:
    pilot_dir, _ = _pilot_inputs(tmp_path)
    pages_path = pilot_dir / "corpus/pages.jsonl"
    pages = [json.loads(line) for line in pages_path.read_text().splitlines()]
    for page in pages:
        page["source_sha256"] = hashlib.sha256(page["page_id"].encode()).hexdigest()
    _write_jsonl(pages_path, pages)
    image_bytes = {"aws-p2": _PNG_BYTES + b"second"}
    image_rows = []
    for page_id, content in image_bytes.items():
        relative = f"images/{page_id}.png"
        image_path = pilot_dir / relative
        image_path.parent.mkdir(parents=True, exist_ok=True)
        image_path.write_bytes(content)
        page = next(row for row in pages if row["page_id"] == page_id)
        image_rows.append(
            {
                "page_id": page_id,
                "path": relative,
                "sha256": hashlib.sha256(content).hexdigest(),
                "source_sha256": page["source_sha256"],
            }
        )
    _write_experiment(
        pilot_dir,
        kind="source_image_pair",
        verified_image_model="vision/model",
        support_rows=[
            {"example_id": "q1", "support_page_ids": ["aws-p1", "aws-p2"]},
            {"example_id": "q2", "support_page_ids": ["aws-p2"]},
        ],
    )
    _write_jsonl(pilot_dir / "source-images.jsonl", image_rows)
    return pilot_dir, image_bytes


def _rewrite_run_to_schema12(run_dir: Path, schema_version: int) -> None:
    manifest_path = run_dir / "manifest.json"
    manifest = json.loads(manifest_path.read_text())
    questions = aws_pilot._read_jsonl(
        Path(manifest["inputs"]["questions"]["path"]), aws_pilot.PilotQuestion
    )
    question_by_id = {question.example_id: question for question in questions}
    requests_path = run_dir / "requests.jsonl"
    requests = [json.loads(line) for line in requests_path.read_text().splitlines()]
    prompt_hashes = {}
    for request in requests:
        question = question_by_id[request["example_id"]]
        human_prompt = _frozen_schema12_user_prompt(question, request["context_pages"])
        request["messages"][0]["content"] = _FROZEN_SCHEMA12_SYSTEM_PROMPT
        content = request["messages"][1]["content"]
        if isinstance(content, str):
            request["messages"][1]["content"] = human_prompt
        else:
            content[0]["text"] = human_prompt
            for index, image in enumerate(request["image_metadata"]):
                content[1 + 2 * index]["text"] = (
                    "Source image: [page_id="
                    f"{image['page_id']}; original_page={image['original_page_number']}]"
                )
        messages = [
            aws_pilot.PromptMessage.model_validate(message)
            for message in request["messages"]
        ]
        request["prompt_sha256"] = aws_pilot._prompt_hash(messages)
        prompt_hashes[request["example_id"], request["arm"]] = request["prompt_sha256"]
        if schema_version == 1:
            request.pop("image_metadata")
    _write_jsonl(requests_path, requests)

    results_path = run_dir / "results.jsonl"
    results = [json.loads(line) for line in results_path.read_text().splitlines()]
    for result in results:
        result["prompt_sha256"] = prompt_hashes[result["example_id"], result["arm"]]
    _write_jsonl(results_path, results)

    manifest["schema_version"] = schema_version
    manifest["system_prompt_sha256"] = hashlib.sha256(
        _FROZEN_SCHEMA12_SYSTEM_PROMPT.encode("utf-8")
    ).hexdigest()
    manifest["requests_sha256"] = aws_pilot.file_sha256(requests_path)
    if schema_version == 1:
        manifest.pop("experiment")
    manifest_path.write_text(json.dumps(manifest) + "\n", encoding="utf-8")


def test_offline_run_and_score_keep_failures_in_fixed_denominator(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    pilot_dir, key = _pilot_inputs(tmp_path)
    output_dir = tmp_path / "run"
    key_path = pilot_dir / "evaluation/answer-key.jsonl"
    protected_paths = {key_path, pilot_dir / "manifest.json"}
    original_open = Path.open

    def forbid_protected_reads(self: Path, *args: Any, **kwargs: Any) -> Any:
        if self in protected_paths:
            raise AssertionError(f"generation opened protected input: {self}")
        return original_open(self, *args, **kwargs)

    monkeypatch.setattr(Path, "open", forbid_protected_reads)
    model = FakeChatModel()
    trace_flags: list[bool] = []
    original_tracing_context = aws_pilot.tracing_context

    def checked_tracing_context(*, enabled: bool) -> object:
        trace_flags.append(enabled)
        return original_tracing_context(enabled=enabled)

    monkeypatch.setattr(aws_pilot, "tracing_context", checked_tracing_context)
    config = RuntimeConfig(
        chat_model="fake-model",
        llm_timeout_seconds=2,
        llm_max_retries=1,
        llm_retry_base_delay_seconds=0,
        llm_retry_max_delay_seconds=0,
        openrouter_api_key="scripted-secret",
    )

    exit_code = aws_pilot.run_pilot(
        pilot_dir=pilot_dir,
        output_dir=output_dir,
        config=config,
        chat_model=model,
    )

    assert exit_code == 1
    monkeypatch.setattr(Path, "open", original_open)
    assert model.call_options == [{"max_tokens": 4096}] * (
        len(key) * len(aws_pilot.LEGACY_ARMS)
    )
    progress = capsys.readouterr().out.splitlines()
    assert len(progress) == len(key) * len(aws_pilot.LEGACY_ARMS)
    assert all(len(line.split()) == 3 for line in progress)
    requests = [
        json.loads(line)
        for line in (output_dir / "requests.jsonl")
        .read_text(encoding="utf-8")
        .splitlines()
    ]
    assert len(requests) == len(key) * len(aws_pilot.LEGACY_ARMS)
    assert requests[0]["arm"] == "no_retrieval"
    assert requests[2]["arm"] == "keyword_text"
    assert [request["arm"] for request in requests] == [
        "no_retrieval",
        "keyword_text",
        "keyword_text",
        "no_retrieval",
    ]
    assert all("support_original_pages" not in request for request in requests)
    for question_id in {request["example_id"] for request in requests}:
        pair = [request for request in requests if request["example_id"] == question_id]
        assert pair[0]["messages"][0] == pair[1]["messages"][0]
        assert pair[0]["choices"] == pair[1]["choices"]
    assert all(
        request["context_pages"] == []
        for request in requests
        if request["arm"] == "no_retrieval"
    )
    assert trace_flags == [False] * len(requests)

    results = [
        json.loads(line)
        for line in (output_dir / "results.jsonl")
        .read_text(encoding="utf-8")
        .splitlines()
    ]
    success = next(
        row
        for row in results
        if row["example_id"] == "q1" and row["arm"] == "keyword_text"
    )
    assert success["provider_metadata"] == {
        "model": "deepseek/actual-model",
        "provider": "DeepSeek",
        "finish_reason": "stop",
    }
    assert success["usage_metadata"]["input_tokens"] == 10
    assert success["provider_cost"] == 0.0001
    assert success["outer_invocation_attempts"] == 1
    failed = next(row for row in results if row["status"] == "call_error")
    assert "scripted-secret" not in failed["error"]
    assert "scripted-id" not in failed["error"]
    assert "[provider link]" in failed["error"]
    manifest = json.loads((output_dir / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["runner_sha256"] == aws_pilot.file_sha256(
        Path(aws_pilot.__file__).resolve()
    )
    assert manifest["top_k"] == 5
    assert manifest["run_config"]["output_token_limit"] == {
        "parameter": "max_tokens",
        "value": aws_pilot.MAX_OUTPUT_TOKENS,
    }

    _write_jsonl(key_path, key)
    metrics = aws_pilot.score_run(output_dir, key_path)
    assert metrics["arms"]["no_retrieval"]["accuracy_numerator"] == 1
    assert metrics["arms"]["no_retrieval"]["denominator"] == 2
    assert metrics["arms"]["no_retrieval"]["transport_failures"] == 1
    assert metrics["arms"]["keyword_text"]["parse_failures"] == 1
    scored = [
        json.loads(line)
        for line in (output_dir / "scores.jsonl")
        .read_text(encoding="utf-8")
        .splitlines()
    ]
    cited = next(
        row
        for row in scored
        if row["example_id"] == "q1" and row["arm"] == "keyword_text"
    )
    blank = next(
        row
        for row in scored
        if row["example_id"] == "q1" and row["arm"] == "no_retrieval"
    )
    assert cited["exact_set_match"] is True
    assert cited["citation_page_membership_valid"] is True
    assert cited["citation_quote_verbatim_valid"] is True
    assert blank["exact_set_match"] is True
    assert blank["blank_citation"] is True
    assert blank["citation_page_membership_valid"] is False
    assert blank["citation_quote_verbatim_valid"] is False
    summary = (output_dir / "summary.md").read_text(encoding="utf-8")
    assert "manual semantic review" in summary
    assert "## no_retrieval\n\n-" in summary

    citation_cases = (
        (
            [
                {
                    "page_id": "aws-p1",
                    "quote": "DynamoDB global tables support low-latency access across AWS Regions.",
                }
            ],
            True,
            True,
            False,
        ),
        (
            [
                {
                    "page_id": "unknown-page",
                    "quote": "DynamoDB global tables support low-latency access across AWS Regions.",
                }
            ],
            False,
            False,
            False,
        ),
        (
            [
                {
                    "page_id": "aws-p1",
                    "quote": "DynamoDB global tables offer low-latency access across AWS Regions.",
                }
            ],
            True,
            False,
            False,
        ),
        (
            [
                {
                    "page_id": "aws-p1",
                    "quote": "DynamoDB global tables support low-latency ... AWS Regions.",
                }
            ],
            True,
            False,
            False,
        ),
        ([], False, False, True),
    )
    for citations, membership_valid, quote_valid, blank_citation in citation_cases:
        for row in results:
            if row["example_id"] == "q1" and row["arm"] == "keyword_text":
                answer = json.loads(row["raw_content"])
                answer["citations"] = citations
                row["raw_content"] = json.dumps(answer)
        (output_dir / "results.jsonl").write_text(
            "".join(json.dumps(row) + "\n" for row in results), encoding="utf-8"
        )
        aws_pilot.score_run(output_dir, key_path)
        rescored = [
            json.loads(line)
            for line in (output_dir / "scores.jsonl")
            .read_text(encoding="utf-8")
            .splitlines()
        ]
        row = next(
            row
            for row in rescored
            if row["example_id"] == "q1" and row["arm"] == "keyword_text"
        )
        assert row["exact_set_match"] is True
        assert row["citation_page_membership_valid"] is membership_valid
        assert row["citation_quote_verbatim_valid"] is quote_valid
        assert row["blank_citation"] is blank_citation

    aws_pilot.score_command(
        argparse.Namespace(run_dir=str(output_dir), answer_key=str(key_path))
    )
    score_output = capsys.readouterr().out
    assert "no_retrieval: 1/2" in score_output
    assert "keyword_text: 1/2" in score_output


def test_run_refuses_an_existing_output_directory(tmp_path: Path) -> None:
    pilot_dir, _ = _pilot_inputs(tmp_path)
    output_dir = tmp_path / "existing"
    output_dir.mkdir()

    with pytest.raises(ValueError, match="already exists"):
        aws_pilot.run_pilot(
            pilot_dir=pilot_dir,
            output_dir=output_dir,
            config=RuntimeConfig(chat_model="fake"),
            chat_model=FakeChatModel(),
        )


def test_input_jsonl_rejects_duplicate_json_fields(tmp_path: Path) -> None:
    path = tmp_path / "questions.jsonl"
    path.write_text(
        '{"example_id":"first","example_id":"second",'
        '"question_text":"Question?","choices":[{"id":"A","text":"one"}]}\n',
        encoding="utf-8",
    )

    with pytest.raises(ValueError, match="duplicate JSON field: example_id"):
        aws_pilot._read_jsonl(path, aws_pilot.PilotQuestion)


def test_ollama_output_limit_keeps_configured_sampling_options() -> None:
    config = RuntimeConfig(
        chat_provider_type=Provider.OLLAMA,
        chat_model="scripted-test",
        chat_temperature=0.25,
        chat_seed=17,
    )
    model = build_chat_model(config)
    parameter, call_options = aws_pilot._model_call_options(config)
    request = model._chat_params([HumanMessage(content="test")], **call_options)

    assert parameter == "options.num_predict"
    assert request["options"] == {
        "num_predict": 4096,
        "temperature": 0.25,
        "seed": 17,
    }
    assert "num_predict" not in request


def test_score_rejects_request_hash_tampering(tmp_path: Path) -> None:
    pilot_dir, key = _pilot_inputs(tmp_path)
    output_dir = tmp_path / "run"
    config = RuntimeConfig(
        chat_model="fake",
        llm_timeout_seconds=2,
        llm_max_retries=1,
        llm_retry_base_delay_seconds=0,
        llm_retry_max_delay_seconds=0,
    )
    aws_pilot.run_pilot(
        pilot_dir=pilot_dir,
        output_dir=output_dir,
        config=config,
        chat_model=FakeChatModel(),
    )
    key_path = pilot_dir / "evaluation/answer-key.jsonl"
    _write_jsonl(key_path, key)
    with (output_dir / "requests.jsonl").open("a", encoding="utf-8") as handle:
        handle.write("\n")

    with pytest.raises(ValueError, match=r"requests.jsonl hash mismatch"):
        aws_pilot.score_run(output_dir, key_path)


def test_score_keeps_invalid_choices_and_rejects_incomplete_or_duplicate_matrix(
    tmp_path: Path,
) -> None:
    pilot_dir, key = _pilot_inputs(tmp_path)
    output_dir = tmp_path / "run"
    aws_pilot.run_pilot(
        pilot_dir=pilot_dir,
        output_dir=output_dir,
        config=RuntimeConfig(chat_model="fake", llm_max_retries=1),
        chat_model=FakeChatModel(),
    )
    key_path = pilot_dir / "evaluation/answer-key.jsonl"
    _write_jsonl(key_path, key)
    results_path = output_dir / "results.jsonl"
    rows = [json.loads(line) for line in results_path.read_text().splitlines()]
    row = next(
        item
        for item in rows
        if item["example_id"] == "q1" and item["arm"] == "no_retrieval"
    )
    row["raw_content"] = json.dumps(
        {"selected_choice_ids": ["Z"], "rationale": "invalid choice", "citations": []}
    )
    results_path.write_text(
        "".join(json.dumps(item) + "\n" for item in rows), encoding="utf-8"
    )

    metrics = aws_pilot.score_run(output_dir, key_path)
    assert metrics["arms"]["no_retrieval"]["invalid_outputs"] == 1
    assert metrics["arms"]["no_retrieval"]["accuracy_numerator"] == 0
    for modified_rows, message in (
        (rows[:-1], "incomplete result matrix"),
        ([*rows, rows[0]], "duplicate result row"),
    ):
        results_path.write_text(
            "".join(json.dumps(item) + "\n" for item in modified_rows),
            encoding="utf-8",
        )
        with pytest.raises(ValueError, match=message):
            aws_pilot.score_run(output_dir, key_path)


def test_three_text_run_uses_full_deck_manual_pages_and_declared_matrix(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    pilot_dir, key = _pilot_inputs(tmp_path)
    _write_experiment(
        pilot_dir,
        kind="three_text",
        support_rows=[
            {"example_id": "q1", "support_page_ids": ["aws-p2"]},
            {"example_id": "q2", "support_page_ids": ["aws-p1"]},
        ],
    )
    retrieval_calls: list[str] = []

    def retrieve_only_first_page(**kwargs: Any) -> list[dict[str, str]]:
        retrieval_calls.append(kwargs["example"]["example_id"])
        return [{"chunk_id": "aws-p1"}]

    monkeypatch.setattr(aws_pilot, "retrieve_chunks", retrieve_only_first_page)
    model = FakeChatModel()
    output_dir = tmp_path / "three-text-run"
    aws_pilot.run_pilot(
        pilot_dir=pilot_dir,
        output_dir=output_dir,
        config=RuntimeConfig(chat_model="fake", llm_max_retries=1),
        chat_model=model,
    )

    rows = [
        json.loads(line)
        for line in (output_dir / "requests.jsonl").read_text().splitlines()
    ]
    assert len(rows) == len(key) * len(aws_pilot.TEXT_ARMS)
    assert set(retrieval_calls) == {"q1", "q2"}
    q1 = {row["arm"]: row for row in rows if row["example_id"] == "q1"}
    assert q1["no_retrieval"]["context_pages"] == []
    no_retrieval_prompt = q1["no_retrieval"]["messages"][1]["content"]
    assert "Example ID:" not in no_retrieval_prompt
    assert "Allowed citation page IDs: []" in no_retrieval_prompt
    assert "Question:\nWhich database supports global DynamoDB access?" in (
        no_retrieval_prompt
    )
    assert "A: Amazon SQS\nB: DynamoDB global tables\nC: Amazon Aurora" in (
        no_retrieval_prompt
    )
    assert [page["page_id"] for page in q1["keyword_text"]["context_pages"]] == [
        "aws-p1"
    ]
    assert (
        'Allowed citation page IDs: ["aws-p1"]'
        in q1["keyword_text"]["messages"][1]["content"]
    )
    assert (
        "SOURCE page_id=aws-p1; original_page=101\n"
        in q1["keyword_text"]["messages"][1]["content"]
    )
    assert [page["page_id"] for page in q1["manual_text"]["context_pages"]] == [
        "aws-p2"
    ]
    assert "Amazon SQS FIFO queues" in q1["manual_text"]["messages"][1]["content"]
    assert all(row["messages"][0]["content"] == aws_pilot.SYSTEM_PROMPT for row in rows)
    assert model.call_options == [{"max_tokens": aws_pilot.MAX_OUTPUT_TOKENS}] * len(
        rows
    )
    manifest = json.loads((output_dir / "manifest.json").read_text())
    assert manifest["schema_version"] == 3
    assert manifest["experiment"]["kind"] == "three_text"
    assert manifest["arms"] == list(aws_pilot.TEXT_ARMS)

    key_path = pilot_dir / "evaluation/answer-key.jsonl"
    _write_jsonl(key_path, key)
    metrics = aws_pilot.score_run(output_dir, key_path)
    assert set(metrics["arms"]) == set(aws_pilot.TEXT_ARMS)


def test_test_split_tokenizer_changes_only_keyword_retrieval(
    tmp_path: Path,
) -> None:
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
    question = {
        "example_id": "q1",
        "question_text": "What does Amazon S3 storage do?",
        "choices": [{"id": "A", "text": "Yes"}, {"id": "B", "text": "No"}],
    }
    contexts: dict[str, list[dict[str, Any]]] = {}
    prompts: dict[str, dict[str, str]] = {}
    for tokenizer in ("whitespace", "alphanumeric_stopwords"):
        pilot_dir, _ = _pilot_inputs(tmp_path / tokenizer)
        _write_jsonl(pilot_dir / "corpus/pages.jsonl", pages)
        _write_jsonl(pilot_dir / "questions.jsonl", [question])
        _write_experiment(
            pilot_dir,
            kind="three_text",
            split="test",
            tokenizer=tokenizer,
            support_rows=[{"example_id": "q1", "support_page_ids": ["aws-p3"]}],
        )
        run_dir = tmp_path / f"run-{tokenizer}"
        aws_pilot.run_pilot(
            pilot_dir=pilot_dir,
            output_dir=run_dir,
            config=RuntimeConfig(chat_model="fake", llm_max_retries=1),
            chat_model=FakeChatModel(),
        )
        manifest = json.loads((run_dir / "manifest.json").read_text())
        assert manifest["experiment"]["split"] == "test"
        assert manifest["experiment"]["tokenizer"] == tokenizer
        requests = [
            json.loads(line)
            for line in (run_dir / "requests.jsonl").read_text().splitlines()
        ]
        by_arm = {request["arm"]: request for request in requests}
        contexts[tokenizer] = by_arm["keyword_text"]["context_pages"]
        prompts[tokenizer] = {
            arm: by_arm[arm]["prompt_sha256"] for arm in ("no_retrieval", "manual_text")
        }

    assert contexts["whitespace"][0]["page_id"] == "aws-p1"
    assert contexts["alphanumeric_stopwords"][0]["page_id"] == "aws-p2"
    assert prompts["whitespace"] == prompts["alphanumeric_stopwords"]


def test_image_pair_sends_saved_png_data_and_keeps_paired_text_identical(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    pilot_dir, image_bytes = _image_bundle(tmp_path)
    config = RuntimeConfig(chat_model="vision/model", llm_max_retries=1)
    model = FakeImageChatModel()
    output_dir = tmp_path / "image-run"
    aws_pilot.run_pilot(
        pilot_dir=pilot_dir,
        output_dir=output_dir,
        config=config,
        chat_model=model,
    )

    requests = [
        json.loads(line)
        for line in (output_dir / "requests.jsonl").read_text().splitlines()
    ]
    assert len(requests) == 4
    assert [row["arm"] for row in requests] == [
        "manual_text",
        "manual_text_images",
        "manual_text_images",
        "manual_text",
    ]
    for example_id in ("q1", "q2"):
        pair = {row["arm"]: row for row in requests if row["example_id"] == example_id}
        text_request = pair["manual_text"]
        image_request = pair["manual_text_images"]
        text_prompt = text_request["messages"][1]["content"]
        image_blocks = image_request["messages"][1]["content"]
        assert image_blocks[0] == {"type": "text", "text": text_prompt}
        assert image_request["context_pages"] == text_request["context_pages"]
        assert image_request["choices"] == text_request["choices"]
        assert image_request["messages"][0] == text_request["messages"][0]
        selected_image = "aws-p2"
        assert image_request["image_metadata"][0]["page_id"] == selected_image
        assert len(image_request["image_metadata"]) == 1
        assert image_blocks[1]["text"] == (
            f"Source image: SOURCE page_id={selected_image}; original_page=202"
        )
        image_block = image_blocks[2]
        decoded = base64.b64decode(
            image_block["image_url"]["url"].removeprefix("data:image/png;base64,"),
            validate=True,
        )
        assert decoded == image_bytes[selected_image]
        assert (
            hashlib.sha256(decoded).hexdigest()
            == image_request["image_metadata"][0]["sha256"]
        )
        assert image_request["image_metadata"][0]["byte_count"] == len(decoded)
    assert model.call_options == [{"max_tokens": aws_pilot.MAX_OUTPUT_TOKENS}] * 4
    assert all(len(messages[1].content) >= 3 for messages in model.calls)
    progress = capsys.readouterr().out
    assert "data:image/png;base64," not in progress

    original_hash = next(
        row["prompt_sha256"]
        for row in requests
        if row["example_id"] == "q1" and row["arm"] == "manual_text_images"
    )
    changed = image_bytes["aws-p2"] + b" changed"
    (pilot_dir / "images/aws-p2.png").write_bytes(changed)
    image_rows = [
        json.loads(line)
        for line in (pilot_dir / "source-images.jsonl").read_text().splitlines()
    ]
    for row in image_rows:
        if row["page_id"] == "aws-p2":
            row["sha256"] = hashlib.sha256(changed).hexdigest()
    _write_jsonl(pilot_dir / "source-images.jsonl", image_rows)
    changed_run = tmp_path / "image-run-changed"
    aws_pilot.run_pilot(
        pilot_dir=pilot_dir,
        output_dir=changed_run,
        config=config,
        chat_model=FakeImageChatModel(),
    )
    changed_requests = [
        json.loads(line)
        for line in (changed_run / "requests.jsonl").read_text().splitlines()
    ]
    changed_hash = next(
        row["prompt_sha256"]
        for row in changed_requests
        if row["example_id"] == "q1" and row["arm"] == "manual_text_images"
    )
    assert original_hash != changed_hash


@pytest.mark.parametrize(
    ("support_rows", "message"),
    [
        (
            [
                {"example_id": "q1", "support_page_ids": ["aws-p1"]},
                {"example_id": "q3", "support_page_ids": ["aws-p2"]},
            ],
            "support-inputs.jsonl must select",
        ),
        (
            [
                {"example_id": "q1", "support_page_ids": ["aws-p1"]},
                {"example_id": "q1", "support_page_ids": ["aws-p2"]},
            ],
            "support-inputs.jsonl must select",
        ),
        (
            [
                {"example_id": "q1", "support_page_ids": ["aws-p1"]},
                {"example_id": "q2", "support_page_ids": ["unknown-page"]},
            ],
            "unknown page IDs",
        ),
    ],
)
def test_bad_support_selectors_fail_before_model_calls(
    tmp_path: Path,
    support_rows: list[dict[str, Any]],
    message: str,
) -> None:
    pilot_dir, _ = _pilot_inputs(tmp_path)
    _write_experiment(pilot_dir, kind="three_text", support_rows=support_rows)
    model = FakeChatModel()
    with pytest.raises(ValueError, match=message):
        aws_pilot.run_pilot(
            pilot_dir=pilot_dir,
            output_dir=tmp_path / "bad-run",
            config=RuntimeConfig(chat_model="fake", llm_max_retries=1),
            chat_model=model,
        )
    assert model.calls == []


def test_selector_key_fields_are_rejected_before_model_calls(tmp_path: Path) -> None:
    pilot_dir, _ = _pilot_inputs(tmp_path)
    _write_experiment(
        pilot_dir,
        kind="three_text",
        support_rows=[
            {
                "example_id": "q1",
                "support_page_ids": ["aws-p1"],
                "course_key_choice_ids": ["B"],
            },
            {"example_id": "q2", "support_page_ids": ["aws-p2"]},
        ],
    )
    model = FakeChatModel()
    with pytest.raises(ValueError, match="invalid SupportInput"):
        aws_pilot.run_pilot(
            pilot_dir=pilot_dir,
            output_dir=tmp_path / "bad-run",
            config=RuntimeConfig(chat_model="fake", llm_max_retries=1),
            chat_model=model,
        )
    assert model.calls == []


def test_malformed_request_errors_do_not_echo_image_data(tmp_path: Path) -> None:
    pilot_dir, _ = _image_bundle(tmp_path)
    model = FakeImageChatModel()
    output_dir = tmp_path / "image-run"
    aws_pilot.run_pilot(
        pilot_dir=pilot_dir,
        output_dir=output_dir,
        config=RuntimeConfig(chat_model="vision/model", llm_max_retries=1),
        chat_model=model,
    )
    request_path = output_dir / "requests.jsonl"
    payload = json.loads(request_path.read_text().splitlines()[1])
    payload["messages"][1]["content"][2]["image_url"]["url"] = {
        "private-data": "data:image/png;base64,secret-image-payload"
    }
    request_path.write_text(json.dumps(payload) + "\n", encoding="utf-8")
    with pytest.raises(ValueError) as error:
        aws_pilot._read_jsonl(request_path, aws_pilot.PilotRequest)
    assert "secret-image-payload" not in str(error.value)


def test_image_bundle_preflight_rejects_model_path_hash_and_association_errors(
    tmp_path: Path,
) -> None:
    mutations = ("model", "path", "image_hash", "source_hash", "missing_image")
    for mutation in mutations:
        case_dir = tmp_path / mutation
        pilot_dir, _ = _image_bundle(case_dir)
        model_name = "wrong/model" if mutation == "model" else "vision/model"
        image_rows = [
            json.loads(line)
            for line in (pilot_dir / "source-images.jsonl").read_text().splitlines()
        ]
        if mutation == "path":
            image_rows[0]["path"] = "../outside.png"
        elif mutation == "image_hash":
            image_rows[0]["sha256"] = "0" * 64
        elif mutation == "source_hash":
            image_rows[0]["source_sha256"] = "0" * 64
        elif mutation == "missing_image":
            image_rows = []
        if mutation != "model":
            _write_jsonl(pilot_dir / "source-images.jsonl", image_rows)
        model = FakeImageChatModel()
        with pytest.raises(ValueError):
            aws_pilot.run_pilot(
                pilot_dir=pilot_dir,
                output_dir=case_dir / "bad-run",
                config=RuntimeConfig(chat_model=model_name, llm_max_retries=1),
                chat_model=model,
            )
        assert model.calls == []


def test_schema3_manifest_rejects_version_prompt_and_arm_mismatches(
    tmp_path: Path,
) -> None:
    pilot_dir, key = _pilot_inputs(tmp_path)
    output_dir = tmp_path / "legacy-run"
    aws_pilot.run_pilot(
        pilot_dir=pilot_dir,
        output_dir=output_dir,
        config=RuntimeConfig(chat_model="fake", llm_max_retries=1),
        chat_model=FakeChatModel(),
    )
    manifest_path = output_dir / "manifest.json"
    manifest = json.loads(manifest_path.read_text())
    key_path = pilot_dir / "evaluation/answer-key.jsonl"
    _write_jsonl(key_path, key)
    for changed, message in (
        ({**manifest, "schema_version": 9}, "unsupported or invalid"),
        ({**manifest, "schema_version": 2}, "system prompt hash mismatch"),
        ({**manifest, "system_prompt_sha256": "0" * 64}, "system prompt hash mismatch"),
        ({**manifest, "arms": list(aws_pilot.TEXT_ARMS)}, "arms do not match"),
        (
            {key: value for key, value in manifest.items() if key != "arms"},
            "arms do not match",
        ),
    ):
        manifest_path.write_text(json.dumps(changed) + "\n", encoding="utf-8")
        with pytest.raises(ValueError, match=message):
            aws_pilot.score_run(output_dir, key_path)


def test_schema1_and_schema2_runs_load_with_frozen_prompts(tmp_path: Path) -> None:
    schema1_pilot, _ = _pilot_inputs(tmp_path / "schema1")
    schema1_run = tmp_path / "schema1-run"
    aws_pilot.run_pilot(
        pilot_dir=schema1_pilot,
        output_dir=schema1_run,
        config=RuntimeConfig(chat_model="fake", llm_max_retries=1),
        chat_model=FakeChatModel(),
    )
    _rewrite_run_to_schema12(schema1_run, 1)

    schema2_text_pilot, _ = _pilot_inputs(tmp_path / "schema2-text")
    _write_experiment(
        schema2_text_pilot,
        kind="three_text",
        support_rows=[
            {"example_id": "q1", "support_page_ids": ["aws-p1"]},
            {"example_id": "q2", "support_page_ids": ["aws-p2"]},
        ],
    )
    schema2_text_run = tmp_path / "schema2-text-run"
    aws_pilot.run_pilot(
        pilot_dir=schema2_text_pilot,
        output_dir=schema2_text_run,
        config=RuntimeConfig(chat_model="fake", llm_max_retries=1),
        chat_model=FakeChatModel(),
    )
    _rewrite_run_to_schema12(schema2_text_run, 2)

    schema2_image_pilot, _ = _image_bundle(tmp_path / "schema2-image")
    schema2_image_run = tmp_path / "schema2-image-run"
    aws_pilot.run_pilot(
        pilot_dir=schema2_image_pilot,
        output_dir=schema2_image_run,
        config=RuntimeConfig(chat_model="vision/model", llm_max_retries=1),
        chat_model=FakeImageChatModel(),
    )
    _rewrite_run_to_schema12(schema2_image_run, 2)

    historical_runs = (
        (schema1_run, 1, aws_pilot.LEGACY_ARMS),
        (schema2_text_run, 2, aws_pilot.TEXT_ARMS),
        (schema2_image_run, 2, aws_pilot.IMAGE_ARMS),
    )
    for run_dir, schema_version, expected_arms in historical_runs:
        manifest = json.loads((run_dir / "manifest.json").read_text())
        requests, results, arms = aws_pilot._load_run(run_dir)

        assert manifest["schema_version"] == schema_version
        assert arms == expected_arms
        assert len(results) == len(requests)
        assert all(
            request.messages[0].content == _FROZEN_SCHEMA12_SYSTEM_PROMPT
            for request in requests
        )
        for request in requests:
            content = request.messages[1].content
            if isinstance(content, str):
                prompt = content
            else:
                assert isinstance(content[0], aws_pilot.TextBlock)
                prompt = content[0].text
            assert prompt.startswith("Example ID:")
            if request.arm == "manual_text_images":
                assert isinstance(content, list)
                assert isinstance(content[1], aws_pilot.TextBlock)
                assert content[1].text.startswith("Source image: [page_id=")


def test_request_matrix_uses_source_questions_and_metrics_keep_both_denominators(
    tmp_path: Path,
) -> None:
    pilot_dir, key = _pilot_inputs(tmp_path)
    output_dir = tmp_path / "run"
    aws_pilot.run_pilot(
        pilot_dir=pilot_dir,
        output_dir=output_dir,
        config=RuntimeConfig(chat_model="fake", llm_max_retries=1),
        chat_model=FakeChatModel(),
    )
    key_path = pilot_dir / "evaluation/answer-key.jsonl"
    _write_jsonl(key_path, key)
    metrics = aws_pilot.score_run(output_dir, key_path)
    no_retrieval = metrics["arms"]["no_retrieval"]
    assert no_retrieval["valid_outputs"] == 1
    assert no_retrieval["output_validity_rate"] == 0.5
    assert no_retrieval["key_agreement_among_valid_numerator"] == 1
    assert no_retrieval["key_agreement_among_valid_denominator"] == 1
    assert no_retrieval["key_agreement_among_valid_rate"] == 1.0

    results_path = output_dir / "results.jsonl"
    result_rows = [json.loads(line) for line in results_path.read_text().splitlines()]
    invalid = next(
        row
        for row in result_rows
        if row["example_id"] == "q1" and row["arm"] == "no_retrieval"
    )
    invalid["raw_content"] = json.dumps(
        {"selected_choice_ids": ["Z"], "rationale": "invalid", "citations": []}
    )
    _write_jsonl(results_path, result_rows)
    all_invalid = aws_pilot.score_run(output_dir, key_path)["arms"]["no_retrieval"]
    assert all_invalid["valid_outputs"] == 0
    assert all_invalid["key_agreement_among_valid_denominator"] == 0
    assert all_invalid["key_agreement_among_valid_rate"] is None

    request_path = output_dir / "requests.jsonl"
    request_rows = [json.loads(line) for line in request_path.read_text().splitlines()]
    request_rows = [row for row in request_rows if row["example_id"] == "q1"]
    _write_jsonl(request_path, request_rows)
    manifest_path = output_dir / "manifest.json"
    manifest = json.loads(manifest_path.read_text())
    manifest["counts"]["requests"] = len(request_rows)
    manifest["request_order"] = manifest["request_order"][:1]
    manifest["requests_sha256"] = aws_pilot.file_sha256(request_path)
    manifest_path.write_text(json.dumps(manifest) + "\n", encoding="utf-8")
    with pytest.raises(ValueError, match="incomplete request matrix"):
        aws_pilot.score_run(output_dir, key_path)


def test_request_and_result_matrix_rejects_declared_shape_and_order_edits(
    tmp_path: Path,
) -> None:
    pilot_dir, key = _pilot_inputs(tmp_path)
    output_dir = tmp_path / "run"
    aws_pilot.run_pilot(
        pilot_dir=pilot_dir,
        output_dir=output_dir,
        config=RuntimeConfig(chat_model="fake", llm_max_retries=1),
        chat_model=FakeChatModel(),
    )
    key_path = pilot_dir / "evaluation/answer-key.jsonl"
    _write_jsonl(key_path, key)
    manifest_path = output_dir / "manifest.json"
    requests_path = output_dir / "requests.jsonl"
    results_path = output_dir / "results.jsonl"
    base_manifest = json.loads(manifest_path.read_text())
    base_requests = [
        json.loads(line) for line in requests_path.read_text().splitlines()
    ]
    base_results = [json.loads(line) for line in results_path.read_text().splitlines()]

    cases: list[
        tuple[str, dict[str, Any], list[dict[str, Any]], list[dict[str, Any]], str]
    ] = []
    missing = base_requests[:-1]
    missing_manifest = json.loads(json.dumps(base_manifest))
    missing_manifest["counts"]["requests"] = len(missing)
    missing_manifest["requests_sha256"] = ""
    cases.append(
        (
            "missing arm",
            missing_manifest,
            missing,
            base_results,
            "incomplete request matrix",
        )
    )
    extra = [*base_requests, {**base_requests[0], "arm": "manual_text"}]
    extra_manifest = json.loads(json.dumps(base_manifest))
    extra_manifest["counts"]["requests"] = len(extra)
    cases.append(
        (
            "extra arm",
            extra_manifest,
            extra,
            base_results,
            "outside declared experiment matrix",
        )
    )
    duplicate = [*base_requests, base_requests[0]]
    duplicate_manifest = json.loads(json.dumps(base_manifest))
    duplicate_manifest["counts"]["requests"] = len(duplicate)
    cases.append(
        (
            "duplicate request",
            duplicate_manifest,
            duplicate,
            base_results,
            "duplicate request row",
        )
    )
    changed_arms = json.loads(json.dumps(base_manifest))
    changed_arms["arms"] = ["manual_text"]
    cases.append(
        ("changed arms", changed_arms, base_requests, base_results, "arms do not match")
    )
    wrong_count = json.loads(json.dumps(base_manifest))
    wrong_count["counts"]["requests"] += 1
    cases.append(
        (
            "wrong count",
            wrong_count,
            base_requests,
            base_results,
            "request count mismatch",
        )
    )
    wrong_order = [*base_requests]
    wrong_order[0], wrong_order[1] = wrong_order[1], wrong_order[0]
    cases.append(
        (
            "wrong order",
            base_manifest,
            wrong_order,
            base_results,
            "requests.jsonl order mismatch",
        )
    )
    wrong_system = json.loads(json.dumps(base_requests))
    wrong_system[0]["messages"][0]["content"] = "tampered system prompt"
    wrong_system[0]["prompt_sha256"] = aws_pilot._prompt_hash(
        [
            aws_pilot.PromptMessage.model_validate(message)
            for message in wrong_system[0]["messages"]
        ]
    )
    cases.append(
        (
            "wrong system prompt",
            base_manifest,
            wrong_system,
            base_results,
            "request system prompt mismatch",
        )
    )
    wrong_human = json.loads(json.dumps(base_requests))
    wrong_human[0]["messages"][1]["content"] += " tampered"
    wrong_human[0]["prompt_sha256"] = aws_pilot._prompt_hash(
        [
            aws_pilot.PromptMessage.model_validate(message)
            for message in wrong_human[0]["messages"]
        ]
    )
    cases.append(
        (
            "wrong human prompt",
            base_manifest,
            wrong_human,
            base_results,
            "request prompt content mismatch",
        )
    )
    wrong_result = [*base_results]
    wrong_result[0] = {**wrong_result[0], "prompt_sha256": "0" * 64}
    cases.append(
        (
            "result hash",
            base_manifest,
            base_requests,
            wrong_result,
            "result prompt hash mismatch",
        )
    )

    for _name, original_manifest, request_rows, result_rows, message in cases:
        manifest = json.loads(json.dumps(original_manifest))
        _write_jsonl(requests_path, request_rows)
        manifest["requests_sha256"] = aws_pilot.file_sha256(requests_path)
        manifest_path.write_text(json.dumps(manifest) + "\n", encoding="utf-8")
        _write_jsonl(results_path, result_rows)
        with pytest.raises(ValueError, match=message):
            aws_pilot.score_run(output_dir, key_path)

    _write_jsonl(requests_path, base_requests)
    _write_jsonl(results_path, base_results)
    manifest_path.write_text(json.dumps(base_manifest) + "\n", encoding="utf-8")
