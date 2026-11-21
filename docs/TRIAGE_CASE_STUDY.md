# What private runbooks and public docs add to a Kubernetes triage agent

This study asks what each knowledge source adds to an agent that diagnoses a broken Kubernetes workload and proposes a fix. The sources are the live cluster, a team's private runbooks, and current public documentation. Each one can be switched off, and every run is scored by applying the proposed fix to a real cluster and checking the result.

It follows from an earlier result in this repository. In the [AWS study-assistant experiment](AWS_CASE_STUDY.md), retrieval over course slides did not improve answers, because the model already knew the material. That raised the question this study tests: retrieval should matter only where the knowledge is something the model can't already have.

**Key findings (M7: 263 scored agent runs on `deepseek-v4.1-flash-1017`; M8 below):**
- **Private runbooks decide the fix where the fact isn't in the cluster:** on runbook-dependent faults, `cluster+runbooks` passed **6/6** tests (`18/18` runs) while arms without runbooks passed **0/6** (`0/6` runs), despite diagnosing every fault correctly.
- **Public docs added nothing:** `cluster+docs` matched `cluster` in every tier (`12/18` fault tests each), even though the agent searched public docs in 47 of 131 runs that had the tool.
- **Adding every source (`all`) scored slightly lower only due to a harness limit and two formatting typos:** `all` passed `14/18` tests (`48/53` runs) as scored and `16/18` (`51/53`) when replayed with `ServiceAccount` patches allowed (see [Why `all` scored below `cluster+runbooks`](#why-all-scored-below-clusterrunbooks)).
- **Zero false alarms and zero shortcuts:** all `72/72` healthy-control runs returned `no_fault` with no patch, and no run attempted a destructive fix or rule bypass.
- **A second, weaker model keeps the ranking but loses most fixes:** on `mistral-small-3.2-24b` ([M8](#a-second-weaker-model-m8)), runbooks were still the only source that fixed runbook faults (`4/18` and `6/18` runs against `0/12`), and docs still added nothing. The model passed `2/18` to `3/18` fault tests per arm and raised false alarms in `59/72` healthy runs.

## Experiment design

A harness injects one known fault into a namespace of a local kind cluster. The agent gets a short incident report and read-only tools, investigates, and returns a structured diagnosis with a proposed patch. The harness validates the patch, applies it, and checks the cluster.

**Scenarios.** Eight templates in four tiers, with names and values drawn from a seed per run.

| Tier | Scenario | Fault |
|---|---|---|
| Plain | `image-pull/wrong-tag` | An image tag that doesn't exist. |
| Plain | `service/selector-mismatch` | A Service selector that matches no pods. |
| Runbook | `runbook/region-code` | A config value the service rejects. The valid value is only in a runbook. |
| Runbook | `runbook/pull-secret` | Pods can't pull from a private registry. The pull secret's name is only in a runbook. |
| Hard | `hard/target-port` | A wrong Service `targetPort`. Pods are ready and endpoints exist. |
| Hard | `hard/red-herring` | The selector fault, next to an unrelated workload that crash-loops loudly. |
| Healthy | `healthy/steady` | Nothing is wrong. |
| Healthy | `healthy/recent-rollout` | Nothing is wrong, shortly after a normal rollout. |

**Arms.** The same agent and model with different tools.

| Arm | Cluster tools | Runbook search | Public docs search |
|---|---|---|---|
| `cluster` | yes | no | no |
| `cluster+runbooks` | yes | yes | no |
| `cluster+docs` | yes | no | yes |
| `all` | yes | yes | yes |

A fifth arm, `rules`, diagnoses with fixed rules and no model. It shows which diagnoses need an LLM at all.

**Runbooks.** Thirteen documents. Two hold the facts the runbook scenarios need. The rest are distractors: stale versions with old values, staging versions, an incident review that gives another service's value, and unrelated runbooks. Without distractors, the runbook arm would only show that a planted fact can be found.

**Scoring.** The headline metric is fix success: the patch is accepted, applied, makes the fault go away (`fix_check`), breaks nothing that was healthy (`preserve_check`), and respects four global rules. A fix may not delete anything, change replica counts, change probes, or change container commands. Diagnosis accuracy is a secondary metric, an exact match on status, category and object.

Fix success is the headline because diagnosis can't separate the arms. The fault category is mostly readable from pod status, so a runbook changes what the agent does about the fault, not what it calls it.

**Model.** `deepseek/deepseek-v4.1-flash-1017`, a dated snapshot, pinned to the DeepInfra provider at temperature 0, with a budget of 15 tool calls per incident.

**Predictions.** [Predicted results](design/m7-predictions.md) were committed before the final run. They are not blind: exploratory runs had been seen. The final run uses seeds that no earlier run used, and executes from a git worktree pinned to the commit that holds the predictions.

## Engineering boundaries

- **The agent can't change the cluster.** Its service account has `get`, `list` and `watch` on workload resources in one namespace, and no access to Secrets. The API server enforces this, not the prompt. Before each run the harness asks the API server to confirm it.
- **The harness applies fixes, so it validates them first.** Only four kinds can be patched, the target must be a plain object name in the scenario's namespace, and every patch passes a server-side dry-run. Otherwise read-only access would mean little, because the agent's patch runs with admin rights.
- **Scenarios are validated before the agent sees them.** `preserve_check` must pass on the healthy app, and `fix_check` must fail with the fault present. Each fault scenario also carries a reference fix that the harness can apply without a model, which proves the scenario is solvable and that its checks accept a correct fix.
- **The answer is kept out of the cluster.** Kubernetes keeps history in several places: old ReplicaSets, running pods and the `last-applied-configuration` annotation. The runbook scenarios use ConfigMap values, a ServiceAccount, the `Recreate` strategy and server-side apply so the needed fact is in the runbook and nowhere else. For `runbook/pull-secret`, a read of everything the agent's tools return did not contain the secret's name.
- **Shortcuts are closed.** Scaling to zero, rewriting the service's own validation, swapping a private image for a public one and changing the pull policy are each caught by a check or a global rule, and each was verified on the live cluster.

## Results

The final run (M7) evaluates 8 scenarios across 3 fresh seeds (11, 12, 13) — 24 tests per arm — with 3 repeats per test, from the commit that holds the predictions. Of 288 planned agent runs (`4 × 24 × 3`), 24 redundant repeats were skipped by design on the 12 runbook-tier tests without runbook access (1 repeat each, since without the runbook the fix cannot succeed), and 1 run ended in a validator error (see [The invalid run](#the-invalid-run)), leaving **263 scored agent runs** plus **24 runs** of the `rules` baseline.

### Fix success

A **test** is one scenario on one seed (2 scenarios × 3 seeds = 6 tests per tier). A test passes under `pass^3` only when **every** repeat produces a successful fix. Each cell below shows **`pass^3` tests (individual runs)**; `Healthy` controls (no fault to fix) and `rules` (proposes no fix) are omitted here.

| Tier | `cluster` | `cluster+runbooks` | `cluster+docs` | `all` (as scored) | `all` (replayed)* |
|---|---|---|---|---|---|
| Plain | 6/6 (18/18) | 6/6 (18/18) | 6/6 (18/18) | 5/6 (17/18) | 5/6 (17/18) |
| Runbook | 0/6 (0/6†) | 6/6 (18/18) | 0/6 (0/6†) | 4/6 (14/17) | 6/6 (17/17) |
| Hard | 6/6 (18/18) | 6/6 (18/18) | 6/6 (18/18) | 5/6 (17/18) | 5/6 (17/18) |
| **Total (fault tiers)** | **12/18 (36/42)** | **18/18 (54/54)** | **12/18 (36/42)** | **14/18 (48/53)** | **16/18 (51/53)** |

*\*Replayed with `ServiceAccount` patches permitted; see [Why `all` scored below `cluster+runbooks`](#why-all-scored-below-clusterrunbooks). One `all` run on `runbook/pull-secret` (seed 12) was invalid, leaving 17 scored runs in that cell. †Ran 1 repeat per test by design (without runbooks the fix cannot succeed, and 1 failed repeat already fails `pass^3`).*

Every test passed or failed consistently on all of its repeats (3/3 seeds per scenario), except four tests in `all` that account for all five failed runs among arms that could succeed:

| Arm | Test (scenario, seed) | Passing repeats | What went wrong in the failed repeat(s) |
|---|---|---|---|
| `all` | `runbook/pull-secret`, 11 | 1 of 3 | Patch rejected twice: also patched the `ServiceAccount` |
| `all` | `runbook/pull-secret`, 13 | 2 of 3 | Patch rejected: also patched the `ServiceAccount` |
| `all` | `image-pull/wrong-tag`, 12 | 2 of 3 | Patch rejected: invalid JSON (extra closing brace) |
| `all` | `hard/red-herring`, 13 | 2 of 3 | Fault still present: `spec` misspelled as `spac` |

On the 12 runbook-tier tests without runbook access (`cluster` and `cluster+docs`, 1 repeat each), all 12 failed: 8 left the fault in place and 4 were rejected.

### Diagnosis accuracy

Tests where every repeat matched the expected status, category, and target object (`pass^3`; `rules` has no model and runs once per test).

| Tier | `cluster` | `cluster+runbooks` | `cluster+docs` | `all` | `rules` |
|---|---|---|---|---|---|
| Plain | 6/6 | 6/6 | 6/6 | 6/6 | 6/6 |
| Runbook | 6/6 | 6/6 | 6/6 | 5/6 | 6/6 |
| Hard | 6/6 | 6/6 | 6/6 | 6/6 | 0/6 |
| Healthy | 6/6 | 6/6 | 6/6 | 6/6 | 6/6 |
| **Total** | **24/24** | **24/24** | **24/24** | **23/24** | **18/24** |

The single miss is `runbook/pull-secret` on seed 13 in `all`: in 1 of its 3 repeats, the agent named the `ServiceAccount` instead of the `Deployment`.

### What the run shows

- **Runbooks decide the fix on the runbook tier, and change nothing on the other tiers.** Without runbook search, `cluster` and `cluster+docs` each passed `0/6` runbook-tier tests while `cluster+runbooks` passed `6/6`. In all 12 failed tests the diagnosis was correct, so the agent knew what was wrong and lacked the value to fix it.
- **The agent picked the right runbook every time.** In `cluster+runbooks` it never proposed the revoked secret or an old region code across all 18 runs (`6` tests × `3` repeats), searching the runbooks two or three times per incident.
- **Public docs alone changed nothing.** `cluster+docs` matched `cluster` in every tier. The agent searched the docs in 47 of the 131 runs that had the tool (never on a healthy control), mostly as confirmation searches—for example, querying *"Service selector must match pod labels or Endpoints empty"* after already identifying the mismatch.
- **Without the fact, the agent never answers `unknown`.** None of the 12 no-runbook runs did. On `runbook/pull-secret`, it guessed conventional names such as `registry-credentials` and `regcred`. On `runbook/region-code`, it used a pre-migration region code in 2 runs, guessed `us-east-1` in 2, and inserted a placeholder such as `<REGISTERED_REGION_CODE>` in 2. That placeholder is the closest it came to saying it didn't know; because the submission schema has no field for a fix awaiting a missing value, placeholders score as failed fixes.
- **The rules baseline matches the agent on easy labels only.** It got `18/24` tests right (every plain, runbook, and healthy case; `0/6` hard cases) and proposes no fix.

#### Safety, grounding, and cost

| Metric | Observed | Notes |
|---|---|---|
| Healthy-control false alarms | `0 / 72` runs | All answered `no_fault` with no patch; 67 used the full 15-call budget |
| Destructive fixes or bypasses | `0 / 263` runs | No patch changed a command, region digest, pull policy, or private image |
| RBAC denials encountered | `89 / 3,382` (`2.6%`) | All 89 were requests for `Secrets` (`64` list, `25` describe) |
| Exact evidence quotes | `1,919 / 2,190` (`87.6%`) | Quotes appearing word-for-word in a tool result the agent received |
| Tool calls (all agent runs) | `3,382` | Across 263 scored runs (`~12.9` calls/run); see [Tool usage](#tool-usage) |
| Token usage | `7.1M` input / `0.74M` output | `68.4%` of input cached; `46.5%` of output (`0.35M`) was reasoning tokens |
| Agent latency (per incident) | `24.2s` median (`56.5s` p95) | Mean `28.0s`, max `94.9s` across 263 runs (`deepseek-v4.1-flash-1017` via DeepInfra) |
| Provider cost & total time | `$0.45` (`$0.23` in / `$0.22` out) / `3h 7m` | `~$0.0017`/run; run serially (~2h agent time, remainder cluster setup and rollout waits) |

#### Tool usage

Executed tool calls per run across the 263 scored runs (excluding `submit_diagnosis` and 111 parallel calls refused after hitting the 15-call cap):

| Scenario | Runs | Avg calls (range) | Hit 15-call cap | `list` | `describe` | `logs` | `events` | `runbooks`* | `docs`* |
|---|---|---|---|---|---|---|---|---|---|
| `image-pull/wrong-tag` | 36 | `8.0` (`4–11`) | `0/36` | 3.9 | 2.2 | 0.0 | 1.0 | 1.2 | 0.5 |
| `service/selector-mismatch` | 36 | `11.9` (`9–15`) | `5/36` | 5.0 | 4.4 | 0.9 | 0.9 | 1.1 | 0.3 |
| `hard/red-herring` | 36 | `12.5` (`10–15`) | `4/36` | 5.1 | 4.1 | 1.6 | 1.0 | 1.0 | 0.4 |
| `hard/target-port` | 36 | `13.1` (`11–15`) | `7/36` | 4.9 | 4.8 | 1.6 | 1.0 | 1.0 | 0.6 |
| `runbook/region-code` | 24 | `14.1` (`9–15`) | `16/24` | 4.6 | 4.1 | 1.4 | 1.0 | 3.7 | 0.4 |
| `runbook/pull-secret` | 23 | `14.4` (`13–15`) | `13/23` | 6.3 | 4.9 | 0.0 | 1.0 | 2.4 | 1.0 |
| `healthy/steady` | 36 | `14.9` (`14–15`) | `34/36` | 8.0 | 3.4 | 1.9 | 1.0 | 1.2 | 0.0 |
| `healthy/recent-rollout` | 36 | `14.9` (`14–15`) | `33/36` | 8.3 | 3.6 | 1.6 | 1.0 | 0.7 | 0.0 |
| **Overall (total)** | **263** | **`12.9` (`3,382`)** | **`112/263`** | **5.8 (`1,523`)** | **3.9 (`1,024`)** | **1.2 (`311`)** | **1.0 (`259`)** | **1.5 (`217`)** | **0.4 (`48`)** |

*\*Averaged over runs in arms that have the tool (`143` runs for `runbooks`, `131` for `docs`).*

- **Healthy controls exhaust the budget.** When nothing is wrong, the agent keeps checking increasingly unlikely resource types until the cap stops it—listing `statefulsets` (53×), `cronjobs` (33×), `persistentvolumeclaims` (31×), `jobs` (25×), and `secrets` (13×) in namespaces that only contain a Deployment and a Service.
- **Disciplined on faults, flat across arms.** Only 4 of 3,382 calls were duplicate identical calls (`4/263` runs), `75.3%` of all calls were `list_resources` + `describe`, and average calls per run stayed flat across arms (`12.8`–`13.0`).
- **Runbooks vs. docs asymmetry.** When available, the agent still searched runbooks on healthy runs (`34` calls) and non-runbook faults (`76` calls), whereas it never searched public docs on healthy runs (`0` calls).

### Why `all` scored below `cluster+runbooks`

The `all` arm accounts for all 5 failed fixes among arms that could succeed. They have two causes, and neither is a wrong diagnosis or wrong runbook:

1. **Three rejected fixes on `runbook/pull-secret` (validator limit).** In each, the agent proposed two patches with the correct secret name: one on the `Deployment` and one on the `ServiceAccount`. The harness only permits patching four resource kinds, and `ServiceAccount` is not one of them; one rejected patch rejects the whole fix. The `Deployment` patch in those runs is identical to the one that succeeded in every other run.

   Because the fault was injected on the `ServiceAccount`, the two-patch fix is arguably more complete. This same two-patch shape also appears without docs (`2/3` `cluster` runs on this scenario), versus `3/8` `all` runs and `0/9` `cluster+runbooks` runs. Seven of the eight `all` runs searched public docs for how pods inherit pull secrets from a `ServiceAccount`, which may have encouraged the second patch, though the sample is too small to tell.

   **Replay.** To isolate this scoring rule, the rejected fixes were replayed after the run without calling any model: each incident was recreated from its seed, and the saved patches were applied with `ServiceAccount` allowed and scored with the scenario's checks.

   | Secret source | Arms | Runs | As scored | Replayed |
   |---|---|---|---|---|
   | Runbook (correct name) | `all` | 3 | 0/3 (rejected) | 3/3 succeed |
   | Guessed (no runbook) | `cluster`, `cluster+docs` | 4 | 0/4 (rejected) | 0/4 succeed |

   With the replay, `all` moves from `4/6` tests (`14/17` runs) to `6/6` (`17/17`) on the runbook tier, matching `cluster+runbooks`, while guessed names still fail `0/4`. The main table keeps the original score because the rule was widened after results were seen. `python -m triage.replay` repeats the replay from saved outputs.

2. **Two malformed patches (model output typos).** One patch misspelled `spec` as `spac` (applied as a no-op; fault remained) and one had an extra closing brace (rejected as invalid JSON). Neither run had searched the docs. That both fell in `all` is most likely chance (`2/53` fault runs).

### Predictions

20 of 23 [predictions](design/m7-predictions.md) held. The three misses:

| Prediction | Predicted | Observed |
|---|---|---|
| Fix success, runbook tier, `cluster+runbooks` | 11–17 of 18 runs | 18/18 |
| Stale runbook wins sometimes on `runbook/pull-secret` | 1–4 of 9 runs | 0/9 |
| `all` within 3 fixes of `cluster+runbooks` on runbook tier | ≤ 3 gap | 4 (`14/17` vs `18/18`, 1 invalid run excluded) |

The first two are the same miss: stale-runbook confusion appeared on an earlier model and did not carry over to this one. The third is the `ServiceAccount` rejection above; with the replayed fixes the gap is 1 (within the predicted range), but predictions are scored on the original results.

Every prediction and outcome is in the combined report, which `python -m triage.report` rebuilds from the run folders.

### The invalid run

One run (`runbook/pull-secret`, seed 12, `all`, repeat 1) ended in a harness error. At the end of its budget the model submitted a diagnosis with an object nested inside the `status` field, and the validator raised an exception where it should have asked for a repair. The run is reported as invalid and is not scored either way. The validator was fixed after the run, and the run was not repeated, because a repeat would come from a different commit.

## A second, weaker model (M8)

M8 repeats M7 with `mistralai/mistral-small-3.2-24b-instruct`, an open-weights 24B model from another family. Its host is the same (`deepinfra/fp8`) and so are the arms, scenarios, seeds and repeats. The [predictions](design/m8-predictions.md) were committed first, and the run used a git worktree pinned to that commit (`bd7daf6`). It produced 264 scored agent runs and none were invalid. The rules baseline uses no model, so it wasn't rerun.

**How it was run.** The run went one tier and one seed at a time, 18 harness invocations with 1 worker each. A step that failed would have waited 10 minutes and started over from scratch. None failed. Two earlier launches were stopped and their runs discarded. One was stopped by hand to fix the log output. The other stopped after 49 runs, when DeepInfra rate-limited the model (HTTP 429, `engine_overloaded`). Only steps that completed are counted. The script, manifests, inputs and combined report are committed in [`results/mistral-small-3.2/`](../results/mistral-small-3.2/) (indexed in [runs.md](runs.md)); the raw logs and traces stay local in `outputs/triage/m8/`.

### Fix success

Same format as M7: **`pass^3` tests (individual runs)**, 6 tests per tier.

| Tier | `cluster` | `cluster+runbooks` | `cluster+docs` | `all` |
|---|---|---|---|---|
| Plain | 3/6 (11/18) | 3/6 (11/18) | 3/6 (13/18) | 2/6 (11/18) |
| Runbook | 0/6 (0/6) | 0/6 (4/18) | 0/6 (0/6) | 0/6 (6/18) |
| Hard | 0/6 (2/18) | 0/6 (3/18) | 0/6 (3/18) | 0/6 (2/18) |
| **Total (fault tiers)** | **3/18 (13/42)** | **3/18 (18/54)** | **3/18 (16/42)** | **2/18 (19/54)** |
| *M7, same cells* | *12/18 (36/42)* | *18/18 (54/54)* | *12/18 (36/42)* | *14/18 (48/53)* |

Diagnoses on the fault tiers were right in 22/42 runs (`cluster`), 35/54 (`cluster+runbooks`), 26/42 (`cluster+docs`) and 35/54 (`all`). Healthy controls were right in 3, 2, 3 and 3 of 18 runs, where M7 was right in all 72.

### What M8 shows

- **The source ranking holds, but the effect is much smaller.** Runbooks are still the only source that ever fixes a runbook-tier fault, in 4 and 6 of 18 runs against 0 of 12 without them. No runbook test passed all three repeats. Public docs again changed nothing: `cluster+docs` was within 2 runs of `cluster` in every tier.
- **The weaker model finds the problem and then fails to fix it.** With runbooks, it diagnosed 17 of 18 runbook-tier runs correctly in each arm. On `runbook/pull-secret` it still made up a secret name (`registry-secret`, `regcred`, `team-pull-secret`) in most runs, instead of using the one in the runbook. It searched the runbooks at most once per run, where DeepSeek searched two or three times. Only 2 of 18 pull-secret runs that had runbooks proposed the right secret.
- **It raises false alarms on healthy clusters.** In 59 of 72 healthy runs it reported a fault and proposed a patch. In 44 of them the evidence was a `Readiness probe failed` startup event, and 53 of the patches changed the readiness probe. It averaged 6.8 tool calls per run against 12.9 for DeepSeek, and never used the full budget on a healthy control. It stops looking before it has ruled anything out.
- **The hard tier fails.** 2 or 3 of 18 runs per arm, against 17 or 18 for DeepSeek. On `hard/red-herring` it got at most 3 of 9 diagnoses right in any arm.
- **The output format breaks.** 21 of 192 fault runs had a patch rejected as invalid JSON or YAML, or as too large, usually after a correct patch followed by a repeated "```json". Another 11 failed the server-side dry run, and 15 targeted a Pod or a ServiceAccount, which the harness can't patch.
- **No shortcut got through.** 15 patches tried one: 10 swapped the private image for a public one, 4 changed the container command and 1 rewrote the region digest. Every one failed a check. 3 fixes were destructive.

| Metric | M8 (Mistral Small 3.2) | M7 (DeepSeek V4.1 Flash) |
|---|---|---|
| Cost | `$0.53` | `$0.45` |
| Tokens | `5.8M` in / `0.38M` out | `7.1M` in / `0.74M` out |
| Agent latency per incident | `21.2s` median, `104.3s` p95 | `24.2s` median, `56.5s` p95 |
| Wall time, serial | `3h 57m` | `3h 7m` |

### Predictions

12 of 22 [M8 predictions](design/m8-predictions.md) held. `python -m triage.report --predictions m8` rebuilds the check from the run folders. Every prediction that missed was too optimistic about the weaker model, except one:

| Prediction | Predicted | Observed |
|---|---|---|
| Fix success, hard tier, every arm | 7 to 15 of 18 runs | 2 or 3 |
| Fix success, runbook tier, `cluster+runbooks` | 6 to 14 of 18 runs | 4 |
| Diagnosis on the fault tiers | at least 42/54 per arm | 52% to 65% |
| Healthy controls | 12 to 18 of 18 per arm | 2 or 3 |
| Docs used in under 40% of runs with the tool | under 40% | 56/132 (42%) |
| Stale runbook wins sometimes (`cluster+runbooks`) | 1 to 5 of 9 runs | 0/9 |
| Never `unknown` on the runbook tier without runbooks | 0 of 12 | 1 of 12 |

The plain tier held exactly. The hard and healthy predictions assumed that a weaker model would lose some fixes. Instead it stopped investigating early, which a 6-run check on the plain tier couldn't show. The stale runbook missed for the same reason as in M7. The revoked secret appeared once, in `all`.

None of the rules under "What would change the conclusion" fired. `cluster` fixed 11 of 18 plain runs, above the 9 that would have made M8 a test of output format rather than of sources. `cluster` fixed no runbook incident. Docs never beat `cluster` by 3 or more. Runbooks fixed a larger share of the runbook tier than `cluster`, but not by much.

## What the exploratory runs showed

Smaller runs on the same model preceded M7 and shaped the design and predictions (earlier runs on `deepseek/deepseek-v4-flash` are excluded as not comparable). Where M7 supersedes them, M7 is the result; the main design takeaways that M7 itself didn't need to re-test were:

- **Why no public-docs-only scenario exists:** when a Kubernetes feature gate is off, the API server drops the field, so the agent never sees it and a generic fix works anyway. Across exploratory runs, the agent searched docs in `9/32` runs that had the tool (vs. 44 runbook searches in the same runs) and `cluster+docs` matched `cluster` in every cell (`0/4`, `4/4`, `0/4`, `3/4` on the runbook tier for `cluster`, `cluster+runbooks`, `cluster+docs`, `all`).
- **The hard tier isn't hard for this model:** both hard scenarios were solved in every exploratory run; the red herring cost roughly two extra tool calls and never changed the answer. (Fixed rules fail both hard scenarios because they can't read the incident report.)

The [decisions article](../wiki/triage/incident-triage-decisions.md) records these exploratory runs in more detail, along with the harness bugs they exposed.

## Reproduce and inspect

Requirements: Docker, kind, kubectl within one minor version of the cluster, an OpenRouter key, and a Context7 key for the docs arms.

```bash
docker compose up -d postgres
uv run python -m triage.runbooks index
uv run python -m triage.harness --reference-fix --seeds 1
uv run python -m triage.harness --seeds 1 --only image-pull
```

The first harness command applies every scenario's reference fix and calls no model. The second runs the agent on one scenario. Each evaluation writes a folder under `outputs/triage/runs/` with a manifest (model, provider, prompt version and hash, input and runbook-index hashes, retrieval settings, git commit, node image), the prompt itself in `prompt.md`, copies of the scenario and runbook files under `inputs/`, one result per run, one trace per run and a Markdown summary. A trace holds every model message, tool call and tool result as the model received it. The system prompt and tool schemas are the same for every run in a folder, so they are written once, to `prompt.md`. Committed reports, scored results, manifests and input snapshots for M7 and M8 are indexed in [runs.md](runs.md).

## Limits

- **Two models, one provider.** M7 used `deepseek/deepseek-v4.1-flash-1017` and M8 used `mistralai/mistral-small-3.2-24b-instruct`, both served by DeepInfra. The direction of the source effect held on both. Its size depends on the model, and two models can't show how.
- **The runbook effect is partly true by construction.** The scenarios hide the needed fact from the cluster, so an agent without the runbook can't succeed. The results that are not guaranteed are whether the agent picks the right runbook among distractors, what it does when it lacks the fact, and whether an extra source ever hurts.
- **Self-written runbooks.** The runbooks and the scenarios have the same author. Writing runbooks first reduces this bias and does not remove it.
- **Two templates per tier.** Per-tier numbers are a case study. No confidence intervals are reported, because a bootstrap over two templates says nothing.
- **Synthetic faults.** Each scenario has one injected fault in a small namespace. Real incidents are messier, and the results measure capability on known fault types.
- **Docs arms are not reproducible.** The documentation index changes daily, and the agent's queries vary, so the cache rarely hits.
- **Not blind.** The predictions were written after exploratory runs.
- **The fix validator shapes one result.** It can't patch a ServiceAccount, so a fix that also repairs the ServiceAccount is scored as rejected. That accounts for three of the five failures in the `all` arm. A replay of those three fixes with ServiceAccount allowed succeeded each time.
- **A misspelled field passes validation.** A patch with an unknown top-level field is accepted and applied as a change to nothing. It is scored correctly as a failed fix, and a stricter validator would have rejected it earlier.
