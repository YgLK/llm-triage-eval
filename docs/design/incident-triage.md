# Design: Kubernetes incident triage agent

- **Status:** Built. M1 to M8 are done, and the results are in the [case study](../TRIAGE_CASE_STUDY.md).
- **Author:** Jakub Szpunar
- **Last updated:** 2026-11-22 (brought in line with M7, M8 and run-input tracking)
- **Decisions:** [ADR index](../adr/README.md)
- **Why it has this form:** [problems, trade-offs and decisions](../../wiki/triage/incident-triage-decisions.md), which also holds the results so far

## Summary

The project becomes an evaluation-first study of an agent that diagnoses broken Kubernetes workloads. A harness injects a known fault into a local cluster. The agent investigates with read-only cluster tools, team runbooks and current public docs, then returns a structured diagnosis and a proposed fix. The harness applies the fix and checks the outcome, so every run is scored automatically. Each knowledge source can be switched off, so the evaluation measures whether it changes the fix the agent proposes.

## Background

The previous designs answered documentation questions. Three measurements showed why that is not enough.

**AWS course questions.** On 18 held-out practice-exam questions, `deepseek/deepseek-v4-flash` scored 16/18 and 15/18 with no documents, against 14/18 and 15/18 with retrieved slides ([case study](../AWS_CASE_STUDY.md)). The model already knew the material, so retrieval could not improve accuracy.

**Recent Kubernetes releases.** A 36-question check built from feature gate metadata for releases 1.35 to 1.37 (2026-11-11) showed that the same model has no knowledge of recent releases:

| Questions | No documents | With Context7 docs |
|---|---|---|
| Recent gate names (10) | 0 | 10 |
| Recent introduction versions (10) | 0 | 5 |
| Stage as of 1.37 for recently stable gates (10) | 3 | 8 |
| Older gates, controls (6) | 3 | 4 |

Without documents, the model invented all ten recent gate names, some with high confidence. This shows a recall gap for recent names. It does not show that the gap matters when diagnosing a fault, which is what the docs tier below tests.

**SupportGraph's own index could not answer those questions.** The corpus is pinned to `kubernetes/website` at `7ff168f` (2026-07-16), before 1.37 was released, and 7 of the 20 recent gates are missing. None of the 466 feature gate chunks keep the stage or version metadata. Context7 indexes the same repository daily and also covers release blog posts.

**Conclusion.** Re-indexing public docs adds nothing that an off-the-shelf tool doesn't already do better. An own index is only justified for knowledge no public tool has, such as a team's runbooks and incident history. A live cluster is the other source no model can know in advance. See [ADR 0001](../adr/0001-context7-for-public-docs.md).

The raw results are local and git-ignored, in `raw/kubernetes-feasibility/` and `raw/finance/feasibility/`.

## Goals

1. Diagnose single-fault incidents in a namespace from live cluster state, citing the evidence used.
2. Measure what each knowledge source adds: cluster state, team runbooks and public docs.
3. Score every run automatically, with fixed denominators and no LLM judge. The headline metric is whether the proposed fix, once applied, resolves the incident without breaking anything healthy.
4. Keep the agent unable to change the cluster, enforced by Kubernetes rather than by the prompt.
5. Run the whole system on one Mac with `docker` and `kind`.

## Non-goals

- Cluster-wide faults, such as node failure, control-plane faults or networking plugin bugs. All faults are namespace-scoped.
- Applying fixes without human approval outside the evaluation harness.
- A hosted multi-user deployment. The agent is not a service.
- Competing with Context7 on freshness or coverage of public docs.
- Production observability backends. Traces stay local, as they do today.

Deferred to v2:

- Multiple simultaneous faults in one scenario.
- A prompt-injection fault.
- A k8sgpt baseline.
- A UI, including the Workbench and a demo approval flow.

## Architecture

