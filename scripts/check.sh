#!/usr/bin/env bash
# One entry point for "is this change OK?": the Crew Task Runner runs it after
# every agent step (taskrunner.test_command), and agents' work must pass it.
# The CI job runs the same script. Owner-only: agents must not edit it.
set -euo pipefail
cd "$(dirname "$0")/.."
export PYTHONDONTWRITEBYTECODE=1

step() { echo; echo "==> $*"; }

step "agent files match .github/agents.json"
python3 tools/project.py agents . --check

step "example routing file is valid"
python3 oompah_dispatch.py check routing.example.json

step "tests"
python3 -W ignore -m unittest discover -s tests -q

echo
echo "All checks passed."
