---
type: index
title: delegate-executors knowledge index
scope: product:delegate-executors
specificity: general
credibility: verified
generated: {at: 2026-12-12, by: agent}
links: [system/architecture.md, operations/usage-and-release.md, decisions/001-claude-plans-cheap-clis-execute.md, decisions/002-shared-agent-skills-folder.md, decisions/003-agents-md-as-executor-memory.md, log.md]
---
# delegate-executors: knowledge index

| Folder | Holds |
|---|---|
| `system/` | How the skill and driver are built |
| `operations/` | How to run, test, configure and release |
| `decisions/` | Why it is built this way (numbered, append-only) |

## Files
- [system/architecture.md](system/architecture.md): roles, driver commands, data flow, prompt context, learning loop, state layout
- [operations/usage-and-release.md](operations/usage-and-release.md): install, test, configure, release
- [decisions/001-claude-plans-cheap-clis-execute.md](decisions/001-claude-plans-cheap-clis-execute.md): orchestrator/executor split and cost model
- [decisions/002-shared-agent-skills-folder.md](decisions/002-shared-agent-skills-folder.md): executor skills via `.agents/skills`
- [decisions/003-agents-md-as-executor-memory.md](decisions/003-agents-md-as-executor-memory.md): learning loop, repo knowledge in every prompt, invariants, plan file
- [log.md](log.md): change log

## Decay by type (applied at read time)
| type | half-life |
|---|---|
| architecture | 180 days |
| runbook | 90 days (CLI flags and model names change fast) |
| decision | none for "why"; superseded only via `superseded_by` |
| log | none |
