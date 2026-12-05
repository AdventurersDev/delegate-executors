---
type: runbook
title: Install, test, configure, release
scope: product:delegate-executors
specificity: specific
credibility: verified
generated: {at: 2026-12-05, by: agent}
sources: [README.md, tools/package_skill.sh, .github/workflows/test.yml, .github/workflows/release.yml, config.example.json]
links: [../system/architecture.md]
---
# Install, test, configure, release

## Install
`git clone https://github.com/AdventurersDev/delegate-executors ~/.claude/skills/delegate-executors`, then `python3 ~/.claude/skills/delegate-executors/scripts/delegate.py doctor` inside a repo.

## Test
`python3 -m unittest discover -s tests -v`. Stubs in `tests/stubs/` emulate `codex exec --json` and `agy -p --output-format json`. Tests isolate `HOME` so user config doesn't leak in.

## Configure
Copy `config.example.json` to `<repo>/.delegate/config.json` or `~/.config/delegate/config.json`; only set keys are overridden. Verify model slugs with `doctor --models` and the Codex model picker when vendors ship new models.

## Release
1. Update `docs/log.md`.
2. `git tag vX.Y.Z && git push origin vX.Y.Z`, or create the release in the GitHub UI or API (`POST /repos/{owner}/{repo}/releases`), which creates the tag.
3. The `release` workflow runs tests, builds `dist/delegate-executors.skill` (`tools/package_skill.sh`) and attaches it to the release (creating it if needed, replacing the asset if present).
