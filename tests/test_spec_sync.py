"""tools/spec_sync.py: tickets from tasks.md, and routing carried from the request."""
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import spec_sync as s  # noqa: E402

TASKS = """# Tasks: 01 Thing

## Rules for every task

- Be good.

- [ ] 1. Add the endpoint
  - Agent: `backend-dev` · Depends on: none
  - Scope: `src/**`
  - Acceptance:
    - it works
- [ ] 2. Show it
  - Agent: `frontend-dev` · Depends on: 1
  - Scope: `frontend/src/**`
- [ ] 3. Deploy it
  - Agent: `ops` · Depends on: none
"""


class FakeGitHub:
    def __init__(self, existing=(), request=None):
        self.existing, self.request, self.created, self.asked = list(existing), request, [], []

    def r(self, path):
        return path

    def issues(self, state="open"):
        return self.existing

    def request_of(self, sha):
        self.asked.append(sha)
        return self.request

    def call(self, method, path, body=None):
        self.created.append(body)
        return {"number": 100 + len(self.created)}


class Sync(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        (self.root / ".kiro/specs/01-thing").mkdir(parents=True)
        (self.root / ".kiro/specs/01-thing/tasks.md").write_text(TASKS)
        (self.root / ".github").mkdir()
        (self.root / ".github/agents.json").write_text(json.dumps({"roles": {"backend-dev": [], "frontend-dev": []}}))
        for cmd in (["init", "-q"], ["add", "-A"],
                    ["-c", "user.name=t", "-c", "user.email=t@example.com", "commit", "-q", "-m", "spec"]):
            subprocess.run(["git", *cmd], cwd=self.root, check=True)
        for name, value in (("ROOT", self.root), ("REPO", "me/proj")):
            patch = mock.patch.object(s, name, value)
            patch.start()
            self.addCleanup(patch.stop)

    def test_opens_a_ticket_per_task_with_dependencies(self):
        gh = FakeGitHub()
        log = s.sync(gh)
        self.assertEqual([c["title"] for c in gh.created], ["[backend-dev] Add the endpoint", "[frontend-dev] Show it"])
        self.assertEqual(gh.created[0]["labels"], ["agent:backend-dev", "spec:01-thing", "status:ready"])
        self.assertIn("**Depends on:** #101", gh.created[1]["body"])
        self.assertIn("https://github.com/me/proj/blob/main/.kiro/specs/01-thing/tasks.md", gh.created[0]["body"])
        self.assertIn("skipped 01-thing/3: `ops` is not a role in .github/agents.json", log)

    def test_tasks_labels_on_the_request_go_on_every_ticket(self):
        request = {"number": 9, "labels": [{"name": "tasks:harness:kiro"}, {"name": "tasks:model:amazon-ergo"},
                                           {"name": "harness:claude"}, {"name": "tasks:"}]}
        gh = FakeGitHub(request=request)
        s.sync(gh)
        for created in gh.created:
            self.assertEqual(created["labels"][3:], ["harness:kiro", "model:amazon-ergo"])
        self.assertEqual(len(gh.asked), 1)
        self.assertRegex(gh.asked[0], r"^[0-9a-f]{40}$")  # the commit that added tasks.md

    def test_nothing_to_open_asks_nothing(self):
        existing = [{"number": n, "title": "x", "body": f"<!-- spec-task: 01-thing/{n} -->"} for n in (1, 2, 3)]
        gh = FakeGitHub(existing)
        self.assertEqual(s.sync(gh), [])
        self.assertEqual((gh.created, gh.asked), ([], []))

    def test_ticks_completed_tasks(self):
        done = [{"number": 5, "state": "closed", "state_reason": "completed", "body": "<!-- spec-task: 01-thing/1 -->"},
                {"number": 6, "state": "closed", "state_reason": "not_planned", "body": "<!-- spec-task: 01-thing/2 -->"}]
        s.tick(FakeGitHub(done))
        text = (self.root / ".kiro/specs/01-thing/tasks.md").read_text()
        self.assertIn("- [x] 1. Add the endpoint", text)
        self.assertIn("- [ ] 2. Show it", text)

    def test_request_of_reads_the_closing_pr(self):
        gh = s.GitHub("tok", "me/proj")
        with mock.patch.object(gh, "call", side_effect=[[{"body": "x. Closes #9"}], {"number": 9}]) as call:
            self.assertEqual(gh.request_of("abc"), {"number": 9})
        self.assertEqual(call.call_args_list[1].args[1], "/repos/me/proj/issues/9")


if __name__ == "__main__":
    unittest.main()
