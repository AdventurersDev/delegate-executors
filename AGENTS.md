# AGENTS.md

Entry point for AI agents working **on this repository** (not for agents using the skill).

- What this is: a Claude skill. `SKILL.md` is the runtime instructions; `scripts/delegate.py` is the driver (stdlib-only Python 3.10+, single file by design so the skill stays portable).
- Knowledge: start at `docs/index.md`. Architecture in `docs/system/`, how to run and release in `docs/operations/`, decisions in `docs/decisions/`.
- Test before every commit: `python3 -m unittest discover -s tests -v`. Tests use stub CLIs in `tests/stubs/`; never call real `codex`/`agy` from tests.
- Keep `SKILL.md` short: it is loaded into Claude's context on every use. Move detail to `references/`, which is read on demand.
- Command output is read by the orchestrating model: keep summaries short (≤ ~25 lines) and never print transcripts.
- Executor schemas in `schemas/` must stay OpenAI strict-mode compatible: every property in `required`, `additionalProperties: false`.
- Plugin: `.claude-plugin/plugin.json` + `marketplace.json` (marketplace `adventurersdev`, plugin source `./`, single skill at the root). Run `claude plugin validate .` after changing them. SKILL.md finds the driver via `${CLAUDE_PLUGIN_ROOT}`.
- Release: bump `version` in `.claude-plugin/plugin.json`, then tag `vX.Y.Z` and push the tag; CI builds `dist/delegate-executors.skill` and attaches it to the GitHub release.
