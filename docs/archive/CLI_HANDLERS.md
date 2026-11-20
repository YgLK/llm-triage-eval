# CLI Handlers

> Archived. This CLI was removed from `main` and is kept at the `v0-rag-qa` tag.

How the documentation Q&A CLI commands dispatched into the
application. This is operational CLI documentation, not a Kubernetes baseline or
eval finding.

## Dispatch

Global arguments are declared in `llm_triage_eval/cli/parser.py`:

- `--config-file`: optional settings TOML
- `--secrets-file`: optional `.env` secrets file

Subcommands are registered by `build_parser(handlers)`. The parser does not
import command implementations directly; it receives a `CliHandlers` callback
bundle and stores the selected callback on `args.func`.

`llm_triage_eval/cli/handlers.py::main` is the runtime entrypoint:

1. Build the parser.
2. Parse global args and the selected subcommand.
3. Load `Settings` from `--config-file` and `--secrets-file`.
4. Configure command logging.
5. Call `args.func(args)`.

```mermaid
sequenceDiagram
    participant User as user
    participant Parser as argparse parser
    participant Setup as settings/logging
    participant Handler as selected handler
    participant Domain as domain/config/artifacts/providers
    participant Terminal as terminal output

    User->>Parser: llm-triage-eval ... <command>
    Parser->>Setup: parse args, resolve args.func
    Setup->>Setup: load Settings, configure logging
    Setup->>Handler: args.func(args)
    Handler->>Domain: call data, retrieval, runtime, eval, or UI modules
    Domain-->>Handler: result/artifact status
    Handler-->>Terminal: print concise status block
```

## Data Prep

### `fetch-kubernetes-docs`

- For: fetch a pinned `kubernetes/website` docs snapshot.
- Call path: `_fetch_kubernetes_docs` -> `Settings.load` -> `data.kubernetes.fetch_kubernetes_docs`.
- Reads: config for project-root resolution.
- Writes: raw corpus directory, default `raw/kubernetes/current`.
- Use when: bootstrapping or refreshing the local Kubernetes corpus.
- Requirements: network access to the upstream repository; `--replace` required if replacing an existing output dir.

### `build-chunks`

- For: turn raw domain docs into section-aware retrieval chunks.
- Call path: `_build_chunks` -> `load_documents` -> `build_chunks` -> `write_chunks_jsonl`.
- Reads: configured dataset root, domain docs.
- Writes: chunk JSONL, default `data/derived/chunks/<domain>.jsonl`.
- Use when: corpus changed, chunk sizing changed, or chunk artifact missing.
- Requirements: local corpus present.

### `build-subsets`

- For: build deterministic smoke and frozen eval subset JSONL files from examples.
- Call path: `_build_subsets` -> `load_jsonl` -> `build_subset` -> `write_subset_jsonl`.
- Reads: `--examples-file`.
- Writes: `smoke.jsonl` and `frozen_experiment.jsonl` under `--output-dir` or `data/eval_subsets`.
- Use when: deriving stable eval subsets from a larger example file.
- Requirements: input examples with answer-mode rows.

## Index And Model Prep

### `benchmark-embeddings`

- For: measure embedding throughput over a chunk sample.
- Call path: `_benchmark_embeddings` -> runtime index config validation -> `_ensure_chunk_artifact` -> `load_benchmark_chunk_records` -> `benchmark_embeddings`.
- Reads: runtime config, chunk JSONL, embedding provider settings.
- Writes: terminal benchmark report only.
- Use when: estimating full indexing time or checking embedding provider latency.
- Requirements: valid indexing config and embedding provider; may build chunks if missing.

### `index-docs`

- For: populate pgvector from chunk records.
- Call path: `_index_docs` -> runtime index config validation -> `_ensure_chunk_artifact` -> `load_chunk_records` -> `index_documents`.
- Reads: runtime config, chunk JSONL.
- Writes: pgvector collection; may drop/recreate it with `--recreate`.
- Use when: after building chunks, changing embedding model, or creating a fresh local DB.
- Requirements: Postgres/pgvector reachable; embedding provider configured.

### `doctor`

