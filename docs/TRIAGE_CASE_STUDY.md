# Evaluating Knowledge Sources in Kubernetes Triage

Full method, results, and limits for the evaluation summarized in the [README](../README.md). This report covers the main DeepSeek evaluation (`deepseek/deepseek-v4.1-flash-1017`, 263 scored agent runs) and a replication on a weaker model (`mistralai/mistral-small-3.2-24b-instruct`, 264 runs).

## Experiment design

The [README](../README.md#evaluation-design) covers the harness loop, the eight scenario templates, and the five arms (`cluster`, `cluster+runbooks`, `cluster+docs`, `all`, and the non-LLM `rules` baseline). The scoring rules and run settings behind the numbers below:

- Of the 13 runbooks, only two hold the facts needed by the runbook scenarios. The rest are distractors: stale versions with old values, a staging version, an incident review for another service, and unrelated runbooks.
- A fix succeeds only if the patch is accepted, applied, clears the fault (`fix_check`), leaves healthy workloads intact (`preserve_check`), and follows four global rules:
  - no deleting resources
  - no changing replica counts
  - no changing probes
  - no changing container commands
- Diagnosis accuracy is a secondary metric requiring an exact match on three submitted fields:
  - `status` (`fault_found`, `no_fault`, or `unknown`)
  - fault `category` (e.g. `image_pull`, `service_dns`)
  - target Kubernetes `object` (e.g. `deployment/checkout`)
- Both evaluations run pinned to DeepInfra (`deepinfra/fp8`) at temperature 0, with a budget of 15 tool calls per incident.

## Engineering boundaries

- **Cluster isolation**
  - The agent's service account is restricted by Kubernetes RBAC to `get`, `list`, and `watch` on workload resources in one namespace, with no access to `Secrets`. The harness verifies these permissions against the API server before each run.
  - Because the harness applies proposed patches with admin rights, it validates every patch first: the target must be one of four allowed kinds (`Deployment`, `Service`, `ConfigMap`, `PersistentVolumeClaim`) with a plain object name in the scenario's namespace, and each patch must pass a server-side dry-run.
- **Scenario validity**
  - Before the agent sees a scenario, `preserve_check` must pass on the healthy app and `fix_check` must fail once the fault is injected.
  - Every fault scenario includes a `reference_fix` that the harness applies without a model, confirming the scenario is solvable and the checks accept a working fix.
- **Anti-cheating**
  - Runbook facts are kept out of cluster history (old ReplicaSets, running pods, and `last-applied-configuration`) using ConfigMaps, a ServiceAccount, the `Recreate` strategy, and server-side apply. On `runbook/pull-secret`, dumping everything the agent's tools can read confirmed the secret name never appears.
  - Known shortcuts (scaling to zero, rewriting the service's own validation, swapping a private image for a public one, and changing the pull policy) are each caught by scenario checks or global rules, verified on the live cluster.

## Results

DeepSeek (`deepseek/deepseek-v4.1-flash-1017`) ran 8 scenarios across 3 fresh seeds (11, 12, 13): 24 tests per arm, 3 repeats per test (1 repeat on runbook tests without runbook access), giving 263 scored agent runs plus 24 runs of the `rules` baseline.

### Fix success

How to read each cell (`pass^3 tests (individual runs)`):
- Per tier: `6` tests (`2` scenarios × `3` seeds) and `18` runs (`6` tests × `3` repeats). A test passes `pass^3` only if all 3 repeats succeed.
- Fault tiers total: `18` fault tests (`3` fault tiers × `6` tests) and `54` runs (`18` tests × `3` repeats). `rules` proposes no fix and is omitted.
- Healthy (no false alarms): `6` control tests (`18` runs) with no fault. A test passes only when all 3 repeats answer `no_fault` with no patch.

| Tier | `cluster` | `cluster+runbooks` | `cluster+docs` | `all` (scored) | `all` (replayed)¹ |
|---|---|---|---|---|---|
| Plain | 6/6 (18/18) | 6/6 (18/18) | 6/6 (18/18) | 5/6 (17/18) | 5/6 (17/18) |
| Runbook | 0/6 (0/6)² | 6/6 (18/18) | 0/6 (0/6)² | 4/6 (14/17)³ | 6/6 (17/17)³ |
| Hard | 6/6 (18/18) | 6/6 (18/18) | 6/6 (18/18) | 5/6 (17/18) | 5/6 (17/18) |
| **Fault tiers total** | **12/18 (36/42)** | **18/18 (54/54)** | **12/18 (36/42)** | **14/18 (48/53)** | **16/18 (51/53)** |
| Healthy (no false alarms) | 6/6 (18/18) | 6/6 (18/18) | 6/6 (18/18) | 6/6 (18/18) | 6/6 (18/18) |

- ¹ Replayed with `ServiceAccount` patches allowed.
- ² Ran 1 repeat/test by design (without runbooks the fix cannot succeed, and 1 failure fails `pass^3`). All 12 failed: 8 left the fault in place, 4 were rejected.
- ³ Excludes 1 invalid run on `runbook/pull-secret` seed 12 (harness validator crash on a malformed `status` field; fixed post-eval, not rerun), leaving 17 scored runs here and 263 overall.

Every test passed 3/3 or failed all repeats except 4 tests in `all` (5 failed runs total, broken down in [Why `all` scored below `cluster+runbooks`](#why-all-scored-below-clusterrunbooks)).

### Diagnosis accuracy

Exact match on `status`, `category`, and target `object` across all repeats (`pass^3`; `rules` runs once per test):

- **`cluster`, `cluster+runbooks`, `cluster+docs`:** `24/24` (6/6 on every tier, including Healthy controls).
- **`all`:** `23/24` (missed 1 of 3 repeats on `runbook/pull-secret`, seed 13, naming the `ServiceAccount` instead of the `Deployment`).
- **`rules`:** `18/24` (`6/6` on Plain, Runbook, and Healthy; `0/6` on Hard).

### What the evaluation shows

- On `cluster+runbooks`, the agent searched runbooks two or three times per incident and never proposed the revoked secret or an old region code across all 18 runs (`6` tests × `3` repeats).
- Across the 131 runs with public docs search, the agent called it in 47 runs (and 0 healthy controls), mostly as confirmation searches, such as querying "Service selector must match pod labels or Endpoints empty" after already identifying the mismatch.
- On the 12 runbook-tier runs without runbook access, every diagnosis was right and none answered `unknown`. On `runbook/pull-secret`, the agent guessed conventional names like `registry-credentials` and `regcred`. On `runbook/region-code`, it used a pre-migration region code in 2 runs, guessed `us-east-1` in 2, and put a placeholder like `<REGISTERED_REGION_CODE>` in 2; because the submission schema has no way to withhold a fix once the fault is known, placeholders score as failed fixes.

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
| Provider cost and total time | `$0.45` (`$0.23` in / `$0.22` out) / `3h 7m` | `~$0.0017`/run; run serially (~2h agent time, remainder cluster setup and rollout waits) |

#### Tool usage

Executed tool calls per run across the 263 scored runs (excluding `submit_diagnosis` and 111 parallel calls refused after hitting the 15-call cap):

| Scenario | Runs | Avg calls (range) | Hit 15-call cap | `list` | `describe` | `logs` | `events` | `runbooks`* | `docs`* |
|---|---|---|---|---|---|---|---|---|---|
| `image-pull/wrong-tag` | 36 | `8.0` (`4 to 11`) | `0/36` | 3.9 | 2.2 | 0.0 | 1.0 | 1.2 | 0.5 |
| `service/selector-mismatch` | 36 | `11.9` (`9 to 15`) | `5/36` | 5.0 | 4.4 | 0.9 | 0.9 | 1.1 | 0.3 |
| `hard/red-herring` | 36 | `12.5` (`10 to 15`) | `4/36` | 5.1 | 4.1 | 1.6 | 1.0 | 1.0 | 0.4 |
| `hard/target-port` | 36 | `13.1` (`11 to 15`) | `7/36` | 4.9 | 4.8 | 1.6 | 1.0 | 1.0 | 0.6 |
| `runbook/region-code` | 24 | `14.1` (`9 to 15`) | `16/24` | 4.6 | 4.1 | 1.4 | 1.0 | 3.7 | 0.4 |
| `runbook/pull-secret` | 23 | `14.4` (`13 to 15`) | `13/23` | 6.3 | 4.9 | 0.0 | 1.0 | 2.4 | 1.0 |
| `healthy/steady` | 36 | `14.9` (`14 to 15`) | `34/36` | 8.0 | 3.4 | 1.9 | 1.0 | 1.2 | 0.0 |
| `healthy/recent-rollout` | 36 | `14.9` (`14 to 15`) | `33/36` | 8.3 | 3.6 | 1.6 | 1.0 | 0.7 | 0.0 |
| **Overall (total)** | **263** | **`12.9` (`3,382`)** | **`112/263`** | **5.8 (`1,523`)** | **3.9 (`1,024`)** | **1.2 (`311`)** | **1.0 (`259`)** | **1.5 (`217`)** | **0.4 (`48`)** |

*\*Averaged over runs in arms that have the tool (`143` runs for `runbooks`, `131` for `docs`).*

- Healthy controls exhaust the budget. When nothing is wrong, the agent keeps checking increasingly unlikely resource types until the cap stops it: listing `statefulsets` (53×), `cronjobs` (33×), `persistentvolumeclaims` (31×), `jobs` (25×), and `secrets` (13×) in namespaces that only contain a Deployment and a Service.
- On fault runs, tool use rarely repeats itself and stays flat across arms: only 4 of 3,382 calls were identical duplicates (`4/263` runs), `75.3%` were `list_resources` or `describe`, and the average stayed between `12.8` and `13.0` calls per run across all four arms.
- When available, the agent still searched runbooks on healthy runs (`34` calls) and non-runbook faults (`76` calls), but it never searched public docs on healthy runs (`0` calls).

### Why `all` scored below `cluster+runbooks`

The `all` arm accounts for all 5 failed fixes among arms that could succeed, spread across 4 tests:

| Test (scenario, seed) | Passing repeats | What went wrong in the failed repeat(s) |
|---|---|---|
| `runbook/pull-secret`, 11 | 1 of 3 | Patch rejected twice: also patched the `ServiceAccount` |
| `runbook/pull-secret`, 13 | 2 of 3 | Patch rejected: also patched the `ServiceAccount` |
| `image-pull/wrong-tag`, 12 | 2 of 3 | Patch rejected: invalid JSON (extra closing brace) |
| `hard/red-herring`, 13 | 2 of 3 | Fault still present: `spec` misspelled as `spac` |

They come from two issues, neither of which is a wrong diagnosis or wrong runbook:

1. Three rejected fixes on `runbook/pull-secret` (harness allowlist mismatch). In all three runs, the model found the right secret in the runbook and proposed two patches: one on the `Deployment` (identical to the runs that passed) and one on the `ServiceAccount` (where the fault was injected, making the fix more complete). The harness rejected them because its 4-kind allowlist leaves out `ServiceAccount`, one rejected patch rejects the whole fix, and the prompt never told the model about the allowlist.

   The same two-patch pattern also showed up without docs (`2/3` `cluster` runs on this scenario), versus `3/8` `all` runs and `0/9` `cluster+runbooks` runs. Seven of the eight `all` runs searched public docs for how pods inherit pull secrets from a `ServiceAccount`, which may have encouraged the second patch, though the sample is too small to tell.

   To verify those fixes actually worked, the rejected runs were replayed after the evaluation without calling any model. Each incident was recreated from its seed, and the saved patches were applied with `ServiceAccount` allowed and checked with the scenario's checks.

   | Secret source | Arms | Runs | As scored | Replayed |
   |---|---|---|---|---|
   | Runbook (correct name) | `all` | 3 | 0/3 (rejected) | 3/3 succeed |
   | Guessed (no runbook) | `cluster`, `cluster+docs` | 4 | 0/4 (rejected) | 0/4 succeed |

   With the replay, `all` moves from `4/6` tests (`14/17` runs) to `6/6` (`17/17`) on the runbook tier, matching `cluster+runbooks`, while guessed names still fail `0/4`. The main table keeps the original `scored` column next to `replayed` so it matches the raw committed results rather than rewriting the score after the fact. `python -m triage.replay` reproduces the replay from saved outputs.

2. Two malformed patches (output typos).
   - `image-pull/wrong-tag`, seed 12: extra `}` in the JSON patch (rejected as invalid JSON; never called docs).
   - `hard/red-herring`, seed 13: misspelled `"spec"` as `"spac"` (applied as a no-op, fault remained; never called docs).

   Neither run used the docs tool. These 2 slips are ~1% formatting noise (`2/191` fault runs; even at `temperature=0`, FP8 GPU inference isn't strictly deterministic) that both happened to land in `all`. Under `pass^3`, 2 single-run typos turn into 2 failed tests.

> Once the 3 `ServiceAccount` rejections are replayed (`17/17` on the Runbook tier), `all` and `cluster+runbooks` are tied in practice. The remaining 2-run gap (`51/53` vs `54/54`) is formatting noise on runs that never called public docs.

<a id="a-second-weaker-model-m8"></a>
## A second, weaker model (Mistral Small 3.2)

This replication repeats the DeepSeek evaluation with `mistralai/mistral-small-3.2-24b-instruct`, an open-weights 24B model from another family, using the same host (`deepinfra/fp8`), temperature (`0`), 15-call budget, arms, scenarios, seeds, and repeats. It ran from a git worktree pinned to commit `bd7daf6` and produced 264 scored agent runs with none invalid. The `rules` baseline uses no model, so it wasn't rerun.

The evaluation ran one tier and one seed at a time (18 single-worker harness invocations), with a 10-minute retry from scratch if a step failed; none did. Two earlier launches were discarded: one stopped manually to fix log output, and another that hit DeepInfra rate limits (HTTP 429, `engine_overloaded`) after 49 runs. Only completed steps are counted. The script, manifests, inputs, and combined report are committed in [`results/mistral-small-3.2/`](../results/mistral-small-3.2/) (indexed in [runs.md](runs.md)), while raw logs and traces stay local in `outputs/triage/m8/`.

### Fix success

Same format as DeepSeek: `pass^3` tests (individual runs), 6 tests per tier.

| Tier | `cluster` | `cluster+runbooks` | `cluster+docs` | `all` |
|---|---|---|---|---|
| Plain | 3/6 (11/18) | 3/6 (11/18) | 3/6 (13/18) | 2/6 (11/18) |
| Runbook | 0/6 (0/6) | 0/6 (4/18) | 0/6 (0/6) | 0/6 (6/18) |
| Hard | 0/6 (2/18) | 0/6 (3/18) | 0/6 (3/18) | 0/6 (2/18) |
| **Fault tiers total** | **3/18 (13/42)** | **3/18 (18/54)** | **3/18 (16/42)** | **2/18 (19/54)** |
| *DeepSeek (fault tiers)* | *12/18 (36/42)* | *18/18 (54/54)* | *12/18 (36/42)* | *14/18 (48/53)* |
| Healthy (no false alarms) | 0/6 (3/18) | 0/6 (2/18) | 0/6 (3/18) | 0/6 (3/18) |
| *DeepSeek (healthy)* | *6/6 (18/18)* | *6/6 (18/18)* | *6/6 (18/18)* | *6/6 (18/18)* |

### Diagnosis accuracy

Individual runs matching `status`, `category`, and target `object` (`11/72` healthy controls overall, vs `72/72` for DeepSeek):

- **`cluster`:** `22/42` fault runs, `3/18` healthy controls
- **`cluster+runbooks`:** `35/54` fault runs, `2/18` healthy controls
- **`cluster+docs`:** `26/42` fault runs, `3/18` healthy controls
- **`all`:** `35/54` fault runs, `3/18` healthy controls

### What Mistral shows

- **Same source pattern, lower ceiling**
  - Runbooks were still the only source that fixed Runbook-tier faults (though never across all 3 repeats).
  - Public docs made no difference: `cluster+docs` stayed within 2 runs of `cluster` in every tier.
  - It diagnosed `17/18` runbook runs per arm right, then failed to use the runbook. It searched runbooks at most once per run (vs 2–3× for DeepSeek), made up secret names (`registry-secret`, `regcred`, `team-pull-secret`) on `runbook/pull-secret`, and used the right secret in only `2/18` runs.
- **False alarms and hard-tier failures**
  - Reported a fault and proposed a patch on `59/72` healthy runs. In 44 of them it cited a startup `Readiness probe failed` event, and 53 patches edited the readiness probe. It averaged `6.8` tool calls/run (vs `12.9` for DeepSeek) and never used the full budget on a healthy control, stopping before ruling anything out.
  - Hard tier mostly failed (`2–3/18` runs per arm vs `17–18/18` for DeepSeek). On `hard/red-herring`, it got at most `3/9` diagnoses right in any arm.
- **Formatting errors and blocked shortcuts**
  - Out of `192` fault runs, `21` patches were rejected as invalid JSON/YAML or too large (usually a valid patch followed by a repeated ```` ```json ````), `11` failed server-side dry-run, and `15` targeted a `Pod` or `ServiceAccount` (disallowed kinds).
  - No shortcut got past the checks: `15` patches tried one (`10` public image swaps, `4` container command edits, `1` region digest rewrite) and all failed. Three fixes were scored destructive (fixing the fault while breaking something healthy).

| Metric | Mistral Small 3.2 | DeepSeek V4.1 Flash |
|---|---|---|
| Cost | `$0.53` | `$0.45` |
| Tokens | `5.8M` in / `0.38M` out | `7.1M` in / `0.74M` out |
| Agent latency per incident | `21.2s` median, `104.3s` p95 | `24.2s` median, `56.5s` p95 |
| Wall time, serial | `3h 57m` | `3h 7m` |

## Limits

- **Scope and sample size**
  - Only two models were tested (`deepseek/deepseek-v4.1-flash-1017` and `mistralai/mistral-small-3.2-24b-instruct`), both on DeepInfra. That shows the direction holds across two models, not how large the effect is on other model families.
  - With two templates per tier, per-tier numbers are a small case study and carry no confidence intervals (bootstrapping over two templates wouldn't mean much).
  - Each scenario injects one known fault into a small namespace, which is cleaner than real production incidents.
- **Scenario and source design**
  - The runbook effect is partly built in: runbook scenarios hide the needed fact from the cluster so arms without runbooks can't fix them. What wasn't guaranteed was picking the right runbook among distractors, handling missing facts, and whether adding public docs hurts.
  - The same author wrote the runbooks and the scenarios. Writing the runbooks first reduces that bias, though it doesn't remove it.
  - No public-docs-only scenario exists. The only Kubernetes features missing from model weights are disabled experimental ones, whose fields the API server drops on apply, so a generic fix still works without docs.
  - The docs arms aren't strictly reproducible: the external index updates daily and agent queries vary, so the local cache rarely hits.
- **Harness validator issues**
  - The validator rejects `ServiceAccount` patches without telling the model in the prompt, which caused 3 of the 5 failures in DeepSeek's `all` arm (all 3 passed on replay).
  - A misspelled top-level field passes dry-run and applies as a no-op, scoring as a failed fix instead of asking the model to repair it.

## Conclusions

- Private runbooks fixed the runbook-tier faults on DeepSeek (`0/6` to `6/6`), and the model never fell for the distractor runbooks. Public docs made no difference (`all` and `cluster+runbooks` are tied in practice once the replay and random typos are accounted for).
- The same pattern held on Mistral Small 3.2 at a much lower ceiling. It only fixed runbook faults when given runbooks (never on all 3 repeats), often failed to turn a right diagnosis into a working patch, missed most hard tests, and raised false alarms on `59/72` healthy runs.

### What would have prevented the avoidable failures

All 5 failures in DeepSeek's `all` arm (and many of Mistral's formatting and disallowed-kind rejections) had right diagnoses and failed on harness or schema gaps:

- List the allowed patch kinds in the prompt, or allow `ServiceAccount` patches. The prompt never mentioned the 4-kind allowlist, which caused 3 false rejections on DeepSeek's `runbook/pull-secret` runs and contributed to 15 disallowed-kind rejections on Mistral.
- Type `patch` as a JSON object and validate `proposed_fix` inside the repair loop. `submit_diagnosis` types `patch` as a raw string and never parses it before accepting the answer, even though the loop already retries bad `status`, `category`, or `object` fields up to twice. Validating patches before ending the loop would have caught DeepSeek's extra `}` and Mistral's 21 malformed or oversized patches.
- Use strict field validation or reject no-op dry-runs. `kubectl patch` silently ignores unknown top-level keys, so `"spac"` instead of `"spec"` passed dry-run and applied as a no-op. Sending `fieldValidation=Strict` through the Kubernetes API, or checking that the dry-run actually changes the target spec before accepting submission, would catch field typos so the model can fix them.
- Let the agent withhold a fix when required facts are missing. Prompting for a patch on every fault, with no schema field for "fault diagnosed, fix blocked on missing info," pushes an agent without runbook access to guess values or put dummy placeholders in the patch instead of saying it lacks the value.

## References

- [README](../README.md#run-it): setup and run commands
- [runs.md](runs.md): committed reports, scored results, manifests, and output folder layout
- [incident-triage-decisions.md](../wiki/triage/incident-triage-decisions.md): exploratory runs and design trade-offs
