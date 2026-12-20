"""Open one GitHub issue per task in .kiro/specs/*/tasks.md, and tick a task's box
once its issue is closed as completed.

Run by a project's .github/workflows/spec-sync.yml (templates/spec-sync.yml) on
every push to main that touches a spec, so new tasks become claimable issues
without anyone opening them. Run it from the project's checkout.

Idempotent. Each issue carries a hidden marker `<!-- spec-task: <spec>/<n> -->`.
An existing issue is matched by that marker, or by its exact title, which then
gets the marker added. "Depends on: 2, 5" in tasks.md becomes
"Depends on: #<issue for task 2>, ...", so the dispatcher only claims a task once
its dependencies are closed.

Routing for the tasks is set on the feature request: a label `tasks:<label>` on
it (`tasks:harness:kiro`, `tasks:model:amazon-ergo`) puts `<label>` on every
ticket opened from its spec. The request is found through the pull request that
added the spec's tasks.md ("Closes #n"), so the checkout needs full history.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import urllib.request
from dataclasses import dataclass
from pathlib import Path

ROOT = Path.cwd()
REPO = os.environ.get("REPO", "")
TASKS_PREFIX = "tasks:"
_TASK_RE = re.compile(r"^- \[[ xX]\] (\d+)\. (.+)$")
_TICKED_RE = re.compile(r"^- \[[xX]\] ")
_MARKER_RE = re.compile(r"<!--\s*spec-task:\s*([\w.-]+/\d+)\s*-->")


class GitHub:
    def __init__(self, token: str, repo: str):
        self.token, self.repo = token, repo

    def r(self, path: str) -> str:
        return f"/repos/{self.repo}{path}"

    def call(self, method: str, path: str, body=None):
        req = urllib.request.Request(
            "https://api.github.com" + path, method=method,
            data=json.dumps(body).encode() if body is not None else None,
            headers={"Authorization": f"Bearer {self.token}", "Accept": "application/vnd.github+json",
                     "User-Agent": "oompah-spec-sync"})
        with urllib.request.urlopen(req, timeout=30) as resp:
            return json.loads(resp.read() or b"null")

    def issues(self, state: str = "open") -> list[dict]:
        out, page = [], 1
        while True:
            got = self.call("GET", self.r(f"/issues?state={state}&per_page=100&page={page}"))
            out += got
            if len(got) < 100:
                return out
            page += 1

    def request_of(self, sha: str) -> dict | None:
        """The issue closed by the pull request that commit `sha` came from."""
        for pr in self.call("GET", self.r(f"/commits/{sha}/pulls")) or []:
            m = re.search(r"(?i)\b(?:closes|fixes|resolves)\s+#(\d+)", pr.get("body") or "")
            if m:
                return self.call("GET", self.r(f"/issues/{m.group(1)}"))
        return None


def roles() -> set[str] | None:
    """The role agents in .github/agents.json, or None when there is no such file."""
    try:
        return set(json.loads((ROOT / ".github" / "agents.json").read_text())["roles"])
    except (OSError, ValueError, KeyError):
        return None


def added_in(path: Path) -> str | None:
    """The commit that added `path`."""
    out = subprocess.run(["git", "log", "--diff-filter=A", "--format=%H", "--", str(path)],
                         cwd=ROOT, capture_output=True, text=True).stdout.split()
    return out[-1] if out else None


def task_labels(request: dict | None) -> list[str]:
    """`tasks:<label>` on the feature request means `<label>` on each of its tickets."""
    names = [l["name"] if isinstance(l, dict) else l for l in (request or {}).get("labels") or []]
    return [n[len(TASKS_PREFIX):] for n in names if n.startswith(TASKS_PREFIX) and n[len(TASKS_PREFIX):]]


@dataclass
class Task:
    spec: str
    number: int
    title: str
    agent: str
    depends: list[int]
    detail: str
    ticked: bool = False

    @property
    def key(self) -> str:
        return f"{self.spec}/{self.number}"

    @property
    def issue_title(self) -> str:
        return f"[{self.agent}] {self.title}"


def parse_tasks(spec: str, text: str) -> list[Task]:
    tasks: list[Task] = []
    current: dict | None = None
    for line in text.splitlines():
        m = _TASK_RE.match(line)
        if m:
            if current:
                tasks.append(_finish(spec, current))
            current = {"n": int(m.group(1)), "title": m.group(2), "lines": [],
                       "ticked": bool(_TICKED_RE.match(line))}
        elif current is not None and (line.startswith("  ") or not line.strip()):
            current["lines"].append(line[2:] if line.startswith("  ") else line)
        elif current is not None:
            tasks.append(_finish(spec, current))
            current = None
    if current:
        tasks.append(_finish(spec, current))
    return tasks


def _finish(spec: str, raw: dict) -> Task:
    detail = "\n".join(raw["lines"]).strip("\n")
    agent = re.search(r"Agent:\s*`([\w-]+)`", detail)
    deps = re.search(r"Depends on:\s*([^\n·]+)", detail)
    depends = [int(n) for n in re.findall(r"\d+", deps.group(1))] if deps else []
    title = re.sub(r"\s*\*\*\(.*?\)\*\*\s*$", "", raw["title"]).strip()
    if not agent:
        raise ValueError(f"{spec} task {raw['n']} has no `Agent:` line")
    return Task(spec, raw["n"], title, agent.group(1), depends, detail, raw.get("ticked", False))


def repo_url() -> str:
    return f"https://github.com/{REPO}/blob/main"


def issue_body(task: Task, dep_issues: list[int]) -> str:
    deps = ", ".join(f"#{n}" for n in dep_issues) or "none"
    return (
        f"**Spec:** [.kiro/specs/{task.spec}/tasks.md]({repo_url()}/.kiro/specs/{task.spec}/tasks.md)"
        f" · Task {task.number} · Design: [.kiro/specs/{task.spec}/design.md]"
        f"({repo_url()}/.kiro/specs/{task.spec}/design.md)\n"
        f"**Agent:** {task.agent}\n"
        f"**Depends on:** {deps}\n\n"
        f"## Task\n\n{task.detail}\n\n"
        f"<!-- spec-task: {task.key} -->\n"
    )


def plan(tasks: list[Task], existing: list[dict]) -> list[tuple[str, Task, dict | None]]:
    """Return actions: ("create", task, None) or ("mark", task, issue)."""
    by_marker: dict[str, dict] = {}
    by_title: dict[str, dict] = {}
    for i in existing:
        m = _MARKER_RE.search(i.get("body") or "")
        if m:
            by_marker[m.group(1)] = i
        by_title.setdefault(i["title"], i)
    actions = []
    for t in tasks:
        if t.key in by_marker:
            continue
        if t.issue_title in by_title:
            actions.append(("mark", t, by_title[t.issue_title]))
        else:
            actions.append(("create", t, None))
    return actions


def issue_numbers(existing: list[dict]) -> dict[str, int]:
    out = {}
    for i in existing:
        m = _MARKER_RE.search(i.get("body") or "")
        if m:
            out[m.group(1)] = i["number"]
    return out


def sync(gh: GitHub, dry_run: bool = False) -> list[str]:
    log = []
    existing = [i for i in gh.issues("all") if "pull_request" not in i]
    numbers = issue_numbers(existing)
    known = roles()
    for path in sorted((ROOT / ".kiro/specs").glob("*/tasks.md")):
        spec = path.parent.name
        tasks = parse_tasks(spec, path.read_text())
        actions = plan(tasks, existing)
        ticked_done = {task.key for action, task, _issue in actions
                       if action == "create" and task.ticked}
        extra: list[str] = []
        if any(action == "create" and not task.ticked for action, task, _issue in actions):
            sha = added_in(path)
            extra = task_labels(gh.request_of(sha) if sha else None)
        for action, task, issue in actions:
            if action == "mark":
                body = (issue.get("body") or "").rstrip() + f"\n\n<!-- spec-task: {task.key} -->\n"
                if not dry_run:
                    gh.call("PATCH", gh.r(f"/issues/{issue['number']}"), {"body": body})
                numbers[task.key] = issue["number"]
                log.append(f"marked #{issue['number']} as {task.key}")
                continue
            if task.ticked:
                log.append(f"skipped {task.key}: already ticked")
                continue
            if known is not None and task.agent not in known:
                log.append(f"skipped {task.key}: `{task.agent}` is not a role in .github/agents.json")
                continue
            missing = [d for d in task.depends
                       if f"{spec}/{d}" not in numbers and f"{spec}/{d}" not in ticked_done]
            if missing:
                log.append(f"skipped {task.key}: dependencies {missing} have no issue yet")
                continue
            deps = [numbers[f"{spec}/{d}"] for d in task.depends if f"{spec}/{d}" in numbers]
            if dry_run:
                numbers[task.key] = -task.number
                log.append(f"would open {task.issue_title} (deps {deps}, labels {extra})")
                continue
            created = gh.call("POST", gh.r("/issues"), {
                "title": task.issue_title,
                "body": issue_body(task, deps),
                "labels": [f"agent:{task.agent}", f"spec:{spec}", "status:ready", *extra],
            })
            numbers[task.key] = created["number"]
            log.append(f"opened #{created['number']} {task.issue_title}")
    return log


_SUB_RE = re.compile(r"^(\s+)- \[ \]")
NOT_DONE = "**Not done:**"


def tick_text(text: str, done: set[int]) -> str:
    """Turn `- [ ] N.` into `- [x] N.` for each N in done, and tick the
    indented `- [ ]` sub-items under it, except a sub-item that says
    `**Not done:**`. A heading or the next task ends the sub-items. Never
    unticks."""
    out = []
    parent_done = False
    for line in text.split("\n"):
        m = _TASK_RE.match(line)
        if m:
            parent_done = int(m.group(1)) in done
            if parent_done and line.startswith("- [ ] "):
                line = "- [x] " + line[len("- [ ] "):]
        elif line.startswith("#"):
            parent_done = False
        elif parent_done and NOT_DONE not in line:
            sub = _SUB_RE.match(line)
            if sub:
                line = sub.group(1) + "- [x]" + line[sub.end():]
        out.append(line)
    return "\n".join(out)


def completed_keys(existing: list[dict]) -> set[str]:
    """Spec task keys whose issue was closed as completed (merged PR), not
    closed as 'not planned' or by hand without the work landing."""
    keys = set()
    for i in existing:
        if i.get("state") != "closed" or i.get("state_reason") != "completed":
            continue
        m = _MARKER_RE.search(i.get("body") or "")
        if m:
            keys.add(m.group(1))
    return keys


def tick(gh: GitHub, dry_run: bool = False) -> list[str]:
    """Tick the box in tasks.md for every task whose issue is completed."""
    log = []
    existing = [i for i in gh.issues("closed") if "pull_request" not in i]
    done_keys = completed_keys(existing)
    for path in sorted((ROOT / ".kiro/specs").glob("*/tasks.md")):
        spec = path.parent.name
        text = path.read_text()
        done = {t.number for t in parse_tasks(spec, text) if t.key in done_keys}
        new = tick_text(text, done)
        if new != text:
            if not dry_run:
                path.write_text(new)
            before = {int(m.group(1)) for m in re.finditer(r"(?m)^- \[x\] (\d+)\.", text)}
            after = {int(m.group(1)) for m in re.finditer(r"(?m)^- \[x\] (\d+)\.", new)}
            log.append(f"ticked {spec}: {sorted(after - before)}")
    return log


def main() -> int:
    gh = GitHub(os.environ["GITHUB_TOKEN"], REPO)
    dry = "--dry-run" in sys.argv
    lines = sync(gh, dry_run=dry) if "--tick-only" not in sys.argv else []
    lines += tick(gh, dry_run=dry)
    for line in lines:
        print(line)
    return 0


if __name__ == "__main__":
    sys.exit(main())
