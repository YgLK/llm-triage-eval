from __future__ import annotations

import argparse
import asyncio
import base64
import hashlib
import json
import re
import sys
import time
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from functools import partial
from pathlib import Path
from typing import (
    TYPE_CHECKING,
    Annotated,
    Any,
    Literal,
    Never,
    Self,
    TypedDict,
    TypeVar,
    cast,
)

from langchain_community.retrievers import BM25Retriever
from langchain_core.messages import HumanMessage, SystemMessage
from langsmith.run_helpers import tracing_context
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    TypeAdapter,
    ValidationError,
    model_validator,
)

from llm_triage_eval.config.settings import Settings
from llm_triage_eval.evaluation.metadata import file_sha256, read_git_state
from llm_triage_eval.providers import Provider, build_chat_model, chat_provider
from llm_triage_eval.retrieval.retrieve import (
    _normalize_tokens,
    build_keyword_retriever,
    retrieve_chunks,
)
from llm_triage_eval.runtime.llm_policy import ainvoke_with_retry

if TYPE_CHECKING:
    from collections.abc import Sequence

    from llm_triage_eval.config.runtime import RuntimeConfig
    from llm_triage_eval.types import ChunkRecord

Arm = Literal["no_retrieval", "keyword_text", "manual_text", "manual_text_images"]
LEGACY_ARMS: tuple[Arm, ...] = ("no_retrieval", "keyword_text")
TEXT_ARMS: tuple[Arm, ...] = ("no_retrieval", "keyword_text", "manual_text")
IMAGE_ARMS: tuple[Arm, ...] = ("manual_text", "manual_text_images")
TOP_K = 5
MAX_OUTPUT_TOKENS = 4096
SCHEMA_VERSION = 3
_SHA256_PATTERN = r"^[0-9a-fA-F]{64}$"
_SCHEMA12_SYSTEM_PROMPT = """You answer AWS certification practice questions. Select the best answer using AWS knowledge even when the supplied evidence is incomplete. For multi-select questions, select every applicable choice. Cite only supplied evidence. Return exactly one JSON object, with no prose or code fences, using this schema:
{"selected_choice_ids":["A"],"rationale":"string","citations":[{"page_id":"string","quote":"verbatim text from that page"}]}
Use an empty citations array when no supplied text supports a citation. Do not invent page IDs or quotes."""
SYSTEM_PROMPT = f"""{_SCHEMA12_SYSTEM_PROMPT}

Copy citation page IDs exactly from the allowed citation page IDs in the question. Each quote must be a short, exact, contiguous excerpt from that source's supplied text; prefer 200 characters or fewer. Keep its words and punctuation unchanged. Do not paraphrase, join fragments or pages, add ellipses, or double-escape line breaks. Literal ellipses already in the source are allowed. Cite only excerpts that support an answer claim."""


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True, strict=True)


class Choice(StrictModel):
    id: str = Field(min_length=1)
    text: str = Field(min_length=1)


class PilotQuestion(StrictModel):
    example_id: str = Field(min_length=1)
    question_text: str = Field(min_length=1)
    choices: list[Choice] = Field(min_length=1)

    @model_validator(mode="after")
    def unique_choice_ids(self) -> Self:
        ids = [choice.id for choice in self.choices]
        if len(ids) != len(set(ids)):
            raise ValueError("choice IDs must be unique")
        return self


class PilotPage(StrictModel):
    page_id: str = Field(min_length=1)
    sample_page_number: int = Field(gt=0)
    original_page_number: int = Field(gt=0)
    source_sha256: str
    text: str = Field(min_length=1)


class ContextPage(TypedDict):
    page_id: str
    sample_page_number: int
    original_page_number: int
    text: str


class TextBlock(StrictModel):
    type: Literal["text"]
    text: str


class ImageUrl(StrictModel):
    url: str


class ImageBlock(StrictModel):
    type: Literal["image_url"]
    image_url: ImageUrl


PromptBlock = TextBlock | ImageBlock


class PromptMessage(StrictModel):
    role: Literal["system", "human"]
    content: str | list[PromptBlock]


class ImageMetadata(StrictModel):
    page_id: str
    source_sha256: str = Field(pattern=_SHA256_PATTERN)
    sha256: str = Field(pattern=_SHA256_PATTERN)
    byte_count: int = Field(gt=0)
    original_page_number: int = Field(gt=0)


class PilotRequest(StrictModel):
    example_id: str
    arm: Arm
    offered_choice_ids: list[str]
    question_text: str
    choices: list[Choice]
    context_pages: list[ContextPage]
    messages: list[PromptMessage] = Field(min_length=2, max_length=2)
    image_metadata: list[ImageMetadata] = Field(default_factory=list)
    prompt_sha256: str


class SupportInput(StrictModel):
    example_id: str = Field(min_length=1)
    support_page_ids: list[str] = Field(min_length=1)

    @model_validator(mode="after")
    def unique_support_page_ids(self) -> Self:
        if len(self.support_page_ids) != len(set(self.support_page_ids)):
            raise ValueError("support page IDs must be unique")
        return self


class SourceImage(StrictModel):
    page_id: str = Field(min_length=1)
    path: str = Field(min_length=1)
    sha256: str = Field(pattern=_SHA256_PATTERN)
    source_sha256: str = Field(pattern=_SHA256_PATTERN)


class ThreeTextExperiment(StrictModel):
    kind: Literal["three_text"]
    split: Literal["development", "test"]
    tokenizer: Literal["whitespace", "alphanumeric_stopwords"] = "whitespace"
    questions_sha256: str = Field(pattern=_SHA256_PATTERN)


class SourceImageExperiment(StrictModel):
    kind: Literal["source_image_pair"]
    split: Literal["development"]
    questions_sha256: str = Field(pattern=_SHA256_PATTERN)
    verified_image_model: str = Field(min_length=1)
    capability_evidence: str = Field(min_length=1)


ExperimentDescriptor = Annotated[
    ThreeTextExperiment | SourceImageExperiment, Field(discriminator="kind")
]
_EXPERIMENT_ADAPTER = TypeAdapter(ExperimentDescriptor)


class LegacyExperiment(StrictModel):
    kind: Literal["legacy"]


Experiment = LegacyExperiment | ThreeTextExperiment | SourceImageExperiment


@dataclass(frozen=True)
class _PreparedSourceImage:
    page_id: str
    content: bytes
    sha256: str
    source_sha256: str


@dataclass(frozen=True)
class PreparedExperiment:
    experiment: Experiment
    arms: tuple[Arm, ...]
    requests: list[PilotRequest]
    request_order: list[dict[str, Any]]
    inputs: dict[str, dict[str, str]]
    page_count: int
    question_count: int


class AnswerCitation(StrictModel):
    page_id: str
    quote: str


class PilotAnswer(StrictModel):
    selected_choice_ids: list[str]
    rationale: str
    citations: list[AnswerCitation]


class AnswerKey(StrictModel):
    model_config = ConfigDict(extra="ignore", strict=True)

    example_id: str = Field(min_length=1)
    course_key_choice_ids: list[str] = Field(min_length=1)
    support_original_pages: list[int] = Field(min_length=1)
    support_subset_page_numbers: list[int] = Field(min_length=1)


ModelT = TypeVar("ModelT", bound=BaseModel)


