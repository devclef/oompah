"""R3: a pull request is adopted only when the dispatcher opened it for its ticket."""
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import oompah_dispatch as d  # noqa: E402
from test_dispatch import PROJECT, RecGH, fake_pr, issue, make_tick  # noqa: E402

REPO = "devclef/oxidize"


def full_pr(n=1, issue_n=101, role="backend-dev", login="bot", repo=REPO):
    return {"number": n, "body": f"Closes #{issue_n}", "user": {"login": login, "type": "User"},
            "head": {"sha": f"sha{n}", "ref": d.branch_for(issue_n, role), "repo": {"full_name": repo}}}


class OwnTicketPr(unittest.TestCase):
    def setUp(self):
        d.activate(REPO, PROJECT)
        self.issue = issue(101, ["agent:backend-dev"])

    def own(self, full, issue_=None):
        return d.own_ticket_pr(full, "bot", REPO, self.issue if issue_ is None else issue_)

    def test_all_conditions_met_returns_issue(self):
        self.assertEqual(self.own(full_pr()), 101)

    def test_other_login(self):
        self.assertIsNone(self.own(full_pr(login="someone-else")))

    def test_other_head_ref(self):
        pr = full_pr()
        pr["head"]["ref"] = "agent/backend-dev/issue-102"
        self.assertIsNone(self.own(pr))
        self.assertIsNone(self.own(full_pr(role="frontend-dev")))

    def test_fork_or_deleted_fork(self):
        self.assertIsNone(self.own(full_pr(repo="someone/oxidize")))
        pr = full_pr()
        pr["head"]["repo"] = None
        self.assertIsNone(self.own(pr))

    def test_no_issue(self):
        self.assertIsNone(d.own_ticket_pr(full_pr(), "bot", REPO, None))

    def test_issue_without_role(self):
        self.assertIsNone(self.own(full_pr(), issue(101, [])))
        self.assertIsNone(self.own(full_pr(), issue(101, ["agent:nobody"])))

    def test_missing_keys(self):
        for drop in ("user", "head", "body"):
            pr = full_pr()
            del pr[drop]
            self.assertIsNone(self.own(pr), drop)
        for drop in ("ref", "repo"):
            pr = full_pr()
            del pr["head"][drop]
            self.assertIsNone(self.own(pr), drop)
        pr = full_pr()
        del pr["user"]["login"]
        self.assertIsNone(self.own(pr))
        pr = full_pr()
        pr["head"]["repo"] = {}
        self.assertIsNone(self.own(pr))


class TickPull(unittest.TestCase):
    def setUp(self):
        d.activate(REPO, PROJECT)

    def test_uses_the_cache(self):
        gh = RecGH()
        tick, _ = make_tick(gh)
        tick.pulls = {3: {"number": 3, "cached": True}}
        self.assertEqual(tick.pull(3), {"number": 3, "cached": True})
        self.assertEqual(gh.events, [])

    def test_falls_back_to_get_and_caches(self):
        gh = RecGH()
        tick, _ = make_tick(gh)
        self.assertEqual(tick.pulls, {})
        self.assertEqual(tick.pull(4), fake_pr(4))
        self.assertEqual(tick.pull(4), fake_pr(4))
        self.assertEqual(gh.events, [("GET", "/pulls/4")])
        self.assertEqual(tick.pulls[4], fake_pr(4))


class TickRunFillsPulls(unittest.TestCase):
    def setUp(self):
        d.activate(REPO, PROJECT)

    def test_one_open_pulls_call(self):
        gh = RecGH(pulls={1: {}, 2: {}})
        tick, _ = make_tick(gh)
        tick.standing_down = True
        tick.crew.runs.return_value = {}
        patches = [mock.patch.object(d, "ensure_clone"),
                   mock.patch.object(d, "global_agents_warning", return_value=None),
                   mock.patch.object(d, "ROLES", ("backend-dev",))]
        patches += [mock.patch.object(d.Tick, name)
                    for name in ("finish_dev_runs", "finish_qa_runs", "merge_ready", "close_human_merged")]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        tick.run()
        opens = [e for e in gh.events if e[0] == "GET" and "/pulls?state=open" in e[1]]
        self.assertEqual(len(opens), 1)
        self.assertEqual(tick.pulls, {1: fake_pr(1), 2: fake_pr(2)})


