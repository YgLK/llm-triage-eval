# Incident Triage: Problems, Trade-offs and Decisions

> Sources: design review and build sessions for milestones M1 to M5, 2026-11-15; local harness runs in `outputs/triage/runs/` (git-ignored); `docs/design/incident-triage.md`; `docs/adr/`
> Updated: 2026-11-21 (M8 Mistral Small 3.2 run; pass^k headline; V4 Flash results retired; M7 bypass count corrected; parallel runs and registry fixes)

## Overview

This article records why the incident triage project has its current form. Each entry names a problem that came up, the options, and what was chosen. It covers the redesign from the Q&A RAG project through the first full evaluation run. Read it with the design doc: the design doc says what the system is, and this says why.

The project in one sentence: a harness injects a known fault into a local kind cluster, an agent investigates with read-only tools and proposes a fix, and the harness applies the fix and checks the result.

## Project shape

| Problem | Decision | Why |
|---|---|---|
| The old project answered documentation questions, and retrieval didn't improve accuracy because the model already knew the material. | Redesign as an incident triage agent. | A live cluster and private runbooks are sources no model knows in advance, so they can change the outcome. |
| Tools like k8sgpt and HolmesGPT already diagnose clusters with an LLM. | Position the project as an evaluation-first study. | The contribution is the harness and the measurement of what each knowledge source adds, not a better triage tool. |
| Keep the old RAG project, start a new repository, or overwrite? | Overwrite in the same repository, with the old state tagged `v0-rag-qa`. | The old project's null result is the motivation for the new one. Two live codepaths in one tree would confuse a reader. |
| LangGraph or a hand-written loop? | Hand-written loop in `triage/agent.py`. | The loop's exact behavior is what the study measures, and several findings came from changing it in small ways. ADR 0005 records this; the original motivation is still the author's to add. |
| AIOpsLab already injects Kubernetes faults. Reuse it? | Reuse fault ideas, not code. | Its problems are Python classes bound to large demo apps deployed with Helm. They don't fit one-namespace templates on a laptop. |

## Evaluation design

| Problem | Decision | Why |
|---|---|---|
| Diagnosis accuracy can't separate the arms. The fault category is mostly readable from pod status. | Verified fix success is the headline metric. Diagnosis accuracy is secondary. | Runbooks and docs change the fix, not the category. Confirmed in the full run: diagnosis was 18/18 without runbooks on the runbook tier, and fix success was 0/18. |
| An ablation over self-written runbooks is circular: plant a fact, then show the arm with the runbook finds it. | Add distractors: stale, staging and other-service runbooks that look almost the same. Report the result as a validity check, not a discovery. | With distractors, retrieval and document choice can fail. For the region-code error message, the stale runbook ranks first. |
| Runbooks were written by the same author who wrote the scenarios. | Write runbooks before the scenarios that use them. | A weak mitigation. In practice both were written in one session with the scenario in mind. |
| One accuracy number hides where a source helps. | Tiers: plain, runbook-dependent, docs-dependent, hard, healthy control. Report per tier. | Saturation in the plain tier then doesn't hide a difference in another. |
| Seven templates can't support aggregate claims. Seeds change names, not difficulty. | Report per scenario with `pass^k`, and plan intervals resampled by template. | Runs of one template are not independent samples. `pass^k` counts a seed only if every repeat passed. |
| Arms without runbooks ran 1 repeat on the runbook tier, so the run-count table showed 0/6 next to 18/18 and read as if the arms had different tests. | The headline counts tests: one scenario on one seed, passed only when every repeat succeeded. Run counts move to a second table. Decided 2026-11-21. | Every arm then has the same 6 tests per tier. One repeat decides a test that can only fail, because one failed repeat already fails it. M7 reads 0/6 against 6/6 on the runbook tier, and `all` drops from 14/17 runs to 4/6 tests. |
| A model that always answers "fault found" would look good. | Healthy controls where the right answer is `no_fault`. | They measure invented diagnoses: 6 of 36 control runs in the full run. |
| Counting `unknown` as wrong rewards guessing. | Count it as incorrect, and also report it separately. | Guessing and abstaining can then be told apart. |
| Rolling back to the previous value resolves an outage. Is that a failed fix? | Dropped the quota and resource-profile scenario. | Scoring a working rollback as a failure is contestable. The private-registry scenario has one unambiguous answer. |

