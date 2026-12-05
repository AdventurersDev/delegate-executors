---
type: decision
title: "002: Executor skills via the shared .agents/skills folder"
scope: product:delegate-executors
specificity: specific
credibility: reported
generated: {at: 2026-12-05, by: agent}
sources: [references/executors.md]
links: [001-claude-plans-cheap-clis-execute.md]
---
# 002: Executor skills via the shared .agents/skills folder

## Context
Executors need project conventions and task-specific workflows without Claude restating them in every card.

## Decision
Repo-wide rules live in `AGENTS.md`; every run prompt tells the executor to follow it. Task-specific skills are named in card frontmatter (`skills: [...]`). The driver resolves each to a `SKILL.md` path in the shared open agent-skills locations (`<repo>/.agents/skills` first) and injects a `# SKILLS` section (with `$name` mentions for codex). Missing skills are flagged in the summary.

## Rationale
Both Codex CLI and Antigravity CLI read `<repo>/.agents/skills/` in the open agent-skills format, the same format as Claude skills, so one folder serves every agent. Credibility is `reported` because it rests on vendor docs as of December 2026, not on tests against the real CLIs.

## Alternatives considered
- Inlining skill text into cards: costs Claude output tokens on every card.
- agy `--agent` / Codex profiles: vendor-specific, no shared format.

## Consequences
The skill must not be installed into executor skill folders (executors must not delegate).

## Affected knowledge
`references/executors.md`, `SKILL.md`.
