#!/usr/bin/env sh
# Build dist/delegate-executors.skill: only the files Claude needs at runtime.
set -eu
cd "$(dirname "$0")/.."
rm -rf dist && mkdir -p dist/stage/delegate-executors
cp -R SKILL.md LICENSE config.example.json references schemas scripts dist/stage/delegate-executors/
find dist/stage -name __pycache__ -prune -exec rm -rf {} +
(cd dist/stage && zip -qr ../delegate-executors.skill delegate-executors)
rm -rf dist/stage
echo "dist/delegate-executors.skill"
