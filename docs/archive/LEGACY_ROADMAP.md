# SupportGraph roadmap for the documentation Q&A project (legacy)

> This was the plan for the project before the incident triage redesign. It is kept for reference and is no longer followed. The current plan is in the [roadmap](../../ROADMAP.md).

Goal: make SupportGraph interview-ready as an LLM systems project.

Shape: execution checklist. No dates. Each phase should leave a demoable artifact or a defensible engineering story.

## Execution order

- Done: agent navigation and offline verification foundations. `docs/MAP.md` maps code to tests and is test-enforced; graph events and hosted-eval contracts are typed; the offline flow covers graph execution, eval artifacts, and workbench loading; CI runs checks and offline tests.
- Next: verify P1 using the current hosted-evaluation workflow. Further module splitting is not a prerequisite.
- Then: establish current smoke and expanded baselines, inspect failures, and choose one P2 quality experiment from that evidence.
- Verify P3 before adding UI behavior. Keep P4 documentary. Defer P5 until the demo and quality story are repeatable.

Verification means observing the running workflow. Existing code and passing offline tests do not mark live acceptance checks complete.

## Current State

- Kubernetes-first grounded support assistant.
- CLI pipeline covers corpus fetch, chunk build, indexing, single run, eval, experiment comparison, failure review, trace display, and UI launch.
- Retrieval stack: Postgres + pgvector, with provider-swappable embeddings.
- Runtime stack: LangGraph workflow with routing, query prep, retrieval, evidence grading, bounded refinement, answer/clarify/abstain, citations, traces.
- Evaluation stack: immutable LangSmith datasets, hosted experiments, explicit baseline promotion, regression policies, and local run artifacts for inspection.
- Workbench: local FastAPI/Jinja/HTMX UI over runs, evals, reports, failures, and traces.
- Historical headline run: Kubernetes Smoke-10, `20260629-002315-kubernetes-smoke`. This local run ID does not identify a promoted LangSmith baseline.
- Historical Smoke-10 metrics: Doc Recall@1 `0.700`, Doc Recall@3 `0.900`, Span Recall@5 `1.000`, MRR@5 `0.800`, ROUGE-L `0.161`, F1 `0.204`, Citation Coverage `0.900`.
- That run's failure bucket: `weak_citations` only, `1` PVC example. Current hosted quality remains to be measured.
- The 50-example expanded subset and variance/model-compatibility tools already exist. Validate the committed subset against the configured chunks before live evaluation.

## P0: Interview Narrative Lock

Goal: make the project easy to explain in 2 minutes and deep enough for a 45-minute technical drilldown.

Status: implemented in README. Maintain the narrative as P1 and P2 produce current evidence.

Checklist:

- Align README, ROADMAP, and wiki on one project story: grounded Kubernetes troubleshooting RAG, not generic chatbot.
- Keep the architecture claim precise: production-shaped modular monolith, not production-ready SaaS.
- Add or preserve a clear system diagram in README showing LangGraph node flow.
- Keep latest eval snapshot in README accurate after meaningful eval reruns.
- Keep one concise "why LangGraph" explanation: stateful retrieval workflow with routing, grading, retries, fallback decisions.
- Keep one concise "why evaluation matters" explanation: string metrics, retrieval metrics, citation validity, manual failure review.
- Keep one concise "what failed" explanation: weak citation case and what it teaches.

Acceptance:

- A reviewer can identify the problem, architecture, eval method, and current result from README alone.
- ROADMAP explains what remains without implying missing core functionality.
- Wiki contains meaningful Kubernetes baseline findings after significant eval changes.

Interview signal:

- Clear product framing.
- Honest system boundaries.
- Ability to explain tradeoffs without overselling.

## P1: Reproducible Local Demo

Goal: a fresh local checkout can run the same demo path without guesswork.

