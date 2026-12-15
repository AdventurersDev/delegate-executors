---
type: decision
title: "003: AGENTS.md is the executors' memory; the driver feeds it from recorded context gaps"
scope: product:delegate-executors
specificity: specific
credibility: reported
generated: {at: 2026-12-12, by: agent}
sources: [scripts/delegate.py, SKILL.md, references/task-card.md, tests/test_delegate.py]
links: [001-claude-plans-cheap-clis-execute.md, 002-shared-agent-skills-folder.md, ../system/architecture.md]
---
# 003: AGENTS.md is the executors' memory; the driver feeds it from recorded context gaps

## Context
Executors start every card with no history (decision 001). Within one card that is fine: the card, the code and resumed retry sessions carry the context. Across cards nothing carried over. A convention the executor had to ask about on card 3 was answered in card 3 only, so card 7 could hit the same gap. The data to spot this was already recorded in `.delegate/` (blocked questions, deviations, probe guesses, retry notes, review findings) but nothing used it. A second gap: reviewers were never told about `AGENTS.md`, so a change could break a repo rule and still be approved. Constraints from outside the repo had no fixed place in a card.

## Decision
1. **Learning loop.** `lessons` collects every context-gap signal from `.delegate/`, groups similar ones by word overlap, and reports groups that occur on at least `lessons.min_cards` (2) different cards. `lessons --done KEY --add RULE` appends the rule under `## Learned from delegated runs` in `<root>/AGENTS.md` and marks the group handled in `.delegate/lessons.json`. A new group similar to a handled one is flagged `↻`: the rule didn't work. Run summaries print one `⚠ recurring context gaps` line per command while any group is open, so the loop doesn't depend on Claude remembering to check.
2. **Repository knowledge in every prompt.** Run, probe, diff-review and spec-review prompts get a `# REPOSITORY KNOWLEDGE` section listing `AGENTS.md`/`CLAUDE.md` and the existing `knowledge_files` (default `docs/index.md`). Paths only, not contents. Reviewers flag rule violations as findings.
3. **Invariants.** Cards get an `## Invariants` section for constraints from outside the repo. The executor must stop as `blocked` if it can't keep one. The goldfish gets a numbered list (card invariants plus the spec's `## Constraints`/`## Invariants`) and must check each. Any card with invariants gets a goldfish review even at tier S.
4. **Retry fallback keeps the previous attempt.** When a resume fails, or a retry switches executor or model, the fresh prompt includes what the parent attempt reported (status, summary, deviations, questions, files changed).
5. **Failure causes.** `ledger` splits first tries into ok / blocked-or-asked (missing context) / checks failed / review changes / executor error, and counts silent guesses and resume fallbacks.
6. **Cross-session plan.** `.delegate/plan.md` keeps Claude's goal and order notes above a Status marker. The driver rewrites the per-card table below it after every run, review and merge. `plan` prints it.

## Rationale
- A gap that hits one card belongs in that card. A gap that hits several cards is a repo fact, and `AGENTS.md` is the one file both CLIs read and that costs no card tokens.
- Grouping by word overlap is crude but deterministic, stdlib-only and cheap. It only proposes candidates; Claude writes the rule, which needs judgement (turning "would assume lowercase" into "Greeting text is lowercase").
- `--add` writes the rule in the same call that closes the gap, keeping to "fewest calls wins".
- Passing paths instead of file contents keeps prompts small and lets executors read only what's relevant.
- Credibility is `reported`: the mechanics are covered by stub-based tests, but whether real executors ask fewer questions after rules are added has not been measured. `ledger`'s blocked/asked count is the measure to watch.

## Alternatives considered
- Executor-side memory (Codex/agy session history across cards): vendor-specific, invisible to the other vendor, and it would leak one card's context into another.
- Auto-writing rules from gaps without Claude: the raw signal is a question or guess, not a fact. Writing it unedited would put guesses into the repo's rules.
- Embedding-based clustering: needs dependencies or API calls, which breaks the single stdlib file design.
- Inlining `AGENTS.md` contents into prompts: costs executor tokens on every call; Codex already loads it natively.

## Consequences
- `AGENTS.md` grows a `## Learned from delegated runs` section that users should review and commit. Worktree runs start from HEAD, so uncommitted rules don't reach them.
- SKILL.md grew by about 220 words (the "Memory across runs and sessions" section, two commands, one rule extension).
- Word-overlap grouping can miss rephrasings and occasionally merge unrelated items. `lessons.similarity` is tunable; `lessons --all` shows everything.

## Affected knowledge
`SKILL.md`, `references/task-card.md`, `references/executors.md`, `references/egm.md`, `README.md`, `config.example.json`, `docs/system/architecture.md`, `docs/operations/usage-and-release.md`.
