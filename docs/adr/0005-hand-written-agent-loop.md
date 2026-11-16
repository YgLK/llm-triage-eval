# 0005: Write the agent loop by hand instead of using LangGraph

- **Status:** Accepted
- **Date:** 2026-11-16

## Context

The earlier project ran a LangGraph pipeline: route the question, retrieve, grade the evidence, answer or abstain. The triage agent needs a different shape. It calls tools in a loop until it submits a diagnosis or runs out of budget.

The decision to write that loop by hand was made before the build started. The reason: in an evaluation, the agent's exact behavior is the subject of the study. Every message and every decision should be in code that can be read and changed, with no framework defaults in between.

This record was written after the build, so it can also state what the choice turned out to be worth. Every result in the study depends on exactly what the model was sent, what it returned, and how the loop reacted. Several findings came from changing that behavior in small ways:

- Forcing the model to answer when the budget ran out produced empty answers.
- Warning the model that three tool calls were left lowered accuracy: in an A/B, one healthy control fell from 8/9 to 4/9.
- One model call ran away to about 133,000 output tokens until a cap was added.
- A provider that refuses requests for an account reason must stop the evaluation, not be scored as an agent failure.

## Decision

Implement the agent as a hand-written tool-calling loop in `triage/agent.py`, over the OpenAI-compatible chat completions API, with no agent framework.

The loop owns these behaviors directly:

- the tool-call budget, and what the model is told about it
- validation of the submitted diagnosis, with a bounded number of repairs
- what happens when the budget is used up: only the submit tool is offered
- a plain-text fallback when tool-call arguments stay unusable
- the output cap, provider pinning, retries on transient errors, and a hard stop on access errors
- one trace record per model message and per tool result, written as the model received it

## Consequences

- **Positive:** every behavior that affected a result is a few lines that can be read, changed and tested. The whole loop is one file.
- **Positive:** the loop is tested offline with a scripted fake model through an HTTP transport. Tests cover the budget, the end-of-budget path, repair, the fallback and the access-error stop, with no cluster and no API key.
- **Positive:** an A/B on one behavior is one parameter. The budget warning was isolated that way.
- **Positive:** traces record exactly what crossed the wire. Evidence validity depends on comparing the agent's quotes with the tool results it received.
- **Positive:** no framework version to pin. A framework upgrade can't change the agent's behavior between runs.
- **Negative:** the loop re-implements things a framework provides, such as retries, message bookkeeping and tool dispatch. It is about 400 lines to maintain.
- **Negative:** it supports one API shape. A provider that doesn't speak OpenAI-compatible tool calling needs new code.
- **Negative:** no checkpointing, streaming or human-in-the-loop steps. A demo with an approval flow would have to build them.
- **Negative:** it doesn't demonstrate LangGraph. The earlier project in this repository does, and its final state is tagged `v0-rag-qa`.

## Alternatives considered

- **Keep LangGraph, as a graph with a tool node.** It would have worked. The costs are that the end-of-budget and repair behavior would be expressed as graph edges and state instead of a visible loop, and that the behavior under study would sit partly inside a framework whose defaults can change. For an agent with one loop and no branching workflow, the graph adds structure the problem doesn't have.
- **A provider's agent SDK.** Ties the study to one vendor's tool-calling semantics, when comparing models across providers is a goal.
- **A prebuilt ReAct agent.** The least code, and the least control over exactly the behaviors that turned out to matter.
