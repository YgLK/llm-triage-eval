# AWS slide pilot

> Archived. These tools were removed from `main`; check out the `v0-rag-qa` tag to run them.

Compare the configured chat model on the same course questions with no slide evidence, retrieved slide text, and manually selected supporting text. A separate development experiment compares selected text with the same text plus original diagrams. This standalone developer tool does not run the Kubernetes graph or hosted evaluation gate.

## Run

```bash
uv run --locked python -m dev_tools.aws_pilot run \
  --config-file llm_triage_eval.toml \
  --pilot-dir raw/aws/experiments/development/v1/three-text \
  --output-dir outputs/dev_tools/aws_pilot/development-three-text
```

The output directory must be new. The frozen 10-question development experiment makes 30 chat calls before transport retries. All three conditions use the same configured model, prompt, choices, and inference settings, including a 4,096-token output cap; only the evidence differs. The initial 1,024-token development run truncated three retrieved answers, so its artifacts remain as a budget diagnostic. Retrieval searches all 879 original slide texts. Calls run sequentially. The manifest records the experiment, declared conditions, nonsecret settings and input hashes. Each result preserves the raw response, usage, reported cost when available, timing, and provider metadata.

The configured provider may charge for chat calls. Postgres and embedding credentials are not needed. LangSmith tracing is disabled for this tool, even when enabled in the surrounding environment.

Score the saved responses separately:

```bash
uv run --locked python -m dev_tools.aws_pilot score \
  --run-dir outputs/dev_tools/aws_pilot/development-three-text \
  --answer-key raw/aws/evaluation/v1/development/evaluation/answer-key.jsonl
```

Scoring makes no model calls. Generation reads source pages, questions, a strict experiment descriptor and sanitized support selectors. Image experiments additionally read declared source PNGs and their provenance records. It never opens answer keys, explanations, review cards or the sample-selection manifest. The original `raw/aws/pilot/v1` bundle retains its two-condition behavior; saved historical runs remain scoreable against their recorded conditions.

## Citation prompt contract

New runs use manifest schema3. The answer JSON remains `selected_choice_ids`, `rationale`, and `citations` containing `page_id` and `quote`. Citation instructions ask the model to copy an allowed source ID exactly and use short, contiguous excerpts with their original words and punctuation. The question identifier stays in saved request metadata and is omitted from model-visible text. The prompt derives an allowed-ID list from the supplied pages; empty context supplies no allowed IDs.

The preference for excerpts of at most 200 characters is guidance, not a relaxed scorer or a new parsing limit. Paraphrased quotes, stitched fragments, invented IDs and inserted ellipses still fail the existing checks. Literal ellipses present in source text may be copied. Unsupported or irrelevant source text permits empty citations; the AWS answering instructions still allow background knowledge. No citation repair or citation-triggered model retries occur.

Saved schema1 and schema2 runs retain their exact original system and user prompts, including source-image requests. Scoring selects the expected prompt contract from the manifest version and verifies hashes and message content against that contract. Unknown versions and mismatches are errors. A new prompt never rewrites historical requests or responses.

Valid IDs and exact quotes establish mechanical source traceability only. Review whether the quoted text supports the answer claim separately.

One controlled development10 run observed verbatim-quote passes increase from 3/10 to 5/10 for retrieved text and from 4/10 to 9/10 for manual text. No invented page IDs appeared; answer agreement remained 10/10 in all three conditions. Remaining failures include noncontiguous excerpts, punctuation changes and normalization of extraction spacing. This is a single development observation, not held-out validation. Full controls, residual failures and semantic limitations are in the local `.audit/aws-citations-results.md` report. The subsequent frozen fresh18 comparison is recorded in [the case study](../AWS_CASE_STUDY.md).

## Retrieval and diagrams

Each slide page is one chunk, with its original PDF page reference. Retrieval uses the existing BM25 helper with reranking disabled and a query made from the question and all offered choices. This first baseline keeps the existing whitespace and case-sensitive tokenization.

The three-condition experiment sends text only. The separate `source-images` development bundle compares `manual_text` with `manual_text_images` for Test 4 question 33 and Test 6 question 17. Both conditions receive identical selected text; the image condition adds original pages 550 and 385 respectively. No generated captions or reviewer interpretations enter either prompt. Four calls use one verified vision model with identical inference settings.