class PRGH(RecGH):
    """RecGH that answers POST /pulls with a new PR, so finish_dev_runs can open one."""

    def call(self, method, path, body=None):
        if method == "POST" and path == "/pulls":
            self.events.append((method, path))
            return {"number": 50, "body": body["body"]}
        return super().call(method, path, body)


class ForeignPRsAreNotAdopted(unittest.TestCase):
    """A PR that says "Closes #n" for an in-review issue, but that another user opened
    or that sits on another branch, is never reviewed, merged, fixed, reused or closed."""

    KINDS = {
        "other user": {"login": "someone-else"},
        "other branch": {"ref": "feature/closes-it-too"},
    }

    def setUp(self):
        d.activate(REPO, PROJECT)
        for p in (mock.patch.object(d, "AUTO_MERGE", True), mock.patch.object(d, "checkout_base"),
                  mock.patch.object(d, "dev_spec", lambda *a, **k: "spec"),
                  mock.patch.object(d, "qa_spec", lambda *a, **k: "spec")):
            p.start()
            self.addCleanup(p.stop)

    def foreign(self, kind, n, issue_n, *labels):
        pr = full_pr(n, issue_n, login=self.KINDS[kind].get("login", "bot"))
        pr["head"]["ref"] = self.KINDS[kind].get("ref", pr["head"]["ref"])
        pr.update({"title": f"PR {n}", "labels": [{"name": lbl} for lbl in labels]})
        return pr

    def setup(self, issue_n, gh_class=RecGH, status="status:in-review"):
        gh = gh_class([issue(issue_n, [status, "agent:backend-dev"])])
        tick, notes = make_tick(gh)
        tick.issue_map = {i["number"]: i for i in gh.issue_list}
        return gh, tick, notes

    @staticmethod
    def writes(gh, n):
        """Every write that names PR or issue `n`."""
        paths = {f"/pulls/{n}", f"/pulls/{n}/merge", f"/issues/{n}"}
        return [e for e in gh.events if e[0] != "GET" and (e[1] == n or e[1] in paths)]

    def test_start_qa_starts_nothing(self):
        for i, kind in enumerate(self.KINDS):
            with self.subTest(kind):
                gh, tick, _ = self.setup(110 + i)
                tick.start_qa([self.foreign(kind, 10 + i, 110 + i, "needs-qa", "agent:backend-dev")], [])
                tick.crew.start.assert_not_called()
                self.assertEqual(self.writes(gh, 10 + i), [])
                self.assertFalse(gh.has("comment"))

    def test_merge_ready_never_merges(self):
        for i, kind in enumerate(self.KINDS):
            with self.subTest(kind):
                gh, tick, _ = self.setup(120 + i)
                tick.merge_ready([self.foreign(kind, 20 + i, 120 + i, "status:qa-passed", "agent:backend-dev")])
                self.assertFalse([e for e in gh.events if e[0] == "PUT"])
                self.assertFalse(gh.has("comment"))

    def test_start_fixes_starts_no_fix_run(self):
        for i, kind in enumerate(self.KINDS):
            with self.subTest(kind):
                gh, tick, _ = self.setup(130 + i)
                pr = self.foreign(kind, 30 + i, 130 + i, "status:changes-requested", "agent:backend-dev")
                self.assertFalse(tick.start_fixes([pr], gh.issue_list))
                tick.crew.start.assert_not_called()
                self.assertFalse([e for e in gh.events if e[0] != "GET"])

    def test_finish_dev_runs_does_not_reuse_the_pr(self):
        for i, kind in enumerate(self.KINDS):
            with self.subTest(kind):
                issue_n, n = 140 + i, 40 + i
                gh, tick, _ = self.setup(issue_n, PRGH, "status:in-progress")
                gh.comments_by[issue_n] = [{"body": d.make_marker(
                    {"kind": "dev", "task_id": f"T{n}", "role": "backend-dev"}), "_trusted": True}]
                git = mock.Mock(side_effect=lambda cwd, *a, token=None: "1" if a[0] == "rev-list" else "")
                with mock.patch.object(d, "git", git):
                    tick.finish_dev_runs(gh.issue_list, [self.foreign(kind, n, issue_n, "agent:backend-dev")],
                                         {f"T{n}": {"status": "completed"}})
                self.assertEqual(self.writes(gh, n), [])
                self.assertIn(("POST", "/pulls"), gh.events)  # its own PR, not the foreign one
                self.assertIn(("label+", 50, ("needs-qa", "agent:backend-dev")), gh.events)

    def mock_gh(self, closed_prs, issue_n):
        gh = mock.Mock()
        gh.r.side_effect = lambda p: p
        gh.login.return_value = "bot"
        calls = []

        def call(method, path, body=None):
            calls.append((method, path, body))
            if path.startswith("/pulls?state=closed"):
                return closed_prs
            if method == "GET" and path == f"/issues/{issue_n}":
                return {"number": issue_n, "state": "open",
                        "labels": [{"name": "status:in-review"}, {"name": "agent:backend-dev"}]}
            return {}
        gh.call.side_effect = call
        return gh, calls

    def test_close_human_merged_does_not_close_the_issue(self):
        for i, kind in enumerate(self.KINDS):
            with self.subTest(kind):
                issue_n = 150 + i
                pr = {**self.foreign(kind, 50 + i, issue_n), "merged_at": "2026-12-01T00:00:00Z"}
                gh, calls = self.mock_gh([pr], issue_n)
                tick, _ = make_tick(gh)
                tick.close_human_merged([issue(issue_n, ["status:in-review", "agent:backend-dev"])], [])
                self.assertFalse([c for c in calls if c[0] == "PATCH"])
                gh.remove_label.assert_not_called()

    def test_close_merged_issue_does_not_close_the_issue(self):
        for i, kind in enumerate(self.KINDS):
            with self.subTest(kind):
                issue_n = 160 + i
                gh, calls = self.mock_gh([], issue_n)
                tick, _ = make_tick(gh)
                tick._close_merged_issue({**self.foreign(kind, 60 + i, issue_n), "merged_at": "2026-12-01T00:00:00Z"})
                self.assertFalse([c for c in calls if c[0] == "PATCH"])
                gh.remove_label.assert_not_called()

    def test_open_foreign_pr_does_not_hold_back_closing(self):
        issue_n = 170
        own = {**full_pr(71, issue_n), "merged_at": "2026-12-01T00:00:00Z"}
        gh, calls = self.mock_gh([own], issue_n)
        tick, _ = make_tick(gh)
        tick.close_human_merged([issue(issue_n, ["status:in-review", "agent:backend-dev"])],
                                [self.foreign("other user", 72, issue_n)])
        self.assertIn(("PATCH", f"/issues/{issue_n}", {"state": "closed", "state_reason": "completed"}), calls)