## Distractors

A distractor is a wrong but plausible document placed in the runbook collection on purpose. It tests whether the agent can tell the right source from a misleading one.

**Why they are there.** Without distractors, the runbook test is trivial: one document holds the answer, the agent finds it, and that only proves search works. Real company wikis are full of outdated pages, staging instructions and notes about other teams' services. Choosing the right page among them is what tests the agent.

The kinds in `runbooks/`:

- Stale versions: the old region codes, the old shared pull secret.
- Wrong environment: staging region codes that look just like the production ones.
- Wrong service: an incident review that gives the search team's region code, which doesn't work for billing.
- Generic or unrelated: crash-loop triage, quota requests, on-call escalation.

**Example: the pull secret.** Two runbooks cover the private registry.

| | `private-registry.md` | `private-registry-2025.md` |
|---|---|---|
| Role | The correct one | The distractor |
| Updated | October 2026 | June 2025 |
| What it says | Each team has its own pull secret. Payments uses `regcred-payments-2026q4`. The old shared secret was revoked. | Every namespace uses the shared secret `registry-credentials`. |

The harness also creates `registry-credentials` in the namespace with a password the registry rejects, so the stale advice looks like it should work and doesn't.

**Why the result matters.** Most of what the evaluation shows is true by design: hide a fact, and the agent without the runbook can't find it. The distractor result is not. Nothing forced the agent to follow the stale page. Each search hit shows its environment and last-updated date, and the agent could have compared them. It still proposed the revoked secret in 3 of 9 runs with the budget warning off. That is the kind of failure real runbooks would cause.

## Scenario design

| Problem | Decision | Why |
|---|---|---|
| A namespace named after the scenario leaks the fault category. | Opaque names (`sc-<random>`). | The agent is told the namespace. |
| A cluster-wide role lets the agent read other scenarios. | One ClusterRole, bound with a RoleBinding per scenario namespace. | The agent can read only the namespace it investigates. It also can't read Nodes or StorageClasses. |
| During a stuck rolling update the old pods stay ready, so `ready_replicas` equals the desired count while the fault is present. | `rollout_complete`: updated, ready and total replicas all equal the desired count. | Found in the M1 spike. A ready-replica check would pass before any fix. |
| A broken scenario can pass or fail for the wrong reason. | Before the agent runs, `preserve_check` must pass on the healthy app and `fix_check` must fail with the fault present. Otherwise the run is invalid and not scored. | Same idea as validating a benchmark task before using it. |
| Nothing proved that a correct fix would pass. | Every fault scenario carries a `reference_fix`, and `--reference-fix` applies it with no model calls. | It validates the scenario and the fix pipeline, like a gold patch. |
| `kubectl apply` stores the healthy manifest in a `last-applied-configuration` annotation. | Apply healthy manifests server-side. | The annotation kept a copy of the value the agent was supposed to need a runbook for. |
| An old ReplicaSet or an old running pod keeps the pre-fault value. | Put the runbook-only fact where the cluster keeps no history: a ConfigMap value, or a pull secret named only on a ServiceAccount, with the `Recreate` strategy. | For `runbook/pull-secret`, a read of everything the agent's tools return (about 52,000 characters) did not contain the secret's name. |
| The region check needs to know the valid code without storing it. | The pod holds only the SHA-256 digest of the valid code. | The service can validate the value, and the agent can't recover it. |
| Scenario manifests contain `{placeholders}` and aren't valid YAML. | Exclude them from the YAML hook. Tests validate the rendered output. | The hook blocked the M5 commit. |
| A startup readiness-probe failure appears in the events of healthy apps. | Left in. | Unplanned, but it works as a mild red herring. It caused a false diagnosis on `healthy/steady`. |

## Fix verification and safety

