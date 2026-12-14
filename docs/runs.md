# Reported evaluations

Each reported evaluation is listed here with what it used. Two evaluations are comparable when their prompt, scenarios, runbooks and retrieval columns match. Each evaluation's files are in its folder under [`results/`](../results/).

| Evaluation | Date | Model | Endpoint | Prompt | Scenarios | Runbooks | Retrieval | Agent runs | Cost | Report |
|---|---|---|---|---|---|---|---|---|---|---|
| DeepSeek V4.1 Flash | 2026-11-16 | `deepseek/deepseek-v4.1-flash-1017` | DeepInfra | v1 (`3c64924c027c`) | `0684faf3f0d2` | `f9cfb3eacca4` | `text-embedding-3-small`, top 4, cosine | 263 | $0.45 | [report](../results/deepseek-v4.1-flash/report.md) |
| Mistral Small 3.2 | 2026-11-21 | `mistralai/mistral-small-3.2-24b-instruct` | `deepinfra/fp8` | v1 (`3c64924c027c`) | `0684faf3f0d2` | `f9cfb3eacca4` | `text-embedding-3-small`, top 4, cosine | 264 | $0.53 | [report](../results/mistral-small-3.2/report.md) |

Both evaluations used 8 scenarios, the arms `cluster`, `cluster+runbooks`, `cluster+docs` and `all`, seeds 11, 12 and 13, and 3 repeats. Arms without runbooks got 1 repeat on the runbook tier. The DeepSeek evaluation also includes the rules baseline, which uses no model.

## What an evaluation folder holds

Every evaluation folder under `outputs/triage/runs/` records:

- `manifest.json`: the model, the endpoint and the inference settings. Also `prompt_version`, `prompt_sha`, `scenarios_sha`, `runbooks_sha`, `runbook_index_sha` and `retrieval` (embedding model, top k, distance), and the git commit as secondary detail.
- `prompt.md`: the exact prompts and tool schemas.
- `inputs/scenarios/` and `inputs/runbooks/`: copies of the scenario and runbook files. `diff -r evalA/inputs evalB/inputs` shows what changed between two evaluations, without git.
- `results.jsonl`, `traces/` and `summary.md`: one result and one trace per run, plus the summary.

The hashes come from `tree_sha` and `prompt_sha` in `triage/harness.py`.

**The runbook index.** The agent doesn't read the runbook files. `search_runbooks` embeds the agent's query and returns the 4 nearest chunks from a Postgres (pgvector) index, by cosine distance. There is no keyword match and no reranker, so the embedding model decides which runbooks the agent sees, distractors included. Each search result is rendered from the chunk text stored in the index.

Before any evaluation with a runbooks arm, the harness checks the index and stops before touching the cluster if any of these fail:
- every chunk's stored text and metadata equal the chunks the current files produce, with none missing or extra;
- the text each vector was computed from equals what the files produce now;
- the index records the retrieval settings it was built with (embedding model, top k, distance), and they are the ones queries use.

The vectors themselves aren't recomputed. That would cost an embedding call per chunk, and the API isn't bit-exact. `runbook_index_sha` and `retrieval` record what the agent could be shown and how it was ranked. Rebuild the index with `uv run python -m triage.runbooks index`, and run the same check by hand with `uv run python -m triage.runbooks check`.

## What `results/` holds

The evaluation folders hold traces of several MB each, so they stay local. Each `results/<evaluation>/` keeps the small files:

- `report.md`: the combined report.
- `results.jsonl`: every scored run.
- `manifests/`: one manifest per harness invocation.
- `prompt.md` and `inputs/`.
- `folders.txt`: the local evaluation folders it was built from.

The Mistral evaluation also keeps `run.sh`, the script that ran it.

These two evaluations predate input saving, so their `prompt.md` and `inputs/` were rebuilt afterwards from git. The Mistral evaluation's commit, `bd7daf6`, is in the history. The DeepSeek evaluation's own commit, `2752029`, is not, because the history was rewritten after the evaluation. Its inputs come from `1c4d630`, committed one minute before the evaluation started. `5a827cf` before it and `d44da5b` after it give the same prompt, scenarios and runbooks hashes, so the inputs are pinned down either way.

For these two evaluations the runbook index can't be checked after the fact. The runbook files didn't change between the two evaluations. Today's index matches them, both in the shown text and in the embedded text (`29114ec59b6c`). The embedding model was the fixed default `openai/text-embedding-3-small` at every commit from the first runbook index through both evaluations, and the stored vectors have its 1536 dimensions. Both evaluations used `TOP_K = 4` and cosine distance, the default in `langchain-postgres` 0.0.17, locked at both commits. The index was built before retrieval settings were recorded, so on 2026-11-22 they were written into its collection metadata, with the vectors left unchanged.

## Evaluation notes

- DeepSeek V4.1 Flash: 7 harness invocations from a worktree pinned to the predictions commit. One run was invalid, a validator error on a malformed submission. 20 of 23 pre-committed predictions held.
- Mistral Small 3.2: 18 harness invocations, one tier and one seed each, with 1 worker. They ran from a worktree pinned at `bd7daf6`. One earlier launch stopped after 49 runs on a DeepInfra HTTP 429 and was discarded whole. Another was stopped by hand to fix the log output. 12 of 22 pre-committed predictions held.
