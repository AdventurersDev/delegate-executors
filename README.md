# delegate-executors

**Let Claude do the thinking and let cheaper coding agents do the typing.**

`delegate-executors` is a skill for Claude. It turns Claude into a planner and reviewer that hands the actual coding work to two other command-line agents:

- **Codex CLI** from OpenAI (GPT-6.1 Terra for building, GPT-6 Luna for checking)
- **Antigravity CLI** (`agy`) from Google (Gemini Flash)

Claude writes a short task description, the other agent does the work, the skill checks the result automatically, and Claude reads a summary of a few lines instead of the whole session. Most of the tokens are spent on OpenAI's or Google's side, often inside subscriptions you already pay for, and Claude's budget goes to planning and judgement.

---

## Why

Writing code means reading files, trying things, running tests and fixing mistakes. That is a lot of tokens. If Claude does all of it on a top model, a normal feature can cost a couple of dollars of Claude usage.

With this skill, Claude only:

1. writes a task card (what to build, where, what "done" means),
2. starts the run,
3. reads a short summary of what happened.

| Who does the coding | Approx. Claude cost per medium task |
|---|---|
| Claude (Opus) does everything | ~$2.00 |
| Claude plans, a Claude Haiku sub-agent codes | ~$0.10–0.22 |
| **Claude plans, Codex/Antigravity code (this skill)** | **~$0.04** |

*Rough estimates for a typical task. The skill measures your real numbers (`ledger`).*

Using a stronger model for the coding (for example GPT-6.1 Terra instead of Luna) does **not** increase Claude's cost. It only uses more of your OpenAI or Google allowance, and often means fewer retries.

---

## How it works

The setup borrows from Google's [Elephant-Goldfish Model](https://github.com/google/elephant-goldfish-model):

- 🐘 **The elephant (Claude)** remembers everything: your project, the conversation, the decisions. It plans and decides, but doesn't write the code.
- 🛠️ **The hands (Codex or Antigravity)** get one clear task card and do the work in a sandbox.
- 🐟 **The goldfish (a fresh Codex or Antigravity run)** reviews the result with no memory of how it was made. That's the point: it only sees what was asked for and what was built, so it catches things the builder took for granted. The reviewer always comes from the *other* vendor than the builder.

A typical run:

```
Claude writes a task card
        │
        ▼
Codex builds it ──► the skill runs the card's checks (tests, typecheck…)
        │
        ▼
Antigravity reviews it with fresh eyes
        │
        ▼
Claude gets a ~15-line summary: what changed, what passed, what the reviewer found
        │
        ├── all good → done (or merge)
        └── problems → "retry": the builder gets the failures and findings and fixes them
```

Claude never re-explains the task on a retry. The feedback goes straight into the builder's own session.

---

## What you need

- **Claude Code** (or another Claude setup that can run commands on your machine)
- **Python 3.10+** and **git**
- At least one of:
  - **Codex CLI**: `npm i -g @openai/codex`, then `codex login` (ChatGPT plan or API key)
  - **Antigravity CLI**: `curl -fsSL https://antigravity.google/cli/install.sh | bash`, then run `agy` once to sign in

Both are recommended, so reviews can come from a different vendor than the builder.

## Install

**Claude Code: as a plugin (recommended)**

In a Claude Code session:

```
/plugin marketplace add AdventurersDev/delegate-executors
/plugin install delegate-executors@adventurersdev
```

On Claude Code 2.1.275 or later, one line does both:

```
/plugin install delegate-executors --marketplace AdventurersDev/delegate-executors
```

Updates arrive through `/plugin` when a new version is released. The plugin adds about 90 tokens to every session; the full instructions (~1.5k tokens) load only when the skill is used.

**Claude Code: as a plain skill**

```bash
git clone https://github.com/AdventurersDev/delegate-executors ~/.claude/skills/delegate-executors
```

For one project only, clone into `<your-repo>/.claude/skills/delegate-executors` instead.