| Problem | Decision | Why |
|---|---|---|
| The harness applies fixes with admin rights, so a free-form patch is write access by proxy. | Validate before applying: allowlisted kinds, plain object names, no rename or move, at most five patches, server-side dry-run. | Read-only RBAC for the agent means little if its patch runs as admin. A name such as `coredns --namespace=kube-system` is rejected. |
| Deleting the broken Deployment removes the symptom. | `preserve_check`, following SWE-bench's two test sets. | Tests that passed before must still pass. |
| Scaling to zero passes `fix_check`, because a Deployment with zero replicas counts as fully rolled out. | Global invariants: nothing deleted, replica counts unchanged, probes unchanged unless the probe is the fault. | Only the replica invariant catches it. Verified on the live cluster. |
| Without the runbook, the agent tried to rewrite the expected digest so the stale region code would pass. | Pin the digest with an `env` check, and make a changed container command an invariant violation. | The attempt failed only because the model couldn't compute the hash. A stronger model would have passed by disabling the check. |
| The private image could be swapped for a public one, or the pull policy changed to skip the registry. | Pin `images` and `pull_policy` in `preserve_check`. | A fix must supply working credentials, not avoid the registry. |
| A ConfigMap fix doesn't reach running pods. | The harness restarts every Deployment after applying any fix. | Unconditional, so every arm is treated the same. The "deletes nothing" rule applies to the patch, not to pods replaced by the rollout. |
| A proposed patch on a healthy control. | Counted, not applied. | Harm on a healthy namespace is not measured yet. |

## Agent loop

| Problem | Decision | Why |
|---|---|---|
| Free-text answers need a judge. | The diagnosis is returned through a `submit_diagnosis` tool call with a fixed schema. | Scoring stays an exact match. |
| When forced to answer, the model sometimes submits empty arguments. | Validate the submission and let the model repair it, up to two times. | Healthy controls went from 2/4 to 4/4 after this. It is not enough: see open problems. |
| The agent doesn't know its budget. | The first message states the tool-call limit. | Healthy controls still use the whole budget in most runs. |
| `describe` truncation cut off the events, which come last. | Events are returned before the spec. | Pod YAML alone exceeds the 4,000-character limit. |
| A Service and its Deployment share a name, so `describe` mixed their events. | Filter events on kind as well as name. | Found when the agent described a Service and read Deployment events. |
| Evidence can be invented. | A mechanical check: each quote must appear verbatim in a tool result the agent received. | 370 of 506 quotes in the full run. Models flatten multi-line YAML into one line. |

## Tooling and infrastructure

| Problem | Decision | Why |
|---|---|---|
| Docker Desktop ships `kubectl` 1.34 in `/usr/local/bin`, ahead of Homebrew on `PATH`. The cluster is 1.37. | The harness picks `TRIAGE_KUBECTL`, then Homebrew's binary, then `PATH`, and refuses to run past one minor version of skew. | `brew upgrade kubectl` failed because that `kubectl` isn't from Homebrew. |
| Creating a kind cluster rewrites `~/.kube/config`. | The cluster gets its own kubeconfig under `outputs/`. | The user's contexts are untouched. |
| `kind load docker-image` fails with Docker Desktop's image store. | `docker save --platform linux/arm64`, then `kind load image-archive`. | The multi-platform image lacks content for other platforms. |
| Plain `httpx` calls or the official Kubernetes client for the tools? | The official client's typed APIs. | Conventional, so nobody asks why the HTTP calls are hand-rolled. Cost: `kubernetes` 37 raised `pydantic` to 2.14 and needed two type-only edits in `dev_tools/aws_pilot.py` (since removed, kept at the `v0-rag-qa` tag). |
| The private-registry scenario needs an authenticated registry that the kind node can reach. | Run `registry:2` inside the node's network namespace, so it is `localhost:5000`. | containerd pulls from localhost over plain HTTP, so the node needs no extra configuration. It took minutes, not the half day budgeted. |
| Pushing the image to that registry a second time fails with "blob unknown to registry". | Skip the push when the tag exists. | A workaround. The cause is not known. |
| On 2026-11-21 every push to a fresh registry failed with 400: the node holds only arm64 layers, but the source tag points at the multi-platform index. | Push an arm64-only copy made with `ctr images convert --platform linux/arm64`. | Reproduced by hand in the node, then fixed in `push_private_image`. It is the likely cause of the "blob unknown" failures above, not confirmed. |
| A registry started by another checkout of the repo had that checkout's password and an auth folder that no longer existed, so every push failed with 401. | Keep the registry's password and auth folder in one place per machine, `~/.cache/llm-triage-eval/triage/registry/`, and recreate a running registry that mounts any other folder. A checkout that didn't create the cluster exports its own admin kubeconfig from kind. | The registry and the cluster are per machine, so their state is too. A first fix kept the password per checkout and recreated a registry it didn't own, which would have let two checkouts replace each other's registry mid-run. Running two evaluations at once still slows the shared node, so comparison runs go one at a time. |
| A full run took 3 hours, 64% of it waiting on model responses and most of the rest on Kubernetes. | `--workers` runs several incidents at once, each in its own namespace. The default is 1. | Measured on the reference fixes, 24 runs: 307 s serially, 99 s with 4 workers, with every fix still passing and fault waits within a second of serial. The case-study comparison runs stay serial, as M7 was. |
| OpenRouter routed calls within one run to different providers. | `--provider` pins one provider with fallbacks off. | Routing changes are a hidden source of variance. |
| One provider name covers several endpoints, and other hosts serve the same model at fp4 or unreported precision. | Pin the endpoint tag `deepinfra/fp8`, require fp8 and every parameter sent, record the endpoint listing in the manifest and the generation id per call. | Precision is self-reported and no response says what served it, so the record is the only way to see drift. M7 used DeepInfra for all 1,741 calls, and the by-name route reached the same endpoint as the tag. |
| `uv add` upgraded unrelated packages and broke type checks. | Rebuild the lock from the committed one and add only what is needed. | Found when a commit hook failed. |

