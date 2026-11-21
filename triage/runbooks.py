"""Private runbook index: chunk the runbooks, index them in pgvector, search.

Usage:
    uv run python -m triage.runbooks index
    uv run python -m triage.runbooks search "REGION_CODE is not a registered region"
    uv run python -m triage.runbooks check
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import sqlalchemy
import yaml
from langchain_core.documents import Document
from langchain_openai import OpenAIEmbeddings
from langchain_postgres import PGVector
from langchain_postgres.vectorstores import DistanceStrategy
from pydantic import SecretStr

from triage.settings import (
    OPENROUTER_API_KEY,
    POSTGRES_DSN,
    Settings,
    normalize_postgres_dsn,
)

RUNBOOK_DIR = Path("runbooks")
COLLECTION = "triage_runbooks"
TOP_K = 4
DISTANCE = DistanceStrategy.COSINE


def retrieval_settings() -> dict[str, Any]:
    """Everything besides the chunks that decides which ones a query returns.

    Stored in the index when it is built, recorded in each run's manifest, and
    compared before a run.
    """
    return {
        "embedding_model": Settings.load().embedding_model,
        "top_k": TOP_K,
        "distance": DISTANCE.value,
    }


_FRONT_MATTER = re.compile(r"\A---\n(.*?)\n---\n", re.DOTALL)

SEARCH_SCHEMA: dict[str, Any] = {
    "type": "function",
    "function": {
        "name": "search_runbooks",
        "description": (
            "Search the team's internal runbooks and incident reviews. Results show "
            "each document's environment and last update. Runbooks can be outdated "
            "or written for another service or environment, so check both."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "query": {
                    "type": "string",
                    "description": "What to look for, such as an error message.",
                },
            },
            "required": ["query"],
        },
    },
}


@dataclass(frozen=True)
class RunbookChunk:
    chunk_id: str
    path: str
    title: str
    updated: str
    environment: str
    section: str
    text: str


def chunk_runbook(path: Path) -> list[RunbookChunk]:
    """Split one runbook into a chunk per `##` section.

    Text before the first section goes into its own chunk, so short runbooks
    without sections still produce one.
    """
    raw = path.read_text(encoding="utf-8")
    match = _FRONT_MATTER.match(raw)
    meta = yaml.safe_load(match.group(1)) if match else {}
    body = raw[match.end() :] if match else raw
    sections: list[tuple[str, list[str]]] = [("Overview", [])]
    for line in body.splitlines():
        if line.startswith("## "):
            sections.append((line[3:].strip(), []))
        elif not line.startswith("# "):
            sections[-1][1].append(line)
    chunks = []
    for index, (section, lines) in enumerate(sections):
        text = "\n".join(lines).strip()
        if not text:
            continue
        chunks.append(
            RunbookChunk(
                chunk_id=f"{path.stem}#{index}",
                path=str(path),
                title=str(meta.get("title", path.stem)),
                updated=str(meta.get("updated", "unknown")),
                environment=str(meta.get("environment", "unknown")),
                section=section,
                text=text,
            )
        )
    return chunks


def load_chunks(directory: Path = RUNBOOK_DIR) -> list[RunbookChunk]:
    return [
        chunk
        for path in sorted(directory.glob("*.md"))
        for chunk in chunk_runbook(path)
    ]


def format_hit(chunk: RunbookChunk) -> str:
    """Render one search hit the way the agent sees it."""
    return (
        f"[{chunk.path} | {chunk.title} | section: {chunk.section} | "
        f"environment: {chunk.environment} | updated: {chunk.updated}]\n{chunk.text}"
    )


def embedded_text(chunk: RunbookChunk) -> str:
    """The text a chunk's vector is computed from.

    The title and section are embedded with the text, so a query for a topic
    can match a chunk that only holds a table.
    """
    return f"{chunk.title}\n{chunk.section}\n{chunk.text}"


def _vectorstore(collection_metadata: dict[str, Any] | None = None) -> PGVector:
    settings = Settings.load()
    embeddings = OpenAIEmbeddings(
        model=settings.embedding_model,
        api_key=SecretStr(settings.require("openrouter_api_key", OPENROUTER_API_KEY)),
        base_url=settings.openrouter_base_url,
    )
    return PGVector(
        embeddings=embeddings,
        connection=normalize_postgres_dsn(
            settings.require("postgres_dsn", POSTGRES_DSN)
        ),
        collection_name=COLLECTION,
        collection_metadata=collection_metadata,
        distance_strategy=DISTANCE,
        use_jsonb=True,
        create_extension=True,
    )


def build_index(directory: Path = RUNBOOK_DIR) -> int:
    """Rebuild the runbook collection from scratch. Returns the chunk count."""
    chunks = load_chunks(directory)
    store = _vectorstore(retrieval_settings())
    store.delete_collection()
    store.create_collection()
    documents = [
        Document(page_content=embedded_text(chunk), metadata=chunk.__dict__)
        for chunk in chunks
    ]
    store.add_documents(documents, ids=[chunk.chunk_id for chunk in chunks])
    return len(chunks)


@dataclass(frozen=True)
class StoredIndex:
    """What the runbook collection holds, read straight from Postgres."""

    chunks: list[RunbookChunk]
    # chunk_id -> the text its vector was computed from.
    embedded: dict[str, str]
    # The retrieval settings it was built with; {} if it records none.
    retrieval: dict[str, Any]


def read_index() -> StoredIndex:
    settings = Settings.load()
    dsn = normalize_postgres_dsn(settings.require("postgres_dsn", POSTGRES_DSN))
    rows_query = sqlalchemy.text(
        "SELECT e.document, e.cmetadata FROM langchain_pg_embedding e "
        "JOIN langchain_pg_collection c ON e.collection_id = c.uuid "
        "WHERE c.name = :name"
    )
    collection_query = sqlalchemy.text(
        "SELECT cmetadata FROM langchain_pg_collection WHERE name = :name"
    )
    engine = sqlalchemy.create_engine(dsn)
    try:
        with engine.connect() as connection:
            rows = connection.execute(rows_query, {"name": COLLECTION}).all()
            meta = connection.execute(
                collection_query, {"name": COLLECTION}
            ).scalar_one_or_none()
    finally:
        engine.dispose()
    chunks = sorted(
        (RunbookChunk(**row.cmetadata) for row in rows), key=lambda c: c.chunk_id
    )
    return StoredIndex(
        chunks=chunks,
        embedded={row.cmetadata["chunk_id"]: row.document for row in rows},
        retrieval={key: (meta or {}).get(key) for key in retrieval_settings()},
    )


def chunks_sha(chunks: list[RunbookChunk]) -> str:
    """A hash of what the agent can be shown: every chunk's text and metadata."""
    ordered = sorted((chunk.__dict__ for chunk in chunks), key=lambda c: c["chunk_id"])
    return hashlib.sha256(json.dumps(ordered, sort_keys=True).encode()).hexdigest()[:12]


