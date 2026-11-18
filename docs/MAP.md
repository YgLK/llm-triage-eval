# Repo Map

Where to change what, and how to verify it. `tests/test_repo_map.py` enforces
that the paths, CLI command names, and event kinds listed here stay accurate.

## Where to change what

| Task | Code | Representative test | Verify command |
| --- | --- | --- | --- |
| CLI command | `llm_triage_eval/cli/parser.py` + `llm_triage_eval/cli/handlers.py` | `tests/app/test_cli_doctor.py` | `uv run pytest tests/app -q` |
| Corpus fetch & data prep | `llm_triage_eval/data/kubernetes.py` + `llm_triage_eval/data/chunks.py` | `tests/data/test_kubernetes.py` | `uv run pytest tests/data -q` |
| Indexing & retrieval | `llm_triage_eval/retrieval/index.py` + `llm_triage_eval/retrieval/retrieve.py` | `tests/retrieval/test_retrieve.py` | `uv run pytest tests/retrieval -q` |
| Graph nodes & stream events | `llm_triage_eval/runtime/graph.py` + `llm_triage_eval/runtime/nodes.py` + `llm_triage_eval/runtime/schemas.py` | `tests/runtime/test_graph.py` | `uv run pytest tests/runtime -q` |
| Prompts | `llm_triage_eval/runtime/prompts.py` | `tests/runtime/test_prompts.py` | `uv run pytest tests/runtime/test_prompts.py -q` |
| Providers & config | `llm_triage_eval/providers.py` + `llm_triage_eval/config/runtime.py` | `tests/config/test_runtime.py` | `uv run pytest tests/config -q` |
| Evaluation metrics & runs | `llm_triage_eval/evaluation/evaluate.py` | `tests/evaluation/test_evaluate.py` | `uv run pytest tests/evaluation -q` |
| Baselines & regression policy | `llm_triage_eval/evaluation/baselines.py` + `llm_triage_eval/evaluation/policy.py` | `tests/evaluation/test_policy.py` | `uv run pytest tests/evaluation/test_baselines.py tests/evaluation/test_policy.py -q` |
| UI workbench | `llm_triage_eval/ui/` | `tests/ui/` | `uv run pytest tests/ui -q` |
| Dev tools | `dev_tools/` | `tests/dev_tools/` | `uv run pytest tests/dev_tools -q` |
| Incident triage harness (scenario templates, checks, cluster lifecycle, run report) | `triage/harness.py`, `triage/scenario.py`, `triage/checks.py`, `triage/cluster.py`, `scenarios/` | `tests/triage/test_scenario.py`, `tests/triage/test_checks.py`, `tests/triage/test_harness.py` | `uv run pytest tests/triage -q` |
| Incident triage fix verification (patch validation, apply, global invariants) | `triage/fix.py` | `tests/triage/test_fix.py` | `uv run pytest tests/triage/test_fix.py -q` |
| Incident triage runbook index (chunking, pgvector collection, `search_runbooks` tool) | `triage/runbooks.py`, `runbooks/` | `tests/triage/test_runbooks.py` | `uv run pytest tests/triage/test_runbooks.py -q` |
| Incident triage public docs search (Context7 backend, disk cache, `search_docs` tool) | `triage/docs.py` | `tests/triage/test_docs.py` | `uv run pytest tests/triage/test_docs.py -q` |
| Incident triage combined report (merge run folders, check predictions, classify failures) | `triage/report.py` | `tests/triage/test_report.py` | `uv run pytest tests/triage/test_report.py -q` |
| Incident triage replay (re-apply saved fixes rejected only for their kind) | `triage/replay.py` | `tests/triage/test_replay.py` | `uv run pytest tests/triage/test_replay.py -q` |
| Incident triage rules baseline (diagnosis without a model) | `triage/rules.py` | `tests/triage/test_rules.py` | `uv run pytest tests/triage/test_rules.py -q` |
| Incident triage agent (hand-written loop, read-only cluster tools) | `triage/agent.py`, `triage/tools.py` | `tests/triage/test_agent.py`, `tests/triage/test_harness.py` | `uv run pytest tests/triage -q` |
| AWS slide experiment | `dev_tools/aws_prepare.py`, `dev_tools/aws_pilot.py`, `dev_tools/aws_compare.py`, `dev_tools/aws_followup.py` | `tests/dev_tools/test_aws_prepare.py`, `tests/dev_tools/test_aws_pilot.py`, `tests/dev_tools/test_aws_compare.py`, `tests/dev_tools/test_aws_followup.py` | `uv run pytest tests/dev_tools/test_aws_prepare.py tests/dev_tools/test_aws_pilot.py tests/dev_tools/test_aws_compare.py tests/dev_tools/test_aws_followup.py tests/test_repo_map.py -q` |
| Reproduce a full flow offline | `tests/_flow.py` | `tests/evaluation/test_flow.py` | `uv run pytest tests/evaluation/test_flow.py -q` |
| Hosted eval run artifacts & gate | `llm_triage_eval/evaluation/hosted.py` + `llm_triage_eval/evaluation/evaluate.py` (`write_eval_run`) | `tests/evaluation/test_flow.py` + `tests/evaluation/test_hosted.py` | `uv run pytest tests/evaluation/test_flow.py tests/evaluation/test_hosted.py -q` |