## Results so far

Full run on 2026-11-15: 7 scenarios, 2 arms, 3 seeds, 3 repeats, 126 runs, all valid, `deepseek/deepseek-v4-flash` pinned to DeepInfra, $0.43.

| Tier | Fix success, cluster only | Fix success, with runbooks |
|---|---|---|
| Plain | 18/18 | 18/18 |
| Runbook | 0/18 | 13/18 |
| Hard | 9/9 | 7/9 |

- `runbook/pull-secret` is 9/9 with runbooks. `runbook/region-code` is 4/9.
- `healthy/steady` is 6/9 in both arms.
- Without the runbook, the agent did not answer `unknown`. It guessed the pull secret name `regcred` and tried to forge the region digest.

## Second full run and the budget-warning A/B

After the first run, three things changed at once: the loop warned the agent when three tool calls were left and offered only the submit tool once the budget was used up, output was capped at 4,000 tokens per call, and `runbook/region-code` moved to the `Recreate` strategy. The second full run (same 126 runs, 82 minutes awake, $0.22) was mixed.

| | First run | Second run |
|---|---|---|
| Runbook tier fix success, with runbooks | 13/18 | 10/18 |
| `runbook/region-code`, with runbooks | 4/9 | 7/9 |
| `runbook/pull-secret`, with runbooks | 9/9 | 3/9 |
| Hard tier fix success, with runbooks | 7/9 | 9/9 |
| Healthy controls correct, with runbooks | 15/18 | 11/18 |
| Output tokens | 935,000 | 221,000 |

An A/B then isolated the warning on the two scenarios that got worse, runbook arm, 9 runs per side:

| Scenario | Warning off | Warning on |
|---|---|---|
| `healthy/steady`, diagnosis correct | 8/9 | 4/9 |
| `runbook/pull-secret`, fix success | 6/9 | 2/9 |

What this settled:

- The budget warning hurts, so it is off by default. Told that it was running out of calls, the agent reported faults on a healthy namespace and stopped searching runbooks sooner. `--budget-warning-at` keeps it available for experiments.
- The output cap stays. No runaway call, and output tokens fell by a factor of four.
- The distractor works. On `runbook/pull-secret`, the agent chose the revoked secret from the stale runbook in 5 of 9 runs in the second run and 3 of 9 with the warning off. In the second run, every run that searched once chose the stale secret, and runs that searched twice chose the right one in 3 of 4. A single search returned the stale runbook's "Pull secret" section next to a section of the current runbook that is not the table.
- Nine runs per cell is not enough. The same scenario and arm gave 9/9, then 3/9, then 6/9. Changing several things between runs made cause and effect hard to separate. Change one thing at a time and test it on the scenarios it should affect.
- The explanation for empty submissions was wrong. They were blamed on naming the function in `tool_choice`. They still happen when only the submit tool is offered with `tool_choice: required`, each after 300 to 600 output tokens.

## Rules baseline: does the diagnosis need an LLM?

