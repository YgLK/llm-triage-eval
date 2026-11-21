# LLM Triage Eval

An evaluation harness for a Kubernetes incident triage agent. It injects a known fault into a local cluster, lets an agent investigate with read-only tools, applies the fix the agent proposes, and checks whether the cluster recovered.

The question it answers: **what does each knowledge source add?** The agent can use the live cluster, a team's private runbooks, and current public documentation. Each source can be switched off, so the evaluation measures what it contributes to the fix.

> **Status:** version 1 is complete. The [case study](docs/TRIAGE_CASE_STUDY.md) has the method, the results and the limits.

**Where to read.** Start with the [case study](docs/TRIAGE_CASE_STUDY.md). The predictions were committed before each run ([M7](docs/design/m7-predictions.md), [M8](docs/design/m8-predictions.md)). The [run index](docs/runs.md) lists each reported run with its model, prompt version and input hashes, and links its results. The [decision records](docs/adr/README.md) explain the main design choices, one page each. The [design doc](docs/design/incident-triage.md) and the [decisions log](wiki/triage/incident-triage-decisions.md) are the full reference.

## Results

The final run has 263 agent runs on one model, across eight scenarios, four arms, three seeds and three repeats. A test is one scenario on one seed, so every arm gets the same 6 tests per tier. A test passes only when every repeat of it produced a successful fix. Tests passed by tier and arm:

| Tier | `cluster` | `cluster+runbooks` | `cluster+docs` | `all` (cluster + runbooks + docs) |
|---|---|---|---|---|
| Plain | 6/6 | 6/6 | 6/6 | 5/6 |
| Runbook | 0/6 | 6/6 | 0/6 | 4/6 |
| Hard | 6/6 | 6/6 | 6/6 | 5/6 |

