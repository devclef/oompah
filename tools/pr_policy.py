#!/usr/bin/env python3
"""PR policy check for a project in the loop. The project's pr-policy workflow
runs this copy (from oompah's main) against the project's own
.github/agents.json taken from the PR's base, so a PR cannot change the rules
it is checked by.

    GH_TOKEN=... REPO=owner/repo PR=12 python3 pr_policy.py [path/to/agents.json]

Rules for agent PRs:
  - the body links an issue with "Closes #n"
  - that issue has exactly one agent:* label naming a role in agents.json
  - every changed file is owned by that role (or shared)
  - no owner-only path, unless agents.json gives that path to the role
  - changed lines (minus exclude_from_size) stay under max_changed_lines

PRs labelled "owner" and opened by the owner or a collaborator are exempt.

Dependabot PRs (author in agents.json `dependabot_authors`, default
dependabot[bot], with account type Bot, from a branch in the same repository)
need no linked issue:
  - with one agent:* label on the PR (the dispatcher adds it with the first fix
    run), the usual rules for that role apply;
  - with none, every changed file must be owned by exactly one role (shared
    paths don't count) and none may be owner-only; the size limit is not
    applied, since a lockfile diff is not code to review.
"""
from __future__ import annotations

import json
import os
import re
import sys
import urllib.request
from pathlib import Path

# Never an agent's to change, in any project. agents.json may add more under
# "owner_only".
OWNER_ONLY = [".kiro/**", ".github/**", "scripts/check.sh", ".qa/**", "CLAUDE.md", "AGENTS.md"]


def glob_to_regex(pattern: str) -> re.Pattern:
    out, i = "", 0
    while i < len(pattern):
        if pattern.startswith("**/", i):
            out += r"(?:.*/)?"
            i += 3
        elif pattern.startswith("**", i):
            out += r".*"
            i += 2
        elif pattern[i] == "*":
            out += r"[^/]*"
            i += 1
        elif pattern[i] == "?":
            out += r"[^/]"
            i += 1
        else:
            out += re.escape(pattern[i])
            i += 1
    return re.compile(rf"^{out}$")


def matches(path: str, patterns: list[str]) -> bool:
    return any(glob_to_regex(p).match(path) for p in patterns)


def owner_only(ownership: dict) -> list[str]:
    return OWNER_ONLY + list(ownership.get("owner_only") or [])


DEPENDABOT_AUTHORS = ["dependabot[bot]"]


def is_dependabot_pr(pr: dict, authors: list[str]) -> bool:
    """A listed bot account's PR from a branch in the base repository itself.
    PR text, labels and branch names play no part; missing keys give False."""
    try:
        user, head_repo, base_repo = pr["user"], pr["head"]["repo"], pr["base"]["repo"]
    except (KeyError, TypeError):
        return False
    if not all(isinstance(x, dict) for x in (user, head_repo, base_repo)):
        return False
    return (user.get("login") in authors and user.get("type") == "Bot"
            and bool(head_repo.get("full_name")) and head_repo.get("full_name") == base_repo.get("full_name"))


def sole_owner(files: list[dict], ownership: dict) -> str | None:
    """The one role whose own paths (not shared ones) hold every file, else None."""
    names = [f["filename"] for f in files]
    found = [r for r, paths in ownership["roles"].items() if names and all(matches(n, paths) for n in names)]
    return found[0] if len(found) == 1 else None


def evaluate_dependabot(pr: dict, files: list[dict], ownership: dict) -> list[str]:
    roles = [l["name"][6:] for l in pr.get("labels", []) if l["name"].startswith("agent:")]
    if roles:
        if len(roles) != 1 or roles[0] not in ownership["roles"]:
            return [f"Dependabot PR must have at most one known agent:* label (found {roles})."]
        return check_files(roles[0], files, ownership)
    hidden = [f["filename"] for f in files if matches(f["filename"], owner_only(ownership))]
    if hidden:
        return [f"`{n}` is owner-only." for n in hidden]
    if sole_owner(files, ownership) is None:
        return ["No single role owns every file this Dependabot PR changes."]
    return []


def evaluate(pr: dict, issue: dict | None, files: list[dict], ownership: dict, owner: str) -> list[str]:
    labels = {l["name"] for l in pr.get("labels", [])}
    trusted_author = (pr.get("user") or {}).get("login") == owner or pr.get("author_association") in (
        "OWNER", "MEMBER", "COLLABORATOR")
    if "owner" in labels and trusted_author:
        return []
    if is_dependabot_pr(pr, list(ownership.get("dependabot_authors") or DEPENDABOT_AUTHORS)):
        return evaluate_dependabot(pr, files, ownership)
    if issue is None:
        return ["PR body must link its issue with `Closes #<n>`."]
    roles = [l["name"][6:] for l in issue.get("labels", []) if l["name"].startswith("agent:")]
    if len(roles) != 1 or roles[0] not in ownership["roles"]:
        return [f"Issue #{issue['number']} must have exactly one known agent:* label (found {roles})."]
    return check_files(roles[0], files, ownership)


def check_files(role: str, files: list[dict], ownership: dict) -> list[str]:
    """Path and size rules for one role; `files` is a list of
    {"filename", "additions", "deletions"}."""
    errors: list[str] = []
    mine = ownership["roles"][role]
    allowed = mine + list(ownership.get("shared") or [])
    size = 0
    for f in files:
        path = f["filename"]
        if matches(path, owner_only(ownership)) and not matches(path, mine):
            # agents.json is owner-only itself, so only the owner can hand a
            # role a path under these.
            errors.append(f"`{path}` is owner-only.")
        elif not matches(path, allowed):
            errors.append(f"`{path}` is outside `{role}`'s owned paths.")
        if not matches(path, ownership.get("exclude_from_size", [])):
            size += int(f.get("additions", 0)) + int(f.get("deletions", 0))
    limit = int(ownership.get("max_changed_lines", 2000))
    if size > limit:
        errors.append(f"{size} changed lines is over the {limit}-line limit; split the ticket.")
    return errors


def _get(path: str, token: str) -> object:
    req = urllib.request.Request(f"https://api.github.com{path}", headers={
        "Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json"})
    with urllib.request.urlopen(req, timeout=30) as resp:
        return json.loads(resp.read())


def main(argv: list[str]) -> int:
    token, repo, number = os.environ["GH_TOKEN"], os.environ["REPO"], os.environ["PR"]
    rules = Path(argv[0] if argv else ".github/agents.json")
    if not rules.is_file():
        # The PR that adds the loop to a project: its base has no rules yet.
        print(f"{rules} is not on the base branch yet: nothing to check.")
        return 0
    ownership = json.loads(rules.read_text())
    pr = _get(f"/repos/{repo}/pulls/{number}", token)
    files, page = [], 1
    while True:
        chunk = _get(f"/repos/{repo}/pulls/{number}/files?per_page=100&page={page}", token)
        files += chunk
        if len(chunk) < 100:
            break
        page += 1
    m = re.search(r"(?i)\b(?:closes|fixes|resolves)\s+#(\d+)", pr.get("body") or "")
    issue = _get(f"/repos/{repo}/issues/{m.group(1)}", token) if m else None
    errors = evaluate(pr, issue, files, ownership, owner=repo.split("/")[0])
    for e in errors:
        print(f"::error::{e}")
    if not errors:
        print("PR policy passed.")
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
