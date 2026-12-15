---
name: delegate-executors
description: Claude plans and orchestrates; Codex CLI (GPT Terra/Luna) and Antigravity CLI (agy, Gemini Flash) do the hands-on work and stateless "goldfish" reviews. Use when asked to delegate, offload, save Claude tokens, use Codex/Antigravity/Terra/Luna/Flash for implementation, or run an Elephant-Goldfish (EGM) spec → review → build loop.
---

# Delegate: the elephant plans, cheap hands build, goldfish check

| Role | Who | Does | Never |
|---|---|---|---|
| **Elephant** | You (Claude) | Holds context, writes cards and specs, reads summaries, decides | Reads executor transcripts; writes implementation code before the ladder is exhausted |
| **Hands** | `codex` (GPT-6.1 Terra) / `agy` (Gemini Flash) | Implements one card in a sandbox | Chooses scope |
| **Goldfish** | Fresh `codex` (GPT-6 Luna) / `agy` run from the *other* vendor | Reviews a spec or diff with zero history | Sees the conversation |

Driver: `D="python3 ${CLAUDE_PLUGIN_ROOT}/scripts/delegate.py"` (installed as a plain skill instead of a plugin: use this skill's base directory in place of `${CLAUDE_PLUGIN_ROOT}`). Run it from inside the target repo. State lives in `.delegate/` (git-excluded automatically).

## Why this pays

Executor and goldfish tokens are billed to OpenAI/Google, or covered by those subscriptions, not Claude. Claude's share of a delegated task is only orchestration: writing the card, 2–3 tool calls and reading summaries. That is about $0.04 per medium task on Opus, versus about $2 if Opus implements it. So Claude's cost is set by card length, call count, retries and summary size, which is what the rules below control. A stronger executor costs Claude nothing extra and often saves retries.

## Rules

1. **Don't study the plumbing.** This file is enough to operate. Read `references/` only when its topic comes up. Don't read `scripts/` or `--help` unless a command errors. Don't check models before runs.
2. **Fewest calls wins.** A medium card takes 2 calls: write the card, then `run` (checks and goldfish review happen inside the run). Several cards: write them all, one `run ... --worktree -b`, one `wait`. Never poll `status`.
3. **Read summaries, not transcripts.** Each command prints ≤ ~25 lines. Logs in `.delegate/runs/<id>/` are for humans.
4. **Acceptance is commands.** Every card ends with `## Checks`. The driver runs them itself after the executor. Trust exit codes over the executor's claims.
5. **Read diffs by exception.** Open hunks only for failed checks, `blocker`/`major` findings, or files flagged `⚠ undeclared` or `⚠ sensitive`.
6. **Put detail where checks can't reach.** A test that pins behaviour needs one line of intent. Spend words on what no command verifies: UX intent, security boundaries, migration semantics, API shape, "don't touch X". Constraints from outside the repo (customer commitments, privacy/legal limits, decisions made elsewhere) go under `## Invariants`: the goldfish checks each one, even at tier S.
7. **One card = one verifiable outcome.** Split anything over ~300 changed lines or two concerns.

## Plan size

| Tier | When | Plan | Gates (automatic inside `run`) |
|---|---|---|---|
| **S** | Mechanical, fully pinned by checks | Goal, files, checks (~10 lines) | checks |
| **M** | Normal feature or bugfix | Full card (`references/task-card.md`) | checks → 1 goldfish |
| **L** | Ambiguous, architectural, security, money, migrations, public API | EGM spec first (`references/egm.md`), then one card per spec section with `spec:` in frontmatter | spec goldfish ×2 before cards; per card: checks → goldfish against the spec |

When unsure how much detail a card needs, `probe` it. A cheap model reads card and repo without editing and lists the guesses it would have to make. Answer the `high` ones under `## Decisions`; zero high-risk guesses means stop writing. Use it for the first cards in an unfamiliar repo and for every L card.

## Commands

```bash
$D doctor                                  # once per machine (--models lists agy slugs)
$D probe CARD                              # optional: what would the executor have to guess?
$D run CARD                                # executor → checks → goldfish (M/L) → one summary
$D run CARD_A CARD_B --worktree -b         # parallel, isolated; then:
$D wait                                    # blocks; reports each finished run once
$D retry ID [--note "..."]                 # resumes the executor's own session with failures + findings
$D merge ID                                # worktree runs: commit, merge, clean up
$D review --spec SPEC --spec-only --reviewers codex,agy   # tier L design review
$D lessons                                 # context gaps that recur across cards
$D lessons --done KEY --add "rule"         # write the rule to AGENTS.md, close the gap (--done alone = dismiss)
$D plan                                    # per-card board; first call when resuming work in a repo with .delegate/
$D ledger                                  # executor spend, first-try pass rate and why first tries failed
```

## Acting on a summary

- `checks n/n pass`, no ⚠, review `approve` → done (`merge` if worktree). Don't open the diff.
- `✗` check or review `changes`/`block` → `retry ID`. Failures and findings are passed on automatically, so don't restate them.
- `status: blocked` / `question:` → the card had a gap: answer it in the card, `run` again.
- `⚠ undeclared` or `⚠ sensitive` → read those hunks yourself before accepting.
- `deviation:` → accept, or retry with `--note`.
- `⚠ recurring context gaps` → `lessons`, then record each lasting fact (below).

## Memory across runs and sessions

Executors keep no memory between runs; `AGENTS.md` is their memory. When you answer a `question:`, write a `--note`, or fill in a probe guess, ask whether the next card would need it too. If so, it belongs in `AGENTS.md`, not only the card. `lessons` finds the gaps that already hit several cards (from questions, deviations, probe guesses, notes and review findings). For each one: `lessons --done KEY --add "one imperative rule"`; the answer is usually in that card's `## Decisions`. `↻ back after a rule was recorded` means that rule is unclear: rewrite it. Commit `AGENTS.md` before worktree runs (they start from HEAD).

Keep goal, order and open decisions above the Status line in `.delegate/plan.md`; the driver maintains the rest after every run.

## Escalation ladder

1. `retry` on the same model, at most twice.
2. `retry ID --tier 1` (Terra → Sol; Flash → Pro).
3. Other vendor: `retry ID -e agy` (or `-e codex`).
4. Implement it yourself, and add one line to the card on why the cheap path failed.

Default to `codex` (Terra) for code and test-driven fixes, and `agy` (Flash) for broad reads, docs, bulk edits and screenshots/PDFs. Reviews come from the other vendor automatically. Full routing table: `references/models.md`.

## Skills and conventions for executors

- Repo-wide rules (style, commands, structure) go in the repo's `AGENTS.md`: zero card tokens. Every run, probe and goldfish gets it, plus `docs/index.md` if present (`knowledge_files` in config); reviewers flag rule violations.
- Task-specific skills: `skills: [name, ...]` in the card. Executors read SKILL.md files from `<repo>/.agents/skills/`, shared by codex and agy. Details: `references/executors.md`.

## Safety

- Hands run in `workspace-write` (codex) or `--sandbox` with auto-approve (agy). Never put secrets in cards.
- Use `--worktree` when the main tree has uncommitted work or when runs are parallel.
- agy has no strict read-only mode; probes and reviews warn if the tree changed.
- Delegated code is unreviewed code until checks (and for M/L a goldfish) pass. You own the merge.

References: `task-card.md` (template, examples), `models.md` (which model for which task), `egm.md` (Elephant-Goldfish loop, spec template), `executors.md` (CLI flags, skills, config, quirks).
