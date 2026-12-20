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


if __name__ == "__main__":
    unittest.main()