Status: CLI and local artifact flow implemented. Fresh-setup and live demo verification remain open. Use the command sequence in [README](LEGACY_RAG.md#run) as the setup source of truth.

Checklist:

- [ ] Follow the README setup in a fresh environment. Use one local config for chunking, indexing, runtime, and evaluation.
- [ ] Configure Postgres, chat and embedding providers, and LangSmith tracing, API key, and project. Evaluation requires LangSmith even when model providers run locally.
- [ ] Fetch the pinned docs revision and build chunks. Reuse an existing corpus only after checking its manifest; do not replace it as a default setup step.
- [ ] Fix source-content loss in `_strip_hugo_noise` before measuring Kubernetes quality. It deletes note bodies, glossary definitions, and inline glossary text, including `containers`, `Pods`, and `ReplicaSets`. Verify extracted text against source or rendered pages, then rebuild chunks, revalidate labels, and reindex. See [source fidelity finding](../../wiki/supportgraph/kubernetes-baseline.md#source-fidelity-finding).
- [x] Validate the committed smoke and expanded examples against the local pinned chunks. Both pass with no errors or warnings.
- [x] Resolve the five `ungrounded_alias_group` errors in Smoke-10. Four source-backed aliases and two supporting spans preserve the questions, reference answers, and requirement groups. Regression tests cover source wording and omitted concepts. See the [validation finding](../../wiki/supportgraph/eval-expansion-variance-tooling.md#pinned-corpus-validation-finding).
- [ ] Review the generated Smoke-10 rubric for semantic discrimination before baseline promotion. Replace alternatives such as `replicas`, `Pod IPs`, `ImagePullBackOff`, and `status fields` when they accept a name without the intended explanation; add near-miss negative tests.
- [ ] Resolve troubleshooting scope gaps. The generic FailedScheduling question needs cause-specific remediation beyond resources, or a resource-specific question. The PVC Pending reference needs delayed binding and consumer-scheduling checks. Preserve source evidence for each decision.
- [ ] Build the index, or restore a compatible dump into a disposable local database. A dump does not replace the corpus manifest or local chunks needed for evaluation metadata.
- [ ] Check Postgres health and the selected collection separately. `doctor` checks LangSmith connectivity, dataset, and baseline access; it does not check corpus files, chunks, or pgvector.
- [ ] Run `doctor --domain kubernetes --subset smoke`. A missing dataset is expected before the first eval publishes it. `State: ready` can still accompany a missing baseline.
- [ ] Run the first smoke eval from a clean checkout. If its only gate reason is `No promoted baseline for dataset`, review the completed experiment and its local artifacts before promotion.
- [ ] Promote the reviewed experiment with `baseline-promote --experiment-id <id> --reason "Initial reviewed smoke baseline"`. Promotion requires a completed experiment, required feedback, and clean Git metadata.
- [ ] Rerun smoke eval against that baseline and inspect the verdict, failures, and traces.
- [ ] Open the workbench and inspect the new run, one example, one trace, and the summary.

Acceptance:

- `docker compose ps postgres` shows Postgres healthy.
- `pg_stat_user_tables` shows `langchain_pg_collection` and `langchain_pg_embedding` after dump restore or indexing.
- The selected collection contains the expected chunks and uses the configured embedding model.
- Smoke eval writes manifest, metrics, predictions, failures, retrieval examples, manual review CSV, trace index, summary, and traces.
- A promoted baseline exists for the exact smoke dataset. The comparison is valid; investigate a `regressed` verdict rather than promoting it automatically.
- UI starts and can load the latest eval run.
- Record the source revision, corpus revision, dataset hash, provider/model settings, experiment and baseline IDs, commands, and observed result. Keep credentials out of the record.

Current prerequisite check: Postgres is healthy. All 10,408 indexed chunk IDs, texts, and span lists match the local pinned artifacts; embeddings are consistently 1,536-dimensional. Collection metadata does not record embedding-model provenance. Both subsets pass static validation. LangSmith access was verified before the smoke label correction; the corrected dataset has a new hash and needs its own hosted baseline. Semantic rubric review and live eval verification remain open.

Interview signal:

- Reproducible engineering.
- Local-first operations.
- Concrete artifact contract, not hidden notebook state.

## P2: RAG Quality + Eval Story

Goal: make quality claims defensible through artifacts, metrics, and failure analysis.

Status: evaluation, failure inspection, regression policies, expanded examples, and study tooling implemented. Current hosted baselines and quality findings need live verification after P1.

Checklist:

- [ ] Establish a reviewed hosted smoke baseline and export its evidence bundle. Retain the historical Smoke-10 finding as historical evidence.
- [ ] Run expanded evaluation with fixed corpus, index, config, and dataset. Review execution errors before interpreting quality metrics, then establish its own reviewed baseline.
- [ ] Classify expanded failures using retrieved evidence and traces. Pick one focused fix, compare on the same dataset and configuration, and update the wiki with the finding.
- For each meaningful change to prompts, retrieval, citation handling, or graph routing, run smoke eval and compare:
  - Doc Recall@1/3/5
  - Span Recall@5
  - MRR@5
  - ROUGE-L
  - F1
  - Citation Coverage
  - citation validity
  - failure labels
- Use `review-failures` for every regression or surprising metric movement.
- Preserve at least one successful trace and one failed/weak trace for demo.
- Keep failure labels actionable: wrong doc, weak citations, unsupported answer, runtime error, incomplete answer if present.
- Avoid tuning only for ROUGE/F1; explain where lexical metrics undercount acceptable grounded answers.
- Keep citation behavior strict: only cite retrieved chunks.
- Keep abstain/clarify behavior visible in traces and eval artifacts.

Acceptance:

- Latest smoke run has all required eval artifacts.
- At least one failure review can be explained from artifacts without reading raw code.
- Metrics section tells a coherent story: retrieval strength, generation limits, grounding/citation quality.
- Any regression has a named suspected cause or a follow-up item.

Historical Smoke-10 findings:

- Canonical headline baseline: `20260629-002315-kubernetes-smoke` (Smoke-10, all eval artifacts present). Failure bucket: `weak_citations` 1 (PVC Pending); `incomplete_answer` 0.
- A same-config verification re-run (`20260629-131400-kubernetes-smoke`, no code/prompt/retrieval change) produced `incomplete_answer` 3. Retrieval metrics matched across those two runs. The documented failures were generation omissions despite retrieved evidence. Suspected cause: LLM generation non-determinism (`openai/gpt-oss-120b:nitro`). This observation does not establish retrieval determinism for every configuration or dataset.
- Candidate follow-up for those Smoke-10 omissions: test a stricter generation prompt before adding post-generation logic. Reproduce the omissions under the current workflow first; this diagnosis does not cover expanded-set retrieval misses.
- Lexical metrics move only slightly across runs (ROUGE-L 0.161 vs 0.149, F1 0.204 vs 0.203) while failure labels move more, which is why the project tracks required-points coverage and failure labels instead of tuning only for ROUGE/F1.
- Demo traces from the canonical headline run: success `kubernetes::pods::turn_2`; failure `kubernetes::troubleshooting-pvc-pending::turn_2` (`weak_citations`).
- Detailed finding in `wiki/supportgraph/kubernetes-baseline.md` (Smoke-10 Generation Variance section).

Eval expansion + variance attribution tooling (2026-06-30):

- New `EvalSubset.EXPANDED` tier between `SMOKE` and `FROZEN_EXPERIMENT`; loads from `data/eval_subsets/<domain>/expanded.jsonl`.
- New CLI: `validate-eval-examples` (doc/span ID existence, grounded alias groups, dup IDs, answer_type), `promote-eval-examples` (validator-gated merge into `expanded.jsonl`).
- New CLI: `eval-variance` (repeated-run K, retrieval-determinism assert, bootstrap CI, between-run std, n=10 vs n=50 sampling-noise comparison, recommended-K, explicit sampling-vs-generation attribution).
- New CLI: `model-ab-compatibility` (blocking gate for model A/B; asserts structured-output json_schema support via fallback-event count).
- Determinism-diagnostic config knobs: `chat_temperature`, `chat_seed`, `openrouter_provider_order`, `openrouter_allow_fallbacks` (diagnostic-only; defaults preserve today's behavior).
- 50 promoted examples at `data/eval_subsets/kubernetes/expanded.jsonl`; candidate staging file retained at `data/eval_subsets/kubernetes/_candidates/expanded.candidates.jsonl`.
- Detailed writeup in `wiki/supportgraph/eval-expansion-variance-tooling.md`.
- Next live steps require Postgres, configured model providers, and LangSmith. Validate the committed expanded subset, establish its hosted baseline, then use repeated runs if variance prevents a decision. Candidate promotion is needed only for new or revised examples.
- Historical expanded run `20260630-213721-kubernetes-expanded` contains retrieval misses, incomplete answers, and runtime errors. Its dataset and chat model differ from the headline Smoke-10 run, so it is diagnostic history rather than a direct regression comparison. Local artifacts under `outputs/` are gitignored and are not guaranteed in a fresh checkout.

Interview signal:

- Evaluation discipline.
- Grounding awareness.
- Debuggable RAG, not prompt-only iteration.

## P3: Workbench Demo Polish

Goal: make the local UI useful for explaining system behavior live.

Status: workbench implemented and covered by offline tests. Verify the live artifact walkthrough before choosing any UI changes.

Checklist:

- Verify homepage lists eval runs, reports, and standalone runs from artifact manifests.
- Verify eval detail page shows headline metrics, failure counts, provider/model snapshot, and artifact paths.
- Verify failure view supports scanning one weak citation case without opening JSONL.
- Verify trace view shows graph path, retrieval attempts, final query, evidence grade, final decision, citations, and raw events.
- Verify error pages are useful for missing or invalid artifacts.
- Keep UI as local operator workbench; do not reposition as customer support chat product.
- If adding UI polish, prioritize density, scanability, and artifact explainability over decorative layout.

Acceptance:

- Demo path:

  ```bash
  uv run grounded-support-rag --config-file support_graph.toml ui --host 127.0.0.1 --port 8008
  ```

- Reviewer can inspect:
  - latest eval run
  - one failure
  - one trace
  - one generated summary/report
- UI labels match CLI/artifact terminology.
- No UI-only source of truth is introduced.

Interview signal:

- Operational debugging surface.
- Full-stack enough to explain the system.
- Artifact-first architecture.

## P4: Production-Shaped Gaps

Goal: be explicit about what would be required before real production traffic.

Status: documentation work only. Implement a deferred capability only when a concrete local reliability or demo failure justifies it.

Checklist:

- Document deferred requirements without implementing them prematurely:
  - auth and authorization
  - tenant isolation
  - conversation persistence
  - request idempotency
  - dependency timeout budgets
  - circuit breakers or degraded modes
  - retention and redaction policies
  - SLOs, dashboards, alerts, runbooks
  - rollout controls for model, prompt, graph, and retrieval changes
- Keep current project described as local-first and evaluation-first.
- Preserve modular monolith unless independent deploy cadence, scaling profile, or ownership boundaries justify a split.
- Keep config validation explicit and actionable.
- Keep provider failures visible; no silent fallbacks.

Acceptance:

- README or ROADMAP can answer "what is not production-ready yet?"
- Tradeoffs are framed as intentional MVP constraints, not omissions.
- No production-only complexity is added unless it improves the interview demo or local reliability.

Interview signal:

- Senior judgment.
- Scope control.
- Production awareness without cargo-cult architecture.

## P5: Stretch Differentiators

Goal: add depth only after demo reproducibility and eval story are solid.

Status: deferred until P1 and P2 acceptance checks pass. Existing experiment and model-compatibility tools can support selected studies without new infrastructure.

Checklist:

- Add an ablation note comparing graph variants if it produces a clear lesson:
  - rerank on/off
  - content-only reasoning on/off
  - neighbor expansion on/off
  - one retrieval attempt vs two
- Add a small LLM-as-judge sample only if cost and reproducibility are acceptable.
- Add a focused citation repair experiment for the weak PVC case.
- Add a query/retrieval inspection note for technical Kubernetes terms and acronyms.
- Add one "model/provider tradeoff" note comparing local vs hosted latency, cost, and quality.
- Consider a tiny canned demo script only after live commands are reliable.

Acceptance:

- Each stretch item has a written finding, not just a code change.
- Findings connect to a design decision.
- Stretch work does not destabilize the baseline demo path.

Interview signal:

- Experiment design.
- Ability to isolate variables.
- Practical RAG improvement loop.

## Demo Path

Follow [README setup and baseline bootstrap](LEGACY_RAG.md#run), then the P1 artifact walkthrough. Keep commands there so the roadmap cannot drift into a second setup guide.

## Do Not Spend Time On Yet

- Do not build auth, accounts, or tenant isolation for the interview demo.
- Do not split services before the modular monolith has a real scaling or ownership problem.
- Do not expand to broad datasets before Kubernetes demo quality is stable.
- Do not add new dependencies unless they materially improve the demo or eval story.
- Do not chase production deployment polish before local reproducibility is boring.
- Do not optimize only for lexical metrics when grounding/citation failures are more important.

## Definition of Interview-Ready

- Fresh setup path is documented and recently verified.
- Database bootstrap path works from either dump restore or full indexing.
- Latest README eval snapshot matches the latest meaningful baseline.
- One smoke eval can be rerun and inspected.
- At least one success and one failure can be explained from trace artifacts.
- Workbench loads latest artifacts and supports the demo path.
- Failure analysis produces a concrete next step.
- Known production gaps are explicit and defensible.
- The project can be described as: local-first, grounded Kubernetes troubleshooting RAG with LangGraph orchestration, pgvector retrieval, strict citations, traces, and reproducible offline evaluation.