The image experiment pins its verified model in `experiment.json`; a model mismatch fails before calls. The prepared bundle uses `qwen/qwen3-vl-8b-instruct`, verified against the public OpenRouter model catalogue. The configured DeepSeek model accepts text only. Keep the image results separate from the primary model comparison. This is an image-use diagnostic, not a cheaper-model comparison.

```bash
uv run --locked python -m dev_tools.aws_pilot run \
  --config-file raw/aws/experiments/development/v1/vision.toml \
  --pilot-dir raw/aws/experiments/development/v1/source-images \
  --output-dir outputs/dev_tools/aws_pilot/development-source-images

uv run --locked python -m dev_tools.aws_pilot score \
  --run-dir outputs/dev_tools/aws_pilot/development-source-images \
  --answer-key raw/aws/experiments/development/v1/scoring/source-images-answer-key.jsonl
```

Exact image payloads are saved in `requests.jsonl` and included in prompt hashes. Image files must match their declared byte hashes and source PDF hash, and belong to the question's selected source pages. Request artifacts therefore contain private course images; keep them local alongside the source material.

## Scoring

- Exact answer-set accuracy compares selected choice IDs with the course key. Order does not matter; multi-select requires the complete set with no extra choices.
- Provider failures, malformed JSON, and invalid choice sets stay visible and count as incorrect in the full question denominator. A missing result row makes the run incomplete rather than reducing the denominator.
- Output validity reports successful strict JSON/schema parsing and a nonempty, unique selection of offered choices, over every planned question. Key agreement among valid outputs uses the valid-output denominator and is null when no outputs are valid. Neither measure repairs fenced JSON or drops failures from strict accuracy.
- Retrieved-page overlap measures coverage of the mapped supporting pages. Those mappings are review references, not proof that every mapped page is required to answer.
- Citation checks test whether a cited page was supplied and whether its quote appears there after whitespace normalization. They do not prove the quote supports the answer.
- Missing citations are reported separately and do not change answer accuracy, including for the no-context arm.

The course keys serve as the reference for this diagnostic; they are not independently certified ground truth. The original 10-question development sample was selected after reviewing the slides and is not a held-out test set. The later fresh18 comparison was held out from model calls and retrieval tuning, with slide coverage reviewed before inference. A 10-question run can expose useful failures but cannot establish general model superiority.

## Inspect results

Each run contains `manifest.json`, `requests.jsonl`, and `results.jsonl`; scoring adds `scores.jsonl`, `metrics.json`, and `summary.md`. Review paired disagreements question by question before changing retrieval or prompts. Do not index answer keys, sample-selection notes, or generated run artifacts as source material.

## Prepare fresh evaluation candidates

The original 10 questions are development data. Their question, key, and corpus JSONL files are frozen byte-for-byte under `raw/aws/evaluation/v1/development/`. Keep the original pilot bundle and run artifacts for historical reproduction.

The new bundle contains 30 candidates, five from each practice test. Selection ranks IDs by SHA256 with the recorded salt and excludes all 25 previously inspected diagnostic questions. Selection precedes coverage review; incomplete or ambiguous cases remain in the candidate set. This is held out from pilot tuning and scored model calls, not guaranteed absent from model training or unknown to the agents preparing the data.

The preparation scripts and course artifacts are not included in this repository, because they contain privately owned course material. With access to the private bundle, the checks are:

```bash
uv run --locked python raw/aws/evaluation/v1/prepare.py --check
uv run --locked python raw/aws/evaluation/v1/review/review_bundle.py --self-check
uv run --locked python raw/aws/evaluation/v1/review/review_bundle.py --check
```

`prepare.py` freezes source hashes, including the original PDF, and checks source fidelity and split exclusions. `review_bundle.py` checks page quotations and reviewed image hashes, then reproduces the review cards and sanitized support-page lists. Running either script without a check flag creates missing outputs and refuses to replace differing files. Neither script calls a model or indexes documents.