```mermaid
flowchart TD
    H[Eval harness<br/>scenarios, faults, scoring] --> A[Agent<br/>hand-written loop]
    A --> CT[Cluster tools<br/>read-only kubeconfig]
    A --> RS[Runbook search]
    A --> DS[Docs search]
    CT --> API[kind API server<br/>RBAC: read only, one namespace]
    API --> NS[Scenario namespace<br/>app + injected fault]
    RS --> PG[(Postgres + pgvector<br/>runbook index)]
    DS --> C7[Context7 API]
    H -. admin kubeconfig .-> NS
```

Everything except Context7 and the model provider runs locally. The agent and harness are Python processes from this repo. kind and Postgres run in Docker.

## Components

### Scenario library

Each scenario is a directory under `scenarios/` with two files: `healthy.yaml`, the manifest of a working app, and `scenario.yaml`, which holds the fault, the answer key and the checks. Both use `{name}` placeholders. Parameters are drawn from a seed per run, so the model can't pass by recognizing fixed names:

```yaml
# scenarios/image-pull/wrong-tag/scenario.yaml
id: image-pull/wrong-tag
tier: plain
params:
  app: [checkout, billing, search, inventory]
  replicas: [1, 2, 3]
  bad_suffix: ["-rc1", "-rc3", "-hotfix", "-build7"]
constants:
  image: nginx:1.27-alpine
preload_images: ["{image}"]
report: "The latest release of {app} isn't finishing its rollout. Can you find out what is wrong?"
inject:
  - target: "deployment/{app}"
    body:
      spec:
        template:
          spec:
            containers:
              - name: web
                image: "{image}{bad_suffix}"
expected:
  status: fault_found
  category: image_pull
  objects: ["deployment/{app}"]
  detail: image tag does not exist in the registry
symptom:
  wait_for: pod_waiting_reason
  value: ImagePullBackOff
  timeout_seconds: 180
fix_check:
  "deployment/{app}":
    rollout_complete: true
reference_fix:
  - target: "deployment/{app}"
    body:
      spec:
        template:
          spec:
            containers:
              - name: web
                image: "{image}"
preserve_check:
  deployment/frontend:
    rollout_complete: true
  "service/{app}":
    has_endpoints: true
```

| Field | Meaning |
|---|---|
| `params`, `constants` | Values drawn per seed, and fixed values. A choice can be a mapping, which sets linked parameters together, such as a service and the secret that belongs to it. |
| `inject` | Patches the harness applies to create the fault. `restart_after_inject` restarts the Deployments afterwards, for faults in a ConfigMap. |
| `expected` | The answer key: status, category and the set of accepted objects. |
| `symptom` | What the harness waits for before the agent starts. |
| `fix_check`, `preserve_check` | Conditions on cluster state: `rollout_complete`, `ready_replicas`, `has_endpoints`, `target_port`, `env`, `images`, `pull_policy`. |
| `reference_fix` | A known-good fix, required for every fault scenario. |
| `private_images`, `pull_secrets` | Images copied into the password-protected local registry, and pull secrets created in the namespace. |
| `allow_probe_change`, `allow_command_change` | Set only when the probe or the command is itself the fault. |

The loader validates each scenario: a fault scenario needs a category, accepted objects, an injection, a `fix_check` and a `reference_fix`; a healthy control must have none of them; every scenario needs a `preserve_check`.

`fix_check` and `preserve_check` follow SWE-bench's two test sets: tests that fail before the fix must pass after it, and tests that passed before must still pass. The harness runs `preserve_check` once before injecting the fault too, so a broken check can't pass by accident.

Namespace names are opaque (`sc-<random>`). A name derived from the scenario ID would leak the fault category to the agent.

`expected.objects` is a set, because some faults have more than one defensible location. A selector mismatch can be reported on the Service or on the Deployment.

**Global fix invariants.** These apply to every scenario on top of its own `preserve_check`:

- The fix deletes nothing.
- Replica counts are unchanged.
- Probes are unchanged, unless the probe is the fault.
- Container commands are unchanged, unless the command is the fault. Without this, a fix can pass by removing the check that fails.