def index_problems(
    index: StoredIndex, files: list[RunbookChunk], retrieval: dict[str, Any]
) -> list[str]:
    """Differences between the index and what the files and settings produce now."""
    problems = []
    for key, value in retrieval.items():
        built = index.retrieval.get(key)
        if built is None:
            problems.append(f"the index does not record its {key}")
        elif built != value:
            problems.append(
                f"the index was built with {key} {built}, but queries use {value}"
            )
    stored = {chunk.chunk_id: chunk for chunk in index.chunks}
    current = {chunk.chunk_id: chunk for chunk in files}
    problems += [
        f"{cid} is not indexed" for cid in sorted(current.keys() - stored.keys())
    ]
    problems += [
        f"{cid} is indexed but no longer in the files"
        for cid in sorted(stored.keys() - current.keys())
    ]
    for cid in sorted(current.keys() & stored.keys()):
        if current[cid] != stored[cid]:
            problems.append(f"{cid} changed since it was indexed")
        elif index.embedded.get(cid) != embedded_text(current[cid]):
            problems.append(f"{cid} was embedded from different text")
    return problems


class RunbookSearch:
    """The `search_runbooks` tool, backed by the pgvector collection."""

    def __init__(self) -> None:
        self._store = _vectorstore()

    def search(self, query: str) -> str:
        hits = self._store.similarity_search(query, k=TOP_K)
        if not hits:
            return "no runbooks matched"
        return "\n\n".join(format_hit(RunbookChunk(**hit.metadata)) for hit in hits)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("index")
    commands.add_parser("check")
    search = commands.add_parser("search")
    search.add_argument("query")
    args = parser.parse_args()
    if args.command == "index":
        print(f"indexed {build_index()} chunks into '{COLLECTION}'")
    elif args.command == "check":
        index = read_index()
        retrieval = retrieval_settings()
        problems = index_problems(index, load_chunks(), retrieval)
        print(
            "\n".join(problems)
            or f"index matches the files ({chunks_sha(index.chunks)}, {retrieval})"
        )
        return 1 if problems else 0
    else:
        print(RunbookSearch().search(args.query))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
