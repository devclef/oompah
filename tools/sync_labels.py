#!/usr/bin/env python3
"""Create the labels a project needs, from routing.json and the project's roles.

    python3 tools/sync_labels.py owner/repo path/to/routing.json   # needs the gh CLI, signed in
    python3 tools/sync_labels.py owner/repo path/to/routing.json --dry-run

The loop's own labels (status:*, needs-qa, owner), one agent:<role> label per
role in the project's .github/agents.json on its default branch, one label per
harness for each of harness:, reviewer:, escalate: and fallback: (named after
the harness's `label` in routing.json, or the harness itself), one
model:<name> label per model a harness lists in `models`, plus the
three approval modes, the two `none` labels and the two dependabot labels
(dependabot:auto, dependabot:skip). The four release labels
(release, release:patch, release:minor, release:major) are added when the
project's release block in routing.json has "allowed": true. Existing labels
are updated, never removed.
"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path



LOOP = [
    ("status:ready", "0e8a16", "Ready to be claimed once dependencies are closed"),
    ("status:in-progress", "fbca04", "Claimed; a Task Runner run is working on it"),
    ("status:in-review", "1d76db", "PR open, waiting for CI and QA"),
    ("status:blocked", "b60205", "Needs a human: run failed or retries exhausted"),
    ("needs-qa", "d93f0b", "PR waiting for QA review"),
    ("status:qa-running", "c5def5", "QA agent is reviewing this PR"),
    ("status:changes-requested", "e99695", "QA or CI failed; a fix run is working on it"),
    ("status:qa-passed", "0e8a16", "QA approved; merges when the required checks are green"),
    ("owner", "000000", "Owner change; exempt from agent path policy"),
    ("fixes-main", "b60205", "Fixes a red main; claimed even while main's CI gate fails"),
]

RELEASE = [
    ("release", "0052cc", "Cut a release of this project"),
    ("release:patch", "c5def5", "Release: raise the patch version"),
    ("release:minor", "c5def5", "Release: raise the minor version"),
    ("release:major", "c5def5", "Release: raise the major version"),
]


def project_roles(repo: str) -> list[str]:
    """Role names from the project's .github/agents.json; none when it has no file yet."""
    got = subprocess.run(["gh", "api", f"repos/{repo}/contents/.github/agents.json",
                          "-H", "Accept: application/vnd.github.raw"], capture_output=True, text=True)
    if got.returncode != 0:
        return []
    return list(json.loads(got.stdout).get("roles") or {})


def labels(routing: dict, roles: list[str] | tuple[str, ...] = (),
           repo: str | None = None) -> list[tuple[str, str, str]]:
    out = list(LOOP) if roles else []
    out += [(f"agent:{r}", "5319e7", f"Worked by the {r} agent") for r in roles]
    for name, harness in routing["harnesses"].items():
        label = (harness.get("label") if isinstance(harness, dict) else None) or name
        out += [
            (f"harness:{label}", "1d76db", f"Route this ticket's work to the {name} harness"),
            (f"reviewer:{label}", "5319e7", f"Have the {name} harness review this ticket's PR"),
            (f"escalate:{label}", "d93f0b", f"After the fix runs fail, escalate to the {name} harness"),
            (f"fallback:{label}", "fbca04", f"If the routed harness is down, let {name} take it"),
        ]
    models = sorted({m for h in routing["harnesses"].values() if isinstance(h, dict)
                     for m in h.get("models") or [] if isinstance(m, str)})
    out += [(f"model:{m}", "c2e0c6", f"Run this ticket's agents on the {m} model") for m in models]
    out += [
        ("escalate:none", "d93f0b", "Never escalate: ask a human after the fix runs"),
        ("fallback:none", "fbca04", "If the routed harness is down, wait and tell the owner"),
        ("approval:auto", "0e8a16", "No review: merge when the required checks are green"),
        ("approval:review", "0e8a16", "A reviewer harness must pass it, then it merges"),
        ("approval:human", "0e8a16", "A human merges it"),
        ("dependabot:auto", "0366d6", "Dependabot PR: the dispatcher may merge it when green and fix it when red"),
        ("dependabot:skip", "0366d6", "Dependabot PR: the dispatcher leaves it alone"),
    ]
    block = ((routing.get("projects") or {}).get(repo) or {}).get("release") if repo else None
    if isinstance(block, dict) and block.get("allowed") is True:
        out += RELEASE
    return out


def main(argv: list[str]) -> int:
    args = [a for a in argv if not a.startswith("-")]
    if len(args) != 2:
        print(__doc__)
        return 2
    repo, dry = args[0], "--dry-run" in argv
    roles = project_roles(repo)
    if not roles:
        print(f"{repo} has no .github/agents.json on its default branch: routing labels only")
    for name, color, description in labels(json.loads(Path(args[1]).read_text()), roles, repo=repo):
        cmd = ["gh", "label", "create", name, "--repo", repo, "--color", color,
               "--description", description, "--force"]
        print(" ".join(cmd[:4]), "->", repo)
        if not dry:
            subprocess.run(cmd, check=True)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