In the private bundle, `review/README.md` is the entry point. Each linked card preserves the question, choices, original course key and explanation, supporting pages and quotes, visual observations, and unresolved gaps. The first reviewed pass labels 21 candidates supported, seven partial, and two ambiguous. Those are LLM-assisted assessments pending human review, not expert-certified truth. The base manifest records the initial freeze; `review/manifest.json` records the later evidence assessment separately.

Only `corpus/pages.jsonl`, containing all 879 original slide texts, is retrieval input. `test/questions.jsonl` contains inference questions and choices. `test/support-inputs.jsonl` contains only question IDs and manually selected source-page IDs. Answer keys, explanations, coverage labels, review cards, and external validation notes stay outside inference and retrieval.

## Fresh test comparison

Preparation freezes the existing review rule and builds separate baseline and candidate inference bundles. It preserves all 30 coverage rows, selects only questions labelled `supported`, `consistent_with_slides`, and `text_evidence_sufficient: true`, and keeps keys, explanations, review material, and coverage labels outside both inference directories. `--check` verifies the outputs without writing; preparation refuses to replace differing files.

```bash
uv run --locked python -m dev_tools.aws_prepare
uv run --locked python -m dev_tools.aws_prepare --check
```

The descriptors select the frozen `test` split, with `whitespace` for baseline and `alphanumeric_stopwords` for candidate. Run each bundle with the same configured model and settings:

```bash
uv run --locked python -m dev_tools.aws_pilot run \
  --config-file llm_triage_eval.toml \
  --pilot-dir raw/aws/experiments/test/v1/baseline \
  --output-dir outputs/dev_tools/aws_pilot/test-baseline

uv run --locked python -m dev_tools.aws_pilot run \
  --config-file llm_triage_eval.toml \
  --pilot-dir raw/aws/experiments/test/v1/candidate \
  --output-dir outputs/dev_tools/aws_pilot/test-candidate
```

Each run has 54 planned requests. The two runs retain the existing three-arm prompts and scorer; only the keyword retriever tokenizer differs. Complete both runs before scoring or inspecting their answers. The comparison validates the paired input, run, order, and control-prompt contracts before scoring either run.

```bash
uv run --locked python -m dev_tools.aws_compare \
  --baseline-run outputs/dev_tools/aws_pilot/test-baseline \
  --candidate-run outputs/dev_tools/aws_pilot/test-candidate \
  --answer-key raw/aws/experiments/test/v1/scoring/answer-key.jsonl \
  --output-dir outputs/dev_tools/aws_pilot/test-comparison
```

The summary reports paired keyword wins, losses and ties; per-arm answer validity, mapped support-page recall and mechanical citation checks; known provider-cost totals with unknown-call counts; and descriptive latency. The 18 scored questions are a small, uneven, LLM-assisted course sample, not an AWS-certified answer set. Separate runs may have provider drift. The report makes no significance or speedup claim. The eligibility rule and disputed-key decisions are recorded in [the fresh30 adjudication](../../.audit/aws-fresh30-adjudication.md).

Use the same model, question and choice order, system prompt, output schema, and inference settings for all conditions:

1. No documents. Supply no source pages and make no retrieval or tool calls for that answer.
2. Retrieved slides. Search the full 879-page deck with a fixed retrieval configuration. Do not restrict the corpus to mapped support pages.
3. Manually selected supporting slides. Load only the sanitized page IDs and their original source content. Do not supply the reviewer's explanations, correct choices, or coverage labels.

The third condition is diagnostic. Missing source facts and diagram relationships absent from a text-only prompt prevent it from being a reliable upper bound. Keep source coverage and text sufficiency visible for each question. Source images may confirm a mapping without having been supplied to the answering model. External AWS documentation can flag a suspect course key, but does not repair the slide corpus.

For the first text-only comparison, include a candidate only when the review labels it `supported`, `consistent_with_slides`, and `text_evidence_sufficient: true`. This selects 18 candidates. Exclude three supported questions that need diagrams, seven partial questions, and two ambiguous questions from strict answer-set scoring. Keep all 30 in the coverage report, with no replacement questions. The eligible counts by test are 4, 2, 4, 2, 1, and 5. This is a small, uneven, LLM-assisted course sample, not an AWS-certified answer set.

