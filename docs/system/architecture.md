---
type: architecture
title: Architecture: elephant, hands, goldfish
scope: product:delegate-executors
specificity: specific
credibility: verified
generated: {at: 2026-12-12, by: agent}
sources: [SKILL.md, scripts/delegate.py, schemas/result.schema.json, schemas/findings.schema.json, schemas/probe.schema.json, tests/test_delegate.py]
links: [../decisions/001-claude-plans-cheap-clis-execute.md, ../decisions/002-shared-agent-skills-folder.md, ../decisions/003-agents-md-as-executor-memory.md]
---
# Architecture

## Roles
- **Elephant**: Claude. Writes task cards and specs, reads summaries, decides. Instructions: `SKILL.md`.
- **Hands**: `codex exec` or `agy -p`, run by the driver in a sandbox (`workspace-write` / `--sandbox`), optionally in a git worktree.
- **Goldfish**: a fresh, read-only executor run from the other vendor, given only card/spec + diff.

## Driver (`scripts/delegate.py`)
Single stdlib file. Commands: `doctor`, `run`, `wait`, `retry`, `probe`, `review`, `status`, `show`, `merge`, `ledger`, `lessons`, `plan`.

`run` flow: parse card (frontmatter, `## Checks`, `## Invariants`) → snapshot changed files → invoke executor with `result.schema.json` → run checks independently → diff vs. snapshot (touched / undeclared / sensitive) → if clean and (tier M/L or the card has invariants): goldfish review → `next` suggestion → rewrite `.delegate/plan.md` → compact summary (plus one `⚠ recurring context gaps` line per command while any are open).

`retry` resumes the executor's own session (`codex exec resume <thread>` / `agy --conversation <id>`) with only the feedback (failed check tails, blocker/major findings, undeclared files, planner note). If the resume fails, or the retry switches executor or model, it starts a fresh session with card + `# PREVIOUS ATTEMPT` (parent's status, summary, deviations, questions, files) + feedback. `record.resume` is `ok`, `fallback` or null.

Prompt context: every run, probe, diff review and spec review gets `# REPOSITORY KNOWLEDGE`, listing the paths of `AGENTS.md`/`CLAUDE.md` and existing `knowledge_files` (not their contents). Diff reviews also get `# INVARIANTS`: the card's `## Invariants` plus the spec's `## Constraints`/`## Invariants`, deduplicated and numbered.

Learning loop (`lessons`): signals = run `questions`, `deviations` and retry `note`s; probe `high` guesses and `missing`; blocker/major findings of reviews tied to a run. Signals group when they share ≥ 2 stemmed words and ≥ `lessons.similarity` of the shorter one's words. A group is recurring when it spans ≥ `lessons.min_cards` distinct card titles. `--done KEY [--add RULE]` stores handled signal ids in `lessons.json` and appends the rule under `## Learned from delegated runs` in `<root>/AGENTS.md`. Open groups similar to handled signals are marked `again`.

Model selection per role: `run` climbs `executors.<x>.ladder`; `probe`/`review` use `executors.<x>.probe|review`. Reviews default to `reviewer_for[author]`.

## Contracts
- Executors must return JSON matching `schemas/*.schema.json` (OpenAI strict-mode compatible).
- Orchestrator-facing output ≤ ~25 lines per command; every command's output size is logged to `.delegate/orchestrator_io.jsonl`.

## State (`.delegate/`, git-excluded via `.git/info/exclude`)
`runs/<id>/` (record.json, prompt.md, cmd.json, executor stdout/stderr, review.json), `reviews/`, `cards/`, `specs/`, `wt/<id>/` (worktrees on branch `delegate/<id>`), `config.json`, `lessons.json` (handled gap signals), `plan.md` (free text above the `## Status` marker is kept; the table below is regenerated), `orchestrator_io.jsonl`.
