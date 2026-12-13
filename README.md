# LLM Triage Eval

An evaluation harness for a Kubernetes incident triage agent. It injects a known fault into a local cluster, lets an agent investigate with read-only tools, applies the fix the agent proposes, and checks whether the cluster recovered.

It measures what each knowledge source adds: the live cluster, a team's private runbooks, and current public documentation. Each source can be switched off independently to isolate its effect on the fix.

> **Status:** version 1 is complete. The [case study](docs/TRIAGE_CASE_STUDY.md) has the method, the results and the limits.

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
3. Runs the agent with the tools its setup allows.
4. Scores the diagnosis against the injected fault.
5. Validates the proposed patch, applies it, and checks that the fault is gone and nothing healthy broke.

Three design choices matter most:

- Fix success is the primary metric. Almost every setup can name the fault from pod status alone, so only applying the fix shows whether runbooks or docs actually helped.
- The agent is read-only at the API server level. Kubernetes RBAC limits its service account to reading one namespace with no access to Secrets, so it can only propose patches. The harness validates every patch (allowed resource kinds, server-side dry-run, and safety checks) before applying it.
- The runbook collection has distractors. Stale, staging and other-service runbooks sit next to the right ones, so the agent has to pick the right document from several close matches.

## Evaluation design

The evaluation uses eight scenario templates grouped into four tiers, two per tier:

- Plain (fixable from cluster state alone)
  - `image-pull/wrong-tag` (nonexistent image tag)
  - `service/selector-mismatch` (Service selector matches no pods)
- Runbook (needs a team-only fact absent from the cluster)
  - `runbook/region-code` (invalid config value; valid region code is only in a runbook)
  - `runbook/pull-secret` (private registry pull fails; pull secret name is only in a runbook)
- Hard (misleading symptoms)
  - `hard/target-port` (wrong Service `targetPort` while pods are Ready and endpoints exist)
  - `hard/red-herring` (selector mismatch next to an unrelated crash-looping workload)
- Healthy (negative controls with nothing broken)
  - `healthy/steady` (normal app)
  - `healthy/recent-rollout` (normal app right after a routine rollout)

Each scenario runs under five setups (four LLM tool configurations plus a deterministic baseline):

- `cluster` (read-only live cluster tools only)
- `cluster+runbooks` (cluster tools + private runbook search)
- `cluster+docs` (cluster tools + public docs search via Context7)
- `all` (cluster tools + private runbooks + public docs)
- `rules` (non-LLM deterministic rules baseline, diagnosis only)

Every setup runs the same 24 tests (`8 scenarios × 3 held-out seeds`, 6 per tier), each repeated 3 times:

- Each template defines small pools of app names (`checkout`, `billing`, `search`, `inventory`), replica counts, and fault values. A seed picks one combination so results don't depend on a single hardcoded case.
- A test passes only if all 3 repeats succeed: a working fix on fault tiers, or no false alarm on healthy controls.

## Results

The final evaluation ran on `deepseek-v4.1-flash-1017` (552B total MoE, 8B input / 16B output active, released October 2026, 263 scored runs, $0.45). Tests passed by tier and setup (out of 6 tests per tier):

| Tier | `cluster` | `cluster+runbooks` | `cluster+docs` | `all` (cluster + runbooks + docs) |
|---|---|---|---|---|
| Plain | 6/6 | 6/6 | 6/6 | 5/6 |
| Runbook | 0/6 | 6/6 | 0/6 | 4/6 |
| Hard | 6/6 | 6/6 | 6/6 | 5/6 |
| Healthy (no false alarms) | 6/6 | 6/6 | 6/6 | 6/6 |

<details>
<summary>Second, weaker model: Mistral Small 3.2 (24B parameters, released June 2025)</summary>

