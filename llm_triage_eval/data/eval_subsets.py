"""Deterministic subset generation for SupportGraph eval tiers."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from llm_triage_eval.types import TargetMode


def _subset_sort_key(example: dict[str, Any], salt: str) -> tuple[str, str]:
    example_id = str(example["example_id"])
    digest = hashlib.sha256(f"{salt}:{example_id}".encode()).hexdigest()
    return digest, example_id


def _subset_salt(target_mode: TargetMode, size: int, salt: str | None) -> str:
    if salt is not None:
        return salt
    return f"grounded-support-rag:{target_mode}:{size}"


def build_subset(
    examples: list[dict[str, Any]],
    size: int,
    target_mode: TargetMode = "answer",
    salt: str | None = None,
) -> list[dict[str, Any]]:
    if size <= 0:
        raise ValueError("size must be positive.")
    effective_salt = _subset_salt(target_mode, size, salt)
    filtered = [
        example for example in examples if example["target_mode"] == target_mode
    ]
    selected = sorted(
        filtered, key=lambda example: _subset_sort_key(example, effective_salt)
    )[:size]
    return sorted(selected, key=lambda example: str(example["example_id"]))


def write_subset_jsonl(examples: list[dict[str, Any]], path: str | Path) -> None:
    subset_path = Path(path)
    subset_path.parent.mkdir(parents=True, exist_ok=True)
    with subset_path.open("w", encoding="utf-8") as handle:
        for example in examples:
            handle.write(json.dumps(example, ensure_ascii=True))
            handle.write("\n")


def load_subset_jsonl(path: str | Path) -> list[dict[str, Any]]:
    subset_path = Path(path)
    if not subset_path.exists():
        raise FileNotFoundError(f"Subset file not found: {subset_path}")
    records: list[dict[str, Any]] = []
    for line in subset_path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            records.append(json.loads(line))
    return records