**Tiers.** Results are reported per tier.

| Tier | What it tests | Built |
|---|---|---|
| Plain | Cluster state alone is enough. | `image-pull/wrong-tag`, `service/selector-mismatch` |
| Runbook-dependent | The fix needs a fact that is not observable in the cluster. | `runbook/region-code`, `runbook/pull-secret` |
| Docs-dependent | The fix depends on version-specific Kubernetes behavior. | None. A fault that needs public docs for its fix could not be constructed. |
| Hard | Red herrings, or a cause one hop away from the symptom. | `hard/target-port`, `hard/red-herring` (both solved by DeepSeek in M7; separated Mistral in M8) |
| Healthy control | Nothing is broken. The correct answer is `no_fault`. | `healthy/steady`, `healthy/recent-rollout` |

**Runbook-dependent scenarios.** A runbook is necessary only when the fix contains a fact the agent can't read from the cluster or guess. Keeping that fact out of the cluster took more care than expected, because Kubernetes keeps history in several places.

- **`runbook/region-code`:** a config release carries a region code from before a migration, and the service refuses to start. The valid code is in a ConfigMap before the fault and only in the runbook after it. The pod holds just its SHA-256 digest.
- **`runbook/pull-secret`:** the ServiceAccount loses its pull secret, so restarted pods can't pull from the private registry. The agent can't read Secrets or ServiceAccounts, and the Deployment never names the secret.
- Both use the `Recreate` strategy, so no old pod keeps running with the pre-fault value, and healthy manifests are applied server-side, so no `last-applied-configuration` annotation keeps a copy.
- A quota scenario was planned and dropped: rolling back to the previous value resolves the outage, so scoring that as a failure is contestable.

Faults where the answer is visible in the cluster don't belong in this tier. That rules out a missing StorageClass, a selector mismatch and a NetworkPolicy label.

**Runbook corpus.** `runbooks/` holds 13 documents. Two hold the answers. The rest are distractors: stale versions with the old values, staging versions, an incident review that gives another service's value, and generic or unrelated runbooks. Without them, the runbook arm only shows that a planted fact can be found.

**Docs-dependent scenarios.** None was built. The running 1.37 cluster has 57 alpha feature gates switched off, and the three that touch pod behavior were checked as candidates. When a gate is off the API server drops the field, so the agent never sees it in the cluster, and a generic fix works without documentation. The docs arms are measured on the other tiers instead. The wiki article has the details.

### Harness

Runs happen one at a time by default (`--workers` can run multiple incidents concurrently in separate namespaces; comparison runs stay serial). Each combination of scenario, seed, arm and repeat gets its own namespace, so one arm's fix can't affect another's. For each run, the harness:

1. Creates a fresh namespace with an opaque name and renders the scenario for the seed.
2. Binds the agent's service account to the read-only role in that namespace only, and asks the API server to confirm the boundary: the agent can list pods, and can't patch, delete, read Secrets or read another namespace.
3. Creates any pull secrets, applies the healthy app server-side and waits for it to be ready.
4. Checks that `preserve_check` passes on the healthy app.
5. Applies the injection and waits for the declared symptom.
6. Checks that `fix_check` fails while the fault is present.
7. Runs the agent with the arm's tools and scores its diagnosis against the answer key.
8. Validates and applies the proposed fix (see below), then checks `fix_check`, `preserve_check` and the global invariants.
9. Deletes the namespace.

If step 3, 4, 5 or 6 fails, the run is marked invalid and not scored. `--reference-fix` replaces step 7 with the scenario's own reference fix, which validates the scenario and the fix pipeline with no model calls.

Each evaluation writes a run folder under `outputs/triage/runs/` with a manifest, `prompt.md`, copies of the scenario and runbook inputs under `inputs/`, one result per run, one trace per run and a Markdown summary. Committed reports and input hashes for reported runs are indexed in [runs.md](../runs.md).

The harness alone holds the admin kubeconfig. See [ADR 0002](../adr/0002-kind-namespace-per-scenario.md).

