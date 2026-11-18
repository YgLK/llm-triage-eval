# SupportGraph: the documentation Q&A project (legacy)

> This describes the project as it was before the incident triage redesign. The code is still in the repository, now in `llm_triage_eval/` after the rename to LLM Triage Eval, and its final state is tagged `v0-rag-qa`. The commands below use the current names; at that tag, use the `grounded-support-rag` CLI, `support_graph.toml` and the `SUPPORT_GRAPH_` variables instead. The current project is described in the [README](../../README.md).

SupportGraph is a local-first, evaluation-first RAG assistant for grounded Kubernetes troubleshooting. It turns a pinned `kubernetes/website` docs snapshot into indexed evidence, runs a LangGraph pipeline that retrieves and grades relevant context for each user turn, and returns grounded answers with citations, traces, and reproducible offline evaluation artifacts for debugging and model comparison. The CLI was `grounded-support-rag` and is now `llm-triage-eval`.

The system is a production-shaped modular monolith, not a production-ready SaaS: it is built to demonstrate a defensible LLM systems story (retrieval, grounding, evaluation, observability) without the auth, tenancy, retention, and SLO machinery real production traffic would require.

## Scope

- Deterministic data prep: raw dataset loading, section-aware chunking, turn-level example building, stable eval subsets
- Retrieval stack: Postgres + pgvector indexing with provider-swappable embeddings
- Runtime graph: retrieve evidence, decide `answer` / `clarify` / `abstain`, return cited responses, persist traces
- Evaluation: retrieval, generation, grounding, and end-to-end metrics with failure review artifacts
- Local workbench: FastAPI + Jinja2 + HTMX UI over runs, evals, reports, and traces

## AWS evaluation case study