def _reject_duplicate_pairs(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    values: dict[str, Any] = {}
    for key, value in pairs:
        if key in values:
            raise ValueError(f"duplicate JSON field: {key}")
        values[key] = value
    return values


def _reject_constant(value: str) -> Never:
    raise ValueError(f"invalid JSON constant: {value}")


def _read_jsonl(path: Path, model: type[ModelT]) -> list[ModelT]:
    rows: list[ModelT] = []
    with path.open(encoding="utf-8") as handle:
        for line_number, line in enumerate(handle, start=1):
            if not line.strip():
                continue
            try:
                payload = json.loads(
                    line,
                    object_pairs_hook=_reject_duplicate_pairs,
                    parse_constant=_reject_constant,
                )
                rows.append(model.model_validate(payload))
            except (json.JSONDecodeError, ValidationError, ValueError) as exc:
                raise ValueError(
                    f"{path}:{line_number}: invalid {model.__name__}: {exc}"
                ) from exc
    return rows


def _read_json(path: Path) -> Any:
    try:
        return json.loads(
            path.read_text(encoding="utf-8"),
            object_pairs_hook=_reject_duplicate_pairs,
            parse_constant=_reject_constant,
        )
    except (json.JSONDecodeError, ValueError) as exc:
        raise ValueError(f"{path}: invalid JSON: {exc}") from exc


def _write_json(path: Path, value: Any) -> None:
    path.write_text(
        json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )


def _write_jsonl(path: Path, rows: Sequence[BaseModel | dict[str, Any]]) -> None:
    with path.open("w", encoding="utf-8") as handle:
        for row in rows:
            value = row.model_dump(mode="json") if isinstance(row, BaseModel) else row
            handle.write(json.dumps(value, ensure_ascii=False) + "\n")


def _chunks(pages: list[PilotPage]) -> list[ChunkRecord]:
    return [
        {
            "chunk_id": page.page_id,
            "domain": "aws_pilot",
            "doc_id": page.page_id,
            "doc_title": f"AWS slide page {page.sample_page_number}",
            "section_id": page.page_id,
            "section_title": f"Original page {page.original_page_number}",
            "parent_titles": [],
            "subchunk_index": 0,
            "text": page.text,
            "span_ids": [page.page_id],
            "token_count": len(page.text.split()),
            "start_sec": None,
            "end_sec": None,
        }
        for page in pages
    ]


def _query(question: PilotQuestion) -> str:
    return "\n".join(
        [question.question_text, *(choice.text for choice in question.choices)]
    )


def _context_page(page: PilotPage) -> ContextPage:
    return {
        "page_id": page.page_id,
        "sample_page_number": page.sample_page_number,
        "original_page_number": page.original_page_number,
        "text": page.text,
    }


def _user_prompt_schema12(question: PilotQuestion, pages: list[ContextPage]) -> str:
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


def _user_prompt(question: PilotQuestion, pages: list[ContextPage]) -> str:
    choices = "\n".join(f"{choice.id}: {choice.text}" for choice in question.choices)
    allowed_page_ids = json.dumps(
        [page["page_id"] for page in pages], ensure_ascii=False
    )
    evidence = "\n\n".join(
        f"SOURCE page_id={page['page_id']}; original_page={page['original_page_number']}\n{page['text']}"
        for page in pages
    )
    return (
        f"Allowed citation page IDs: {allowed_page_ids}\n\n"
        f"Question:\n{question.question_text}\n\n"
        f"Choices:\n{choices}\n\nEvidence:\n{evidence}"
    )


def _system_prompt_for_schema(schema_version: int) -> str:
    if schema_version in {1, 2}:
        return _SCHEMA12_SYSTEM_PROMPT
    if schema_version == SCHEMA_VERSION:
        return SYSTEM_PROMPT
    raise ValueError("unsupported or invalid run manifest")


def _user_prompt_for_schema(
    schema_version: int, question: PilotQuestion, pages: list[ContextPage]
) -> str:
    if schema_version in {1, 2}:
        return _user_prompt_schema12(question, pages)
    if schema_version == SCHEMA_VERSION:
        return _user_prompt(question, pages)
    raise ValueError("unsupported or invalid run manifest")


def _prompt_hash(messages: list[PromptMessage]) -> str:
    serialized = json.dumps(
        [message.model_dump(mode="json") for message in messages],
        ensure_ascii=False,
        separators=(",", ":"),
    )
    return hashlib.sha256(serialized.encode("utf-8")).hexdigest()


def _arms_for_experiment(experiment: Experiment) -> tuple[Arm, ...]:
    if isinstance(experiment, LegacyExperiment):
        return LEGACY_ARMS
    if isinstance(experiment, ThreeTextExperiment):
        return TEXT_ARMS
    return IMAGE_ARMS


def build_requests(
    pages: list[PilotPage],
    questions: list[PilotQuestion],
    config: RuntimeConfig,
    *,
    supports: list[SupportInput],
    experiment: Experiment,
    images: tuple[_PreparedSourceImage, ...] = (),
) -> tuple[list[PilotRequest], list[dict[str, Any]]]:
    if not pages or not questions:
        raise ValueError("AWS pilot requires at least one page and one question")
    for label, values in (
        ("page_id", [page.page_id for page in pages]),
        ("sample_page_number", [page.sample_page_number for page in pages]),
        ("original_page_number", [page.original_page_number for page in pages]),
        ("example_id", [question.example_id for question in questions]),
    ):
        if len(values) != len(set(values)):
            raise ValueError(f"duplicate {label} in pilot inputs")
    by_page_id = {page.page_id: page for page in pages}
    arms = _arms_for_experiment(experiment)
    supports_by_id = {
        support.example_id: support.support_page_ids for support in supports
    }
    images_by_id = {image.page_id: image for image in images}
    retrieval_config = None
    retriever = None
    if not isinstance(experiment, SourceImageExperiment):
        retrieval_config = replace(
            config,
            retrieval_top_k=TOP_K,
            retrieval_candidate_k=TOP_K,
        )
        retriever = build_keyword_retriever(
            retrieval_config, chunk_records=_chunks(pages)
        )
        if (
            isinstance(experiment, ThreeTextExperiment)
            and experiment.tokenizer == "alphanumeric_stopwords"
        ):
            if retriever is None:
                raise ValueError("AWS pilot requires a keyword retriever")
            retriever = BM25Retriever.from_documents(
                retriever.docs,
                preprocess_func=partial(_normalize_tokens, drop_stopwords=True),
            )
            retriever.k = retrieval_config.retrieval_candidate_k
    requests: list[PilotRequest] = []
    order: list[dict[str, Any]] = []
    for index, question in enumerate(questions):
        context: list[ContextPage] = []
        if retriever is not None and retrieval_config is not None:
            hits = retrieve_chunks(
                example={"example_id": question.example_id, "domain": "aws_pilot"},
                keyword_retriever=cast("Any", retriever),
                config=retrieval_config,
                top_k=TOP_K,
                candidate_k=retrieval_config.retrieval_candidate_k,
                query=_query(question),
                domain="aws_pilot",
                retrieval_mode="keyword",
                rerank=False,
            )
            for hit in hits:
                page_id = hit.get("chunk_id")
                if page_id not in by_page_id:
                    raise ValueError(
                        f"retrieval returned unknown AWS page ID: {page_id}"
                    )
                page = by_page_id[page_id]
                context.append(_context_page(page))
        selected_pages = [
            _context_page(by_page_id[page_id])
            for page_id in supports_by_id.get(question.example_id, [])
        ]
        question_images = [
            images_by_id[page["page_id"]]
            for page in selected_pages
            if page["page_id"] in images_by_id
        ]
        run_order = arms if index % 2 == 0 else tuple(reversed(arms))
        order.append({"example_id": question.example_id, "arms": list(run_order)})
        for arm in run_order:
            context_pages = (
                context
                if arm == "keyword_text"
                else selected_pages
                if arm in {"manual_text", "manual_text_images"}
                else []
            )
            human_prompt = _user_prompt(question, context_pages)
            human_content: str | list[PromptBlock] = human_prompt
            image_metadata: list[ImageMetadata] = []
            if arm == "manual_text_images":
                blocks: list[PromptBlock] = [TextBlock(type="text", text=human_prompt)]
                for image in question_images:
                    page = by_page_id[image.page_id]
                    blocks.extend(
                        [
                            TextBlock(
                                type="text",
                                text=(
                                    "Source image: SOURCE page_id="
                                    f"{page.page_id}; original_page={page.original_page_number}"
                                ),
                            ),
                            ImageBlock(
                                type="image_url",
                                image_url=ImageUrl(
                                    url="data:image/png;base64,"
                                    + base64.b64encode(image.content).decode("ascii")
                                ),
                            ),
                        ]
                    )
                    image_metadata.append(
                        ImageMetadata(
                            page_id=page.page_id,
                            source_sha256=image.source_sha256,
                            sha256=image.sha256,
                            byte_count=len(image.content),
                            original_page_number=page.original_page_number,
                        )
                    )
                human_content = blocks
            messages = [
                PromptMessage(role="system", content=SYSTEM_PROMPT),
                PromptMessage(role="human", content=human_content),
            ]
            requests.append(
                PilotRequest(
                    example_id=question.example_id,
                    arm=arm,
                    offered_choice_ids=[choice.id for choice in question.choices],
                    question_text=question.question_text,
                    choices=question.choices,
                    context_pages=context_pages,
                    messages=messages,
                    image_metadata=image_metadata,
                    prompt_sha256=_prompt_hash(messages),
                )
            )
    return requests, order


def _read_experiment_descriptor(path: Path) -> ExperimentDescriptor:
    try:
        return _EXPERIMENT_ADAPTER.validate_python(_read_json(path))
    except ValidationError as exc:
        raise ValueError(f"{path}: invalid experiment descriptor") from exc


def _read_support_inputs(
    path: Path, questions: list[PilotQuestion], pages: list[PilotPage]
) -> list[SupportInput]:
    if not path.is_file():
        raise ValueError("experiment requires support-inputs.jsonl")
    supports = _read_jsonl(path, SupportInput)
    question_ids = [question.example_id for question in questions]
    support_ids = [support.example_id for support in supports]
    if len(support_ids) != len(set(support_ids)) or set(support_ids) != set(
        question_ids
    ):
        raise ValueError("support-inputs.jsonl must select every question exactly once")
    page_ids = {page.page_id for page in pages}
    for support in supports:
        unknown = set(support.support_page_ids) - page_ids
        if unknown:
            raise ValueError(
                f"support input has unknown page IDs for {support.example_id}: {sorted(unknown)}"
            )
    return supports


def _read_prepared_images(
    pilot_dir: Path,
    path: Path,
    supports: list[SupportInput],
    pages: list[PilotPage],
) -> tuple[_PreparedSourceImage, ...]:
    if not path.is_file():
        raise ValueError("source_image_pair requires source-images.jsonl")
    records = _read_jsonl(path, SourceImage)
    image_ids = [image.page_id for image in records]
    if len(image_ids) != len(set(image_ids)):
        raise ValueError("source-images.jsonl contains duplicate page IDs")
    selected_ids = {
        page_id for support in supports for page_id in support.support_page_ids
    }
    page_by_id = {page.page_id: page for page in pages}
    prepared: list[_PreparedSourceImage] = []
    for image in records:
        if image.page_id not in selected_ids:
            raise ValueError(f"source image is not selected support: {image.page_id}")
        page = page_by_id[image.page_id]
        if image.source_sha256.lower() != page.source_sha256.lower():
            raise ValueError(f"source image provenance mismatch: {image.page_id}")
        relative_path = Path(image.path)
        if (
            relative_path.is_absolute()
            or ".." in relative_path.parts
            or relative_path.suffix != ".png"
            or relative_path.as_posix() != image.path
        ):
            raise ValueError(f"invalid source image path: {image.path}")
        image_path = (pilot_dir / relative_path).resolve(strict=True)
        try:
            image_path.relative_to(pilot_dir)
        except ValueError as exc:
            raise ValueError(f"source image path escapes bundle: {image.path}") from exc
        content = image_path.read_bytes()
        digest = hashlib.sha256(content).hexdigest()
        if not content.startswith(b"\x89PNG\r\n\x1a\n"):
            raise ValueError(f"source image is not a PNG: {image.path}")
        if digest != image.sha256.lower():
            raise ValueError(f"source image hash mismatch: {image.path}")
        prepared.append(
            _PreparedSourceImage(
                page_id=image.page_id,
                content=content,
                sha256=digest,
                source_sha256=page.source_sha256,
            )
        )
    image_page_ids = {image.page_id for image in prepared}
    if any(
        not image_page_ids.intersection(support.support_page_ids)
        for support in supports
    ):
        raise ValueError("source_image_pair question has no selected image")
    return tuple(prepared)


def _prepare_experiment(pilot_dir: Path, config: RuntimeConfig) -> PreparedExperiment:
    pilot_dir = pilot_dir.resolve()
    pages_path = pilot_dir / "corpus/pages.jsonl"
    questions_path = pilot_dir / "questions.jsonl"
    descriptor_path = pilot_dir / "experiment.json"
    support_path = pilot_dir / "support-inputs.jsonl"
    images_path = pilot_dir / "source-images.jsonl"
    pages = _read_jsonl(pages_path, PilotPage)
    questions = _read_jsonl(questions_path, PilotQuestion)
    inputs = {
        name: {"path": str(path.resolve()), "sha256": file_sha256(path)}
        for name, path in (("pages", pages_path), ("questions", questions_path))
    }
    if not descriptor_path.exists():
        if (
            support_path.exists()
            or images_path.exists()
            or (pilot_dir / "images").exists()
        ):
            raise ValueError(
                "support selectors or source images require experiment.json"
            )
        experiment: Experiment = LegacyExperiment(kind="legacy")
        supports: list[SupportInput] = []
        images: tuple[_PreparedSourceImage, ...] = ()
    else:
        if not descriptor_path.is_file():
            raise ValueError("experiment.json must be a file")
        experiment = _read_experiment_descriptor(descriptor_path)
        if file_sha256(questions_path) != experiment.questions_sha256:
            raise ValueError("questions.jsonl hash differs from experiment descriptor")
        supports = _read_support_inputs(support_path, questions, pages)
        inputs["experiment"] = {
            "path": str(descriptor_path.resolve()),
            "sha256": file_sha256(descriptor_path),
        }
        inputs["support_inputs"] = {
            "path": str(support_path.resolve()),
            "sha256": file_sha256(support_path),
        }
        if isinstance(experiment, ThreeTextExperiment):
            if images_path.exists() or (pilot_dir / "images").exists():
                raise ValueError("three_text experiment cannot include source images")
            images = ()
        else:
            if config.chat_model != experiment.verified_image_model:
                raise ValueError("configured model differs from verified_image_model")
            images = _read_prepared_images(pilot_dir, images_path, supports, pages)
            inputs["source_images"] = {
                "path": str(images_path.resolve()),
                "sha256": file_sha256(images_path),
            }
    arms = _arms_for_experiment(experiment)
    requests, request_order = build_requests(
        pages,
        questions,
        config,
        supports=supports,
        experiment=experiment,
        images=images,
    )
    return PreparedExperiment(
        experiment=experiment,
        arms=arms,
        requests=requests,
        request_order=request_order,
        inputs=inputs,
        page_count=len(pages),
        question_count=len(questions),
    )


def _response_value(response: Any, field: str) -> Any:
    return (
        response.get(field)
        if isinstance(response, dict)
        else getattr(response, field, None)
    )


def _provider_details(response: Any) -> tuple[dict[str, Any], Any]:
    response_metadata = _response_value(response, "response_metadata") or {}
    extra = _response_value(response, "additional_kwargs") or {}
    usage = _response_value(response, "usage_metadata")
    sources = [
        source for source in (response_metadata, extra) if isinstance(source, dict)
    ]
    details: dict[str, Any] = {}
    for field, names in {
        "model": ("model_name", "model"),
        "provider": ("provider", "provider_name"),
        "finish_reason": ("finish_reason", "stop_reason"),
    }.items():
        value = next(
            (
                source[name]
                for source in sources
                for name in names
                if source.get(name) is not None
            ),
            None,
        )
        if isinstance(value, (str, int, float)):
            details[field] = value
    for source in (response_metadata, extra, usage):
        if not isinstance(source, dict):
            continue
        for key in ("cost", "total_cost"):
            if isinstance(source.get(key), (str, int, float)):
                return details, source[key]
        for key in ("usage", "token_usage", "native_usage"):
            nested = source.get(key)
            if isinstance(nested, dict):
                for cost_key in ("cost", "total_cost"):
                    if isinstance(nested.get(cost_key), (str, int, float)):
                        return details, nested[cost_key]
    return details, "unknown"


def _messages(request: PilotRequest) -> list[SystemMessage | HumanMessage]:
    system_content = request.messages[0].content
    human_content = request.messages[1].content
    if not isinstance(system_content, str):
        raise ValueError("system prompt content must be text")
    human: str | list[str | dict[str, Any]]
    if isinstance(human_content, list):
        human = [block.model_dump(mode="json") for block in human_content]
    else:
        human = human_content
    return [
        SystemMessage(content=system_content),
        HumanMessage(content=human),
    ]


def _model_call_options(config: RuntimeConfig) -> tuple[str, dict[str, Any]]:
    if chat_provider(config) is Provider.OLLAMA:
        options: dict[str, Any] = {
            "num_predict": MAX_OUTPUT_TOKENS,
            "temperature": config.chat_temperature,
        }
        if config.chat_seed is not None:
            options["seed"] = config.chat_seed
        return "options.num_predict", {"options": options}
    return "max_tokens", {"max_tokens": MAX_OUTPUT_TOKENS}


async def _execute_requests(
    requests: list[PilotRequest], results_path: Path, model: Any, config: RuntimeConfig
) -> int:
    failed = 0
    _, call_options = _model_call_options(config)
    with results_path.open("w", encoding="utf-8") as handle:
        for request in requests:
            attempts = 0
            started = time.monotonic()

            async def invoke(current: PilotRequest = request) -> Any:
                nonlocal attempts
                attempts += 1
                return await model.ainvoke(_messages(current), **call_options)

            try:
                with tracing_context(enabled=False):
                    response = await ainvoke_with_retry(
                        invoke,
                        timeout_seconds=config.llm_timeout_seconds,
                        max_attempts=config.llm_max_retries,
                        base_delay_seconds=config.llm_retry_base_delay_seconds,
                        max_delay_seconds=config.llm_retry_max_delay_seconds,
                    )
                details, cost = _provider_details(response)
                row = {
                    "example_id": request.example_id,
                    "arm": request.arm,
                    "prompt_sha256": request.prompt_sha256,
                    "raw_content": _response_value(response, "content"),
                    "status": "ok",
                    "error": None,
                    "outer_invocation_attempts": attempts,
                    "elapsed_seconds": time.monotonic() - started,
                    "usage_metadata": _response_value(response, "usage_metadata"),
                    "provider_cost": cost,
                    "provider_metadata": details,
                }
            except Exception as exc:
                failed += 1
                message = str(exc)
                if config.openrouter_api_key:
                    message = message.replace(config.openrouter_api_key, "[redacted]")
                message = re.sub(r"https?://[^\s\"']+", "[provider link]", message)
                row = {
                    "example_id": request.example_id,
                    "arm": request.arm,
                    "prompt_sha256": request.prompt_sha256,
                    "raw_content": None,
                    "status": "call_error",
                    "error": f"{type(exc).__name__}: {message}",
                    "outer_invocation_attempts": attempts,
                    "elapsed_seconds": time.monotonic() - started,
                    "usage_metadata": None,
                    "provider_cost": "unknown",
                    "provider_metadata": {},
                }
            handle.write(json.dumps(row, ensure_ascii=False) + "\n")
            handle.flush()
            print(f"{request.example_id} {request.arm} {row['status']}", flush=True)
    return failed


def _run_config(config: RuntimeConfig) -> dict[str, Any]:
    limit_parameter, _ = _model_call_options(config)
    return {
        "provider": chat_provider(config).value,
        "model": config.chat_model,
        "temperature": config.chat_temperature,
        "seed": config.chat_seed,
        "output_token_limit": {
            "parameter": limit_parameter,
            "value": MAX_OUTPUT_TOKENS,
        },
        "routing": {
            "openrouter_provider_order": config.openrouter_provider_order,
            "openrouter_allow_fallbacks": config.openrouter_allow_fallbacks,
        },
        "retry": {
            "outer_max_attempts": config.llm_max_retries,
            "timeout_seconds": config.llm_timeout_seconds,
            "base_delay_seconds": config.llm_retry_base_delay_seconds,
            "max_delay_seconds": config.llm_retry_max_delay_seconds,
        },
    }


def run_pilot(
    *,
    pilot_dir: Path,
    output_dir: Path,
    config: RuntimeConfig,
    chat_model: Any | None = None,
) -> int:
    prepared = _prepare_experiment(pilot_dir, config)
    try:
        output_dir.mkdir(parents=True, exist_ok=False)
    except FileExistsError as exc:
        raise ValueError(f"output directory already exists: {output_dir}") from exc

    request_path = output_dir / "requests.jsonl"
    _write_jsonl(request_path, prepared.requests)
    repo_root = Path(__file__).resolve().parents[1]
    git = read_git_state(repo_root)
    manifest = {
        "schema_version": SCHEMA_VERSION,
        "state": "running",
        "started_at": datetime.now(UTC).isoformat(),
        "completed_at": None,
        "counts": {
            "pages": prepared.page_count,
            "questions": prepared.question_count,
            "requests": len(prepared.requests),
        },
        "inputs": prepared.inputs,
        "requests_sha256": file_sha256(request_path),
        "system_prompt_sha256": hashlib.sha256(
            SYSTEM_PROMPT.encode("utf-8")
        ).hexdigest(),
        "runner_sha256": file_sha256(Path(__file__).resolve()),
        "run_config": _run_config(config),
        "git": {"sha": git.sha, "dirty": git.dirty},
        "top_k": TOP_K,
        "experiment": prepared.experiment.model_dump(mode="json"),
        "arms": list(prepared.arms),
        "request_order": prepared.request_order,
    }
    _write_json(output_dir / "manifest.json", manifest)
    model = chat_model if chat_model is not None else build_chat_model(config)
    failed = asyncio.run(
        _execute_requests(
            prepared.requests, output_dir / "results.jsonl", model, config
        )
    )
    manifest["state"] = "complete_with_errors" if failed else "complete"
    manifest["completed_at"] = datetime.now(UTC).isoformat()
    _write_json(output_dir / "manifest.json", manifest)
    return int(failed > 0)


def _answer_text(content: Any) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        text_parts: list[str] = []
        for part in content:
            if not isinstance(part, dict) or part.get("type") != "text":
                continue
            text = part.get("text")
            if isinstance(text, str):
                text_parts.append(text)
        return "".join(text_parts)
    raise ValueError("model response content is not text")


def _parse_answer(content: Any) -> PilotAnswer:
    payload = json.loads(
        _answer_text(content),
        object_pairs_hook=_reject_duplicate_pairs,
        parse_constant=_reject_constant,
    )
    return PilotAnswer.model_validate(payload)


def _quote(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


def _citation_checks(
    citations: list[AnswerCitation], pages: list[ContextPage]
) -> tuple[bool, bool, bool]:
    by_id = {page["page_id"]: page for page in pages}
    blank = not citations or any(
        not item.page_id.strip() or not item.quote.strip() for item in citations
    )
    membership = bool(citations) and all(item.page_id in by_id for item in citations)
    quotes = bool(citations) and all(
        item.page_id in by_id
        and bool(item.quote.strip())
        and _quote(item.quote) in _quote(by_id[item.page_id]["text"])
        for item in citations
    )
    return membership, quotes, blank


def _validate_manifest_inputs(manifest: dict[str, Any], experiment: Experiment) -> None:
    inputs = manifest.get("inputs")
    expected_inputs = {"pages", "questions"}
    if isinstance(experiment, (ThreeTextExperiment, SourceImageExperiment)):
        expected_inputs |= {"experiment", "support_inputs"}
    if isinstance(experiment, SourceImageExperiment):
        expected_inputs.add("source_images")
    if not isinstance(inputs, dict) or set(inputs) != expected_inputs:
        raise ValueError("run manifest input artifacts do not match its experiment")
    expected_filenames = {
        "pages": "pages.jsonl",
        "questions": "questions.jsonl",
        "experiment": "experiment.json",
        "support_inputs": "support-inputs.jsonl",
        "source_images": "source-images.jsonl",
    }
    for name, artifact in inputs.items():
        if (
            not isinstance(artifact, dict)
            or set(artifact) != {"path", "sha256"}
            or not isinstance(artifact.get("path"), str)
            or not re.fullmatch(_SHA256_PATTERN, str(artifact.get("sha256", "")))
        ):
            raise ValueError(f"invalid run input record: {name}")
        path = Path(artifact["path"])
        if path.name != expected_filenames[name] or (
            name == "pages" and path.parent.name != "corpus"
        ):
            raise ValueError(f"run input path does not match its artifact name: {name}")
        if not path.is_file():
            raise FileNotFoundError(f"run input {name} is missing: {path}")
        if file_sha256(path) != artifact.get("sha256"):
            raise ValueError(f"run input hash mismatch for {name}: {path}")
    if isinstance(experiment, (ThreeTextExperiment, SourceImageExperiment)):
        descriptor_path = Path(inputs["experiment"]["path"])
        if inputs["questions"]["sha256"] != experiment.questions_sha256:
            raise ValueError("run questions hash differs from experiment descriptor")
        try:
            descriptor = _EXPERIMENT_ADAPTER.validate_python(
                _read_json(descriptor_path)
            )
        except (ValidationError, ValueError) as exc:
            raise ValueError("run experiment input is invalid") from exc
        if descriptor != experiment:
            raise ValueError("run experiment input differs from manifest")


def _read_manifest(run_dir: Path) -> dict[str, Any]:
    manifest = _read_json(run_dir / "manifest.json")
    schema_version = (
        manifest.get("schema_version") if isinstance(manifest, dict) else None
    )
    if type(schema_version) is not int or schema_version not in {1, 2, SCHEMA_VERSION}:
        raise ValueError("unsupported or invalid run manifest")
    if manifest.get("state") not in {"complete", "complete_with_errors"}:
        raise ValueError(f"run is not complete: {manifest.get('state')!r}")
    experiment, arms = _manifest_experiment_arms(manifest)
    if manifest.get("arms") != list(arms):
        raise ValueError("run manifest arms do not match its experiment")
    _validate_manifest_inputs(manifest, experiment)
    counts = manifest.get("counts")
    if not isinstance(counts, dict) or set(counts) != {
        "pages",
        "questions",
        "requests",
    }:
        raise ValueError("run manifest counts are invalid")
    if any(type(counts[name]) is not int or counts[name] < 1 for name in counts):
        raise ValueError("run manifest counts are invalid")
    expected_system_prompt = _system_prompt_for_schema(schema_version)
    if (
        manifest.get("system_prompt_sha256")
        != hashlib.sha256(expected_system_prompt.encode("utf-8")).hexdigest()
    ):
        raise ValueError("run manifest system prompt hash mismatch")
    if manifest.get("top_k") != TOP_K:
        raise ValueError("run manifest retrieval top_k mismatch")
    return manifest


def _manifest_experiment_arms(
    manifest: dict[str, Any],
) -> tuple[Experiment, tuple[Arm, ...]]:
    schema_version = manifest.get("schema_version")
    if schema_version == 1:
        if "experiment" in manifest:
            raise ValueError("schema1 manifest cannot declare an experiment")
        experiment: Experiment = LegacyExperiment(kind="legacy")
    else:
        value = manifest.get("experiment")
        if not isinstance(value, dict):
            raise ValueError(
                f"schema{schema_version} manifest must declare an experiment"
            )
        try:
            if value.get("kind") == "legacy":
                experiment = LegacyExperiment.model_validate(value)
            else:
                experiment = cast(
                    "Experiment", _EXPERIMENT_ADAPTER.validate_python(value)
                )
        except ValidationError as exc:
            raise ValueError("run manifest experiment is invalid") from exc
        run_config = manifest.get("run_config")
        if isinstance(experiment, SourceImageExperiment) and (
            not isinstance(run_config, dict)
            or run_config.get("model") != experiment.verified_image_model
        ):
            raise ValueError("run model differs from verified_image_model")
    return experiment, _arms_for_experiment(experiment)


def _read_request_questions_and_pages(
    manifest: dict[str, Any],
) -> tuple[list[PilotQuestion], dict[str, PilotQuestion], dict[str, PilotPage]]:
    inputs = manifest["inputs"]
    pages = _read_jsonl(Path(inputs["pages"]["path"]), PilotPage)
    questions = _read_jsonl(Path(inputs["questions"]["path"]), PilotQuestion)
    if not pages or not questions:
        raise ValueError("run inputs must contain pages and questions")
    page_ids = [page.page_id for page in pages]
    question_ids = [question.example_id for question in questions]
    if len(set(page_ids)) != len(page_ids):
        raise ValueError("duplicate page ID in run input")
    if len(set(question_ids)) != len(question_ids):
        raise ValueError("duplicate question ID in run input")
    counts = manifest["counts"]
    if counts["pages"] != len(pages) or counts["questions"] != len(questions):
        raise ValueError("run manifest input counts mismatch")
    return (
        questions,
        {question.example_id: question for question in questions},
        {page.page_id: page for page in pages},
    )


def _read_request_supports(
    manifest: dict[str, Any],
    experiment: Experiment,
    question_ids: list[str],
    page_by_id: dict[str, PilotPage],
) -> dict[str, list[str]]:
    if not isinstance(experiment, (ThreeTextExperiment, SourceImageExperiment)):
        return {}
    path = Path(manifest["inputs"]["support_inputs"]["path"])
    supports = _read_jsonl(path, SupportInput)
    support_ids = [support.example_id for support in supports]
    if len(set(support_ids)) != len(support_ids) or set(support_ids) != set(
        question_ids
    ):
        raise ValueError("run support inputs do not match question input")
    supports_by_id = {
        support.example_id: support.support_page_ids for support in supports
    }
    if any(
        page_id not in page_by_id
        for support in supports
        for page_id in support.support_page_ids
    ):
        raise ValueError("run support input references unknown page")
    return supports_by_id


def _read_request_images(
    manifest: dict[str, Any],
    experiment: Experiment,
    supports_by_id: dict[str, list[str]],
    page_by_id: dict[str, PilotPage],
) -> dict[str, SourceImage]:
    if not isinstance(experiment, SourceImageExperiment):
        return {}
    path = Path(manifest["inputs"]["source_images"]["path"])
    source_images = _read_jsonl(path, SourceImage)
    image_ids = [image.page_id for image in source_images]
    if len(set(image_ids)) != len(image_ids):
        raise ValueError("duplicate source image page ID in run input")
    selected_ids = {
        page_id for page_ids in supports_by_id.values() for page_id in page_ids
    }
    images_by_id = {image.page_id: image for image in source_images}
    if not set(images_by_id) <= selected_ids:
        raise ValueError("run source image is outside selected support pages")
    if any(
        image.source_sha256.lower() != page_by_id[image.page_id].source_sha256.lower()
        for image in source_images
    ):
        raise ValueError("run source image provenance mismatch")
    if any(
        not set(page_ids) & set(images_by_id) for page_ids in supports_by_id.values()
    ):
        raise ValueError("run source image pair has a question without an image")
    return images_by_id


def _validate_request_context(
    request: PilotRequest,
    key: tuple[str, str],
    page_by_id: dict[str, PilotPage],
    supports_by_id: dict[str, list[str]],
) -> None:
    context_ids = [page["page_id"] for page in request.context_pages]
    if len(context_ids) != len(set(context_ids)) or any(
        page_id not in page_by_id for page_id in context_ids
    ):
        raise ValueError(f"request context contains duplicate or unknown pages: {key}")
    if any(
        request.context_pages[index] != _context_page(page_by_id[page_id])
        for index, page_id in enumerate(context_ids)
    ):
        raise ValueError(f"request context differs from source pages: {key}")
    if request.arm == "no_retrieval" and request.context_pages:
        raise ValueError(f"no_retrieval request contains evidence: {key}")
    if request.arm == "keyword_text" and len(request.context_pages) > TOP_K:
        raise ValueError(f"keyword request exceeds top_k: {key}")
    if request.arm in {"manual_text", "manual_text_images"} and (
        context_ids != supports_by_id.get(request.example_id, [])
    ):
        raise ValueError(f"manual request differs from selected support: {key}")


def _validate_image_request(
    request: PilotRequest,
    content: list[PromptBlock],
    expected_prompt: str,
    schema_version: int,
    key: tuple[str, str],
    page_by_id: dict[str, PilotPage],
    supports_by_id: dict[str, list[str]],
    images_by_id: dict[str, SourceImage],
) -> None:
    if not content or content[0] != TextBlock(type="text", text=expected_prompt):
        raise ValueError(f"image request text differs from manual prompt: {key}")
    expected_image_ids = [
        page_id
        for page_id in supports_by_id[request.example_id]
        if page_id in images_by_id
    ]
    if [item.page_id for item in request.image_metadata] != expected_image_ids:
        raise ValueError(f"image request metadata differs from selected images: {key}")
    if len(content) != 1 + 2 * len(expected_image_ids):
        raise ValueError(f"image request block count mismatch: {key}")
    for index, (page_id, metadata) in enumerate(
        zip(expected_image_ids, request.image_metadata, strict=True)
    ):
        page = page_by_id[page_id]
        source_image = images_by_id[page_id]
        image_label = (
            f"[page_id={page_id}; original_page={page.original_page_number}]"
            if schema_version in {1, 2}
            else f"SOURCE page_id={page_id}; original_page={page.original_page_number}"
        )
        label = TextBlock(type="text", text=f"Source image: {image_label}")
        block = content[2 + 2 * index]
        if content[1 + 2 * index] != label or not isinstance(block, ImageBlock):
            raise ValueError(f"image request label or block mismatch: {key}")
        prefix = "data:image/png;base64,"
        encoded = block.image_url.url.removeprefix(prefix)
        image_bytes = (
            base64.b64decode(encoded, validate=True)
            if block.image_url.url.startswith(prefix)
            else b""
        )
        if (
            metadata.source_sha256.lower() != source_image.source_sha256.lower()
            or metadata.sha256.lower() != source_image.sha256.lower()
            or metadata.original_page_number != page.original_page_number
            or metadata.byte_count != len(image_bytes)
            or hashlib.sha256(image_bytes).hexdigest() != metadata.sha256.lower()
            or not image_bytes.startswith(b"\x89PNG\r\n\x1a\n")
        ):
            raise ValueError(f"image request payload mismatch: {key}")


def _validate_request_content(
    request: PilotRequest,
    question: PilotQuestion,
    schema_version: int,
    key: tuple[str, str],
    experiment: Experiment,
    page_by_id: dict[str, PilotPage],
    supports_by_id: dict[str, list[str]],
    images_by_id: dict[str, SourceImage],
) -> None:
    expected_prompt = _user_prompt_for_schema(
        schema_version, question, request.context_pages
    )
    content = request.messages[1].content
    if isinstance(content, str):
        if content != expected_prompt or request.image_metadata:
            raise ValueError(f"request prompt content mismatch for {key}")
        if request.arm == "manual_text_images":
            raise ValueError(f"manual_text_images request has no image: {key}")
        return
    if (
        not isinstance(experiment, SourceImageExperiment)
        or request.arm != "manual_text_images"
    ):
        raise ValueError(f"unexpected multimodal request content: {key}")
    _validate_image_request(
        request,
        content,
        expected_prompt,
        schema_version,
        key,
        page_by_id,
        supports_by_id,
        images_by_id,
    )


def _validate_request_order(
    requests: list[PilotRequest],
    questions: list[PilotQuestion],
    arms: tuple[Arm, ...],
    manifest: dict[str, Any],
) -> None:
    expected_order = [
        {
            "example_id": question.example_id,
            "arms": list(arms if index % 2 == 0 else tuple(reversed(arms))),
        }
        for index, question in enumerate(questions)
    ]
    if manifest.get("request_order") != expected_order:
        raise ValueError("run manifest request_order mismatch")
    expected_request_order = [
        (row["example_id"], arm) for row in expected_order for arm in row["arms"]
    ]
    actual_request_order = [(request.example_id, request.arm) for request in requests]
    if actual_request_order != expected_request_order:
        raise ValueError("requests.jsonl order mismatch with manifest")
    if manifest["counts"]["requests"] != len(requests):
        raise ValueError("run manifest request count mismatch")


def _read_requests(
    run_dir: Path, manifest: dict[str, Any], arms: tuple[Arm, ...]
) -> list[PilotRequest]:
    request_path = run_dir / "requests.jsonl"
    if file_sha256(request_path) != manifest.get("requests_sha256"):
        raise ValueError("requests.jsonl hash mismatch with manifest")
    requests = _read_jsonl(request_path, PilotRequest)
    experiment, _ = _manifest_experiment_arms(manifest)
    questions, question_by_id, page_by_id = _read_request_questions_and_pages(manifest)
    question_ids = [question.example_id for question in questions]
    supports_by_id = _read_request_supports(
        manifest, experiment, question_ids, page_by_id
    )
    images_by_id = _read_request_images(
        manifest, experiment, supports_by_id, page_by_id
    )
    request_map: dict[tuple[str, str], PilotRequest] = {}
    for request in requests:
        key = (request.example_id, request.arm)
        if request.example_id not in question_by_id or request.arm not in arms:
            raise ValueError(f"request is outside declared experiment matrix: {key}")
        if key in request_map:
            raise ValueError(f"duplicate request row: {key}")
        if request.prompt_sha256 != _prompt_hash(request.messages):
            raise ValueError(f"request prompt hash mismatch for {key}")
        question = question_by_id[request.example_id]
        if (
            request.question_text != question.question_text
            or request.choices != question.choices
        ):
            raise ValueError(f"request question differs from source input: {key}")
        if [choice.id for choice in request.choices] != request.offered_choice_ids:
            raise ValueError(f"request choice IDs mismatch for {key}")
        schema_version = manifest["schema_version"]
        if request.messages[0].content != _system_prompt_for_schema(schema_version):
            raise ValueError(f"request system prompt mismatch for {key}")
        _validate_request_context(request, key, page_by_id, supports_by_id)
        _validate_request_content(
            request,
            question,
            schema_version,
            key,
            experiment,
            page_by_id,
            supports_by_id,
            images_by_id,
        )
        request_map[key] = request
    expected = {(question_id, arm) for question_id in question_ids for arm in arms}
    if set(request_map) != expected:
        missing = sorted(expected - set(request_map))
        raise ValueError(f"incomplete request matrix; missing={missing}")
    _validate_request_order(requests, questions, arms, manifest)
    return requests


def _read_results(
    run_dir: Path, requests: list[PilotRequest], arms: tuple[Arm, ...]
) -> list[dict[str, Any]]:
    request_map = {(request.example_id, request.arm): request for request in requests}
    expected = set(request_map)
    results_path = run_dir / "results.jsonl"
    results: list[dict[str, Any]] = []
    result_map: dict[tuple[str, str], dict[str, Any]] = {}
    with results_path.open(encoding="utf-8") as handle:
        for line_number, line in enumerate(handle, start=1):
            if not line.strip():
                continue
            try:
                row = json.loads(line)
            except json.JSONDecodeError as exc:
                raise ValueError(f"{results_path}:{line_number}: invalid JSON") from exc
            if not isinstance(row, dict):
                raise ValueError(
                    f"{results_path}:{line_number}: result must be an object"
                )
            example_id = row.get("example_id")
            arm = row.get("arm")
            if not isinstance(example_id, str) or arm not in arms:
                raise ValueError(
                    f"{results_path}:{line_number}: invalid result identity"
                )
            key = (example_id, cast("Arm", arm))
            if key in result_map:
                raise ValueError(f"duplicate result row: {key}")
            if key not in request_map:
                raise ValueError(f"result has no matching request: {key}")
            if row.get("prompt_sha256") != request_map[key].prompt_sha256:
                raise ValueError(f"result prompt hash mismatch for {key}")
            if row.get("status") not in {"ok", "call_error"}:
                raise ValueError(f"invalid result status for {key}")
            result_map[key] = row
            results.append(row)
    if set(result_map) != expected:
        missing = sorted(expected - set(result_map))
        raise ValueError(f"incomplete result matrix; missing={missing}")
    return results


def _load_run(
    run_dir: Path,
) -> tuple[list[PilotRequest], list[dict[str, Any]], tuple[Arm, ...]]:
    manifest = _read_manifest(run_dir)
    _, arms = _manifest_experiment_arms(manifest)
    requests = _read_requests(run_dir, manifest, arms)
    return requests, _read_results(run_dir, requests, arms), arms


def score_run(run_dir: Path, answer_key_path: Path) -> dict[str, Any]:
    requests, results, arms = _load_run(run_dir)
    keys = _read_jsonl(answer_key_path, AnswerKey)
    request_by_id = {request.example_id: request for request in requests}
    keys_by_id: dict[str, AnswerKey] = {}
    for key in keys:
        if key.example_id in keys_by_id:
            raise ValueError(f"duplicate answer-key row: {key.example_id}")
        request = request_by_id.get(key.example_id)
        if request is None:
            raise ValueError(f"answer key has unknown question ID: {key.example_id}")
        if not set(key.course_key_choice_ids) <= set(request.offered_choice_ids):
            raise ValueError(f"answer key has illegal choice ID: {key.example_id}")
        if len(key.course_key_choice_ids) != len(set(key.course_key_choice_ids)):
            raise ValueError(f"answer key has duplicate choice ID: {key.example_id}")
        if len(key.support_original_pages) != len(key.support_subset_page_numbers):
            raise ValueError(
                f"answer-key page mapping length mismatch: {key.example_id}"
            )
        keys_by_id[key.example_id] = key
    if set(keys_by_id) != set(request_by_id):
        missing = sorted(set(request_by_id) - set(keys_by_id))
        raise ValueError(f"answer key is missing question IDs: {missing}")

    result_by_key = {(row["example_id"], row["arm"]): row for row in results}
    scored: list[dict[str, Any]] = []
    for request in requests:
        row = result_by_key[request.example_id, request.arm]
        key = keys_by_id[request.example_id]
        answer: PilotAnswer | None = None
        parse_status = "not_attempted" if row["status"] == "call_error" else "parsed"
        parse_error = None
        if row["status"] == "ok":
            try:
                answer = _parse_answer(row.get("raw_content"))
            except (
                ValueError,
                ValidationError,
                TypeError,
                json.JSONDecodeError,
            ) as exc:
                parse_status = "parse_error"
                parse_error = f"{type(exc).__name__}: {exc}"
        selected = answer.selected_choice_ids if answer else []
        valid_selection = (
            bool(selected)
            and len(selected) == len(set(selected))
            and set(selected) <= set(request.offered_choice_ids)
        )
        if answer is not None and not valid_selection:
            parse_status = "invalid_output"
        citations = answer.citations if answer else []
        membership, quotes, blank = _citation_checks(citations, request.context_pages)
        retrieved = sorted(
            {page["original_page_number"] for page in request.context_pages}
        )
        overlap = sorted(set(key.support_original_pages) & set(retrieved))
        scored.append(
            {
                "example_id": request.example_id,
                "arm": request.arm,
                "call_status": row["status"],
                "parse_status": parse_status,
                "parse_error": parse_error,
                "selected_choice_ids": selected,
                "valid_output": bool(answer is not None and valid_selection),
                "exact_set_match": bool(
                    valid_selection and set(selected) == set(key.course_key_choice_ids)
                ),
                "retrieved_original_pages": retrieved,
                "support_page_overlap": overlap,
                "support_page_overlap_count": len(overlap),
                "support_page_count": len(set(key.support_original_pages)),
                "support_page_recall": len(overlap)
                / len(set(key.support_original_pages)),
                "citations": [item.model_dump(mode="json") for item in citations],
                "citation_page_membership_valid": membership,
                "citation_quote_verbatim_valid": quotes,
                "blank_citation": blank,
            }
        )

    metrics = _metrics(scored, len(keys_by_id), answer_key_path, arms)
    _write_jsonl(run_dir / "scores.jsonl", scored)
    _write_json(run_dir / "metrics.json", metrics)
    (run_dir / "summary.md").write_text(_summary(metrics), encoding="utf-8")
    return metrics


def _metrics(
    rows: list[dict[str, Any]],
    denominator: int,
    answer_key_path: Path,
    run_arms: tuple[Arm, ...],
) -> dict[str, Any]:
    arms: dict[str, Any] = {}
    for arm in run_arms:
        subset = [row for row in rows if row["arm"] == arm]
        correct = sum(row["exact_set_match"] for row in subset)
        valid = sum(row["valid_output"] for row in subset)
        correct_valid = sum(
            row["valid_output"] and row["exact_set_match"] for row in subset
        )
        support_total = sum(row["support_page_count"] for row in subset)
        support_found = sum(row["support_page_overlap_count"] for row in subset)
        arms[arm] = {
            "accuracy_numerator": correct,
            "denominator": denominator,
            "accuracy": correct / denominator,
            "valid_outputs": valid,
            "output_validity_rate": valid / denominator,
            "key_agreement_among_valid_numerator": correct_valid,
            "key_agreement_among_valid_denominator": valid,
            "key_agreement_among_valid_rate": correct_valid / valid if valid else None,
            "transport_failures": sum(
                row["call_status"] == "call_error" for row in subset
            ),
            "parse_failures": sum(
                row["parse_status"] == "parse_error" for row in subset
            ),
            "invalid_outputs": sum(
                row["parse_status"] == "invalid_output" for row in subset
            ),
            "mapped_support_pages_found": support_found,
            "mapped_support_pages_total": support_total,
            "mapped_support_page_recall": support_found / support_total
            if support_total
            else 0.0,
            "citation_membership_passes": sum(
                row["citation_page_membership_valid"] for row in subset
            ),
            "citation_quote_passes": sum(
                row["citation_quote_verbatim_valid"] for row in subset
            ),
            "blank_citation_answers": sum(row["blank_citation"] for row in subset),
        }
    return {
        "schema_version": SCHEMA_VERSION,
        "questions": denominator,
        "answer_key_sha256": file_sha256(answer_key_path),
        "citation_checks": "Mechanical checks only; manual semantic review required.",
        "mapped_page_recall": "Reference coverage, not proof that every mapped page is mandatory.",
        "arms": arms,
    }


def _summary(metrics: dict[str, Any]) -> str:
    lines = [
        "# AWS Pilot Score",
        "",
        f"Questions: {metrics['questions']}",
        "Accuracy uses a fixed denominator. Call errors and invalid outputs count as incorrect.",
        "Mapped page recall measures reference coverage, not proof that every mapped page is mandatory.",
        "Citation checks are mechanical and require manual semantic review.",
        "",
    ]
    for arm, values in metrics["arms"].items():
        lines.extend(
            [
                f"## {arm}",
                "",
                f"- accuracy: {values['accuracy_numerator']}/{values['denominator']} ({values['accuracy']:.3f})",
                f"- valid outputs: {values['valid_outputs']}/{values['denominator']} ({values['output_validity_rate']:.3f})",
                f"- key agreement among valid: {values['key_agreement_among_valid_numerator']}/{values['key_agreement_among_valid_denominator']} ({values['key_agreement_among_valid_rate'] if values['key_agreement_among_valid_rate'] is not None else 'n/a'})",
                f"- transport failures: {values['transport_failures']}",
                f"- parse failures: {values['parse_failures']}",
                f"- invalid outputs: {values['invalid_outputs']}",
                f"- mapped support page recall: {values['mapped_support_pages_found']}/{values['mapped_support_pages_total']} ({values['mapped_support_page_recall']:.3f})",
                f"- citation membership passes: {values['citation_membership_passes']}/{values['denominator']}",
                f"- verbatim quote passes: {values['citation_quote_passes']}/{values['denominator']}",
                f"- blank citation answers: {values['blank_citation_answers']}",
                "",
            ]
        )
    return "\n".join(lines)


def _validate_chat_config(config: RuntimeConfig) -> None:
    provider = chat_provider(config)
    if not config.chat_model:
        raise ValueError("Missing chat_model for AWS pilot.")
    if provider is Provider.OPENROUTER and not config.openrouter_api_key:
        raise ValueError("Missing LLM_TRIAGE_EVAL_OPENROUTER_API_KEY for AWS pilot.")


def run_command(args: argparse.Namespace) -> int:
    settings = Settings.load(args.config_file, args.secrets_file)
    config = settings.runtime
    _validate_chat_config(config)
    pilot_dir = Path(args.pilot_dir).resolve()
    run_dir = (
        Path(args.output_dir).resolve()
        if args.output_dir
        else Path(__file__).resolve().parents[1]
        / "outputs/dev_tools/aws_pilot"
        / datetime.now(UTC).strftime("%Y%m%dT%H%M%S%fZ")
    )
    failed = run_pilot(pilot_dir=pilot_dir, output_dir=run_dir, config=config)
    print(f"Wrote AWS pilot run to {run_dir}")
    if failed:
        print("One or more provider calls failed; see results.jsonl.", file=sys.stderr)
    return failed


def score_command(args: argparse.Namespace) -> int:
    run_dir = Path(args.run_dir).resolve()
    metrics = score_run(run_dir, Path(args.answer_key).resolve())
    print(f"Wrote AWS pilot score to {run_dir}")
    print(f"Questions: {metrics['questions']}")
    for arm, values in metrics["arms"].items():
        print(f"{arm}: {values['accuracy_numerator']}/{values['denominator']}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Run or score the local AWS pilot.")
    subparsers = parser.add_subparsers(dest="command", required=True)
    run = subparsers.add_parser("run", help="Run a prepared AWS pilot experiment.")
    run.add_argument("--config-file", default="llm_triage_eval.toml")
    run.add_argument("--pilot-dir", default="raw/aws/pilot/v1")
    run.add_argument("--secrets-file", default=None)
    run.add_argument("--output-dir", default=None)
    run.set_defaults(func=run_command)
    score = subparsers.add_parser("score", help="Score a completed pilot run.")
    score.add_argument("--run-dir", required=True)
    score.add_argument(
        "--answer-key", default="raw/aws/pilot/v1/evaluation/answer-key.jsonl"
    )
    score.set_defaults(func=score_command)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return cast("int", args.func(args))
    except Exception as exc:
        print(f"AWS pilot error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