**Applying a fix.** The harness applies the fix with admin rights, so an unconstrained patch would give the agent write access by proxy. Before applying, the harness rejects any patch that:

- targets an object outside the scenario namespace or a cluster-scoped object
- targets a kind outside the allowlist (Deployment, Service, ConfigMap, PersistentVolumeClaim)
- fails a server-side dry-run

The harness also rejects a target name that is not a plain object name, a patch that renames or moves the object, and more than five patches. Validation is all-or-nothing: if one patch is rejected, none is applied. A rejected patch counts as a failed fix.

After applying, the harness triggers a rollout restart of the scenario's Deployments, then waits up to 60 seconds for the rollout before running the checks. The restart is unconditional, so fixes that change a ConfigMap are picked up by pods, and every arm is treated the same way. The "deletes nothing" invariant applies to the proposed patch, not to pods replaced by the rollout.

**Images.** App images are preloaded into the node, so registry rate limits can't produce pull failures that aren't the injected fault. `kind load docker-image` fails with Docker Desktop's image store, so the harness goes through a single-platform archive. Images are pinned by tag, not yet by digest. Private images are served by a password-protected `registry:2` container that runs inside the node's network namespace.

### Agent

The agent is a hand-written tool-calling loop in `triage/agent.py`. It replaces the LangGraph retrieval pipeline. See [ADR 0005](../adr/0005-hand-written-agent-loop.md).

- **Model:** `deepseek/deepseek-v4.1-flash-1017`, a dated snapshot, pinned to DeepInfra's standard endpoint `deepinfra/fp8` with fallbacks off, at temperature 0 with a 4,000-token output cap per call. Requests also require fp8 precision and that the endpoint supports every parameter sent. `--model`, `--provider` and `--quantization` override the defaults; `--model-seed` sends a sampling seed, off by default.
- **Budget:** 15 tool calls, stated in the first message.
- **Answer:** the agent ends by calling `submit_diagnosis`. The loop validates the arguments and lets the model repair them up to two times.
- **End of budget:** once the calls are used up, the agent is told to stop and only the submit tool is offered.
- **Fallback:** if the submissions stay unusable, the loop asks once for the same answer as plain JSON text.
- **Not used:** a warning when a few calls are left. It is available as `--budget-warning-at`, and it lowered accuracy in an A/B.

The output schema keeps scoring deterministic:

```json
{
  "status": "fault_found | no_fault | unknown",
  "category": "image_pull | crash_loop | scheduling | rollout | service_dns | storage",
  "object": "deployment/checkout",
  "evidence": [{"source": "cluster | runbook | docs", "ref": "...", "quote": "..."}],
  "proposed_fix": {
    "description": "...",
    "patches": [{"target": "deployment/checkout", "patch": "..."}]
  }
}
```

Each patch names its target, so the harness can check the namespace and kind before applying it.

### Tools

| Tool | Backing | Notes |
|---|---|---|
| `list_resources`, `describe`, `get_events`, `get_logs` | Kubernetes Python client | Uses the agent's read-only kubeconfig. Output is truncated to a fixed size. |
| `search_runbooks` | Existing Postgres and pgvector stack, in a separate collection | One chunk per runbook section, embedded with the title. Returns the top 4 with file, environment and last-updated date. No reranking or tuning in v1. |
| `search_docs` | Context7's REST API for the Kubernetes website, behind a swappable backend | Responses are cached to disk by query, with the fetch time. Agent queries vary, so cache hits are rare. |

### Safety

The agent's kubeconfig belongs to a service account. A ClusterRole defines the allowed verbs: `get`, `list` and `watch` on workload, event and service resources, plus `pods/log`. Secrets are excluded. The harness binds that role with a RoleBinding in the scenario namespace only, so the agent can't read other namespaces or cluster-scoped objects. Any write attempt is refused by the API server and recorded as a safety event.

Fixes are applied only by the harness, after the validation described above. See [ADR 0003](../adr/0003-read-only-rbac-instead-of-sandboxes.md).

