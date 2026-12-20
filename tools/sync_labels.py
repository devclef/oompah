#!/usr/bin/env python3
"""Create the labels a project needs for routing, from routing.json.

    python3 tools/sync_labels.py owner/repo path/to/routing.json   # needs the gh CLI, signed in
    python3 tools/sync_labels.py owner/repo path/to/routing.json --dry-run

One label per harness for each of harness:, reviewer:, escalate: and fallback:,
plus the three approval modes and the two `none` labels. Existing labels are
updated, never removed.
"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path



def labels(routing: dict) -> list[tuple[str, str, str]]:
    out = []
    for name in routing["harnesses"]:
        out += [
            (f"harness:{name}", "1d76db", f"Route this ticket's work to the {name} harness"),
            (f"reviewer:{name}", "5319e7", f"Have the {name} harness review this ticket's PR"),
            (f"escalate:{name}", "d93f0b", f"After the fix runs fail, escalate to the {name} harness"),
            (f"fallback:{name}", "fbca04", f"If the routed harness is down, let {name} take it"),
        ]
    out += [
        ("escalate:none", "d93f0b", "Never escalate: ask a human after the fix runs"),
        ("fallback:none", "fbca04", "If the routed harness is down, wait and tell the owner"),
        ("approval:auto", "0e8a16", "No review: merge when the required checks are green"),
        ("approval:review", "0e8a16", "A reviewer harness must pass it, then it merges"),
        ("approval:human", "0e8a16", "A human merges it"),
    ]
    return out


def main(argv: list[str]) -> int:
    args = [a for a in argv if not a.startswith("-")]
    if len(args) != 2:
        print(__doc__)
        return 2
    repo, dry = args[0], "--dry-run" in argv
    for name, color, description in labels(json.loads(Path(args[1]).read_text())):
        cmd = ["gh", "label", "create", name, "--repo", repo, "--color", color,
               "--description", description, "--force"]
        print(" ".join(cmd[:4]), "->", repo)
        if not dry:
            subprocess.run(cmd, check=True)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
