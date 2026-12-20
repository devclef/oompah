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

TICKED = """# Tasks: 01 Thing

- [x] 1. Already done
  - Agent: `backend-dev` · Depends on: none
  - Scope: `src/**`
- [ ] 2. Uses the done work
  - Agent: `backend-dev` · Depends on: 1
  - Scope: `src/**`
- [ ] 3. Needs work not opened yet
  - Agent: `backend-dev` · Depends on: 2, 4
  - Scope: `src/**`
- [ ] 4. Open it later
  - Agent: `backend-dev` · Depends on: none
  - Scope: `src/**`
"""

MIXED = """# Tasks: 01 Thing

- [x] 1. Done without an issue
  - Agent: `backend-dev` · Depends on: none
- [ ] 2. Needs done and tracked work
  - Agent: `backend-dev` · Depends on: 1, 3
- [x] 3. Done with an issue
  - Agent: `backend-dev` · Depends on: none
"""

TITLE = """# Tasks: 01 Thing

- [x] 1. Already done
  - Agent: `backend-dev` · Depends on: none
"""

BLOCKED = """# Tasks: 01 Thing

- [ ] 1. Needs missing work
  - Agent: `backend-dev` · Depends on: 2
- [ ] 2. Not opened
  - Agent: `backend-dev` · Depends on: none
"""

LATE_TICKED = """# Tasks: 01 Thing

- [ ] 1. Needs done work
  - Agent: `backend-dev` · Depends on: 2
  - Scope: `src/**`
- [x] 2. Done without an issue
  - Agent: `backend-dev` · Depends on: none
  - Scope: `src/**`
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

    def write(self, text):
        (self.root / ".kiro/specs/01-thing/tasks.md").write_text(text)

    def test_ticked_task_without_an_issue_is_done(self):
        self.write(TICKED)
        gh = FakeGitHub()
        log = s.sync(gh)
        self.assertIn("skipped 01-thing/1: already ticked", log)
        self.assertNotIn("[backend-dev] Already done", [c["title"] for c in gh.created])

    def test_only_ticked_tasks_open_nothing_and_ask_nothing(self):
        self.write(TITLE)
        gh = FakeGitHub()
        log = s.sync(gh)
        self.assertEqual(log, ["skipped 01-thing/1: already ticked"])
        self.assertEqual((gh.created, gh.asked), ([], []))

    def test_ticked_task_with_a_marker_is_left_alone(self):
        self.write(TITLE)
        gh = FakeGitHub([{"number": 9, "title": "x", "body": "<!-- spec-task: 01-thing/1 -->"}])
        log = s.sync(gh)
        self.assertEqual((log, gh.created, gh.asked), ([], [], []))

    def test_ticked_dependency_without_an_issue_is_met_and_omitted(self):
        self.write(TICKED)
        gh = FakeGitHub()
        s.sync(gh)
        self.assertEqual([c["title"] for c in gh.created],
                         ["[backend-dev] Uses the done work", "[backend-dev] Open it later"])
        self.assertIn("**Depends on:** none\n", gh.created[0]["body"])

    def test_ticked_dependency_after_its_dependent_is_still_met(self):
        self.write(LATE_TICKED)
        gh = FakeGitHub()
        log = s.sync(gh)
        self.assertEqual([c["title"] for c in gh.created], ["[backend-dev] Needs done work"])
        self.assertIn("**Depends on:** none\n", gh.created[0]["body"])
        self.assertIn("skipped 01-thing/2: already ticked", log)

    def test_ticked_dependency_with_an_issue_is_still_named(self):
        self.write(MIXED)
        gh = FakeGitHub([{"number": 7, "title": "x", "body": "<!-- spec-task: 01-thing/3 -->"}])
        log = s.sync(gh)
        self.assertEqual([c["title"] for c in gh.created], ["[backend-dev] Needs done and tracked work"])
        self.assertIn("**Depends on:** #7\n", gh.created[0]["body"])
        self.assertNotIn("skipped 01-thing/3: already ticked", log)

    def test_ticked_task_with_a_title_match_is_marked_as_before(self):
        self.write(TITLE)
        gh = FakeGitHub([{"number": 9, "title": "[backend-dev] Already done", "body": "old"}])
        log = s.sync(gh)
        self.assertEqual(log, ["marked #9 as 01-thing/1"])
        self.assertIn("<!-- spec-task: 01-thing/1 -->", gh.created[0]["body"])

    def test_dry_run_does_not_patch_a_title_match(self):
        self.write(TITLE)
        gh = FakeGitHub([{"number": 9, "title": "[backend-dev] Already done", "body": "old"}])
        log = s.sync(gh, dry_run=True)
        self.assertEqual(log, ["marked #9 as 01-thing/1"])
        self.assertEqual(gh.created, [])

    def test_unticked_dependency_without_an_issue_still_blocks(self):
        self.write(BLOCKED)
        gh = FakeGitHub()
        log = s.sync(gh)
        self.assertIn("skipped 01-thing/1: dependencies [2] have no issue yet", log)
        self.assertEqual([c["title"] for c in gh.created], ["[backend-dev] Not opened"])

    def test_dry_run_makes_the_same_ticked_decisions(self):
        self.write(TICKED)
        gh = FakeGitHub()
        log = s.sync(gh, dry_run=True)
        self.assertEqual(gh.created, [])
        self.assertEqual(log, [
            "skipped 01-thing/1: already ticked",
            "would open [backend-dev] Uses the done work (deps [], labels [])",
            "skipped 01-thing/3: dependencies [4] have no issue yet",
            "would open [backend-dev] Open it later (deps [], labels [])",
        ])

    def test_parse_tasks_knows_which_tasks_are_ticked(self):
        tasks = s.parse_tasks("01-thing", TICKED)
        self.assertEqual([(t.number, t.ticked) for t in tasks],
                         [(1, True), (2, False), (3, False), (4, False)])

    def test_request_of_reads_the_closing_pr(self):
        gh = s.GitHub("tok", "me/proj")
        with mock.patch.object(gh, "call", side_effect=[[{"body": "x. Closes #9"}], {"number": 9}]) as call:
            self.assertEqual(gh.request_of("abc"), {"number": 9})
        self.assertEqual(call.call_args_list[1].args[1], "/repos/me/proj/issues/9")


if __name__ == "__main__":
    unittest.main()