- For: read-only LangSmith connectivity, dataset, and baseline checks for the selected domain and subset.
- Call path: `_doctor` -> `Settings.load` -> hosted config validation -> `load_eval_examples` -> dataset digest -> gateway ping and dataset lookup -> `find_promoted_baseline`.
- Reads: settings, local eval examples, LangSmith dataset and experiment metadata.
- Writes: terminal status only; no dataset publication, eval, model calls, or output directories.
- Use when: checking hosted access before evaluation. A missing dataset is expected before the first eval publishes it.
- Requirements: hosted-eval configuration and LangSmith access. Exit `0` means the dataset exists, even if the promoted baseline is missing. Corpus, chunks, pgvector, and local run artifacts are not checked.

## Runtime And Eval

### `run`

- For: run the retrieval-backed graph for one stored example.
- Call path: `_run_example` -> runtime config validation -> `load_example_record` -> index preflight -> `run_graph_async` -> `format_run_output`.
- Reads: eval example JSONL/subset files, runtime config, pgvector index.
- Writes: standalone run manifest, result, and trace under `outputs/runs`.
- Use when: inspecting one example with optional `--verbose` evidence and trace detail.
- Requirements: chat provider, embedding provider, Postgres/pgvector index, example record.

### `eval`

- For: run the evaluation harness over a split/subset.
- Call path: `_eval_split` -> hosted config validation -> `load_eval_examples` -> `run_hosted_evaluation` -> `write_eval_run` -> `format_eval_output`.
- Reads: eval subset/examples, runtime config, pgvector index.
- Writes: eval run artifacts under `outputs/evals/runs/<run-id>` (manifest, metrics, predictions, traces, gate verdict).
- Use when: measuring retrieval, generation, grounding, citations, and failure buckets against the promoted baseline.
- Requirements: chat provider, embedding provider, Postgres/pgvector index, LangSmith.

