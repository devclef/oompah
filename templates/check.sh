#!/usr/bin/env bash
# One entry point for "is this change OK?": the Crew Task Runner runs it after
# every agent step (taskrunner.test_command), and agents' work must pass it.
# Keep it in step with the CI jobs that gate a PR. Owner-only: agents must not
# edit it.
set -euo pipefail
cd "$(dirname "$0")/.."

step() { echo; echo "==> $*"; }

step "replace this with {{project}}'s checks"
exit 1

echo
echo "All checks passed."