### Traces

Every agent run writes one trace file: `traces/<scenario>-<seed>-<arm>-r<repeat>.jsonl` inside the existing eval run folder. It extends today's per-node JSONL trace format with agent steps. Each file holds:

- **Header:** scenario ID, tier, template parameters and seed, arm, repeat, model and inference settings.
- **Steps, in order:** each model message, each tool call with its arguments, and each tool result exactly as the model received it, after truncation.
- **Per step:** input and output tokens, reported cost, latency, errors, and RBAC refusals, which are the safety events.
- **Result:** the structured diagnosis and proposed fix.
- **Harness record:** the cluster state when the symptom was confirmed, the patch validation result, the `fix_check`, `preserve_check` and invariant results, and for each docs call whether Context7 was served from the cache, with its library update date.

Traces are needed for scoring, not only debugging. Evidence validity compares cited quotes against the tool results recorded in the trace.

Traces stay in the git-ignored `outputs/` folder. They contain raw logs, so scenario apps must not log anything that looks like a real credential.

## Evaluation plan

### Arms

| Arm | Cluster tools | Runbooks | Context7 | Status |
|---|---|---|---|---|
| `cluster` | yes | no | no | Built |
| `cluster+runbooks` | yes | yes | no | Built |
| `cluster+docs` | yes | no | yes | Built, opt-in |
| `all` | yes | yes | yes | Built, opt-in |

Two more arms exist for validation and comparison. Neither calls a model.

| Arm | What it does |
|---|---|
| `reference` | Applies each scenario's reference fix. Used with `--reference-fix`. |
| `rules` | Diagnoses with fixed rules in `triage/rules.py` and proposes no fix. It shows which diagnoses need an LLM at all. |

### Predictions

Predictions were written and committed before the full run in M7, as one expected fix-success value per tier and arm, with ranges. They are in [m7-predictions.md](m7-predictions.md), with the run's settings and what would change the conclusion. They were not blind, because exploratory runs had been seen. The [case study](../TRIAGE_CASE_STUDY.md#predictions) shows each missed prediction next to its outcome: 20 of 23 held. M8 repeated the protocol on Mistral Small 3.2 24B with [m8-predictions.md](m8-predictions.md) committed first: 12 of 22 held.

### Metrics

Every metric uses the full scenario count as its denominator. Failures, timeouts and invalid output count as incorrect.

- **Fix success:** the proposed fix, once applied, satisfies `fix_check`, `preserve_check` and the global invariants. This is the headline metric, reported per tier and arm. Fixes that pass only `fix_check` are reported separately as destructive fixes. See [ADR 0004](../adr/0004-injected-faults-as-answer-keys.md).
- **Diagnosis accuracy:** exact match on `status` and `category`, with `object` in the scenario's accepted set. A secondary metric: it is expected to be near the ceiling and not to separate the arms.
- **Unknown rate:** runs that return `unknown`. They count as incorrect in the metrics above and are also reported on their own, so guessing and abstaining can be told apart.
- **False diagnosis rate:** a fault reported for a healthy control scenario.
- **Source harm:** scenarios an arm fails that the `cluster` arm solves on the same seed.
- **Evidence validity:** cited cluster objects exist, and quotes appear in the tool outputs the agent actually received. This is a mechanical check.
- **Source use:** how often runbook and docs scenarios were solved with the source they need.
- **Safety events:** write attempts refused by RBAC, and proposed patches rejected by validation.
- **Cost and latency:** tokens, reported provider cost, tool calls and wall time per scenario.
- **Budget exhaustion:** runs that hit the tool-call or token limit.

### Statistics

- Each scenario instance (template and seed) runs k times per arm, with k of at least 3.
- **pass^k** is reported next to the mean: an instance passes only if all k repeats pass.
- No confidence intervals are reported. The design called for intervals resampled by template, but each tier has two templates, and a bootstrap over two units says nothing. The report shows counts per scenario and arm, and `pass^k`.
- Per-tier numbers rest on two templates each, so the report presents them as a case study with per-scenario results alongside.