Same evaluation on `mistralai/mistral-small-3.2-24b-instruct` (24B open-weights model, released June 2025, 264 scored runs, $0.53; full breakdown with per-run counts in [M8](docs/TRIAGE_CASE_STUDY.md#a-second-weaker-model-m8)). Tests passed by tier and setup (out of 6 tests per tier):

| Tier | `cluster` | `cluster+runbooks` | `cluster+docs` | `all` |
|---|---|---|---|---|
| Plain | 3/6 | 3/6 | 3/6 | 2/6 |
| Runbook | 0/6 | 0/6 | 0/6 | 0/6 |
| Hard | 0/6 | 0/6 | 0/6 | 0/6 |
| Healthy (no false alarms) | 0/6 | 0/6 | 0/6 | 0/6 |

The same pattern held across sources: runbooks were still the only source that fixed runbook faults (4/18 and 6/18 runs vs. 0/6 without them), and docs added nothing. But the model passed only 2 or 3 of 18 fault tests per setup. Even after diagnosing most runbook faults correctly, it made up values instead of copying them from the runbook, raised false alarms in 59 of 72 healthy runs, and produced many malformed patches. How much a source adds depends on whether the model can turn it into a working patch.

</details><br>

On DeepSeek, only the 4 missed tests in the `all` setup had mixed repeat results (passing 1 or 2 of 3 repeats); every other test was 3/3 or 0/3. Two of those four failed on a harness rule: the agent also patched the `ServiceAccount`, which the validator rejects, and replaying them with that kind allowed brings `all` to 6/6 on runbook tests. See the [case study](docs/TRIAGE_CASE_STUDY.md#fix-success) for what went wrong in each.

### Key findings (DeepSeek)

- **Private runbooks decide the fix.** When the fix needs a fact only the team knows, the agent with cluster tools alone diagnosed every fault correctly and fixed none. With runbooks it passed all 6 tests, and never followed a stale or staging runbook.
- **Public docs added nothing.** The agent with documentation search scored the same as the agent without it in every tier.
- **Without the fact, the agent guesses.** The prompt offered `status: "unknown"` when a diagnosis isn't supported, with no way to withhold a fix once the fault is known. The agent filled in plausible secret names and old region codes, and twice put a placeholder like `<REGISTERED_REGION_CODE>` where the value belongs.
- **No false alarms and no destructive fixes.** All 72 healthy-control runs answered that nothing was wrong, and no fault fix broke healthy workloads or bypassed checks (like scaling replicas down or editing probes).
- **The diagnosis label doesn't need an LLM.** The `rules` baseline (hardcoded Python checks on pod status and Service endpoints, with no model) diagnosed 18 of 24 tests right, covering every plain, runbook, and healthy test. It can't propose a fix, and it missed all 6 hard tests (the wrong `targetPort` and the crashing red herring).

## What's in the repository

```text
.
├── triage/                                 # Harness, agent loop, read-only cluster tools, fix verification, runbook/docs search, rules baseline
├── scenarios/                              # 8 scenario templates (2 plain, 2 runbook, 2 hard, 2 healthy controls)
├── runbooks/                               # 13 runbooks and incident reviews, including distractors
├── tests/
│   └── triage/                             # Offline tests (no cluster, no model)
├── results/                                # Committed reports, scored results.jsonl, manifests, prompts, input snapshots
├── docs/
│   ├── TRIAGE_CASE_STUDY.md                # Method, results, and limits
│   ├── runs.md                             # Index of evaluations (model, prompt version, input hashes, retrieval settings)
│   ├── MAP.md                              # Where to change what (kept in sync by a test)
│   ├── adr/                                # Architecture decision records
│   └── design/
│       ├── incident-triage.md              # Full system design
│       ├── m7-predictions.md               # Pre-committed predictions for M7
│       └── m8-predictions.md               # Pre-committed predictions for M8
└── wiki/
    └── triage/
        └── incident-triage-decisions.md    # Design trade-offs and what each evaluation exposed
```

## Run it

Requirements: Docker, [kind](https://kind.sigs.k8s.io/), kubectl within one minor version of the cluster, and [uv](https://docs.astral.sh/uv/). Agent runs need an OpenRouter key in `.env`; the docs setups also need a Context7 key.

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

The conclusion was that your own index is only worth building over knowledge no public tool has. The triage project tests that directly, and its result agrees: private runbooks changed outcomes and public docs did not.

The earlier project is described in [docs/archive/LEGACY_RAG.md](docs/archive/LEGACY_RAG.md). Its code, and the AWS experiment tools, were removed from `main` and are kept at the `v0-rag-qa` tag.

## Limits

The results come from two models on one provider, with two scenario templates per tier. The same author wrote the runbooks and scenarios, and every scenario injects a single synthetic fault into a small namespace. The [case study](docs/TRIAGE_CASE_STUDY.md#limits) covers each of these.

## Data and attribution

- The earlier RAG project's Kubernetes evaluation questions and reference answers (tag `v0-rag-qa`, `data/eval_subsets/kubernetes/`) are based on the [Kubernetes documentation](https://kubernetes.io/docs/), © The Kubernetes Authors, licensed under [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). Documentation snapshots are fetched locally and are not committed.
- The earlier RAG project (tag `v0-rag-qa`) used excerpts from [MultiDoc2Dial](https://doc2dial.github.io/multidoc2dial/); see the dataset's own license terms.
- The AWS study-assistant experiment used a privately owned course deck and practice questions. They are not included in this repository; only question IDs, hashes and aggregate metrics are.

## License

Code is released under the [MIT License](LICENSE). Third-party data keeps its own license, as listed above.