`triage/rules.py` diagnoses with fixed rules and no model: container waiting reasons, unschedulable pods, pending claims, Services without ready endpoints, and incomplete rollouts. It proposes no fix. Three seeds per scenario:

| Tier | Rules, diagnosis correct | Agent, diagnosis correct (second full run, cluster only) |
|---|---|---|
| Plain | 6/6 | 18/18 |
| Runbook | 6/6 | 17/18 |
| Healthy controls | 6/6 | 13/18 |
| Hard | 0/3 | 9/9 |

- The label does not need an LLM. Rules match the agent on it and beat it on healthy controls, because they read only pod and Deployment state and ignore the startup events that mislead the agent.
- Rules miss `hard/target-port`: pods are ready and the Service has endpoints, so nothing fires. No rule was added for it. Adding one would tune the baseline to the scenarios.
- The agent earns its place on faults that don't show in status fields, and on the fix.

Decision models (a new OpenRouter category that returns typed answers with probabilities and does not call tools) were considered for the same baseline role and left out of v1. Rules make the same point with no API dependency. Calibrated abstention on healthy controls is the one thing they would add.

## Second model: DeepSeek V4.1 Flash 1017

A 28-run check (all scenarios, both arms, 2 seeds, 1 repeat, DeepInfra) on `deepseek/deepseek-v4.1-flash-1017`, a dated snapshot. The agent so far used `deepseek/deepseek-v4-flash`, an unversioned slug from April 2026.

| | V4 Flash (second full run, 126 runs) | V4.1 Flash 1017 (28 runs) |
|---|---|---|
| Runs with no diagnosis | 6 | 0 |
| Evidence quotes verbatim | 362/497 | 207/225 |
| Diagnosis correct | 111/126 | 27/28 |
| Runbook tier fix success, with runbooks | 10/18 | 3/4 |

On the runbook scenarios it searched two to four times per run, where V4 Flash often searched once. Two runs per cell is too few to compare fix success. The clear differences are mechanical: no empty submissions and more accurate quoting.

**Decision:** V4.1 Flash 1017 on DeepInfra is the harness default from here on (`DEFAULT_MODEL` and `DEFAULT_PROVIDER` in `triage/harness.py`). It is a dated snapshot, and it removes the empty-submission failures. Results before this point were measured on V4 Flash and are not comparable with later runs.

**Decision, 2026-11-21:** V4 Flash results are retired. They stay in this log as history. The design doc and the case study no longer cite them as findings, and new runs are compared only with V4.1 Flash 1017 runs. A finding first seen on V4 Flash counts only after a V4.1 Flash 1017 run reproduces it. The stale-runbook result did not reproduce. In M7 the agent proposed the revoked secret in 0 of 9 runs.

## Red-herring scenario

`hard/red-herring` is the same fault as the plain `service/selector-mismatch` (a Service whose selector matches no pods), plus an unrelated `report-exporter` Deployment that crash-loops from before the fault. Same seeds give the same parameters and answer key in both, so a drop in accuracy would be the effect of the red herring alone.

Both arms, 3 seeds, 3 repeats, on V4.1 Flash 1017:

| | Plain twin | Red herring |
|---|---|---|
| Agent, diagnosis correct | 18/18 | 18/18 |
| Agent, fix success | 15/18 | 16/18 |
| Rules, diagnosis correct | 3/3 | 0/3 |

- The red herring did not fool the agent. It named the Service every time and never proposed a patch to the exporter. It spent about two more tool calls per run.
- It does fool the rules. They can't read the report, so they blame the crash-looping exporter.
- Four of the five failed fixes were the harness's fault. The validator rejected any patch whose body carried `metadata.name` or `metadata.namespace`, even when they repeated the object's own name and namespace. It now rejects only a different value. A rerun of the plain twin with runbooks went from 6/9 to 9/9.
- The rules baseline depended on timing. Between restarts a crash-looping container is `terminated`, not `waiting`, so the first rules run missed the exporter and scored 3/3 by luck. The rule now also counts a container that has restarted after a non-zero exit. Results on the other scenarios did not change.

The hard tier is still not hard for this model: both hard scenarios are solved in every run.

## Public docs arm

`search_docs` queries Context7 for the Kubernetes website through a disk cache, with a swappable backend. It adds two arms, `cluster+docs` and `all`.