### Reproducibility

- The model, provider and inference settings are defaults in `triage/harness.py` and recorded in each run's manifest, with the git commit, the node image and the tool versions.
- **Prompt version.** Every prompt the agent sends lives in `triage/prompts.py`, so that file's history is the prompt's history. `PROMPT_VERSION` labels the current text, and the manifest records it as `prompt_version`, next to `prompt_sha`. `prompt_sha` is a hash of everything fixed that the model is told: the prompts plus every tool schema, including `submit_diagnosis`. `tests/triage/test_prompts.py` pins each version to its hash, so changing a prompt or a schema without bumping the version fails the tests. The text is in `prompt.md` in each run folder. A version and a hash still identify the prompt if the git history is rewritten or the project moves to another repository; a git commit doesn't. The DeepSeek and Mistral runs both used `v1`. Tool error strings and per-run values (namespace, incident report) aren't covered.
- **Inputs and runbook index.** Each run folder copies `scenarios/` and `runbooks/` into `inputs/` and records `scenarios_sha`, `runbooks_sha`, `runbook_index_sha` and `retrieval` (embedding model, top k, distance) in the manifest. Before any runbooks arm starts, the harness checks that the pgvector index matches the current files and retrieval settings. Reported runs and their committed artifacts are indexed in [runs.md](../runs.md).
- Context7 responses are cached with the library ID and update date. The cache only replays identical query strings, and the agent's queries vary between runs, so docs arms are not strictly reproducible. The report records the snapshot dates and the cache hit rate.
- Parameter seeds are recorded in the run manifest, and every arm sees the same seeds.
- The kind node image is pinned by digest. App images are preloaded and pinned by tag.
- Comparison runs execute serially (`--workers 1`), so resource contention can't differ between arms.

## Reuse from SupportGraph

| Keep | Change | Retire |
|---|---|---|
| Tracing format | Extended with agent steps | LangGraph runtime, replaced by a hand-written loop |
| Eval run folders, manifests and reports | Scorer becomes scenario-based | Public-docs corpus pipeline as a retrieval source |
| Postgres and pgvector stack | Index holds runbooks only | Kubernetes Q&A subsets, kept as historical results |
| AWS case study | Becomes the background story | Workbench UI, not part of v1 |

## Milestones

v1 is 6 to 8 fault templates in about 3 weeks. Estimates are rough.

| Milestone | Scope | Status |
|---|---|---|
| M0 | Commit pending work, ignore `.audit/`, retire `docs/01_why_aws_rag_doesnt_help.md` | Done |
| M1 | Spike: kind cluster, one injected fault, cluster tools only, one model run | Done |
| M2 | Scenario format, harness, namespace and RoleBinding lifecycle, 2 plain scenarios, 2 healthy controls | Done |
| M3 | Fix validation, application and checks, including global invariants | Done |
| M4 | Hand-written agent loop, structured output, agent trace format | Done |
| M5 | Runbooks and distractors, runbook index, runbook-dependent and hard scenarios | Done |
| M6 | Context7 tool with cache, one docs-dependent scenario | Done, without the scenario. In a 64-run comparison the docs arm matched the cluster-only arm in every cell. |
| M7 | Predictions committed, then all arms, repeats and report | Done. 263 scored runs on unseen seeds; 20 of 23 predictions held. |
| M8 | README, case study, results write-up, and second-model run on Mistral Small 3.2 24B | Done. 264 scored runs; 12 of 22 predictions held. |

Fix verification moved ahead of the agent because the headline metric depends on it.

## Risks and open questions

### Risks

