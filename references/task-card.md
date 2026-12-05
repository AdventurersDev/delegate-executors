# Task card

A card is the only thing the executor knows. Write it for a competent stranger with repo access and zero context. Keep it short where checks pin behaviour and specific where they don't.

## Template

```markdown
---
tier: M                # S | M | L
executor: codex        # codex | agy (optional; CLI flag overrides)
effort: medium         # optional; low | medium | high | xhigh
timeout_min: 30        # optional
spec: .delegate/specs/x.md   # optional (tier L): goldfish reviews against it
skills: [okf-docs]           # optional: executor skills to load (see executors.md)
model: gpt-6.1-sol           # optional: pin a model (see models.md)
---
# <Imperative title: "Add retry with backoff to webhook sender">

## Goal
One or two sentences: the outcome and why. The "why" lets the executor pick sensibly when the card is silent.

## Context
- Where the relevant code lives (paths, entry points, the existing pattern to copy: "follow `src/jobs/email.ts`").
- Facts the repo doesn't make obvious (external API behaviour, decisions already made, links to spec sections).

## Do
- Concrete changes, in order when order matters.

## Don't
- Scope fences: files/modules not to touch, no new deps, keep public signature X unchanged.

## Decisions (answers to probe guesses)
- Q: what if retries exhaust? → A: log at warn, mark row `failed`, don't throw.

## Checks
```sh
npm test -- webhook
npm run typecheck
grep -q "maxAttempts" src/webhook/send.ts
```
```

### Checks syntax
- Put commands in the first fenced block under `## Checks`, one per line. Lines starting with `#` are ignored. Without a fence, lines starting with `$ ` are used.
- Each runs with `sh -c` in the run's working directory, timeout 10 min. Exit 0 = pass.
- Prefer narrow, fast checks (one test file, typecheck, a `grep` for a required symbol) over the full suite. Add the full suite once, on the last card of a batch.
- A check that can pass with a wrong implementation is a goldfish target. Say so in `## Context` if you know it's weak.

## Example — tier S

```markdown
---
tier: S
---
# Rename `getUsr` to `getUser`

## Goal
Consistent naming. Pure rename, no behaviour change.

## Do
- Rename the function in `src/users/repo.ts` and all call sites.

## Checks
```sh
npm run typecheck
! grep -rn "getUsr" src
```
```

## Example — tier M

```markdown
---
tier: M
executor: codex
---
# Add idempotency keys to POST /payments

## Goal
Clients retry on timeout and we double-charge. Same key + same body within 24h must return the original response without re-charging.

## Context
- Handler: `src/api/payments/create.ts`. Store: Postgres via `src/db/client.ts` (use the existing `withTx`).
- Header name is `Idempotency-Key` (already documented in `docs/system/api.md`).
- Stripe call is in `src/billing/charge.ts`. Do not change it.

## Do
- Migration: table `idempotency_keys(key text pk, request_hash text, response jsonb, created_at timestamptz)`.
- In the handler: look up key → if hit and hash matches, return stored response; if hit and hash differs, 422.
- Store response after a successful charge, same transaction as the payment row.

## Don't
- No new dependencies. Don't touch `src/billing/**`.

## Decisions
- Missing header → behave exactly as today (no key = no idempotency).
- Expiry: rows older than 24h are ignored on read; no cleanup job in this card.

## Checks
```sh
npm test -- payments/create
npm run typecheck
npm run migrate:check
```
```

## Card smells (fix before `run`)
- "Improve", "clean up", "make robust": no outcome. Name the observable change.
- Checks that only run the whole suite: slow retries, vague failure tails.
- Context that restates the code: the executor can read code. Write what the code doesn't say.
- More than ~40 lines for tier S/M: the card is probably two cards.
