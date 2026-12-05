---
type: decision
title: "001: Claude plans, Codex/Antigravity CLIs execute and review"
scope: product:delegate-executors
specificity: specific
credibility: verified
generated: {at: 2026-12-05, by: agent}
verified: {at: 2026-12-05, by: tobias}
sources: [README.md, SKILL.md]
links: [../system/architecture.md]
---
# 001: Claude plans, Codex/Antigravity CLIs execute and review

## Context
Implementation burns most tokens (reading, trying, testing, fixing). Doing it on Opus costs ~$2 of Claude usage per medium task. A Haiku sub-agent is cheaper (~$0.10–0.22) but still billed to Claude.

## Decision
Claude only orchestrates. Codex CLI and Antigravity CLI do implementation (`run`) and stateless reviews (`probe`, `review`), billed to OpenAI/Google plans. Claude reads capped summaries; acceptance is proven by commands the driver runs itself.

## Rationale
- Claude-side cost per delegated medium task ≈ $0.04 (card writing + 2–3 calls + summaries), independent of which executor model is used.
- Cross-vendor goldfish reviews decorrelate errors and are nearly free (Elephant-Goldfish Model).
- Stronger executors (GPT-6.1 Terra) cost Claude nothing extra and reduce retries, which are Claude's main variable cost.

## Alternatives considered
- Claude Haiku sub-agents: same per-token price as GPT-6 Luna, but billed to Claude, and 5× pricier above 100K-token prompts.
- Official `openai/codex-plugin-cc`: Codex only, no cross-vendor review, no card/check contract.

## Consequences
- Requires local `codex` and/or `agy` with their own auth.
- Claude's cost is driven by card length, call count, retries and summary size, so the skill optimises those (auto-review inside `run`, `wait`, session-resuming `retry`).

## Affected knowledge
`system/architecture.md`, `README.md`.
