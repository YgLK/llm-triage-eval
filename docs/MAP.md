# Repo Map

Where to change what, and how to verify it. `tests/test_repo_map.py` enforces
that the paths listed here exist, that every module in `triage/` is listed, and
that every runnable module has an entry under Commands.

## Where to change what

| Task | Code | Representative test | Verify command |
| --- | --- | --- | --- |
| Harness (CLI, run loop, arms and what each one enables, writing the run folder) | `triage/harness.py`, `triage/arms.py` | `tests/triage/test_harness.py` | `uv run pytest tests/triage/test_harness.py -q` |
| Scenario setup (healthy app, fault injection, symptom wait, RBAC self-check) | `triage/scenario_setup.py` | `tests/triage/test_harness.py` | `uv run pytest tests/triage -q` |
| Scoring (diagnosis against the answer key, evidence quotes, token usage) | `triage/scoring.py` | `tests/triage/test_harness.py` | `uv run pytest tests/triage/test_harness.py -q` |
| Result record (one typed record per run, reading and writing `results.jsonl`) | `triage/result.py` | `tests/triage/test_result.py` | `uv run pytest tests/triage/test_result.py -q` |
| Kubernetes kind spellings (canonical and plural kinds for scoring, fixes, replay and tools) | `triage/kinds.py` | `tests/triage/test_result.py` | `uv run pytest tests/triage/test_result.py -q` |
| Run summary (Markdown tables, run folder location) | `triage/summary.py` | `tests/triage/test_harness.py` | `uv run pytest tests/triage/test_harness.py -q` |
| Scenario templates | `triage/scenario.py`, `scenarios/` | `tests/triage/test_scenario.py` | `uv run pytest tests/triage/test_scenario.py -q` |
| Symptom and recovery checks | `triage/checks.py` | `tests/triage/test_checks.py` | `uv run pytest tests/triage/test_checks.py -q` |
| Cluster lifecycle (kind, namespaces, RBAC, local registry) | `triage/cluster.py`, `triage/kind-config.yaml` | `tests/triage/test_harness.py` | `uv run pytest tests/triage -q` |
| Fix verification (patch validation, apply, global invariants) | `triage/fix.py` | `tests/triage/test_fix.py` | `uv run pytest tests/triage/test_fix.py -q` |
| Agent (hand-written loop, read-only cluster tools) | `triage/agent.py`, `triage/tools.py` | `tests/triage/test_agent.py`, `tests/triage/test_tools.py` | `uv run pytest tests/triage/test_agent.py tests/triage/test_tools.py -q` |
| Prompts (every prompt the agent sends, `PROMPT_VERSION`; the test pins each version to its hash) | `triage/prompts.py` | `tests/triage/test_prompts.py` | `uv run pytest tests/triage/test_prompts.py -q` |
| Runbook index (chunking, pgvector collection, `search_runbooks` tool) | `triage/runbooks.py`, `runbooks/` | `tests/triage/test_runbooks.py` | `uv run pytest tests/triage/test_runbooks.py -q` |
| Public docs search (Context7 backend, disk cache, `search_docs` tool) | `triage/docs.py` | `tests/triage/test_docs.py` | `uv run pytest tests/triage/test_docs.py -q` |
| Rules baseline (diagnosis without a model) | `triage/rules.py` | `tests/triage/test_rules.py` | `uv run pytest tests/triage/test_rules.py -q` |
| Combined report (merge run folders, check predictions, classify failures) | `triage/report.py` | `tests/triage/test_report.py` | `uv run pytest tests/triage/test_report.py -q` |
| Replay (re-apply saved fixes rejected only for their kind) | `triage/replay.py` | `tests/triage/test_replay.py` | `uv run pytest tests/triage/test_replay.py -q` |
| Settings (`.env` secrets, model endpoints) | `triage/settings.py`, `.env.example` | `tests/triage/test_settings.py` | `uv run pytest tests/triage/test_settings.py -q` |

## Commands

- `python -m triage.harness` -> run scenario templates against the local kind cluster (`--seeds`, `--repeats`, `--only`, `--arms`, `--model`, `--provider`, `--workers` for runs at once), score each diagnosis, apply and verify each proposed fix, and write a run folder with the manifest, results, traces and a Markdown summary; needs Docker, kind and kubectl; `--reference-fix` skips the agent and applies each scenario's own reference fix, with no model calls
- `python -m triage.runbooks index` -> rebuild the runbook collection in pgvector from `runbooks/`; needs Postgres and an OpenRouter key; `python -m triage.runbooks search` runs one query against it; `python -m triage.runbooks check` compares the index with the files (the harness runs the same check before any runbooks arm)
- `python -m triage.docs` -> run one public-docs query through Context7 and the disk cache; needs `CONTEXT7_API_KEY` in the secrets file
- `python -m triage.report` -> combine saved run folders into one report, compare each prediction of one milestone (`--predictions m7|m8`) with its outcome and count failures by cause; reads results from disk and reruns nothing
- `python -m triage.replay` -> recreate incidents from a saved `results.jsonl` and re-apply fixes that were rejected only for their kind, with `--allow-kind`; calls no model and changes no saved result; needs Docker, kind and kubectl

## Verify

```bash
make check                 # prek: ruff, ruff format, ty, lockfile
uv run pytest -q           # offline suite; needs no cluster and no model
```