Exit codes are `0` for passed, `1` for regressed, and `2` for invalid. A completed experiment without a promoted baseline has an invalid comparison. See [README baseline bootstrap](archive/LEGACY_RAG.md#run) before the first evaluation.

### `baseline-promote`

- For: explicitly select a reviewed experiment as the baseline for its immutable dataset.
- Call path: `_baseline_promote` -> hosted config validation -> `promote_baseline` -> export and verify evidence -> update and reread experiment metadata.
- Reads: hosted experiment, feedback, trace records, and the domain's smoke policy. Smoke and expanded policies currently have identical feedback requirements.
- Writes: verified ZIP under `outputs/baselines` and a baseline marker on the hosted experiment.
- Use when: establishing the first baseline or intentionally replacing one after review. Supply an experiment ID and a reason.
- Requirements: completed experiment, clean Git metadata, matching metric schema, no execution errors, and required feedback. Promotion validates completeness, not an absolute quality threshold.

### `baseline-export`

- For: export an experiment's evidence without changing its baseline marker.
- Call path: `_baseline_export` -> hosted config validation -> `export_baseline` -> ZIP write and checksum verification.
- Reads: hosted experiment and trace records.
- Writes: verified ZIP under `outputs/baselines`.
- Use when: preserving a reviewable experiment snapshot.
- Requirements: hosted-eval configuration and LangSmith access.

### `experiment-smoke10`

- For: run predefined Smoke-10 experiment variants and comparison output.
- Call path: `_experiment_smoke10` -> hosted config validation -> `run_smoke10_experiment_async` -> `load_eval_examples` and hosted variant runs -> `format_experiment_output`.
- Reads: smoke eval subset, runtime config, pgvector index.
- Writes: tagged LangSmith experiments; prints study ID, experiment IDs, and comparison recommendation.
- Use when: comparing graph variants on a small stable subset.
- Requirements: chat provider, embedding provider, Postgres/pgvector index, corpus manifest, chunks, and LangSmith.

## Inspection

### `review-failures`

- For: inspect failure examples and review artifacts from one completed eval run.
- Call path: `_review_failures` -> `_required_eval_run_dir` -> `load_jsonl(failures.jsonl)` -> `format_review_failures_output`.
- Reads: `outputs/evals/runs/<run-id>/failures.jsonl` and sibling artifacts.
- Writes: terminal failure summary only.
- Use when: filtering failures by label, target mode, or display limit.
- Requirements: complete eval run artifacts.

### `trace-show`

- For: inspect the trace summary for one evaluated example.
- Call path: `_trace_show` -> `_required_eval_run_dir` -> `trace_index.json` lookup -> `load_trace_events` -> `summarize_trace_events` -> `format_trace_show_output`.
- Reads: eval run `trace_index.json` and selected trace JSONL under `traces/`.
- Writes: terminal trace summary only.
- Use when: debugging graph path, decision points, and latencies for one example.
- Requirements: complete eval run artifacts with trace files.

## Eval Authoring

### `validate-eval-examples`

- For: validate curated eval examples against the pinned chunk corpus.
- Call path: `_validate_eval_examples` -> `_resolve_chunk_file` -> `load_examples` -> `load_subset_jsonl` -> `build_chunk_index` -> `validate_examples`.
- Reads: examples JSONL and chunk JSONL.
- Writes: terminal validation report only.
- Use when: checking candidates or final subsets before eval/promotion.
- Requirements: local chunk artifact; no provider calls.

### `promote-eval-examples`

- For: merge verified candidates into the final expanded subset.
- Call path: `_promote_eval_examples` -> `_resolve_chunk_file` -> `load_examples` -> `validate_examples` -> `promote_examples`.
- Reads: candidates JSONL, chunk JSONL, optional existing target file.
- Writes: target subset JSONL, default `data/eval_subsets/<domain>/expanded.jsonl`.
- Use when: moving reviewed candidates into the eval suite.
- Requirements: local chunk artifact and validation-clean candidates; no provider calls.

## Variance And Model Gates

### `eval-variance`

- For: repeat eval runs to attribute metric variance and assert deterministic retrieval.
- Call path: `_eval_variance` -> hosted config validation -> `load_eval_examples` -> `build_eval_config` -> `run_variance_study_async`.
- Reads: eval subset, runtime config, pgvector index.
- Writes: repeated tagged LangSmith experiments; prints study ID, experiment IDs, retrieval determinism, and recommended repeat count. The CLI does not call the legacy local report writer.
- Use when: estimating recommended repeat count or separating generation variance from retrieval drift.
- Requirements: chat provider, embedding provider, Postgres/pgvector index, corpus manifest, chunks, and LangSmith.

### `model-ab-compatibility`

- For: gate a candidate OpenRouter chat model before model A/B work.
- Call path: `_model_ab_compatibility` -> hosted config validation -> `load_eval_examples` -> `build_eval_config` -> `run_compatibility_gate_async`.
- Reads: eval subset, runtime config, pgvector index.
- Writes: a tagged LangSmith experiment and terminal pass/fail report for fallback and runtime-error counts.
- Use when: confirming candidate structured-output support and fallback tolerance.
- Requirements: OpenRouter candidate chat model, embedding provider, Postgres/pgvector index, corpus manifest, chunks, and LangSmith.

## Workbench

### `ui`

- For: serve the local SupportGraph Workbench.
- Call path: `_serve_ui` -> `Settings.load` -> `llm_triage_eval.ui.create_app(build_loader(settings))` -> `uvicorn.run`.
- Reads: local settings and existing run/eval/report/trace artifacts through the UI loader.
- Writes: no CLI artifacts directly; live UI actions may create standalone run artifacts.
- Use when: browsing runs, evals, reports, traces, and live examples in a local web UI.
- Requirements: `uvicorn` app dependencies; provider/index requirements depend on UI action.

## Command List

Current parser commands:

- `fetch-kubernetes-docs`
- `build-chunks`
- `build-subsets`
- `benchmark-embeddings`
- `index-docs`
- `run`
- `eval`
- `baseline-promote`
- `baseline-export`
- `experiment-smoke10`
- `review-failures`
- `trace-show`
- `ui`
- `validate-eval-examples`
- `promote-eval-examples`
- `eval-variance`
- `model-ab-compatibility`
- `doctor`
