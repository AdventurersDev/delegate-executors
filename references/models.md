# Model routing

Pick the executor and tier per card. The aim is the cheapest model that passes on the first try, because Claude pays for retries in orchestration even though it never pays for executor tokens. Check `ledger` (first-try pass rate per model) after a dozen runs and move the defaults to match.

Model line-ups change every few months. Verify slugs with `doctor --models` (agy) and the Codex model picker, then update `.delegate/config.json`, not this file.

## OpenAI, via `codex` (Dec 2026)

| Model | Slug | Good at | Use for |
|---|---|---|---|
| Luna | `gpt-6-luna` | Fast and very cheap. Strong when what a good result looks like is already defined. | Probes, goldfish reviews (with `effort: high`), tier S cards, extraction, conversions, bulk mechanical edits |
| Terra | `gpt-6.1-terra` | Balanced everyday workhorse. Strong visual reasoning and computer use. | **Default for implementation**: M cards, UI work from screenshots, test-driven fixes |
| Sol | `gpt-6.1-sol` | Depth and polish on hard, ambiguous, high-value work | Escalation (`--tier 1`): tricky bugs, concurrency, cross-module refactors, security-sensitive code |
| Astra | (GPT-6) | Most capable and most expensive | Rarely worth it when Claude already did the thinking; prefer Sol |

Codex rule of thumb: a smaller model needs higher reasoning effort (a Sol-medium task ≈ Terra-high ≈ Luna-xhigh). Raise `effort` before raising the tier.

## Google, via `agy` (Dec 2026)

| Model | Good at | Use for |
|---|---|---|
| Gemini Flash (3.x, agy default) | Fast, 1M-token context, reads images, PDFs, audio and video; strong agentic tool use | Broad repo reads, docs, bulk edits across many files, tasks with screenshots or PDFs, and goldfish reviews of codex work |
| Gemini 3.1 Pro | Deeper reasoning, slower | Escalation for agy (`--tier 1`) |
| Claude Sonnet/Opus, GPT-OSS (paid Google AI tiers) | Same models as elsewhere, billed to your Google plan | When you want a Claude-grade executor without spending Claude allowance (`-m <slug from agy models>`) |

## Routing by task

| Task | First choice | Then |
|---|---|---|
| Rename, small fix, lint, dependency bump (tier S) | codex Luna | codex Terra |
| Feature or bugfix with tests (tier M) | codex Terra | Terra high → Sol |
| Frontend from a design or screenshot | codex Terra or agy Flash | the other one |
| Docs, READMEs, changelogs, comments | agy Flash | codex Terra |
| Many-file mechanical edit, codemod | agy Flash | codex Luna (split the card) |
| Explaining or summarising a large codebase area | agy Flash (1M context) | — |
| Concurrency, security, data migration (tier L) | codex Sol, after an EGM spec | Claude implements |
| Probe / goldfish review | codex Luna (high) or agy Flash, always the vendor that didn't write the code | both vendors for tier L |

Two cheap models from different vendors catch more problems than one expensive model reviewing its own vendor's work. That's why reviews switch vendor by default.