Official AWS documentation leaves test 3 question 13 and test 5 question 38 ambiguous. Keep their original course keys unchanged and exclude them from strict scoring. External documentation does not add evidence to the slide corpus. Report strict answer-set agreement, output validity, and agreement among valid outputs with explicit denominators. Review whether citations support the answer separately from page membership and verbatim-quote checks. Correct answers alone do not establish that the model used the slides.

The same-model comparison is complete; see [the case study](../AWS_CASE_STUDY.md) and [aggregate results](../AWS_RESULTS.json). A future experiment can evaluate one smaller deployment candidate under the same conditions. Compare total provider and retrieval cost, latency, answer agreement, and evidence support. Any cheaper-model improvement remains an experimental outcome, not a target to manufacture by changing prompts or selecting favorable questions. No smaller-model comparison has been run; offline preparation exists under [the follow-up section below](#smaller-model-follow-up).

## Smaller-model follow-up

`dev_tools/aws_followup.py` prepares and reports one smaller-model run over the previously evaluated frozen set. It reuses the existing normalized candidate bundle; this is a follow-up on questions already inspected and scored once, not a new untouched test set, so earlier outcomes must not tune prompts, retrieval, or question selection.

`raw/aws/experiments/test/v1/smaller.toml` is a separate nonsecret configuration. It keeps every historical inference setting (temperature 0, no seed, floating routing, retries, timeout, 4,096-token cap) and leaves `chat_model` unset until a deployment candidate is selected.

Offline preflight requires no credentials, constructs no provider client, and makes no network calls:

```bash
uv run --locked python -m dev_tools.aws_followup preflight \
  --config-file raw/aws/experiments/test/v1/smaller.toml \
  --pilot-dir raw/aws/experiments/test/v1/candidate \
  --historical-run outputs/dev_tools/aws_pilot/20261017-fresh18-stopwords \
  --answer-key raw/aws/experiments/test/v1/scoring/answer-key.jsonl \
  --output-dir raw/aws/experiments/test/v1/smaller
```

It verifies the bundle holds only inference inputs (no keys or reviews), rebuilds exactly one request per question and condition, requires the generated requests byte-identical to the historical normalized run, and rejects an unset or placeholder `chat_model` and any deviation from the historical inference settings. On success it writes a frozen `protocol.json` recording the run configuration, source hashes, runner revision, request hash, and the scoring-key hash. The output directory must be new, and missing private artifacts produce actionable errors.

Paid phase — only after the exact model/provider, verified current capabilities and pricing, the estimated spend including retries, the routing choice, and an explicit spending limit are approved and frozen:

```bash
uv run --locked python -m dev_tools.aws_followup run \
  --protocol raw/aws/experiments/test/v1/smaller/protocol.json \
  --config-file raw/aws/experiments/test/v1/smaller.toml \
  --pilot-dir raw/aws/experiments/test/v1/candidate \
  --output-dir outputs/dev_tools/aws_pilot/<new-run-label>
```

The run command re-verifies the frozen protocol before any provider call: configured model and settings, input hashes, rebuilt requests, runner revision, and the scoring key must all match the protocol or it refuses. Direct `aws_pilot run` is not bound to the protocol, so it must not be used for this follow-up.

Keep every planned result, including failures: no selective retries, replacement questions, silent model fallback, or post-result tuning. Provider elapsed time excludes retrieval and is not end-to-end latency; reported costs with unknown values are not a billing total.

The report runs offline and writes scoring artifacts only into the new run directory:

```bash
uv run --locked python -m dev_tools.aws_followup report \
  --run-dir outputs/dev_tools/aws_pilot/<new-run-label> \
  --answer-key raw/aws/experiments/test/v1/scoring/answer-key.jsonl \
  --protocol raw/aws/experiments/test/v1/smaller/protocol.json \
  --context-run outputs/dev_tools/aws_pilot/20261017-fresh18-stopwords \
  --output-dir outputs/dev_tools/aws_pilot/<new-run-label>-report
```

The report also binds to the frozen protocol: it rejects any run whose model, settings, inputs, requests, or runner revision drifted, requires the current `aws_pilot.py` to still match the frozen runner revision, and rejects an answer key other than the frozen one — all before writing any scoring artifact into the run directory.

It pairs retrieved text with the no-document condition per question (wins, losses, ties), adds manual text as a diagnostic pair, and separates valid answer disagreements from changes involving invalid output. Per-arm validity, full-denominator key agreement, mechanical citation checks, known costs with unknown counts, and descriptive timing follow the existing scorer. `--context-run` shows the historical model as labelled context only after input, experiment, and prompt-contract verification; its saved scores are re-validated by re-running the scorer over the copied raw results with the same answer key in a temporary directory, so the historical directory stays byte-for-byte unchanged and tampered or differently-keyed scores are rejected. Context is read-only, discloses elapsed-time and provider drift, and is never pooled with the new run's paired questions. Semantic citation support stays separate from the mechanical checks.

## Prepared experiment inputs

`experiment.json` selects `three_text` for development or test, or `source_image_pair` for development, and pins the question-file hash. `support-inputs.jsonl` contains only `example_id` and nonempty `support_page_ids`. The image experiment also has `source-images.jsonl` with page ID, contained PNG path, image hash and source PDF hash. All relationships validate before model construction. Missing or duplicate selectors, unknown pages, image tampering and incomplete question-by-condition matrices are errors.

Local preparation is repeatable with `.audit/prepare_aws_development.py --check`. It checks frozen development question bytes, the complete corpus and original PDF hash, source-image associations and model capability evidence. The scoring key for the two image questions stays outside generation bundles. A self-declared development descriptor alone does not establish membership in the frozen development set.

## Offline development retrieval check

The local `.audit/aws_retrieval_check.py` diagnostic reproduces the saved development10 baseline over all879 pages. It compares whitespace, lowercase whitespace, alphanumeric tokens, and a follow-up using the existing English stopword list. Query text, top5 and reranking stay fixed. Support selectors are read only after predictions; no keys, credentials, fresh-test questions or model calls are used.

```bash
PYTHONPATH=. uv run --locked python .audit/aws_retrieval_check.py --self-check
PYTHONPATH=. uv run --locked python .audit/aws_retrieval_check.py --check
```

The stopword candidate finds17/25 mapped development page references versus12/25 for the baseline, with no per-question reference-count regressions. It recovers both SQS pages but still misses DynamoDB. Active retrieval remains unchanged. This exploratory development result is not held-out evidence or answer accuracy. Inspect `.audit/aws-retrieval-findings.md` and the complete per-question `.audit/aws-retrieval-check.json` before promoting a change. Local diagnostic artifacts require this workspace's private course sources and saved run.

The diagnostic JSON binds the source-code hashes present when it was recorded. Citation schema3 changes the runner hash, so historical `--check` comparisons can report different metadata even when retrieval predictions are unchanged. Preserve those snapshots and use their recorded source environment for exact reproduction. They are not repository quality gates. The previous schema2 runner source is retained locally in `.audit/snapshots/aws_pilot-schema2.py`.

## Offline query comparison

The subsequent `.audit/aws_query_check.py` diagnostic keeps the stopword tokenizer,879-page corpus and top5 fixed. It compares question plus all choices, question only, and per-page maximum scores over question plus each offered choice. Every choice is included; support selectors are read only after predictions. No keys, credentials, fresh-test questions or model calls are used.

```bash
PYTHONPATH=. uv run --locked python .audit/aws_query_check.py --self-check
PYTHONPATH=. uv run --locked python .audit/aws_query_check.py --check
```

Mapped development references are17/25,7/25 and18/25 respectively. Per-choice maximum improves two questions and regresses one; all variants still miss DynamoDB. No query change is promoted. Inspect `.audit/aws-query-findings.md` for per-question tradeoffs and cutoff-tie limits, and `.audit/aws-query-check.json` for complete evidence. These measurements do not establish answer accuracy or citation gains.

The query comparison also binds its recorded runner hash. Its historical snapshot is preserved when citation code changes; its measurements do not describe a newly generated schema3 model run.

## Verify offline

```bash
uv run --locked pytest tests/dev_tools/test_aws_prepare.py tests/dev_tools/test_aws_pilot.py tests/dev_tools/test_aws_compare.py tests/test_repo_map.py -q
```

The tests use scripted responses and temporary data. They exercise orchestration and scoring without model providers or private course files.