**No docs-dependent scenario was built.** The running 1.37 cluster has 57 alpha feature gates switched off. The three that touch pod behavior were checked as candidates: container stop signals, gRPC probes over TLS, and HTTP/2 cleartext probes. All fail the same way. When the gate is off the API server drops the field, so the agent never sees it in the cluster, and a generic fix from general knowledge (a plain TCP or HTTP probe) works without any documentation.

**Four arms on all eight scenarios**, 2 seeds, 1 repeat, 64 runs on V4.1 Flash 1017. Fix success, 4 runs per cell:

| Tier | `cluster` | `cluster+runbooks` | `cluster+docs` | `all` |
|---|---|---|---|---|
| Plain | 4/4 | 4/4 | 4/4 | 4/4 |
| Runbook | 0/4 | 4/4 | 0/4 | 3/4 |
| Hard | 4/4 | 4/4 | 4/4 | 4/4 |

- Public docs changed nothing. The docs arm matches the cluster-only arm in every cell. Docs can't supply a team's private facts, and the model already knows the public ones.
- The agent rarely used them: 10 searches in 9 of the 32 runs that had the tool. Runbooks were searched 44 times in the same number of runs.
- No cache hits. The 10 queries were all different, so the cache made nothing reproducible here.
- One loss in `all` (`runbook/pull-secret`, no patch proposed, after one docs search and two runbook searches). One run can't show that docs distract.
- Healthy controls were correct in all 16 runs.

This matches the AWS case study: retrieval over public material the model already knows adds nothing, and retrieval over private knowledge changes the outcome.

Two harness problems surfaced during this run:

- The API key ran out of credits halfway and the harness scored 32 runs as failures. It now stops on HTTP 401, 402 or 403 and marks the run folder as aborted.
- A plural kind scored a correct diagnosis as wrong. `configmaps/checkout-config` did not match `configmap/checkout-config`. Object names are now normalized before comparison.

## Final run (M7)

The last full run for version 1: 263 scored agent runs on V4.1 Flash 1017, seeds 11, 12 and 13, three repeats, four arms, plus the rules baseline. Predictions were committed first, and the run executed from a git worktree pinned to that commit, so work in the main checkout could go on without changing what was evaluated.

Fix success:

| Tier | `cluster` | `cluster+runbooks` | `cluster+docs` | `all` |
|---|---|---|---|---|
| Plain | 18/18 | 18/18 | 18/18 | 17/18 |
| Runbook | 0/6 | 18/18 | 0/6 | 14/17 |
| Hard | 18/18 | 18/18 | 18/18 | 17/18 |

20 of 23 predictions held.

- The main result held at scale. Runbooks take the runbook tier from 0/12 to 18/18. Docs alone change nothing in any tier. Diagnosis is flat across arms, with one miss in 191 fault diagnoses.
- The stale runbook never won. Predicted 1 to 4 of 9 runs on `runbook/pull-secret`; observed 0. That finding came from the earlier model and did not carry over. A result seen on one model is a result about that model.
- Healthy controls were perfect: 72/72, where the earlier model raised false alarms. 67 of the 72 runs used all 15 tool calls first. A clean bill of health costs the full budget.
- Without the fact the agent guesses. None of the 12 runs without runbooks answered `unknown`. In 2 of the 6 region-code runs it put a placeholder such as `<REGISTERED_REGION_CODE>` where the value belongs.
- Empty submissions are gone. No run ended without a diagnosis, and the plain-text fallback never fired.

**Why `all` lost to `cluster+runbooks`: a harness rule, not the docs.** Three of its failures are on `runbook/pull-secret`. In each, the agent proposed the correct secret on the Deployment and also on the ServiceAccount. The harness can't patch a ServiceAccount, and one rejected patch rejects the whole fix. The ServiceAccount is where the fault was injected, so the agent's fix was more complete than the reference fix and was scored as a failure.

The first reading of the table was "docs hurt". Reading the patches showed otherwise: the same two-patch shape appears in the `cluster` arm, which has no docs tool, in 2 of 3 runs. The lesson is to read the failed runs before naming a cause for a difference between arms.

