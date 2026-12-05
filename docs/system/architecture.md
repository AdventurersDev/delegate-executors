---
type: architecture
title: Architecture: elephant, hands, goldfish
scope: product:delegate-executors
specificity: specific
credibility: verified
generated: {at: 2026-12-05, by: agent}
sources: [SKILL.md, scripts/delegate.py, schemas/result.schema.json, schemas/findings.schema.json, schemas/probe.schema.json]
links: [../decisions/001-claude-plans-cheap-clis-execute.md, ../decisions/002-shared-agent-skills-folder.md]
---
# Architecture

## Roles
- **Elephant**: Claude. Writes task cards and specs, reads summaries, decides. Instructions: `SKILL.md`.
- **Hands**: `codex exec` or `agy -p`, run by the driver in a sandbox (`workspace-write` / `--sandbox`), optionally in a git worktree.
- **Goldfish**: a fresh, read-only executor run from the other vendor, given only card/spec + diff.

## Driver (`scripts/delegate.py`)
Single stdlib file. Commands: `doctor`, `run`, `wait`, `retry`, `probe`, `review`, `status`, `show`, `merge`, `ledger`.

`run` flow: parse card (frontmatter, `## Checks`) → snapshot changed files → invoke executor with `result.schema.json` → run checks independently → diff vs. snapshot (touched / undeclared / sensitive) → if tier M/L and clean: goldfish review → `next` suggestion → compact summary.

`retry` resumes the executor's own session (`codex exec resume <thread>` / `agy --conversation <id>`) with only the feedback (failed check tails, blocker/major findings, undeclared files, planner note). Falls back to a fresh session with card + feedback.

Model selection per role: `run` climbs `executors.<x>.ladder`; `probe`/`review` use `executors.<x>.probe|review`. Reviews default to `reviewer_for[author]`.

## Contracts
- Executors must return JSON matching `schemas/*.schema.json` (OpenAI strict-mode compatible).
- Orchestrator-facing output ≤ ~25 lines per command; every command's output size is logged to `.delegate/orchestrator_io.jsonl`.

## State (`.delegate/`, git-excluded via `.git/info/exclude`)
`runs/<id>/` (record.json, prompt.md, cmd.json, executor stdout/stderr, review.json), `reviews/`, `cards/`, `specs/`, `wt/<id>/` (worktrees on branch `delegate/<id>`), `config.json`.