To inspect the flow artifacts on disk, run
`uv run pytest tests/evaluation/test_flow.py --basetemp=outputs/tmp-flow` and open
the run dir under outputs/tmp-flow (`manifest.json`, `predictions.jsonl`, traces/).

## Quality gate workflow

Configure providers and LangSmith, then establish the first reviewed baseline
using [README setup](archive/LEGACY_RAG.md#run). `doctor` checks hosted access only.
Postgres, the selected index, and local corpus/chunk artifacts need separate checks.

Change code or prompts, then run
`uv run grounded-support-rag eval --domain kubernetes --subset smoke`.

Exit codes: 0 = passed, 1 = regressed, 2 = invalid (execution/feedback errors or
no/incompatible baseline — an infrastructure signal, not a quality verdict).
Each run writes outputs/evals/runs/<run_id>/ (summary.md, failures.jsonl,
traces/, gate verdict in manifest.json) and shows in the workbench
(`make ui`). Policies live in `data/eval_policies/kubernetes`/*.toml. Promote a
completed experiment to baseline with
`uv run grounded-support-rag baseline-promote --experiment-id <id> --reason "..."`.

## CLI commands

Subcommands registered in `llm_triage_eval/cli/parser.py` (`build_parser`);
handlers live in `llm_triage_eval/cli/handlers.py`.

- `fetch-kubernetes-docs` -> `_fetch_kubernetes_docs`: snapshot Kubernetes docs into raw/kubernetes/ (gitignored)
- `build-chunks` -> `_build_chunks`: build section-aware chunks
- `build-subsets` -> `_build_subsets`: build deterministic eval subsets
- `benchmark-embeddings` -> `_benchmark_embeddings`: benchmark local embedding throughput
- `index-docs` -> `_index_docs`: index chunks into pgvector
- `run` -> `_run_example`: run the graph for one example
- `eval` -> `_eval_split`: run the evaluation harness
- `baseline-promote` -> `_baseline_promote`: promote a run to baseline
- `baseline-export` -> `_baseline_export`: export a baseline snapshot
- `experiment-smoke10` -> `_experiment_smoke10`: smoke experiment over 10 examples
- `review-failures` -> `_review_failures`: inspect failures from a run
- `trace-show` -> `_trace_show`: print a run trace
- `ui` -> `_serve_ui`: serve the workbench UI
- `validate-eval-examples` -> `_validate_eval_examples`: validate eval example files
- `promote-eval-examples` -> `_promote_eval_examples`: promote eval examples
- `eval-variance` -> `_eval_variance`: estimate eval metric variance
- `model-ab-compatibility` -> `_model_ab_compatibility`: check model A/B compatibility
- `doctor` -> `_doctor`: check LangSmith connectivity, dataset, and baseline access

## Standalone developer commands

- `python -m triage.runbooks index` -> rebuild the runbook collection in pgvector from `runbooks/`; needs Postgres and the embedding provider; `python -m triage.runbooks search` runs one query against it
- `python -m triage.docs` -> run one public-docs query through Context7 and the disk cache; needs `CONTEXT7_API_KEY` in the secrets file
- `python -m triage.report` -> combine saved run folders into one report, compare each M7 prediction with its outcome and count failures by cause; reads results from disk and reruns nothing
- `python -m triage.replay` -> recreate incidents from a saved `results.jsonl` and re-apply fixes that were rejected only for their kind, with `--allow-kind`; calls no model and changes no saved result; needs Docker, kind and kubectl
- `python -m triage.harness` -> run scenario templates against the local kind cluster (`--seeds`, `--repeats`, `--only`, `--arms`, `--model`, `--provider`), score each diagnosis, apply and verify each proposed fix, and write a run folder with the manifest, results, traces and a Markdown summary; needs Docker, kind and kubectl; `--reference-fix` skips the agent and applies each scenario's own reference fix, with no model calls
- `python -m dev_tools.aws_pilot run` -> compare no-retrieval, keyword-text and manually selected AWS slide answers; separate paired source-image development experiment
- `python -m dev_tools.aws_pilot score` -> score a completed AWS pilot run against its course key; preserve versioned citation prompt contracts for historical runs
- `python -m dev_tools.aws_prepare` -> prepare and verify frozen AWS test inputs
- `python -m dev_tools.aws_compare` -> validate and summarize paired AWS test runs
- `python -m dev_tools.aws_followup` -> protocol-bound preflight, execution gate, and paired report for the smaller-model AWS follow-up run
- [AWS slide pilot guide](AWS_PILOT.md)
- [AWS evidence-retrieval case study](AWS_CASE_STUDY.md)

## Graph stream events

`GraphStreamEventKind` values in `llm_triage_eval/runtime/schemas.py`.

- `query_ready` -> `prepare_query_node` in `llm_triage_eval/runtime/graph.py`
- `query_refined` -> `refine_query_node` in `llm_triage_eval/runtime/graph.py`
- `retrieval_complete` -> `retrieve_docs_node` in `llm_triage_eval/runtime/graph.py`
- `evidence_graded` -> `grade_evidence_node` in `llm_triage_eval/runtime/graph.py`
- `response_started` -> `_response_started_event` in `llm_triage_eval/runtime/nodes.py`
- `response_delta` -> `_emit_buffered_response_preview` / `_emit_streaming_answer_preview` in `llm_triage_eval/runtime/nodes.py`
- `response_completed` -> `finalize_node` in `llm_triage_eval/runtime/graph.py`
- `fallback` -> `_emit_fallback_event` in `llm_triage_eval/runtime/graph.py`
- `error` -> `astream_graph_events` in `llm_triage_eval/runtime/graph.py`

## Canonical examples

- CLI command: `doctor` — `_register_doctor` in `llm_triage_eval/cli/parser.py`, `_doctor` in `llm_triage_eval/cli/handlers.py`, tested by `tests/app/test_cli_doctor.py`
- Graph event: `retrieval_complete` — `RetrievalCompleteEvent` in `llm_triage_eval/runtime/schemas.py`, emitted by `retrieve_docs_node` in `llm_triage_eval/runtime/graph.py`, tested by `tests/runtime/test_graph.py`
- Eval metric: `doc_recall_at_k` in `llm_triage_eval/evaluation/evaluate.py`, tested by `tests/evaluation/test_evaluate.py`

## Verify

```bash
make check                           # prek: ruff, ruff format, ty, lockfile
uv run pytest -m "not integration"   # offline suite
uv run pytest --run-integration      # needs live Postgres and Ollama
uv run ruff check
uv run ruff format --check
uv run ty check
```