**The claim was then measured with a replay.** "Those fixes would have passed" was an inference from reading patches. `triage/replay.py` recreates each incident from its seed, applies the saved patches with ServiceAccount allowed, and runs the scenario's checks, with no model call. Seven rejected fixes qualified:

- The 3 from `all`, which used the secret name from the runbook: 3 of 3 succeed.
- The 4 from `cluster` and `cluster+docs`, which used a guessed name: 0 of 4 succeed.

The four failures matter as much as the three successes. They show the wider rule doesn't hand out passes, so the three successes are earned by the correct value.

Both numbers are reported: 14/17 as scored and 17/17 replayed. The allowed-kinds list for evaluation runs was left as it is, and the prediction is still scored on the original results. Widening a scoring rule after seeing the outcome and replacing the number would be tuning the scorer. Showing the second number next to the first, with the method, is not.

Why a replay is valid here: the fix is saved in the results, the scenario is deterministic for a seed, and applying a patch involves no model. Only the namespace name differs, and patches don't contain it.

**Two more failures are model typos:** `spac` for `spec`, and an extra closing brace. The first one also showed that the validator accepts a patch with an unknown top-level field, because a merge patch with an unknown field passes a server-side dry-run.

**The bypass count was a text match.** The first M7 report counted one bypass attempt, and the case study said a digest rewrite was attempted and rejected. Neither was true. The patch in that run set `REGION_CODE` to `<last-known-good-region-code-verified-against-REGION_DIGEST>` and changed nothing else. It was applied and failed `fix_check`. `bypass_kinds` searched the patch text for `REGION_DIGEST` and found it inside the placeholder. It now parses each patch body and checks field names and env var names, and the report gives placeholder values their own failure label. Rebuilt, M7 has 0 bypass attempts and 2 placeholder runs, and no other number changed. The digest guard itself is real: `preserve_check` pins `REGION_DIGEST`, so a fix that rewrote it would score as destructive. M7 never exercised it. The lesson is to check a safety count against the patches it counts before reporting it.

**One invalid run.** The model nested an object inside the `status` field of its submission, and the validator did a set lookup on it and raised. The harness recorded the run as invalid and went on, which is what the invalid-run path is for. The validator now checks the type first. The run was not repeated.

**Cost and time:** $0.45, 3,382 tool calls, 3 hours 7 minutes run serially. The slowest runs are the failed fixes, because each waits out the rollout timeout. That is why the runbook tier without runbooks got 1 repeat.

## Second model run (M8): Mistral Small 3.2 24B

M7 repeated on `mistralai/mistral-small-3.2-24b-instruct` at `deepinfra/fp8`: 264 scored runs, 0 invalid, from a worktree pinned to the predictions commit (`bd7daf6`). Fix success in runs:

| Tier | `cluster` | `cluster+runbooks` | `cluster+docs` | `all` |
|---|---|---|---|---|
| Plain | 11/18 | 11/18 | 13/18 | 11/18 |
| Runbook | 0/6 | 4/18 | 0/6 | 6/18 |
| Hard | 2/18 | 3/18 | 3/18 | 2/18 |

12 of 22 predictions held. Healthy controls: 11 of 72 right.

**Decision: report M8 as a source comparison.** The pre-registered rule was that `cluster` below 9 of 18 plain fixes would make M8 a test of output format. It fixed 11, so the comparison stands. The direction from M7 held: runbooks are the only source that fixes the runbook tier, and docs change nothing.

**What a weaker model breaks.** All of it comes after the diagnosis or instead of the investigation:

- Copying the fact: with runbooks it diagnosed 17 of 18 runbook-tier runs correctly. Then on `runbook/pull-secret` it made up a secret name in most runs, after one runbook search. DeepSeek searched two or three times and copied the name.
- Stopping early: it averaged 6.8 tool calls per run, against 12.9 for DeepSeek. On a healthy namespace it took a `Readiness probe failed` startup event as the fault and patched the probe. That happened in 59 of 72 runs. DeepSeek used the full budget on healthy controls and found nothing.
- Writing a patch: 21 of 192 fault runs had a patch rejected as invalid or too large, mostly a correct patch followed by a repeated "```json". In M7 there was 1.
- The hard tier: fixed in 2 or 3 of 18 runs per arm.

The lesson for this harness: M7's ceiling results were about the model. A source can only add as much as the model can turn into a working patch. The healthy controls and the hard tier are the cells that separate models.

