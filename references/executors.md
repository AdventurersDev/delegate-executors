# Executors: flags, models, quirks

Model names change often. Run `delegate.py doctor` (it lists `agy models`) and adjust `.delegate/config.json` or `~/.config/delegate/config.json`. See `config.example.json` in the skill root.

## Codex CLI (`codex`, install: `npm i -g @openai/codex`, then `codex login`)

What the driver runs:
```bash
codex exec --json -o last.json --output-schema result.schema.json \
  -C <cwd> --sandbox workspace-write|read-only -m <model> \
  -c 'model_reasoning_effort="medium"' "<prompt>"
# retry, same session:
codex exec --json -o last.json --output-schema ... -C <cwd> --sandbox ... resume <thread_id> "<feedback>"
```
- `--json` → JSONL on stdout; `thread.started` gives the thread id, `turn.completed.usage` gives tokens. Progress goes to stderr.
- `--output-schema` requires strict JSON Schema (all properties required, `additionalProperties: false`). The bundled schemas comply.
- Default sandbox is read-only; `--full-auto` is gone (use `--sandbox workspace-write`).
- Needs a git repo (worktrees are fine). Project `.codex/config.toml` loads only for trusted projects.
- Models (Dec 2026): `gpt-6.1-terra` (balanced, default for runs; needs Codex CLI ≥ 0.159.0), `gpt-6.1-sol` (escalation), `gpt-6-luna` (cheapest; default for probes and reviews). Rule of thumb from OpenAI: smaller model → raise reasoning effort.

## Antigravity CLI (`agy`, install: `curl -fsSL https://antigravity.google/cli/install.sh | bash`)

What the driver runs (cwd set via the process; agy has no `-C`):
```bash
agy -p "<prompt>" --output-format json --json-schema result.schema.json \
  --print-timeout 30m [--model <slug>] [--effort medium] \
  --sandbox --dangerously-skip-permissions        # write runs only
# retry, same session:
agy -p "<feedback>" --conversation <conversation_id> ...
```
- JSON envelope: `status` (`SUCCESS`/`ERROR`/…), `response`, `structured_output` (with `--json-schema`), `conversation_id`, `usage{input_tokens,output_tokens,thinking_tokens,cache_read_tokens,total_tokens}`.
- Authenticate once interactively (`agy`); headless runs reuse cached credentials. Or use `ANTIGRAVITY_API_KEY` / Gemini API key provider for headless boxes.
- Default headless mode is `auto`: workspace edits run, risky commands are **soft-denied, and the run still exits 0**. That's why the driver runs checks itself.
- Known issue: `agy -p` could hang when not attached to a TTY. The driver uses `stdin=/dev/null`, `--print-timeout`, and a hard process timeout.
- No read-only mode. Reviews and probes run without `--dangerously-skip-permissions` and the driver fingerprints the tree before and after.
- Default model is Gemini Flash (3.x). Unknown `--model` fails with no fallback. Copy slugs exactly from `agy models` (some include effort, e.g. `...-high`).
- Pre-approve safe commands in `~/.gemini/antigravity-cli/settings.json`:
  `{"permissions":{"allow":["command(git)","command(regex:npm run (test|lint|typecheck))"]}}`

## Skills and project instructions

Both CLIs use the open agent-skills format (`SKILL.md` with `name` and `description`, loaded on demand), the same format as Claude's skills.

| Location | codex | agy |
|---|---|---|
| `<repo>/.agents/skills/<name>/` (and parent folders up to the repo root) | ✓ | ✓ |
| `~/.agents/skills/` | ✓ | |
| `~/.codex/skills/` | ✓ | |
| `~/.gemini/config/skills/` (older builds: `~/.gemini/antigravity-cli/skills/`) | | ✓ |

- **Share one set:** put project skills in `<repo>/.agents/skills/` and every executor finds them. To reuse Claude skills, symlink: `ln -s ../.claude/skills .agents/skills` (Codex follows symlinks).
- **Ask for skills in a card:** `skills: [okf-docs, tdd]` in the frontmatter. The driver adds a `# SKILLS` section with each SKILL.md path (and `$name` mentions for codex). Missing skills are flagged `⚠ skills not found locally`.
- **Repo conventions go in `AGENTS.md`**, not in cards. Codex loads it automatically, and the run prompt tells every executor to follow it. Stable rules cost zero card tokens there.
- **Every prompt gets a `# REPOSITORY KNOWLEDGE` section** (run, probe, diff review and spec review) listing the rule files present (`AGENTS.md`, `CLAUDE.md`) and the knowledge indexes in `knowledge_files` (default `docs/index.md`). Probes treat what those answer as known, and reviewers flag violations of their rules. Only paths are passed, never contents, so the cost is a few lines of prompt. agy doesn't load `AGENTS.md` natively; this section is how it finds the rules.
- **Only `CLAUDE.md`?** `ln -s CLAUDE.md AGENTS.md`, so Codex reads it natively too. `doctor` warns about this.
- Don't install this skill (`delegate-executors`) into an executor's skill folder: executors must not delegate.

## Config (`config.example.json`)

Merged in order: built-in defaults → `~/.config/delegate/config.json` → `<repo>/.delegate/config.json`. Only the keys you set are overridden.

- `executors.<name>.ladder` + `effort`: models for implementation runs. `run --tier N` picks `ladder[N]`; `null` = the CLI's default model.
- `executors.<name>.probe` / `.review`: `{model, effort}` for the read-only roles. Default to the cheapest model; they only read and object.
- `default_executor`; `reviewer_for` (which vendor reviews whose work); `timeout_min`; `check_timeout_s`; `inline_diff_max_chars`.
- `sensitive`: globs always flagged for you to read (auth, migrations, billing, infra, env).
- `knowledge_files`: repo paths every run, probe and review is pointed at when they exist (default `["docs/index.md"]`). Add your docs index or architecture overview here.
- `lessons.min_cards` (default 2): how many different cards a gap must hit before it counts as recurring. `lessons.similarity` (default 0.5): two signals group together when they share at least 2 words and at least this fraction of the shorter one's words. The grouping is a word-overlap heuristic: it surfaces candidates, and you decide what becomes a rule.
