---
type: runbook
title: Install, test, configure, release
scope: product:delegate-executors
specificity: specific
credibility: verified
generated: {at: 2026-12-12, by: agent}
sources: [README.md, .claude-plugin/plugin.json, .claude-plugin/marketplace.json, tools/package_skill.sh, .github/workflows/test.yml, .github/workflows/release.yml, config.example.json]
links: [../system/architecture.md]
---
# Install, test, configure, release

## Install
Plugin: `/plugin marketplace add AdventurersDev/delegate-executors`, then `/plugin install delegate-executors@adventurersdev` (marketplace name `adventurersdev`, plugin at the repo root, source `./`). Plain skill: `git clone https://github.com/AdventurersDev/delegate-executors ~/.claude/skills/delegate-executors`, then `python3 ~/.claude/skills/delegate-executors/scripts/delegate.py doctor` inside a repo.

## Test
`python3 -m unittest discover -s tests -v`. Stubs in `tests/stubs/` emulate `codex exec --json` and `agy -p --output-format json`. Tests isolate `HOME` so user config doesn't leak in.

## Configure
Copy `config.example.json` to `<repo>/.delegate/config.json` or `~/.config/delegate/config.json`; only set keys are overridden. Verify model slugs with `doctor --models` and the Codex model picker when vendors ship new models. Point executors at your docs with `knowledge_files`, and tune recurring-gap detection with `lessons.min_cards` / `lessons.similarity`. `doctor` reports whether `AGENTS.md` and the knowledge files are found, and how many recurring gaps are still open.

## Release
1. Bump `version` in `.claude-plugin/plugin.json` (it pins installed users until changed) and update `docs/log.md`.
   Validate: `claude plugin validate .`
2. `git tag vX.Y.Z && git push origin vX.Y.Z`, or create the release in the GitHub UI or API (`POST /repos/{owner}/{repo}/releases`), which creates the tag.
3. The `release` workflow runs tests, builds `dist/delegate-executors.skill` (`tools/package_skill.sh`) and attaches it to the release (creating it if needed, replacing the asset if present).