class OwnPRIsStillHandled(unittest.TestCase):
    """Positive control: the dispatcher's own PR on branch_for(n, role) is adopted."""

    def setUp(self):
        d.activate(REPO, PROJECT)
        for p in (mock.patch.object(d, "AUTO_MERGE", True), mock.patch.object(d, "checkout_base"),
                  mock.patch.object(d, "dev_spec", lambda *a, **k: "spec")):
            p.start()
            self.addCleanup(p.stop)

    def own(self, n, issue_n, *labels):
        return {**full_pr(n, issue_n), "title": f"PR {n}", "labels": [{"name": lbl} for lbl in labels]}

    def test_merge_ready_merges_and_closes(self):
        gh = RecGH([issue(181, ["status:in-review", "agent:backend-dev"])])
        tick, _ = make_tick(gh)
        tick.issue_map = {181: gh.issue_list[0]}
        tick.merge_ready([self.own(81, 181, "status:qa-passed", "agent:backend-dev")])
        self.assertIn(("PUT", "/pulls/81/merge"), gh.events)
        self.assertIn(("PATCH", "/issues/181"), gh.events)

    def test_start_fixes_starts_a_fix_run(self):
        gh = RecGH([issue(182, ["status:in-review", "agent:backend-dev"])])
        tick, _ = make_tick(gh)
        tick.issue_map = {182: gh.issue_list[0]}
        self.assertTrue(tick.start_fixes([self.own(82, 182, "status:changes-requested", "agent:backend-dev")],
                                         gh.issue_list))
        self.assertEqual(tick.crew.start.call_count, 1)


if __name__ == "__main__":
    unittest.main()