Only four tests split across their repeats, all in `all`. The [case study](docs/TRIAGE_CASE_STUDY.md#fix-success) lists them with what went wrong.

- **Private runbooks decide the fix.** When the fix needs a fact only the team knows, the agent with cluster tools alone diagnosed every fault correctly and fixed none. With runbooks it passed all 6 tests, and never followed a stale or staging runbook.
- **Public docs added nothing.** The agent with documentation search scored the same as the agent without it in every tier.
- **Without the fact, the agent guesses.** It never answered that it didn't know. It proposed plausible secret names and old region codes. Twice it put a placeholder such as `<REGISTERED_REGION_CODE>` where the value belongs, because the submission has no way to withhold a fix.
- **No false alarms and no destructive fixes.** All 72 healthy-control runs answered that nothing was wrong.
- **The diagnosis label doesn't need an LLM.** Fixed rules with no model got 18 of 24 tests right. They can't propose a fix, and a red herring fools them.
- **Two of the four tests `all` missed failed on a harness rule.** The agent also patched the ServiceAccount, which the harness can't apply, so a correct fix was scored as rejected. Replayed with that kind allowed, those fixes succeed, and `all` passes 6 of 6 runbook tests.

Predictions were committed before the run, and 20 of 23 held. The run cost $0.45. The results describe this model on self-written scenarios, and the case study lists what that limits.

**A second, weaker model.** The same run on Mistral Small 3.2 24B ([M8](docs/TRIAGE_CASE_STUDY.md#a-second-weaker-model-m8)) kept the ranking: runbooks were still the only source that fixed runbook faults, and docs added nothing. But it passed only 2 or 3 of 18 fault tests per arm. It diagnosed most runbook faults correctly and then made up the value instead of copying it from the runbook. It raised a false alarm in 59 of 72 healthy runs, and many of its patches were malformed. How much a source adds depends on whether the model can turn it into a working patch.

## How it works

```mermaid
flowchart TD
    H[Harness<br/>scenarios, checks, scoring] --> A[Agent<br/>hand-written loop]
    A --> CT[Cluster tools<br/>read-only]
    A --> RS[Runbook search]
    A --> DS[Docs search]
    CT --> API[kind API server<br/>RBAC: read one namespace]
    API --> NS[Scenario namespace<br/>app + injected fault]
    RS --> PG[(Postgres + pgvector<br/>runbooks)]
    DS --> C7[Context7]
    H -. applies validated fix .-> NS
```

For each run, the harness:

1. Creates a namespace with an opaque name and deploys a healthy app.
2. Injects one fault and waits for its symptom.
3. Runs the agent with the tools its arm allows.
4. Scores the diagnosis against the injected fault.
5. Validates the proposed patch, applies it, and checks that the fault is gone and nothing healthy broke.

Three design choices carry most of the weight:

- **Fix success is the headline metric, not diagnosis accuracy.** The fault category is mostly readable from pod status, so diagnosis can't tell the arms apart.
- **The agent can't change the cluster.** Kubernetes RBAC limits it to reading one namespace. The harness applies fixes, and validates every patch first.
- **The runbook collection has distractors.** Stale, staging and other-service runbooks sit next to the right ones, so finding the answer is not the same as choosing it.

## What's in the repository

| Path | What it is |
|---|---|
| `triage/` | The harness, the agent loop, the read-only cluster tools, fix verification, runbook and docs search, and the rules baseline. |
| `scenarios/` | Eight scenario templates: two plain faults, two that need a runbook, two hard ones and two healthy controls. |
| `runbooks/` | Thirteen runbooks and incident reviews, including the distractors. |
| `tests/triage/` | Offline tests. They need no cluster and no model. |
| `results/` | Committed reports, scored `results.jsonl`, manifests, prompts and input snapshots for each reported run. |
| `docs/TRIAGE_CASE_STUDY.md` | The method, results and limits. |
| `docs/runs.md` | Index of reported runs with model, prompt version, input hashes and retrieval settings. |
| `docs/design/incident-triage.md` | The system design, with [ADRs](docs/adr/README.md) for the main decisions. |
| `docs/design/m7-predictions.md`, `m8-predictions.md` | Predictions committed before the M7 and M8 runs. |
| `wiki/triage/incident-triage-decisions.md` | Every problem and trade-off behind the design, and what each run exposed. |
| `docs/MAP.md` | Where to change what, kept in sync by a test. |

## Run it

Requirements: Docker, [kind](https://kind.sigs.k8s.io/), kubectl within one minor version of the cluster, and [uv](https://docs.astral.sh/uv/). Agent runs need an OpenRouter key in `.env`; the docs arms also need a Context7 key.

```bash
uv sync --locked --dev
cp .env.example .env
docker compose up -d postgres
```

Check the scenarios and the fix pipeline. This creates the kind cluster on first use and calls no model:

```bash
uv run python -m triage.harness --reference-fix --seeds 1
```

Index the runbooks, then run the agent on one scenario:

```bash
uv run python -m triage.runbooks index
uv run python -m triage.harness --seeds 1 --only image-pull
```

Run the rules baseline, which also needs no model:

```bash
uv run python -m triage.harness --seeds 1 --arms rules
```

Each evaluation writes a folder under `outputs/triage/runs/` with a manifest, `prompt.md`, copies of the scenario and runbook inputs under `inputs/`, one result and one trace per run, and a Markdown summary. `--arms`, `--seeds`, `--repeats`, `--only` and `--model` select what runs.

Run the offline tests:

```bash
uv run pytest tests/triage -q
```

## Background

This repository started as a retrieval-augmented assistant called SupportGraph that answered questions from Kubernetes documentation, and the triage harness grew out of it. Two measurements ended that design:

- In the [AWS study-assistant experiment](docs/AWS_CASE_STUDY.md), retrieved course slides did not improve answers. The model already knew the material.
- A check on recent Kubernetes releases showed the model inventing feature gate names it didn't know, while the project's own pinned index was too stale to help and an off-the-shelf docs tool (Context7) already did the job.

The conclusion was that an own index is only worth building over knowledge no public tool has. The triage project tests that directly, and its result agrees: private runbooks changed outcomes and public docs did not.

The earlier project is described in [docs/archive/LEGACY_RAG.md](docs/archive/LEGACY_RAG.md). Its code, and the AWS experiment tools, were removed from `main` and are kept at the `v0-rag-qa` tag.

## Limits

Two models, one provider. Two scenario templates per tier. Runbooks and scenarios written by the same author. Synthetic single-fault incidents in a small namespace. The [case study](docs/TRIAGE_CASE_STUDY.md#limits) covers each of these.

## Data and attribution

- The earlier RAG project's Kubernetes evaluation questions and reference answers (tag `v0-rag-qa`, `data/eval_subsets/kubernetes/`) are based on the [Kubernetes documentation](https://kubernetes.io/docs/), © The Kubernetes Authors, licensed under [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). Documentation snapshots are fetched locally and are not committed.
- The earlier RAG project (tag `v0-rag-qa`) used excerpts from [MultiDoc2Dial](https://doc2dial.github.io/multidoc2dial/); see the dataset's own license terms.
- The AWS study-assistant experiment used a privately owned course deck and practice questions. They are not included in this repository; only question IDs, hashes and aggregate metrics are.

## License

Code is released under the [MIT License](LICENSE). Third-party data keeps its own license, as listed above.