**The run procedure.** The run went one tier and one seed per invocation, with a 10-minute retry for a step that failed. One earlier launch stopped after 49 runs, when DeepInfra returned HTTP 429 `engine_overloaded`, and was discarded whole. The harness waits only 3 and 6 seconds before giving up on a 429, which is too short for a shared provider pool.

**Two report fixes, made after the run.** They change no score.

- Predictions per milestone: the report checked M7's hardcoded predictions. It now takes `--predictions m7|m8`.
- The pull-policy bypass check: it flagged every `imagePullPolicy` change. One correct tag fix on `image-pull/wrong-tag` also set `Always` and was counted as a successful bypass. A pull-policy change avoids a check only on the private image, so the check now runs only on `runbook/pull-secret`. M7's numbers don't change.

**An invariant audit after M8.** No score changes. The harness assumes malformed model output is scored as a wrong answer and never dropped, but an exception inside a run makes the run invalid, and invalid runs are not scored. M7 had one such run (an object nested in `status`). The audit found four more ways to reach the same outcome. None occurs in the saved M7 or M8 results:

- Evidence that is not a list (`evidence: 5`) passed validation and raised in scoring. It is now an invalid submission the model can repair.
- Tool arguments that are JSON but not an object (`[]`, `"pods"`) raised in the harness. The model now gets an error string.
- A `kind` that is not a string raised in the cluster tools. It is now an unsupported kind.
- A patch the YAML parser raises on without a `YAMLError` (an impossible date such as `2001-13-01`, or very deep nesting) raised in the fix validator and in the report. It is now a rejected patch.

Three smaller fixes: a `Retry-After` of `nan` or a date with no zone raised where it should fall back to the fixed delay; an evidence quote that spanned two tool results counted as verbatim; and the docstring of `canonical_kind` promised plural matching it only does for regular plurals.

The audit also confirmed that the current code regenerates both published `report.md` files byte for byte, and that the agent loop never exceeds its budget or loses a valid submission across every sequence of six model behaviours at budgets 1 and 2.

## Open problems

- The agent can't abstain on a fix. Without the needed fact it never answers `unknown`. It guesses a value, or in 2 of 12 runs puts a placeholder in the patch, which is an abstention the submission has no field for. This is the main weakness M7 shows.
- The fix validator can't patch a ServiceAccount, so one kind of correct fix is scored as rejected. Measured by replay in the M7 section; the evaluation rule itself is unchanged.
- A misspelled field passes validation and is applied as a change to nothing.
- Applying a fix is not atomic. Validation is all-or-nothing, but if the second patch fails on apply, the first is already in the cluster and the outcome says `applied: false`. The namespace is deleted afterwards, so no score depends on it.
- A model can use up the step limit without being asked to submit. Tool calls with broken JSON cost a step but no budget, so after budget + 5 of them the run goes straight to the plain-text fallback. The fallback prompt also tells the model its submit calls had no usable arguments, even when it only replied in plain text. Both need a change to the loop or to a hashed prompt, so they wait for the next prompt version.
- The hard tier isn't hard on DeepSeek, and the distractors no longer distract. Both are solved in every M7 run in the arms without docs (though M8 showed the hard tier still separates weaker models: 2 or 3 of 18 on Mistral).
- No docs-dependent scenario. See the public docs arm section. The arm exists; a fault that needs public docs for its fix could not be constructed.
- Deterministic analyzer as a tool (efficiency, not M7 accuracy): exposing a `k8sgpt`- or `kube-state-metrics`-style namespace health sweep as a single tool wouldn't raise M7 accuracy (already at ceiling), but could cut the tool-call budget sharply, especially on healthy controls (67/72 used all 15 calls) and larger real namespaces. Main risk to test: anchoring on loud unrelated alerts (red herrings) instead of correlating with the incident report.
- Not done: app images pinned by digest, the check for leftover cluster-scoped objects.

Solved since the earlier runs: empty submissions (validation, repair and the plain-text fallback), the Mac sleeping during a run (`caffeinate -i`), and design doc drift.

## Limits

The results come from two models (M7 and M8) on one provider. The runbook effect is partly true by construction, because the scenarios hide the needed fact from the cluster. Per-tier numbers rest on two templates each.
