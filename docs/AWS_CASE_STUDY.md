# Evaluating evidence retrieval for an AWS study assistant

This experiment asks whether a retrieval change makes course-based explanations easier to verify. Answer agreement, source coverage, output validity and citation support are separate outcomes. A model can answer a familiar AWS question correctly without using the slides.

## Experiment design

The source material is a privately owned 879-page AWS Solutions Architect Associate course deck and course practice questions. Reference answers come from the course's correct-answer markers. They are not official AWS exam answers or independently certified ground truth. Evidence mapping and disputed-key adjudication are LLM-assisted.

Ten questions are development data. Thirty further candidates were selected deterministically before coverage review, excluding historically inspected question IDs. The frozen evidence rule selects 18 with slide support, consistent course keys and sufficient text evidence. Three diagram-dependent questions, seven partially supported questions and two ambiguous questions remain visible in the 30-question coverage report. None were replaced.

The baseline uses the existing whitespace, case-sensitive BM25 tokenizer. The candidate uses lowercase alphanumeric tokens with the existing English stopword list. Earlier development analysis motivated that single change. Both tokenizers were frozen before test outputs, and both reproduce their recorded development rankings. The query includes every offered choice, top-k is five, and reranking is disabled. Each slide page is one retrieval unit.

Each tokenizer is evaluated in a separate run with the same model, system prompt, question order and inference settings. Each run has no-document, retrieved-text and manually selected-text conditions. Retrieval searches all 879 pages. Manual evidence contains original source text, without reviewer explanations or answer keys. Identical control prompts repeat across runs; their outputs remain separate observations over the same 18 questions.

## Engineering boundaries

`dev_tools/aws_prepare.py` validates the frozen evaluation and review manifests, preserves selected question rows and the complete corpus bytes, and writes separate inference and scoring artifacts. It refuses differing existing outputs and supports a read-only check. Strict inference models reject added answer-key fields.

`dev_tools/aws_pilot.py` saves versioned manifests, exact requests, raw responses, invocation attempts, provider costs when reported and elapsed times. It keeps historical prompt contracts scoreable. A frozen preflight compares both request sets and verifies identical control prompts, source hashes, model settings and development rankings before provider calls.

`dev_tools/aws_compare.py` rejects mismatched source, runner, settings and control-prompt contracts before scoring. It reports a fixed question denominator, paired retrieval and answer changes, citation checks, known costs and missing-cost counts. Call failures and invalid outputs remain visible. The shared Kubernetes retriever is unchanged.

## Results

On 17 October 2026, both runs completed all 54 planned result rows using `deepseek/deepseek-v4-flash`. Temperature was zero, the output cap was 4,096 tokens, and no seed was set. The provider route was not pinned. [Aggregate results and reproducibility hashes](AWS_RESULTS.json) preserve the comparison without distributing course content.

The tokenizer change improved deterministic retrieval over these 18 questions:

- Mapped question-page references retrieved increased from 10/36 to 20/36. These are 36 page references across 18 questions, not 36 independent questions.
- Nine questions gained references, one lost references, and eight were unchanged.
- Questions with any mapped reference increased from 10/18 to 14/18. Questions with all mapped references increased from 4/18 to 11/18.

Answer agreement did not establish an answering benefit:

- Retrieved text agreed with the course key on 14/18 baseline questions and 15/18 candidate questions.
- No-document controls scored 16/18 and 15/18. Manual-text controls scored 16/18 and 17/18.
- The paired retrieved answers had two candidate wins, one loss, and 15 ties. Every changed score involved an invalid output on one side. No valid wrong answer became a valid correct answer in these pairs.

All planned observations remain in the denominators. Six responses were empty with a length finish reason, and two baseline retrieved calls timed out. Baseline and candidate had 49/54 and 51/54 valid outputs respectively. Failures were retained without selective reruns.

Mechanical citation checks improved for retrieved answers. Supplied-page membership passed on 13/18 baseline answers and 16/18 candidate answers. Normalized contiguous quotation checks passed on 8/18 and 13/18. The identical manual-evidence prompts produced quotation passes of 12/18 and 7/18, which illustrates generation variability. These checks neither prove semantic support nor isolate a tokenizer effect on citation behavior.