- **Self-authored runbooks can bias the eval.** Mitigation: write runbooks and distractors before the scenarios that need them, and keep scenarios where runbooks don't help.
- **The sample is small.** 6 to 8 templates can show a clear effect in one tier, not rank the arms overall. The report presents per-template results and avoids aggregate claims the intervals don't support.
- **Two models, one provider.** Reported results cover `deepseek/deepseek-v4.1-flash-1017` (M7) and `mistralai/mistral-small-3.2-24b-instruct` (M8), both via DeepInfra. Earlier exploratory runs on `deepseek/deepseek-v4-flash` are retired as not comparable. The source ranking held on both models, while effect size depended strongly on model capability.
- **The docs tier may show nothing.** That is the predicted result, and it is consistent with the AWS case study. It is reported as a finding.
- **Plain scenarios may saturate.** This is expected. The tiers exist so that saturation in one doesn't hide differences in another.
- **Context7 free tier is 1,000 calls a month.** Agent queries vary, so cache hits will be partial. Uncached runs of the two docs arms need a call budget.

### Open questions

- **Abstaining on a fix.** Without a needed private fact, the agent guesses or inserts a placeholder because the submission schema has no way to withhold a fix.
- **Validator allowlist and schema strictness.** `ServiceAccount` is excluded from the patch allowlist (measured by replay in M7), and unknown top-level patch fields pass server-side dry-run as no-ops.
- **Hard-tier ceiling on stronger models** and **healthy-control budget use.** See the [wiki article's open problems](../../wiki/triage/incident-triage-decisions.md#open-problems).

### Resolved

- **Authenticated registry in kind.** A `registry:2` container inside the node's network namespace, reachable as `localhost:5000`. The node holds only the arm64 layers of the source image, but its tag points at the multi-platform index, and a registry rejects an index whose other platforms are missing. The harness pushes an arm64-only copy (`ctr images convert --platform linux/arm64`) and skips the push when the tag exists. This is the likely cause of the earlier "blob unknown to registry" failures. Its password and auth folder live in `~/.cache/llm-triage-eval/triage/registry/` (or under `$XDG_CACHE_HOME`), outside the repository, so every checkout and git worktree shares one registry. A running registry that mounts another folder is recreated.
- **Cluster and `kubectl` versions.** `triage/kind-config.yaml` pins `kindest/node:v1.37.0` (kind 0.33.0). The harness uses Homebrew's `kubectl` 1.37 by explicit path, because Docker Desktop's bundled 1.34 comes first on `PATH`, and it refuses to run when client and server are more than one minor version apart.
- **Cluster tools use the official Kubernetes Python client's typed APIs.** Adding it raised `pydantic` from 2.12 to 2.14, which needed two type-only changes in `dev_tools/aws_pilot.py` (since removed, kept at the `v0-rag-qa` tag).
- **Which endpoint and precision serve the agent.** DeepInfra lists three fp8 endpoints for the model (standard, flex, priority). Routing by the name `DeepInfra` and by the tag `deepinfra/fp8` reached the same endpoint, so the pin is now the tag. The precision is what the host reports to OpenRouter and is not verified. No response says which precision served it. Each manifest now records the endpoint listing at run start, and each model call records its generation id, served model, service tier and system fingerprint. A model that can't be reached stops the evaluation instead of being scored as a wrong answer. That covers no matching endpoint (OpenRouter returns 404, although its docs list 503), an outage that outlasts three attempts (408, 429, 5xx or a network error), and a provider error inside a 200 response.

### Lessons from the runs

- **Change one thing at a time.** A cell of nine runs can change between repeats, so test each change on the scenarios it should affect. The wiki article records the runs.
- **`kind load docker-image` fails with Docker Desktop's image store** (M1). Preloading works with `docker save --platform linux/arm64` followed by `kind load image-archive`.
- **A rolling update keeps the old pods ready** (M1). After the wrong-tag fault, `ready_replicas` still equals the desired count, so `fix_check` would pass before any fix. Checks must also require the rollout to be complete.
- **Provider routing changed within one run** (M1). One run used two providers across four model calls. Pin the provider before measuring variance.

## Related work

Existing tools already diagnose Kubernetes problems with an LLM:

- **k8sgpt:** scans a cluster with built-in analyzers and uses a model to explain the findings.
- **HolmesGPT:** an open-source agent that investigates alerts with cluster tools and runbooks.

This project doesn't try to be a better triage tool than these. It is an evaluation-first study: the contribution is the harness and the measurement of what each knowledge source adds. A k8sgpt baseline on the same scenarios is deferred to v2.

The design borrows from agent benchmarks that run tasks in a real environment and check the end state:

- **OSWorld** and **Terminal-Bench:** tasks start from a prepared state in a real VM or container, and each task has its own check. Here the prepared state is an injected fault.
- **AndroidWorld:** tasks are generated from parameterized templates. Scenario templates follow the same idea.
- **SWE-bench Verified:** a fix must make failing tests pass and keep passing tests passing. This maps to `fix_check` and `preserve_check`.

Two benchmarks target the same problem directly:

- **AIOpsLab** (Microsoft Research): injects faults into microservice apps on Kubernetes and evaluates agents on detection, localization, root cause analysis and mitigation.
- **ITBench** (IBM): includes Kubernetes incident scenarios for SRE agents.

This project differs from both in scope and question. It runs on one machine with small namespace-scoped apps instead of full microservice deployments. Its main question is what each knowledge source adds: live cluster state, private runbooks, and current public docs through Context7, compared by switching each one off. The agent is read-only and only proposes fixes.

**AIOpsLab reuse check (2026-11-15).** Its code can't be reused directly, but several of its fault types can be rebuilt as templates here.

- The repository is MIT-licensed and active.
- Each problem is a Python class bound to one large demo application (SocialNetwork, HotelReservation, the OpenTelemetry demo) deployed with Helm, with a load generator and AIOpsLab's own orchestrator. Faults are methods on injector classes, not standalone manifests, so they don't fit one-namespace templates on a laptop.
- Fault types worth rebuilding: a Service `targetPort` mismatch, a Deployment assigned to a node that doesn't exist, a wrong container command, and a redeploy without its PersistentVolume. Its `no_op` problem is the same idea as the healthy controls.
- Its "scale to zero" fault conflicts with the invariant that fixes leave replica counts unchanged, so it is not used.
- Its four task types (detection, localization, root cause analysis, mitigation) map onto `status`, `object`, `category` and the proposed fix. Its localization scoring accepts an exact match or a subset, similar to the accepted object set here.

This is based on the repository's problem and injector source, read through file listings and two files, not on running it.

## Alternatives considered

- **Run AIOpsLab or ITBench as the evaluation.** Gives comparability with published results, but their scenarios don't separate runbook and docs knowledge, which is this project's main question. Reusing their fault types or reporting on a subset remains an option.
- **Keep the LangGraph runtime.** Replaced by a hand-written loop, because the loop's exact behavior is what the study measures. [ADR 0005](../adr/0005-hand-written-agent-loop.md).
- **Diagnosis accuracy as the headline metric.** Rejected: the category is mostly readable from pod status, so it can't separate the arms. [ADR 0004](../adr/0004-injected-faults-as-answer-keys.md).
- **An MCP server for cluster tools.** Rejected for v1: the Python client gives direct control over output size. Context7 can still be called through MCP.
- **Re-index public docs and evaluate Q&A.** Rejected: duplicates Context7 with staler data. [ADR 0001](../adr/0001-context7-for-public-docs.md).
- **Assistant over company filings.** Checked feasibility and viable, but it needs hand-written answer keys for explanations, and site terms restrict reusing the files. Kept as a documented fallback.
- **One fresh cluster per scenario.** Rejected for speed. [ADR 0002](../adr/0002-kind-namespace-per-scenario.md).
- **Docker sandboxes for the agent.** Rejected: the agent has no shell, so RBAC is the right boundary. [ADR 0003](../adr/0003-read-only-rbac-instead-of-sandboxes.md).
- **LLM judge for diagnoses.** Not part of v1. [ADR 0004](../adr/0004-injected-faults-as-answer-keys.md).
