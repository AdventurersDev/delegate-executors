# Elephant-Goldfish with cheap goldfish

Google's Elephant-Goldfish Model (github.com/google/elephant-goldfish-model, Apache 2.0) splits design from review: a stateful **elephant** drafts a spec with you; fresh, history-free **goldfish** reviewers attack it; you resolve and approve; then a coding agent builds it.

This skill keeps that split but changes who does what:

| EGM step | Stock EGM | Here |
|---|---|---|
| Brainstorm/draft (elephant) | Your main agent | Claude (you). Unchanged; this is where context is worth paying for. |
| Goldfish review | Fresh subagents of the *same* expensive model | `delegate.py review --spec-only`: GPT Luna + Gemini Flash in parallel. Nearly free, and different vendors make different mistakes. |
| Implement | "Ask your coding agent" | One card per spec section → `delegate.py run` on cheap hands |
| Code review | (not in stock EGM) | Automatic inside `run` for tier M/L; with `spec:` in the card it checks the diff against the approved spec |
| Drift | `/egm-drift-report` | Unchanged. Use the plugin if installed. |

The insight: goldfish reviews are where stock EGM spends the most tokens (several fresh contexts that re-read the spec and code). Cheap executors are ideal goldfish, because their job is to read and object, and their lack of shared history is what makes them useful.

## If the EGM plugin is installed
Use `/egm-brainstorm` and `/egm-draft` for the elephant phase (they produce `concepts_brief.md` and `design_draft.md`). Instead of `/egm-review`, run:

```bash
$D review --spec design_draft.md --spec-only --reviewers codex,agy
```
Then use `/egm-resolve` on the findings (they're in `.delegate/reviews/<id>.json`), approve, and continue with cards here.

## If not: minimal spec template (tier L)

Save working specs in `.delegate/specs/`. Once approved, promote the durable parts into the repo's docs (e.g. via okf-docs).

```markdown
# <Feature> — design

## Intent
Problem, who it's for, what success looks like (observable).

## Constraints
Non-negotiables: compatibility, performance budgets, security boundaries, data rules.
One per bullet: each becomes an invariant that every card's goldfish checks.

## Design
Components, data shapes/contracts (exact schemas, signatures), flows incl. failure paths.

## Decisions
Choice → reason → rejected alternatives (one line each).

## Plan
Ordered sections; each becomes one card with its own checks. Mark which sections can run in parallel.

## Open questions
Anything you couldn't settle. Must be empty before approval.
```

## Loop for tier L

1. Elephant drafts the spec with the user (no code).
2. `review --spec-only` ×2 vendors → resolve every blocker/major with the user → repeat until the verdict is `approve` or the only findings left are minor.
3. Split `## Plan` into cards. `probe` each; answer high-risk guesses *in the spec* first, then copy them into the card.
4. `run` cards with `spec: <path>` in their frontmatter (parallel where the plan allows: `--worktree -b`, then `wait`). Checks and a goldfish review against the spec run automatically.
5. Per card: `retry` until clean, then `merge`. Keep the spec path and card order above the Status line in `.delegate/plan.md`, so a later session can pick up with `plan`.
6. Final: one goldfish review of the merged result against the whole spec (`review --base <start-ref> --spec <spec>`).

Rule from EGM worth keeping: **the elephant writes no implementation code.** If you find yourself writing code in a spec, it's a decision that belongs in `## Design` as a contract (signature, schema, example I/O), not an implementation.