Reported provider costs sum to $0.01469801436 across both runs. Two timed-out calls have unknown costs, so this is not a billing total. Retrieved-call median elapsed times were 11.47 seconds and 8.27 seconds. These single-run observations include invocation retries and exclude retrieval, ingestion, and scoring. They do not establish a speedup.

## Failure analysis

Test 3 question 15 illustrates better retrieval without an attributable answer gain. The baseline retrieved none of its three mapped pages and returned an empty response. The candidate retrieved all three pages and returned a valid answer matching the course key, with citations supporting the endpoint-cost distinction. This demonstrates improved evidence availability. The missing baseline answer prevents a comparison of valid answer reasoning.

Test 3 question 14 illustrates a regression. The baseline retrieved one of three mapped pages and returned the complete course-key answer set. The candidate retrieved none of the mapped pages and returned an empty response. The baseline also cited a page about a NAT instance for an Elastic IP claim about a different target instance. Passing page-membership and quotation checks did not establish that the citation supported that recommendation. Retrieval coverage, output reliability, and semantic citation support require separate diagnosis.

Test 1 question 65 exposes a reasoning failure even with all four mapped pages supplied manually. The workload needs two instances during normal operation. The model chooses a minimum of two spread across two availability zones. The course key chooses four, preserving two after losing one zone. The model cites generic multi-zone availability and configurable scaling limits, without establishing surviving capacity. A relevant citation does not justify every part of the recommendation. The original key and eligibility stay unchanged.

The initial evidence review used 36 shuffled retrieved-answer cards with variant names and course keys withheld. The rubric distinguishes answer support from individual citation support and permits faithful paraphrases to pass semantic review even when they fail quotation matching. These annotations are LLM-assisted diagnostics, not validated ground truth. Missing citation annotations and overly generous support judgments required a separate correction, with the original preserved. The correction reviewer used the variant mapping to identify the flagged capacity question and group labels, so that pass was not fully blinded. All 36 corrected cards have complete citation annotations. No numeric semantic-support improvement is claimed without human validation.

The defensible outcome is better availability of mapped slide evidence from one small retrieval change. This experiment provides no evidence that RAG improves answer accuracy over the same model without documents on this sample. The engineering contribution is the reproducible comparison and its failure boundaries.

## Reproduce and inspect

See [AWS pilot commands](AWS_PILOT.md#fresh-test-comparison) for preparation, execution and comparison. The course source bundle and generated responses stay local. Exact reproduction requires those source assets; repository tests use synthetic fixtures and make no provider calls.

```bash
uv run --locked pytest tests/dev_tools/test_aws_pilot.py tests/dev_tools/test_aws_prepare.py tests/dev_tools/test_aws_compare.py tests/test_repo_map.py -q --no-cov
uv run --locked python -m dev_tools.aws_prepare
uv run --locked python -m dev_tools.aws_prepare --check
```

With the saved private runs in this workspace, `PYTHONPATH=. uv run --locked python .audit/aws_result_review.py` creates `.audit/aws-engineering-result/demo.html`. The local viewer contains all 108 saved answers, failures, citations, and expandable cited source text. It is an inspection artifact, not an interactive inference service. Its content was generated from validated runs; visual browser verification was unavailable because the computer-use tool exposed no browser. Keep this viewer private because it contains course questions and source text.

An evidence-based CV description is: "Built a reproducible RAG evaluation over an 879-page course corpus, separating retrieval coverage, answer agreement, citation checks, and provider failures. A development-selected BM25 tokenizer increased mapped reference retrieval from 10/36 to 20/36 on 18 held-out questions, without a demonstrated answer-accuracy gain."

## Limits

The scored set is small, uneven and filtered for source coverage. It measures neither general AWS competence nor exam readiness. Unknown training overlap remains possible. Reference-page overlap measures availability of reviewed evidence, not whether the model relied on it or needed every mapped page. Exact quotation checks do not prove entailment.

Sequential runs, floating provider routing and an unset seed limit causal claims about generated answers. Provider latency and costs are descriptive observations from one run per tokenizer. They do not establish a speedup or a general cost advantage. Semantic review is LLM-assisted and limited to the source text supplied to the reviewer.