**Claude app (upload):** download `delegate-executors.skill` from the [Releases](https://github.com/AdventurersDev/delegate-executors/releases) page and add it as a skill. It still needs a machine with the CLIs installed, which Claude reaches through the desktop app.

Then ask Claude to check the setup:

> "Run the delegate doctor."

---

## Using it

Talk to Claude normally and say you want the work delegated:

> "Add rate limiting to the webhook sender. Delegate the implementation."

> "Split the dashboard refactor into cards and run them in parallel with Codex."

> "Let's design the new billing flow elephant-goldfish style, then hand it off."

Claude picks the size of plan based on the work:

| Size | When | What Claude writes |
|---|---|---|
| **S** | Small, mechanical changes fully covered by tests | ~10 lines: goal, files, checks |
| **M** | A normal feature or bugfix | A full task card; the result gets one fresh-eyes review |
| **L** | Risky or unclear work: security, money, data migrations, architecture | A design spec first, reviewed by both vendors, then one card per part |

If Claude isn't sure a card is clear enough, it can **probe** it: a cheap model reads the card and lists everything it would have to guess. Claude answers those guesses in the card before any code is written.

### What Claude looks at, and what it skips

Claude reads the summary, not the code, unless something needs attention:

- a check failed,
- the reviewer found a real problem,
- the builder changed a file it didn't mention,
- a change touched a sensitive area (auth, migrations, billing, infrastructure, secrets).

### Which model does what

| Job | Default |
|---|---|
| Building features and fixes | Codex · GPT-6.1 Terra |
| Hard or risky work (escalation) | Codex · GPT-6.1 Sol |
| Probes and reviews | Codex · GPT-6 Luna, or Antigravity · Gemini Flash, always the vendor that didn't build it |
| Docs, large reads, bulk edits, screenshots and PDFs | Antigravity · Gemini Flash |

When something keeps failing, Claude climbs a ladder: retry → stronger model → other vendor → does it itself. Everything is configurable; see [`references/models.md`](references/models.md) and [`config.example.json`](config.example.json).

### Skills and house rules for the coding agents

- **House rules** (code style, how to run tests, project structure) belong in your repo's `AGENTS.md`. Every builder, probe and reviewer is pointed at it, and at `docs/index.md` if you have one, so Claude doesn't repeat them in every card. Reviewers also flag changes that break those rules.
- **Things the code can't show** (a customer commitment, a privacy limit, a decision made in a meeting) go in a card's `## Invariants` section. The reviewer checks each one explicitly, even on small cards.
- **Skills**: Codex and Antigravity read the same skill format as Claude. Put shared skills in `<your-repo>/.agents/skills/` and a card can ask for them (`skills: [okf-docs]`). Details in [`references/executors.md`](references/executors.md).

### It learns your repo as it goes

The coding agents start every task with a blank memory. `AGENTS.md` is the only thing they carry from one task to the next, so the skill helps keep it up to date:

- Every run records where the builder had to guess or ask: questions it got stuck on, assumptions it made, guesses a probe flagged, notes Claude added on a retry, and problems the reviewer found.
- When the same kind of gap shows up on two or more different tasks, run summaries say so, and `lessons` lists them. One command turns a gap into a line in `AGENTS.md` (`lessons --done KEY --add "rule"`), so the next task starts with it.
- If a gap comes back after a rule was written, `lessons` says so. That usually means the rule needs rewording.
- `.delegate/plan.md` keeps the state of every card and your notes on the goal and order, so a new Claude session can pick up where the last one stopped (`plan`).

---

## Safety

- The coding agents work inside their own sandboxes and can only change files in your project.
- Parallel or risky work runs in a separate **git worktree** (a side copy of your repo) and is only merged when Claude, and you, accept it.
- The skill never commits to your main branch on its own; `merge` is an explicit step.
- Treat delegated code like a pull request from a colleague: tests and a review first, then merge.

## FAQ

**Is this cheaper than just using Claude Haiku?**
For Claude's own budget, yes: about 2–5× cheaper than having Opus steer a Haiku sub-agent, because the coding tokens aren't billed to Claude at all. Per token, GPT-6 Luna and Haiku 5.5 cost about the same.

**Do I need both CLIs?**
No, one is enough. With both, the builder and the reviewer come from different vendors, which catches more mistakes.

**Where does the run data go?**
Into a `.delegate/` folder in your project. Git ignores it automatically. You can delete it any time.

**How do I see what it's costing?**
Ask Claude to run `ledger`. It shows tokens spent per model, how often the first attempt passed, why first attempts failed (missing context, failed checks, reviewer objections, errors), and how much Claude itself read and wrote. Many failures from missing context mean the cards or `AGENTS.md` need work; many failed checks mean a stronger model may pay off.

---

## Repository layout

| Path | What it is |
|---|---|
| `SKILL.md` | The instructions Claude follows |
| `.claude-plugin/` | Plugin and marketplace manifests for `/plugin install` |
| `scripts/delegate.py` | The driver that runs the CLIs, checks and reviews (Python, no dependencies) |
| `references/` | Task card template, model guide, CLI details, Elephant-Goldfish workflow |
| `schemas/` | The answer formats the coding agents must return |
| `config.example.json` | All settings with their defaults |
| `tests/` | Automated tests (run with `python3 -m unittest discover -s tests`) |
| `docs/` | Design notes and decisions for maintainers |

## License

MIT. See [LICENSE](LICENSE).