The [AWS study-assistant experiment](../AWS_CASE_STUDY.md) evaluates retrieval separately from the Kubernetes graph. It compares answers without documents, BM25-retrieved slides and manually selected evidence, with frozen inputs, separate scoring keys and explicit citation checks. [Preparation and comparison commands](../AWS_PILOT.md#fresh-test-comparison) reproduce the experiment when the private course sources are available; offline tests use synthetic fixtures.

## Stack

- Runtime: `Python 3.11`, `LangGraph`, `LangChain`
- Retrieval: `Postgres`, `pgvector`
- Providers: `OpenRouter`, `Ollama`
- Workbench: `FastAPI`, `Jinja2`, `HTMX`

## LangGraph Runtime
Runtime behavior:

- Routes the user turn before retrieval
- Builds a search query from conversation context
- Retrieves and grades evidence before generation
- Retries retrieval with query refinement when evidence is partial
- Returns grounded `answer`, `clarify`, or `abstain` outputs with citations and trace artifacts

```mermaid
flowchart TD
    A([START]) --> B[route_query]
    B -->|document_query| C[prepare_query]
    B -->|chitchat / unsupported| G[resolve_without_answer]
    C --> D[retrieve_docs]
    D --> E[grade_evidence]
    E -->|sufficient| F[generate_response]
    E -->|partial and attempts remain| H[refine_query]
    H --> D
    E -->|insufficient or attempts exhausted| G
    F --> I[finalize]
    G --> I
    I --> J([END])
```

## Why This Stack

- **LangGraph** models retrieval as a stateful workflow: route the turn, prepare a query, retrieve, grade evidence, retry with query refinement, and fall back to `clarify` / `abstain` when evidence is insufficient. One graph makes routing, grading, retries, and fallback decisions inspectable in traces instead of hiding them in ad hoc prompt chains.
- **Postgres + pgvector** keeps retrieval grounded in a pinned Kubernetes docs corpus. Answers cite retrieved chunks only, so quality is bounded by what the index returns rather than parametric memory, and the index is reproducible from a fetched docs ref.
- **Evaluation** catches regressions before claims. LangSmith hosts immutable datasets and experiments; local artifacts support failure review. Retrieval metrics (Doc Recall@1/3/5, Span Recall@5, MRR@5), generation metrics (ROUGE-L, F1), citation metrics, required-points coverage, and manual review separate retrieval, grounding, citation, and answer-completeness failures. Offline tests exercise the workflow with scripted external services.
- **What the historical Smoke-10 failure teaches:** the one remaining `weak_citations` case is a PVC Pending answer that is well-grounded and cites acceptable storage docs (`storage-classes`, `csi-storage-capacity`, `persistent-volume-claim`), but legacy citation coverage still expects the gold `concepts/storage/dynamic-provisioning` doc/span that was not retrieved. It shows that strict gold-span citation metrics can undercount acceptable grounded answers. Reproduce the case under the current evaluation workflow before choosing a citation fix.

## Evaluation Snapshot

Historical headline run: Kubernetes Smoke-10 troubleshooting baseline (`10` examples):

- Chat: `openrouter / openai/gpt-oss-120b:nitro`
- Embeddings: `openrouter / openai/text-embedding-3-small`
- Run: `20260629-002315-kubernetes-smoke`
- `Doc Recall@1 0.700`, `Doc Recall@3 0.900`, `Span Recall@5 1.000`, `MRR@5 0.800`
- `ROUGE-L 0.161`, `F1 0.204`, `Citation Coverage 0.900`
- Failure bucket: `weak_citations` only (`1` PVC example); `incomplete_answer` cleared

The Kubernetes baseline is intentionally artifact-heavy: each eval writes traces, prediction records, retrieval examples, manual-review CSVs, and a summary that separates retrieval, grounding, citation, and answer-completeness failures.

These historical metrics do not describe the current promoted LangSmith baseline or expanded-set quality. See [ROADMAP](LEGACY_ROADMAP.md) for the remaining live verification and quality work.

## Run

For a fresh checkout, create local config files. If these files already exist, edit them instead of overwriting them.

```bash
uv sync --locked --dev
cp .env.example .env
cp llm_triage_eval.kubernetes.toml llm_triage_eval.toml
docker compose up -d postgres
```

Required local config:

- `.env`: set `LLM_TRIAGE_EVAL_POSTGRES_DSN`
- `.env`: if using OpenRouter for chat or embeddings, set `LLM_TRIAGE_EVAL_OPENROUTER_API_KEY`
- `.env`: set `LANGSMITH_TRACING=true`, `LANGSMITH_API_KEY`, and `LANGSMITH_PROJECT` for evaluation and `doctor`
- `llm_triage_eval.toml`: choose provider combination under `[runtime]`

Use `llm_triage_eval.toml` throughout the demo. The committed Kubernetes config disables tracing; the `.env` setting above overrides it. LangSmith is required for evaluation even with local model providers. The general-purpose `llm_triage_eval.toml.example` is an alternative starting point with different model and prompt defaults.

Build the corpus and index in a fresh environment:

```bash
uv run --locked llm-triage-eval --config-file llm_triage_eval.toml fetch-kubernetes-docs --ref 7ff168ffa18eb581d9cf0cbfb959f81dae6d78fd --output raw/kubernetes/current
uv run --locked llm-triage-eval --config-file llm_triage_eval.toml build-chunks --domain kubernetes
uv run --locked llm-triage-eval --config-file llm_triage_eval.toml validate-eval-examples --domain kubernetes --examples-file data/eval_subsets/kubernetes/smoke.jsonl
uv run --locked llm-triage-eval --config-file llm_triage_eval.toml validate-eval-examples --domain kubernetes --examples-file data/eval_subsets/kubernetes/expanded.jsonl
uv run --locked llm-triage-eval --config-file llm_triage_eval.toml index-docs --domain kubernetes
```

If the corpus already exists, inspect `raw/kubernetes/current/manifest.json` before reusing it. `--replace` deletes the existing corpus and is not part of the default setup. Indexing calls the embedding provider.

Stop if either validator reports errors. Smoke-10 and the 50-example expanded set pass static validation against the pinned corpus. This checks token grounding, not factual correctness or equivalent meaning across aliases. Review the generated questions, references, and rubric before baseline promotion; [ROADMAP P1](LEGACY_ROADMAP.md#p1-reproducible-local-demo) tracks the remaining semantic review.

If you have a compatible `support_graph.pg.dump`, restore it instead of indexing. Use a disposable local database; this command replaces existing database objects. You still need matching local corpus metadata and chunks. The dump's embedding model must match the runtime config.

```bash
docker compose up -d postgres
docker compose exec -T postgres pg_restore -U postgres -d support_graph --clean --if-exists < support_graph.pg.dump
```

Check local database health and collection counts:

```bash
docker compose ps postgres
docker compose exec -T postgres psql -U postgres -d support_graph -c 'SELECT c.name, count(e.collection_id) AS chunks FROM langchain_pg_collection c LEFT JOIN langchain_pg_embedding e ON e.collection_id = c.uuid GROUP BY c.name;'
```

Compare the selected collection's count with the chunk JSONL. These Docker commands check the Compose database; if your DSN points elsewhere, check that database instead.

Check hosted dataset access, then run smoke evaluation:

```bash
uv run --locked llm-triage-eval --config-file llm_triage_eval.toml doctor --domain kubernetes --subset smoke
uv run --locked llm-triage-eval --config-file llm_triage_eval.toml eval --domain kubernetes --subset smoke
```

`doctor` checks LangSmith connectivity, dataset, and baseline access without model calls or dataset writes. It does not check corpus files, chunks, or pgvector. A missing dataset is expected before the first eval publishes it. `State: ready` means the dataset exists and can still accompany `Promoted baseline: missing`.

Evaluation calls model providers and writes a hosted experiment plus local artifacts under `outputs/evals/runs/<run-id>/`. Exit codes are `0` for passed, `1` for regressed, and `2` for invalid. The first completed run can exit `2` solely because no promoted baseline exists. Check the reported reasons before proceeding.

For the initial baseline, run from a clean Git checkout. Review the experiment, `summary.md`, failures, and traces. If execution and feedback are complete and the only gate reason is `No promoted baseline for dataset`, promote that reviewed experiment. Substitute its experiment ID, not the local run ID:

```bash
uv run --locked llm-triage-eval --config-file llm_triage_eval.toml baseline-promote --experiment-id <experiment-id> --reason "Initial reviewed smoke baseline"
uv run --locked llm-triage-eval --config-file llm_triage_eval.toml eval --domain kubernetes --subset smoke
```

Promotion records the baseline for that exact dataset and writes a verified evidence ZIP under `outputs/baselines/`. It requires a completed experiment, required feedback, and clean Git metadata. Review later regressions rather than promoting them automatically. Expanded evaluation needs its own baseline because its dataset differs.

`eval` prints a run-directory path such as `outputs/evals/runs/<run-id>`. Use its final path segment as `--run-id` for inspection, then open the workbench:

```bash
uv run --locked llm-triage-eval --config-file llm_triage_eval.toml review-failures --run-id <run-id>
uv run --locked llm-triage-eval --config-file llm_triage_eval.toml trace-show --run-id <run-id> --example-id <example-id>
uv run --locked llm-triage-eval --config-file llm_triage_eval.toml ui --host 127.0.0.1 --port 8008
```

Open `http://127.0.0.1:8008` and inspect the new eval, one example, its trace, and the summary. Existing artifacts can be browsed without running another evaluation.

For command dispatch and handler responsibilities, see `CLI_HANDLERS.md`.
For where-to-change-what and an index of commands and stream events, see `MAP.md`.

## Development checks

Install the locked dev tools and Git hook (replaces an existing pre-commit shim):

```bash
uv sync --locked --dev
uv run --locked prek install -f
```

Run repository checks before handing off a change:

```bash
make check
uv run --locked pytest
```

`prek` reads `.pre-commit-config.yaml`. Hooks check file hygiene, YAML/TOML,
large added files, private keys, Ruff lint/format, lockfile freshness, and
whole-project types. Hygiene and Ruff hooks may edit files; review changes and
rerun. Keep the Ruff hook revision aligned with `uv.lock`. Tests skip live
integration checks unless `--run-integration` is passed.

Tool settings live in `ruff.toml` and `ty.toml` (both tools use TOML, not YAML).
Ruff checks basic correctness, imports, common bug patterns, modern Python syntax,
and unused suppressions. ty uses its default type checks plus errors for blanket
and unused ignore comments, missing generic type arguments, and unsound returns.
Both infer the Python version from
`project.requires-python` in `pyproject.toml`.
