---
type: log
title: Change log
scope: product:delegate-executors
specificity: specific
credibility: verified
generated: {at: 2026-12-05, by: agent}
---
# Change log

- 2026-12-05: v1.0.0 published. Driver with run/wait/retry/probe/review/merge/ledger/doctor; automatic goldfish review for tier M/L; per-role models (Terra builds, Luna probes and reviews); card `skills:`; Claude-side accounting in `ledger`; stub-based test suite and CI.
- 2026-12-05: Installable as a Claude Code plugin: `.claude-plugin/plugin.json` and `marketplace.json` (marketplace `adventurersdev`). Validated and test-installed with Claude Code 2.1.337 (~90 tokens always-on, ~1.5k on invoke).
- 2026-12-12: v1.1.0. Learning loop: `lessons` groups context gaps (questions, deviations, probe guesses, retry notes, review findings) that recur across cards; `lessons --done KEY --add RULE` writes them to `AGENTS.md`; run summaries flag open recurring gaps. Every run/probe/review prompt lists `AGENTS.md`/`CLAUDE.md` and `knowledge_files` (default `docs/index.md`); reviewers flag rule violations. Cards get `## Invariants`, checked by the goldfish one by one and forcing a review at any tier. Retry fallback carries the previous attempt's report. `ledger` shows first-try failure causes. `plan` + `.delegate/plan.md` for cross-session state. `doctor` checks rule and knowledge files. Decision 003.
