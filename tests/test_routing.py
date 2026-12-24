"""Routing: who handles a ticket, and that each Crew touches only its own."""
import base64
import json
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
# `python3 -m unittest tests.test_routing` runs from the repo root, where the
# shared helpers in test_dispatch are not on the path; discover adds tests/ itself.
sys.path.insert(0, str(Path(__file__).resolve().parent))

import oompah_dispatch as d  # noqa: E402
from test_dispatch import PROJECT, RecGH, issue, make_tick, pr_item  # noqa: E402
from test_dispatch import fake_pr  # noqa: E402

REPO = "devclef/oxidize"
ROUTING = json.loads((Path(__file__).resolve().parents[1] / "routing.example.json").read_text())
NOW = datetime(2026, 12, 20, 12, 0, tzinfo=timezone.utc)


def cfg(**defaults):
    """A small routing file: three harnesses, everything else from `defaults`."""
    return {"harnesses": {"local": {}, "kiro": {}, "claude": {}},
            "defaults": defaults, "projects": {REPO: dict(PROJECT)}}


def beat(minutes_ago=0, down_for=None):
    return {"at": NOW - timedelta(minutes=minutes_ago),
            "down_until": NOW + timedelta(minutes=down_for) if down_for else None, "comment_id": 1}


def marker_comment(data):
    return {"body": d.make_marker(data), "_trusted": True}


class Base(unittest.TestCase):
    def setUp(self):
        d.activate(REPO, PROJECT)
        for p in (mock.patch.object(d, "_now", lambda: NOW), mock.patch.object(d, "checkout_base"),
                  mock.patch.object(d, "dev_spec", lambda *a, **k: "spec"),
                  mock.patch.object(d, "qa_spec", lambda *a, **k: "spec")):
            p.start()
            self.addCleanup(p.stop)

    def tick(self, gh, me, routing=None, health=None):
        tick, notes = make_tick(gh)
        tick.me, tick.cfg, tick.health = me, routing or cfg(), health or {}
        tick.issue_map = {i["number"]: i for i in gh.issue_list}  # as run() sets it
        self.notes = notes
        return tick


class ResolvePolicy(unittest.TestCase):
    def test_built_in_policy_is_the_single_local_crew(self):
        policy = d.resolve_policy({}, REPO, "backend-dev", set())
        self.assertEqual((policy["harness"], policy["reviewer"], policy["merge"], policy["review"]),
                         ("local", "local", "auto", True))
        self.assertEqual(d.tiers(policy), [("local", 3)])

    def test_layers_apply_in_order(self):
        routing = cfg(harness="local", fix_runs=2, roles={"backend-dev": {"harness": "kiro"}})
        routing["projects"][REPO].update({"fix_runs": 5, "roles": {"backend-dev": {"harness": "claude"}}})
        self.assertEqual(d.resolve_policy(routing, REPO, "frontend-dev", set())["harness"], "local")
        policy = d.resolve_policy(routing, REPO, "backend-dev", set())
        self.assertEqual((policy["harness"], policy["fix_runs"]), ("claude", 5))
        other = d.resolve_policy(routing, "devclef/other", "backend-dev", set())
        self.assertEqual((other["harness"], other["fix_runs"]), ("kiro", 2))

    def test_labels_win(self):
        routing = cfg(harness="local", escalation=[{"harness": "kiro", "fix_runs": 3}],
                      fallback={"after_minutes": 5, "to": ["local"]})
        labels = {"harness:claude", "reviewer:kiro", "approval:human", "escalate:none", "fallback:none"}
        policy = d.resolve_policy(routing, REPO, "backend-dev", labels)
        self.assertEqual((policy["harness"], policy["reviewer"], policy["merge"]), ("claude", "kiro", "human"))
        self.assertEqual(policy["escalation"], [])
        self.assertEqual(policy["fallback"], {"after_minutes": 5, "to": []})

    def test_approval_modes(self):
        for label, review, merge in (("approval:auto", False, "auto"), ("approval:review", True, "auto"),
                                     ("approval:human", True, "human")):
            policy = d.resolve_policy(cfg(), REPO, "backend-dev", {label})
            self.assertEqual((policy["review"], policy["merge"]), (review, merge), label)

    def test_a_label_naming_an_unknown_harness_is_ignored(self):
        policy = d.resolve_policy(cfg(), REPO, "backend-dev", {"harness:gpt", "approval:maybe", "escalate:x"})
        self.assertEqual(policy, d.resolve_policy(cfg(), REPO, "backend-dev", set()))

    def test_a_harness_label_alias_routes_like_the_harness_name(self):
        routing = cfg(fix_runs=2)
        routing["harnesses"]["kiro"]["label"] = "k"
        d.check_routing(routing)
        for key in ("harness", "reviewer", "escalate", "fallback"):
            alias = d.resolve_policy(routing, REPO, "backend-dev", {f"{key}:k"})
            self.assertEqual(alias, d.resolve_policy(routing, REPO, "backend-dev", {f"{key}:kiro"}), key)
            self.assertNotEqual(alias, d.resolve_policy(routing, REPO, "backend-dev", set()), key)
            self.assertEqual(d.resolve_policy(cfg(fix_runs=2), REPO, "backend-dev", {f"{key}:k"}),
                             d.resolve_policy(cfg(fix_runs=2), REPO, "backend-dev", set()), key)
        self.assertEqual(d.resolve_policy(routing, REPO, "backend-dev", {"harness:k"})["harness"], "kiro")

    def test_check_refuses_a_bad_harness_label(self):
        for label in ("claude", "Claude", "local", "none", "", "a b", "a:b", 1, None):
            routing = cfg()
            routing["harnesses"]["kiro"]["label"] = label
            with self.assertRaises(ValueError, msg=repr(label)):
                d.check_routing(routing)
        routing = cfg()
        routing["harnesses"]["kiro"]["label"] = routing["harnesses"]["claude"]["label"] = "k"
        with self.assertRaises(ValueError):
            d.check_routing(routing)
        routing["harnesses"]["claude"]["label"] = "claude"
        d.check_routing(routing)

    def test_escalate_label_names_one_harness_with_the_policy_fix_runs(self):
        policy = d.resolve_policy(cfg(fix_runs=2), REPO, "backend-dev", {"escalate:claude"})
        self.assertEqual(d.tiers(policy), [("local", 2), ("claude", 2)])

    def test_model_layers_apply_in_order(self):
        routing = cfg(model="d", roles={"backend-dev": {"model": "dr"}})
        routing["harnesses"]["local"]["model"] = "h"
        self.assertEqual(d.model_for(routing, d.resolve_policy(routing, "x/y", "frontend-dev", set()), "local"), "d")
        self.assertEqual(d.model_for(routing, d.resolve_policy(routing, "x/y", "backend-dev", set()), "local"), "dr")
        routing["projects"][REPO].update({"model": "p", "roles": {"backend-dev": {"model": "pr"}}})
        policy = d.resolve_policy(routing, REPO, "backend-dev", set())
        self.assertEqual(d.model_for(routing, policy, "local"), "pr")
        policy = d.resolve_policy(routing, REPO, "frontend-dev", set())
        self.assertEqual(d.model_for(routing, policy, "local"), "p")
        self.assertIsNone(d.model_for({}, d.resolve_policy({}, REPO, "x", set()), "local"))
        self.assertEqual(d.model_for(routing, {}, "local"), "h")

    def test_model_label_wins_and_a_fix_run_recomputes_it(self):
        routing = cfg(model="d", escalation=[{"harness": "claude", "fix_runs": 1}])
        routing["harnesses"]["local"]["models"] = ["d", "big"]
        routing["harnesses"]["kiro"]["models"] = ["d", "big"]
        routing["harnesses"]["claude"]["models"] = ["d"]
        labels = {"model:big"}
        # first dev run on local
        policy = d.resolve_policy(routing, REPO, "backend-dev", labels)
        self.assertEqual(d.model_for(routing, policy, "local"), "big")
        # a fix run starts later: the policy is resolved again from the labels, and the
        # harness the fix route picks decides whether the label's model still holds
        policy = d.resolve_policy(routing, REPO, "backend-dev", labels)
        name, _, _ = d.fix_route(policy, {"local": 3})
        self.assertEqual(name, "claude")
        self.assertEqual(d.model_for(routing, policy, name, d.step_model(policy, name)), "d")
        # the label removed between runs: back to the layers
        policy = d.resolve_policy(routing, REPO, "backend-dev", set())
        self.assertEqual(d.model_for(routing, policy, "local"), "d")

    def test_a_model_the_harness_does_not_accept_is_ignored(self):
        routing = cfg(model="d")
        routing["harnesses"]["local"]["models"] = ["d", "small"]
        routing["harnesses"]["kiro"]["models"] = ["other"]
        routing["harnesses"]["kiro"]["model"] = "other"
        routing["harnesses"]["claude"]["models"] = ["d"]
        routing["projects"][REPO]["model"] = "nope"
        policy = d.resolve_policy(routing, REPO, "backend-dev", {"model:small"})
        self.assertEqual(d.model_for(routing, policy, "local"), "small")
        self.assertEqual(d.model_for(routing, policy, "kiro"), "other")
        policy = d.resolve_policy(routing, REPO, "backend-dev", {"model:unlisted"})
        self.assertNotIn("unlisted", policy["model_layers"])
        self.assertEqual(d.model_for(routing, policy, "local"), "d")

    def test_escalation_entry_carries_its_own_model(self):
        routing = cfg(model="d", escalation=[{"harness": "claude", "model": "opus"}])
        routing["harnesses"]["claude"]["models"] = ["opus", "d"]
        policy = d.resolve_policy(routing, REPO, "backend-dev", set())
        self.assertEqual(d.model_for(routing, policy, "claude", d.step_model(policy, "claude")), "opus")
        routing["harnesses"]["claude"]["models"] = ["d"]
        self.assertEqual(d.model_for(routing, policy, "claude", d.step_model(policy, "claude")), "d")

    def test_no_model_keys_leaves_the_policy_unchanged(self):
        policy = d.resolve_policy(cfg(), REPO, "backend-dev", {"approval:human"})
        self.assertEqual(set(policy), set(d.BUILTIN_POLICY))
        self.assertIsNone(d.model_for(cfg(), policy, "local"))

    def test_example_routing_file(self):
        d.check_routing(ROUTING)
        dev = d.resolve_policy(ROUTING, REPO, "backend-dev", set())
        self.assertEqual(d.tiers(dev), [("local", 3), ("kiro", 3)])
        self.assertEqual(dev["fallback"]["to"], ["local"])
        spec = d.resolve_policy(ROUTING, REPO, "spec-author", set())
        self.assertEqual((spec["harness"], spec["review"], spec["merge"]), ("kiro", False, "auto"))
        self.assertEqual(d.tiers(spec), [("kiro", 3)])

    def test_example_routing_file_uses_model_keys(self):
        d.check_routing(ROUTING)
        self.assertIn("models", ROUTING["harnesses"]["kiro"])
        self.assertIn("model", ROUTING["defaults"]["roles"]["spec-author"])
        self.assertEqual(ROUTING["harnesses"]["local"]["models"], [])  # local takes no model from a layer or label
        self.assertTrue(any("model" in s for s in ROUTING["defaults"]["escalation"]))


class FixRoute(unittest.TestCase):
    POLICY = {"harness": "local", "fix_runs": 3,
              "escalation": [{"harness": "kiro", "fix_runs": 2}, {"harness": "local"}, {"harness": "claude", "fix_runs": 1}]}

    def test_a_harness_is_tried_once(self):
        self.assertEqual(d.tiers(self.POLICY), [("local", 3), ("kiro", 2), ("claude", 1)])

    def test_attempts_walk_the_chain(self):
        used = [{}, {"local": 2}, {"local": 3}, {"local": 3, "kiro": 1}, {"local": 3, "kiro": 2},
                {"local": 3, "kiro": 2, "claude": 1}]
        got = [d.fix_route(self.POLICY, u) for u in used]
        self.assertEqual([g[0] for g in got], ["local", "local", "kiro", "kiro", "claude", "claude"])
        self.assertEqual([g[2] for g in got], [False] * 5 + [True])

    def test_a_harness_brought_in_by_a_label_gets_its_full_share(self):
        policy = {"harness": "kiro", "fix_runs": 3, "escalation": []}
        self.assertEqual(d.fix_route(policy, {"local": 3}), ("kiro", 0, False))
        self.assertEqual(d.fix_route(policy, {"local": 3, "kiro": 3}), ("kiro", 0, True))

    def test_attempts_are_counted_for_the_harness_they_were_for(self):
        comments = [marker_comment({"kind": "dev", "task_id": "a", "fix": True}),
                    marker_comment({"kind": "dev", "task_id": "b", "fix": True, "crew": "local", "tier": "kiro"}),
                    marker_comment({"kind": "dev", "task_id": "c", "fix": True, "crew": "kiro"}),
                    marker_comment({"kind": "dev-result", "task_id": "c", "commits": False})]
        self.assertEqual(d.fix_attempts_by(comments), {"local": 1, "kiro": 1})
        self.assertEqual(d.fix_attempts(comments), 2)

    def test_no_escalation_is_used_up_after_fix_runs(self):
        policy = {"harness": "local", "fix_runs": 3, "escalation": []}
        self.assertEqual(d.fix_route(policy, {"local": 2}), ("local", 0, False))
        self.assertEqual(d.fix_route(policy, {"local": 3}), ("local", 0, True))


class Health(unittest.TestCase):
    POLICY = {"fallback": {"after_minutes": 30, "to": ["claude", "local"]}}

    def test_unknown_health_means_up_and_no_fallback(self):
        self.assertEqual(d.effective_harness("kiro", self.POLICY, {}, NOW), "kiro")

    def test_declared_down_falls_back_at_once_to_the_first_that_is_up(self):
        health = {"kiro": beat(0, down_for=40), "claude": beat(20), "local": beat(1)}
        self.assertEqual(d.effective_harness("kiro", self.POLICY, health, NOW), "local")

    def test_silence_falls_back_only_after_the_grace(self):
        health = {"kiro": beat(25), "local": beat(1)}
        self.assertEqual(d.effective_harness("kiro", self.POLICY, health, NOW), "kiro")
        health["kiro"] = beat(31)
        self.assertEqual(d.effective_harness("kiro", self.POLICY, health, NOW), "local")

    def test_a_crew_that_never_reported_is_down(self):
        self.assertEqual(d.effective_harness("kiro", self.POLICY, {"local": beat(1)}, NOW), "local")

    def test_no_fallback_waits_on_the_same_harness(self):
        policy = {"fallback": {"after_minutes": 30, "to": []}}
        self.assertEqual(d.effective_harness("kiro", policy, {"kiro": beat(0, 40), "local": beat()}, NOW), "kiro")

    def test_heartbeat_round_trip(self):
        body = d.heartbeat_body("kiro", NOW, NOW + timedelta(minutes=60))
        health = d.parse_health([{"body": body, "_trusted": True, "id": 7},
                                 {"body": d.heartbeat_body("evil", NOW, None), "_trusted": False}])
        self.assertEqual(set(health), {"kiro"})
        self.assertEqual(health["kiro"], {"at": NOW, "down_until": NOW + timedelta(minutes=60), "comment_id": 7})

    def test_unavailable_errors(self):
        self.assertTrue(d.harness_unavailable({"error": "You have hit your usage limit"}))
        self.assertTrue(d.harness_unavailable(
            {"task_details": [{"status": "failed", "error": "429 Too Many Requests"}]}))
        self.assertFalse(d.harness_unavailable({"error": "test failed"}))
        # The agent's own output is not the harness speaking.
        self.assertFalse(d.harness_unavailable({"error": "assertion failed at src/api.rs:1429"}))
        self.assertFalse(d.harness_unavailable(
            {"task_details": [{"status": "failed", "error": "check failed",
                               "result": "test rate limit exceeded ... FAILED"}]}))
        self.assertFalse(d.harness_unavailable(None))

    def test_claude_rate_limit_error_kind(self):
        bare = "Claude Code returned an error result: {'errorKind': 'rate_limit'}"
        self.assertTrue(d.harness_unavailable({"error": bare}))
        self.assertTrue(d.harness_unavailable({"error": '{"errorKind" : "rate_limit"}'}))
        full = ("Claude Code returned an error result: {'errorKind':'rate_limit', "
                "'rateLimit': {'status': 'rejected'}}")
        self.assertTrue(d.harness_unavailable(
            {"task_details": [{"status": "failed", "error": full}]}))

    def test_rate_limit_mentions_are_not_the_harness(self):
        for text in ("tests/test_rate_limit.py failed", "error in rate_limit.py", "test_rate_limit failed"):
            self.assertFalse(d.harness_unavailable({"error": text}), text)
            self.assertFalse(d.harness_unavailable(
                {"task_details": [{"status": "failed", "error": text}]}), text)
        # Claude's text in a step's result is the agent's output, not the run error.
        self.assertFalse(d.harness_unavailable(
            {"task_details": [{"status": "failed", "error": "check failed",
                               "result": "{'errorKind': 'rate_limit', 'rateLimit': {'status': 'rejected'}}"}]}))


class Claim(Base):
    def gh(self, *labels):
        return RecGH([issue(1, ["status:ready", "agent:backend-dev", *labels])])

    def claimed(self, gh):
        return bool(gh.has("status", 1))

    def test_only_the_routed_crew_claims(self):
        for me, expected in (("local", True), ("kiro", False)):
            gh = self.gh()
            tick = self.tick(gh, me)
            tick.claim(gh.issue_list, [])
            self.assertEqual(self.claimed(gh), expected, me)

    def test_harness_label_moves_the_ticket(self):
        for me, expected in (("local", False), ("kiro", True)):
            gh = self.gh("harness:kiro")
            tick = self.tick(gh, me)
            tick.claim(gh.issue_list, [])
            self.assertEqual(self.claimed(gh), expected, me)

    def test_claim_marker_names_the_crew_and_agent_name_is_used(self):
        gh = self.gh("harness:kiro")
        tick = self.tick(gh, "kiro")
        with mock.patch.object(d, "AGENT_NAME", "{project}-{role}"):
            tick.claim(gh.issue_list, [])
        self.assertEqual(tick.crew.start.call_args.kwargs["agent"], "oxidize-backend-dev")
        marker = d.latest_marker([{"body": gh.has("comment", 1)[0][2]}], "dev")
        self.assertEqual((marker["crew"], marker["role"]), ("kiro", "backend-dev"))

    def test_fallback_crew_claims_when_the_routed_one_is_down(self):
        routing = cfg(harness="kiro", fallback={"after_minutes": 30, "to": ["local"]})
        health = {"kiro": beat(0, down_for=50), "local": beat()}
        gh = self.gh()
        tick = self.tick(gh, "local", routing, health)
        tick.claim(gh.issue_list, [])
        self.assertTrue(self.claimed(gh))
        self.assertIn("`kiro` is unavailable", gh.has("comment", 1)[0][2])

    def test_fallback_none_waits_and_tells_the_owner_once(self):
        routing = cfg(harness="kiro", fallback={"after_minutes": 30, "to": ["local"]})
        health = {"kiro": beat(0, down_for=50), "local": beat()}
        gh = self.gh("fallback:none")
        tick = self.tick(gh, "local", routing, health)
        tick.claim(gh.issue_list, [])
        self.assertFalse(self.claimed(gh))
        self.assertEqual(len(self.notes), 1)
        self.assertIn("waiting for harness kiro", self.notes[0])
        gh.comments_by[1] = [{"body": gh.has("comment", 1)[0][2], "_trusted": True}]
        tick.claim(gh.issue_list, [])
        self.assertEqual(len(self.notes), 1)

    def test_another_crews_run_does_not_use_this_crews_slot(self):
        busy = issue(2, ["status:in-progress", "agent:frontend-dev"])
        gh = RecGH([issue(1, ["status:ready", "agent:backend-dev"]), busy])
        tick = self.tick(gh, "local")
        tick.owned = {2: "kiro"}
        tick.claim(gh.issue_list, [])
        self.assertTrue(self.claimed(gh))
        gh2 = RecGH([issue(1, ["status:ready", "agent:backend-dev"]), busy])
        tick2 = self.tick(gh2, "local")
        tick2.owned = {2: "local"}
        tick2.claim(gh2.issue_list, [])
        self.assertFalse(self.claimed(gh2))


class Races(Base):
    """The tick's list is seconds old: look again before starting on an item."""

    def test_claim_backs_off_when_another_crew_just_took_the_issue(self):
        gh = RecGH([issue(1, ["status:ready", "agent:backend-dev"])])
        gh.issue_labels = {1: ["status:in-progress"]}
        tick = self.tick(gh, "local")
        tick.claim(gh.issue_list, [])
        self.assertFalse(tick.crew.start.called)
        self.assertFalse(gh.has("status", 1))

    def test_fix_backs_off_when_another_crew_just_started_one(self):
        gh = RecGH([issue(101, ["status:in-review", "agent:backend-dev"])])
        gh.issue_labels = {101: ["status:in-progress"]}
        tick = self.tick(gh, "local")
        tick.start_fixes([pr_item(1, "status:changes-requested", "agent:backend-dev")], gh.issue_list)
        self.assertFalse(tick.crew.start.called)

    def test_review_backs_off_when_another_crew_just_started_one(self):
        gh = RecGH()
        gh.issue_labels = {1: ["status:qa-running"]}
        tick = self.tick(gh, "local")
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(d, "QA_CLONE", Path(tmp)):
            tick.start_qa([pr_item(1, "needs-qa", "agent:backend-dev")], [])
        self.assertFalse(tick.crew.start.called)

    def test_a_pr_merged_meanwhile_is_left_alone(self):
        gh = RecGH()
        gh.call = lambda method, path, body=None: gh.events.append((method, path)) or {
            **fake_pr(1), "state": "closed"}
        self.tick(gh, "local").merge_ready([pr_item(1, "status:qa-passed", "agent:backend-dev")])
        self.assertFalse([e for e in gh.events if e[0] == "PUT"])
        self.assertFalse(gh.has("status"))

    def test_a_crew_back_from_silence_sits_out_one_tick(self):
        self.assertFalse(d.rejoining(None, NOW))
        self.assertTrue(d.rejoining({"previous_at": None}, NOW))
        self.assertTrue(d.rejoining({"previous_at": NOW - timedelta(minutes=11)}, NOW))
        self.assertFalse(d.rejoining({"previous_at": NOW - timedelta(minutes=4)}, NOW))


class StartMarkerOrder(Base):
    """A start writes its run marker before any label names the run."""

    def assert_marker_first(self, gh, kind, n, expected_writes):
        markers = [e for e in gh.events if e[0] == "comment" and e[1] == n
                   and d.latest_marker([{"body": e[2]}], kind)]
        self.assertEqual(len(markers), 1, gh.events)
        writes = [e for e in gh.events
                  if e[0] in ("status", "label+", "label-")
                  or (e[0] == "POST" and e[1].endswith("/assignees"))]
        self.assertEqual(writes, expected_writes, gh.events)
        marker_at = gh.events.index(markers[0])
        for write in writes:
            self.assertLess(marker_at, gh.events.index(write), gh.events)

    def test_claim_marker_precedes_the_assignee_and_status(self):
        gh = RecGH([issue(1, ["status:ready", "agent:backend-dev"])])
        tick = self.tick(gh, "local")
        self.assertTrue(tick.claim(gh.issue_list, []))
        self.assert_marker_first(gh, "dev", 1, [
            ("POST", "/issues/1/assignees"),
            ("status", 1, "status:in-progress", ("status:ready",)),
        ])

    def test_fix_marker_precedes_both_status_changes(self):
        gh = RecGH([issue(101, ["status:in-review", "agent:backend-dev"])])
        tick = self.tick(gh, "local")
        prs = [pr_item(1, "status:changes-requested", "agent:backend-dev")]
        self.assertTrue(tick.start_fixes(prs, gh.issue_list))
        self.assert_marker_first(gh, "dev", 101, [
            ("label-", 1, "status:changes-requested"),
            ("status", 101, "status:in-progress", ("status:in-review",)),
        ])

    def test_qa_marker_precedes_the_qa_running_label(self):
        gh = RecGH()
        tick = self.tick(gh, "local")
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(d, "QA_CLONE", Path(tmp)):
            self.assertTrue(tick.start_qa([pr_item(1, "needs-qa", "agent:backend-dev")], []))
        self.assert_marker_first(gh, "qa", 1, [("label+", 1, ("status:qa-running",))])


class Recovery(Base):
    """Only the Crew routing gives a markerless item recovers it, once."""

    def qa_pr(self):
        return [pr_item(1, "status:qa-running", "agent:backend-dev")]

    def writes(self, gh):
        return [e for e in gh.events if e[0] != "GET"]

    def retain_notice(self, gh, n):
        gh.comments_by[n] = [{"body": gh.has("comment", n)[0][2], "_trusted": True}]

    def test_only_the_crew_the_issue_is_routed_to_recovers_it(self):
        for me, expected in (("local", True), ("kiro", False)):
            with self.subTest(me=me):
                gh = RecGH([issue(7, ["status:in-progress", "agent:backend-dev"])])
                tick = self.tick(gh, me)
                tick.recover(gh.issue_list, [])
                self.assertEqual(bool(gh.has("comment", 7)), expected)
                self.assertEqual(bool(gh.has("status", 7)), expected)
                if not expected:
                    self.assertEqual(gh.events, [])

    def test_only_the_qa_reviewer_recovers_a_qa_running_pr(self):
        routing = cfg(harness="local", reviewer="claude")
        for me, expected in (("local", False), ("claude", True), ("kiro", False)):
            with self.subTest(me=me):
                gh = RecGH([issue(101, ["status:in-review", "agent:backend-dev"])])
                tick = self.tick(gh, me, routing)
                tick.recover([], self.qa_pr())
                self.assertEqual(bool(gh.has("comment", 1)), expected)
                self.assertEqual(bool(gh.has("status", 1)), expected)
                if not expected:
                    self.assertEqual(self.writes(gh), [])

    def test_an_existing_dev_marker_leaves_the_issue_untouched(self):
        gh = RecGH([issue(7, ["status:in-progress", "agent:backend-dev"])])
        gh.comments_by[7] = [marker_comment(
            {"kind": "dev", "task_id": "t1", "role": "backend-dev", "crew": "local"})]
        tick = self.tick(gh, "local")
        tick.recover(gh.issue_list, [])
        self.assertEqual(gh.events, [])

    def test_a_current_head_qa_marker_leaves_the_pr_untouched(self):
        gh = RecGH([issue(101, ["status:in-review", "agent:backend-dev"])])
        gh.comments_by[1] = [marker_comment(
            {"kind": "qa", "task_id": "q1", "sha": "sha1", "crew": "local"})]
        tick = self.tick(gh, "local")
        tick.recover([], self.qa_pr())
        self.assertEqual(self.writes(gh), [])

    def test_repeated_issue_recovery_keeps_one_notice(self):
        gh = RecGH([issue(7, ["status:in-progress", "agent:backend-dev"])])
        tick = self.tick(gh, "local")
        tick.recover(gh.issue_list, [])
        self.assertEqual(len(gh.has("comment", 7)), 1)
        self.retain_notice(gh, 7)
        for _ in range(2):
            gh.events.clear()
            tick.recover(gh.issue_list, [])
            self.assertEqual(gh.has("comment", 7), [])
            self.assertEqual(gh.has("status", 7),
                             [("status", 7, "status:ready", ("status:in-progress",))])

    def test_repeated_qa_recovery_keeps_one_notice(self):
        gh = RecGH([issue(101, ["status:in-review", "agent:backend-dev"])])
        tick = self.tick(gh, "local")
        tick.recover([], self.qa_pr())
        self.assertEqual(len(gh.has("comment", 1)), 1)
        self.retain_notice(gh, 1)
        for _ in range(2):
            gh.events.clear()
            tick.recover([], self.qa_pr())
            self.assertEqual(gh.has("comment", 1), [])
            self.assertEqual(gh.has("status", 1),
                             [("status", 1, "needs-qa", ("status:qa-running",))])


class FinishRuns(Base):
    def test_a_crew_leaves_another_crews_dev_run_alone(self):
        gh = RecGH([issue(1, ["status:in-progress", "agent:backend-dev"])])
        gh.comments_by[1] = [marker_comment({"kind": "dev", "task_id": "t1", "role": "backend-dev", "crew": "kiro"})]
        tick = self.tick(gh, "local")
        tick.finish_dev_runs(gh.issue_list, [], {})  # the run is unknown here: it is kiro's
        self.assertEqual(gh.events, [])
        self.assertEqual(tick.owned, {1: "kiro"})

    def test_a_marker_without_a_crew_is_the_local_crews(self):
        gh = RecGH([issue(1, ["status:in-progress", "agent:backend-dev"])])
        gh.comments_by[1] = [marker_comment({"kind": "dev", "task_id": "t1", "role": "backend-dev"})]
        self.tick(gh, "kiro").finish_dev_runs(gh.issue_list, [], {})
        self.assertEqual(gh.events, [])
        gh.events.clear()
        self.tick(gh, "local").finish_dev_runs(gh.issue_list, [], {})
        self.assertTrue(gh.has("status", 1))  # blocked: local does not know the run

    def test_out_of_credits_queues_the_ticket_again_and_stands_down(self):
        gh = RecGH([issue(1, ["status:in-progress", "agent:backend-dev"])])
        gh.comments_by[1] = [marker_comment({"kind": "dev", "task_id": "t1", "role": "backend-dev", "crew": "kiro"})]
        tick = self.tick(gh, "kiro")
        runs = {"t1": {"status": "failed", "error": "usage limit reached"}}
        tick.finish_dev_runs(gh.issue_list, [], runs)
        self.assertEqual(gh.has("status", 1), [("status", 1, "status:ready", ("status:in-progress",))])
        self.assertTrue(tick.stand_down)

    def test_out_of_credits_fix_run_is_not_an_attempt(self):
        gh = RecGH([issue(101, ["status:in-progress", "agent:backend-dev"])])
        gh.comments_by[101] = [marker_comment(
            {"kind": "dev", "task_id": "t1", "role": "backend-dev", "crew": "kiro", "fix": True})]
        tick = self.tick(gh, "kiro")
        tick.finish_dev_runs(gh.issue_list, [pr_item(1)], {"t1": {"status": "failed", "error": "quota exceeded"}})
        self.assertIn(("label+", 1, ("status:changes-requested",)), gh.events)
        posted = gh.comments_by[101] + [{"body": gh.has("comment", 101)[0][2], "_trusted": True}]
        self.assertEqual(d.fix_attempts(posted), 0)

    def test_a_crew_leaves_another_crews_review_alone(self):
        gh = RecGH()
        gh.comments_by[1] = [marker_comment({"kind": "qa", "task_id": "q1", "sha": "sha1", "crew": "claude"})]
        tick = self.tick(gh, "local")
        tick.finish_qa_runs([pr_item(1, "status:qa-running")], {})
        self.assertEqual(gh.events, [])


class Notes(Base):
    HEALTH = {"local": None, "claude": None}

    def health(self, **kw):
        return {"local": beat(), "claude": beat(), **kw}

    def test_requeue_for_an_unavailable_harness_is_capped(self):
        gh = RecGH([issue(1, ["status:in-progress", "agent:backend-dev"])])
        gh.comments_by[1] = [marker_comment({"kind": "unavailable", "harness": "kiro"})] * d.MAX_UNAVAILABLE_REQUEUES \
            + [marker_comment({"kind": "dev", "task_id": "t1", "role": "backend-dev", "crew": "kiro"})]
        tick = self.tick(gh, "kiro")
        tick.finish_dev_runs(gh.issue_list, [], {"t1": {"status": "failed", "error": "usage limit reached"}})
        self.assertEqual(gh.has("status", 1), [("status", 1, "status:blocked", ("status:in-progress",))])
        self.assertFalse(tick.stand_down)

    def test_a_run_on_a_silent_crew_is_reported_once_by_one_crew(self):
        def run_as(me):
            gh = RecGH([issue(1, ["status:in-progress", "agent:backend-dev"])])
            gh.comments_by[1] = [marker_comment({"kind": "dev", "task_id": "t1", "role": "backend-dev", "crew": "kiro"})]
            tick = self.tick(gh, me, health=self.health(kiro=beat(45)))
            tick.finish_dev_runs(gh.issue_list, [], {})
            return gh, tick
        gh, tick = run_as("claude")  # first by name among the Crews that are up
        self.assertEqual(len(gh.has("comment", 1)), 1)
        self.assertIn("has a run on kiro", self.notes[0])
        gh.comments_by[1].append({"body": gh.has("comment", 1)[0][2], "_trusted": True})
        gh.events.clear()
        tick.finish_dev_runs(gh.issue_list, [], {})
        self.assertFalse(gh.has("comment", 1))
        self.assertFalse(run_as("local")[0].has("comment", 1))

    def test_a_crew_standing_down_for_credits_is_not_stranded(self):
        gh = RecGH([issue(1, ["status:in-progress", "agent:backend-dev"])])
        gh.comments_by[1] = [marker_comment({"kind": "dev", "task_id": "t1", "role": "backend-dev", "crew": "kiro"})]
        self.tick(gh, "claude", health=self.health(kiro=beat(1, down_for=50))).finish_dev_runs(gh.issue_list, [], {})
        self.assertEqual(gh.events, [])

    def test_a_pr_waiting_for_a_reviewer_that_is_down_is_reported(self):
        routing = cfg(reviewer="kiro", fallback={"after_minutes": 30, "to": []})
        gh = RecGH()
        tick = self.tick(gh, "claude", routing, self.health(kiro=beat(45)))
        tick.note_waiting([], [pr_item(1, "needs-qa", "agent:backend-dev")])
        self.assertEqual(len(gh.has("comment", 1)), 1)
        self.assertIn("waiting for harness kiro", self.notes[0])

    def test_merge_refused_because_another_crew_merged_is_not_a_block(self):
        gh = RecGH(merge_error="GitHub PUT /pulls/1/merge -> 405: already merged")
        calls = []

        def call(method, path, body=None):
            calls.append(method)
            if method == "PUT":
                raise RuntimeError(gh.merge_error)
            return {**fake_pr(1), "state": "open" if calls.count("GET") < 2 else "closed",
                    "merged": calls.count("GET") >= 2}
        gh.call = call
        self.tick(gh, "local").merge_ready([pr_item(1, "status:qa-passed", "agent:backend-dev")])
        self.assertFalse(gh.has("status"))

    def test_a_closed_issues_labels_still_decide_for_its_pr(self):
        gh = RecGH()
        gh.issue_labels = {101: ["agent:backend-dev", "approval:human"]}
        self.tick(gh, "local").merge_ready([pr_item(1, "status:qa-passed", "agent:backend-dev")])
        self.assertFalse([e for e in gh.events if e[0] == "PUT"])


class Fixes(Base):
    ROUTING = cfg(harness="local", fix_runs=3, escalation=[{"harness": "kiro", "fix_runs": 2}])

    def setup(self, attempts):
        gh = RecGH([issue(101, ["status:in-review", "agent:backend-dev"])])
        gh.comments_by[101] = [marker_comment({"kind": "dev", "task_id": f"f{i}", "role": "backend-dev", "fix": True,
                                               "tier": "local" if i < 3 else "kiro"})
                               for i in range(attempts)]
        if attempts > 3:
            gh.comments_by[1] = [marker_comment({"kind": "escalated", "to": "kiro"})]
        return gh, [pr_item(1, "status:changes-requested", "agent:backend-dev")]

    def started(self, me, attempts):
        gh, prs = self.setup(attempts)
        tick = self.tick(gh, me, self.ROUTING)
        tick.start_fixes(prs, gh.issue_list)
        return gh, tick

    def test_first_fix_runs_stay_on_the_first_harness(self):
        gh, tick = self.started("local", 2)
        self.assertTrue(tick.crew.start.called)
        self.assertFalse(self.started("kiro", 2)[1].crew.start.called)

    def test_after_the_fix_runs_the_next_harness_takes_it(self):
        gh, tick = self.started("kiro", 3)
        self.assertTrue(tick.crew.start.called)
        self.assertIn("Escalated to `kiro`", " ".join(c[2] for c in gh.has("comment", 1)))
        self.assertEqual(self.notes, ["oxidize #101 escalated from local to kiro"])
        marker = d.latest_marker([{"body": gh.has("comment", 101)[0][2]}], "dev")
        self.assertEqual((marker["crew"], marker["tier"], marker["fix"]), ("kiro", "kiro", True))
        local_gh, local = self.started("local", 3)
        self.assertFalse(local.crew.start.called)
        self.assertEqual(local_gh.events, [])

    def test_escalation_is_announced_once(self):
        gh, tick = self.started("kiro", 4)
        self.assertTrue(tick.crew.start.called)
        self.assertEqual(self.notes, [])

    def test_the_last_harness_asks_a_human_when_the_chain_is_used_up(self):
        gh, tick = self.started("kiro", 5)
        self.assertFalse(tick.crew.start.called)
        self.assertIn(("status", 1, "status:blocked", ("status:changes-requested",)), gh.events)
        self.assertIn("tried `local`, then `kiro`", gh.has("comment", 1)[0][2])
        self.assertEqual(self.started("local", 5)[0].events, [])

    def test_escalate_none_label_keeps_the_ticket_from_the_paid_harness(self):
        gh, prs = self.setup(3)
        gh.issue_list[0]["labels"].append({"name": "escalate:none"})
        tick = self.tick(gh, "local", self.ROUTING)
        tick.start_fixes(prs, gh.issue_list)
        self.assertFalse(tick.crew.start.called)
        self.assertIn(("status", 101, "status:blocked", ("status:in-review",)), gh.events)

    def test_escalated_fix_falls_back_when_the_paid_harness_is_down(self):
        routing = cfg(harness="local", fix_runs=3, escalation=[{"harness": "kiro", "fix_runs": 2}],
                      fallback={"after_minutes": 30, "to": ["local"]})
        gh, prs = self.setup(3)
        tick = self.tick(gh, "local", routing, {"local": beat()})
        tick.start_fixes(prs, gh.issue_list)
        self.assertTrue(tick.crew.start.called)
        marker = d.latest_marker([{"body": gh.has("comment", 101)[0][2]}], "dev")
        self.assertEqual((marker["crew"], marker["tier"]), ("local", "kiro"))  # counts for kiro


class Review(Base):
    def prs(self, *labels):
        return [pr_item(1, "needs-qa", "agent:backend-dev", *labels)]

    def test_only_the_reviewer_crew_starts_the_review(self):
        routing = cfg(reviewer="claude")
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(d, "QA_CLONE", Path(tmp)):
            for me, expected in (("local", False), ("claude", True)):
                gh = RecGH()
                tick = self.tick(gh, me, routing)
                tick.start_qa(self.prs(), [])
                self.assertEqual(tick.crew.start.called, expected, me)
            marker = d.latest_marker([{"body": gh.has("comment", 1)[0][2]}], "qa")
            self.assertEqual(marker["crew"], "claude")

    def test_approval_auto_approves_on_green_checks_without_a_run(self):
        gh = RecGH()
        tick = self.tick(gh, "local")
        tick.start_qa(self.prs("approval:auto"), [])
        self.assertFalse(tick.crew.start.called)
        self.assertIn(("status", 1, "status:qa-passed", ("needs-qa",)), gh.events)
        marker = d.latest_marker([{"body": gh.has("comment", 1)[0][2]}], "qa")
        self.assertEqual((marker["sha"], marker["skipped"]), ("sha1", True))

    def test_no_review_pr_is_seen_through_by_the_work_harness(self):
        routing = cfg(roles={"spec-author": {"harness": "kiro", "review": False}})
        d.activate(REPO, {**PROJECT, "role_names": ["backend-dev", "spec-author"]})
        self.addCleanup(d.activate, REPO, PROJECT)
        prs = [pr_item(1, "needs-qa", "agent:spec-author")]
        local_gh, kiro_gh = RecGH(), RecGH()
        local_gh.pr_role = kiro_gh.pr_role = "spec-author"  # issue #101 is a spec-author ticket
        local = self.tick(local_gh, "local", routing)
        local.start_qa(prs, [])
        self.assertEqual([e for e in local.gh.events if e[0] != "GET"], [])
        kiro = self.tick(kiro_gh, "kiro", routing)
        kiro.start_qa(prs, [])
        self.assertTrue(kiro.gh.has("status", 1))

    def test_ci_failure_still_goes_back_to_the_agent_without_review(self):
        gh = RecGH(failed=[{"name": "CI OK", "annotations": "boom", "logs": "log"}])
        tick = self.tick(gh, "local")
        tick.start_qa(self.prs("approval:auto"), [])
        self.assertIn(("status", 1, "status:changes-requested", ("needs-qa",)), gh.events)


class Merge(Base):
    def test_exactly_one_crew_merges(self):
        prs = [pr_item(1, "status:qa-passed", "agent:backend-dev")]
        for me, expected in (("local", True), ("kiro", False)):
            gh = RecGH()
            self.tick(gh, me).merge_ready(prs)
            self.assertEqual(bool([e for e in gh.events if e[0] == "PUT"]), expected, me)

    def test_approval_human_announces_instead_of_merging(self):
        gh = RecGH()
        self.tick(gh, "local").merge_ready([pr_item(1, "status:qa-passed", "agent:backend-dev", "approval:human")])
        self.assertFalse([e for e in gh.events if e[0] == "PUT"])
        self.assertEqual(self.notes, ["oxidize PR #1 is ready to merge: PR 1"])

    def test_issue_labels_decide_for_the_pr(self):
        gh = RecGH()
        tick = self.tick(gh, "local")
        tick.issue_map = {101: issue(101, ["agent:backend-dev", "approval:human"])}
        tick.merge_ready([pr_item(1, "status:qa-passed", "agent:backend-dev")])
        self.assertFalse([e for e in gh.events if e[0] == "PUT"])


class SpecAuthor(unittest.TestCase):
    def test_spec_role_gets_the_spec_writing_run(self):
        d.activate(REPO, PROJECT)
        spec = d.dev_spec({"number": 9, "title": "Add budgets", "body": "I want budgets"}, "spec-author",
                          paths=[".kiro/specs/**"])
        self.assertIn("`requirements.md`, `design.md`, `tasks.md`", spec)
        self.assertIn("Write no product code", spec)
        self.assertIn("`.kiro/specs/**`", spec)
        self.assertIn("I want budgets", spec)
        self.assertNotIn("Implement GitHub issue", spec)


class Projects(unittest.TestCase):
    def test_activate_sets_the_project(self):
        d.activate("acme/shop", {"required_checks": ["build"], "targeted_checks": "`go test ./x`"})
        self.addCleanup(d.activate, REPO, PROJECT)
        self.assertEqual((d.NAME, d.REPO, d.MARKER), ("shop", "acme/shop", "oompah"))
        self.assertEqual(d.DEV_CLONE, d.BASE.parent / "shop-crew" / "dev")
        self.assertEqual((d.REQUIRED_CHECKS, d.CI_CHECK), (("build",), "build"))
        self.assertEqual(d.agent_name("backend-dev"), "shop-backend-dev")
        self.assertIn("shop-crew/dev", d.WORKTREE_RULE)
        self.assertIn("`go test ./x`", d.dev_spec({"number": 1, "title": "t", "body": ""}, "dev", paths=[]))
        self.assertEqual(d.latest_marker([{"body": d.make_marker({"kind": "dev"})}])["kind"], "dev")

    def test_render_agent_sets_name_and_model(self):
        d.activate("acme/shop", {})
        self.addCleanup(d.activate, REPO, PROJECT)
        out = json.loads(d.render_agent(json.dumps({"name": "qa", "prompt": "p"}), "qa", "sonnet"))
        self.assertEqual(out, {"name": "shop-qa", "prompt": "p", "model": "sonnet"})


class RoutingFile(unittest.TestCase):
    def control(self, content=None, error=None):
        gh = mock.Mock()
        gh.r.side_effect = lambda p: p
        if error:
            gh.call.side_effect = error
        else:
            gh.call.return_value = {"content": base64.b64encode(json.dumps(content).encode()).decode()}
        return gh

    def test_check_names_the_unknown_harness(self):
        bad = cfg(escalation=[{"harness": "gpt"}])
        with self.assertRaisesRegex(ValueError, "defaults names unknown harness.*gpt"):
            d.check_routing(bad)
        with self.assertRaisesRegex(ValueError, "projects"):
            d.check_routing({"harnesses": {"local": {}}})

    def test_check_refuses_wrong_types(self):
        for bad in ({"fallback": "local"}, {"fallback": {"to": "local"}}, {"fallback": {"after_minutes": None}},
                    {"fix_runs": None}, {"fix_runs": "3"}, {"escalation": [{"harness": "kiro", "fix_runs": "x"}]},
                    {"escalation": "kiro"}, {"review": "yes"}, {"harness": 3}):
            with self.assertRaises(ValueError, msg=bad):
                d.check_routing(cfg(**bad))
        with self.assertRaises(ValueError):
            d.check_routing({**cfg(), "harnesses": {"local": {"max_runs": "2"}}})

    def test_check_refuses_a_bad_max_runs_per_project(self):
        for bad in ("2", 0, 1.5, True):
            routing = cfg()
            routing["harnesses"]["local"] = {"max_runs_per_project": bad}
            with self.assertRaisesRegex(ValueError, r"harnesses\.local\.max_runs_per_project", msg=bad):
                d.check_routing(routing)
        routing = cfg()
        routing["harnesses"]["local"] = {"max_runs": 3, "max_runs_per_project": 2}
        self.assertIs(d.check_routing(routing), routing)

    def test_a_bad_or_unreadable_file_uses_the_last_good_copy(self):
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(d, "BASE", Path(tmp)), \
                mock.patch.object(d, "ROUTING_CACHE", Path(tmp) / "routing.cache.json"):
            with self.assertRaises(RuntimeError):
                d.load_routing(self.control(error=RuntimeError("GitHub GET -> 404")))
            good = cfg(harness="kiro")
            self.assertEqual(d.load_routing(self.control(good)), good)
            said = []
            self.assertEqual(d.load_routing(self.control(cfg(harness="gpt")), said.append), good)
            self.assertEqual(d.load_routing(self.control(error=d.TransientError("503")), said.append), good)
            self.assertEqual(d.load_routing(self.control(cfg(fallback="local")), said.append), good)
            self.assertEqual(d.load_routing(self.control(["not", "an", "object"]), said.append), good)
            self.assertEqual(len(said), 4)

    def test_crew_name_must_be_set(self):
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(d, "CREW_FILE", Path(tmp) / "crew"), \
                mock.patch.dict(d.os.environ, {}, clear=False):
            d.os.environ.pop("OOMPAH_CREW", None)
            with self.assertRaises(RuntimeError):
                d.crew_name()
            (Path(tmp) / "crew").write_text("kiro\n")
            self.assertEqual(d.crew_name(), "kiro")


class TickBudget(unittest.TestCase):
    def test_the_default_is_twenty_seconds(self):
        self.assertEqual(d.TICK_BUDGET_SECS, 20)
        self.assertEqual(d.tick_budget_secs(cfg(), "local"), 20)
        self.assertEqual(d.tick_budget_secs({}, "local"), 20)
        self.assertEqual(d.tick_budget_secs(None, "local"), 20)

    def test_a_harness_can_set_its_own_budget(self):
        routing = cfg()
        routing["harnesses"]["local"]["tick_budget_secs"] = 5
        routing["harnesses"]["kiro"]["tick_budget_secs"] = 90
        self.assertEqual(d.tick_budget_secs(routing, "local"), 5)
        self.assertEqual(d.tick_budget_secs(routing, "kiro"), 90)
        self.assertEqual(d.tick_budget_secs(routing, "claude"), 20)

    def test_check_accepts_whole_seconds_of_at_least_five(self):
        for value in (5, 6, 20, 120):
            routing = cfg()
            routing["harnesses"]["local"]["tick_budget_secs"] = value
            with self.subTest(value=value):
                self.assertIs(d.check_routing(routing), routing)

    def test_check_refuses_bad_budgets(self):
        for bad in ("20", 20.0, None, True, False, 4, 0, -5):
            routing = cfg()
            routing["harnesses"]["local"]["tick_budget_secs"] = bad
            with self.subTest(bad=bad), \
                    self.assertRaisesRegex(ValueError, r"harnesses\.local\.tick_budget_secs"):
                d.check_routing(routing)

    def test_the_example_routing_file_sets_a_valid_budget(self):
        d.check_routing(ROUTING)
        for name, harness in ROUTING["harnesses"].items():
            self.assertEqual(d.tick_budget_secs(ROUTING, name), 20)
            self.assertEqual(harness["tick_budget_secs"], 20)


class ControlRepo(unittest.TestCase):
    def test_the_deployment_repository_must_be_named(self):
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(d, "CONTROL_FILE", Path(tmp) / "control"), \
                mock.patch.dict(d.os.environ, {}, clear=False):
            d.os.environ.pop("OOMPAH_CONTROL_REPO", None)
            with self.assertRaises(RuntimeError):
                d.control_repo()
            (Path(tmp) / "control").write_text("me/deploy\n")
            self.assertEqual(d.control_repo(), "me/deploy")
            (Path(tmp) / "control").write_text("not a repo\n")
            with self.assertRaises(RuntimeError):
                d.control_repo()


class Heartbeat(unittest.TestCase):
    def control(self, comments):
        gh = mock.Mock()
        gh.r.side_effect = lambda p: p
        gh.comments.return_value = comments
        return gh

    ROUTING = {"control": {"status_issue": 1}}

    def test_no_status_issue_means_nothing_is_known(self):
        self.assertEqual(d.sync_heartbeat(self.control([]), {}, "local", NOW, None), {})

    def test_first_beat_is_posted_and_a_fresh_one_is_left_alone(self):
        gh = self.control([])
        health = d.sync_heartbeat(gh, self.ROUTING, "local", NOW, None)
        self.assertEqual(gh.call.call_args.args[:2], ("POST", "/issues/1/comments"))
        self.assertEqual(set(health), {"local"})
        fresh = [{"body": d.heartbeat_body("local", NOW - timedelta(minutes=1), None), "_trusted": True, "id": 5}]
        gh = self.control(fresh)
        d.sync_heartbeat(gh, self.ROUTING, "local", NOW, None)
        gh.call.assert_not_called()

    def test_an_old_beat_or_a_change_of_state_is_patched(self):
        old = [{"body": d.heartbeat_body("local", NOW - timedelta(minutes=5), None), "_trusted": True, "id": 5}]
        gh = self.control(old)
        d.sync_heartbeat(gh, self.ROUTING, "local", NOW, None)
        self.assertEqual(gh.call.call_args.args[:2], ("PATCH", "/issues/comments/5"))
        fresh = [{"body": d.heartbeat_body("local", NOW, None), "_trusted": True, "id": 5}]
        gh = self.control(fresh)
        health = d.sync_heartbeat(gh, self.ROUTING, "local", NOW, NOW + timedelta(minutes=60))
        self.assertIn("standing down", gh.call.call_args.args[2]["body"])
        self.assertEqual(health["local"]["down_until"], NOW + timedelta(minutes=60))

    def test_a_failed_write_keeps_what_was_read(self):
        old = [{"body": d.heartbeat_body("local", NOW - timedelta(minutes=5), None), "_trusted": True, "id": 5},
               {"body": d.heartbeat_body("kiro", NOW, NOW + timedelta(minutes=30)), "_trusted": True, "id": 6}]
        gh = self.control(old)
        gh.call.side_effect = d.TransientError("503")
        health = d.sync_heartbeat(gh, self.ROUTING, "local", NOW, None)
        self.assertEqual(set(health), {"local", "kiro"})
        self.assertEqual(health["kiro"]["down_until"], NOW + timedelta(minutes=30))

    def test_liveness_uses_githubs_time_of_the_last_write(self):
        body = d.heartbeat_body("kiro", NOW - timedelta(hours=2), None)  # this Crew's clock is 2 h slow
        health = d.parse_health([{"body": body, "_trusted": True, "id": 1,
                                  "updated_at": NOW.strftime("%Y-%m-%dT%H:%M:%SZ")}])
        self.assertEqual(health["kiro"]["at"], NOW)

    def test_an_unreadable_status_issue_means_nothing_is_known(self):
        gh = self.control([])
        gh.comments.side_effect = d.TransientError("503")
        self.assertEqual(d.sync_heartbeat(gh, self.ROUTING, "local", NOW, None), {})


class EntryPoint(unittest.TestCase):
    """run(): every project ticks as this Crew; one failing project doesn't stop the rest."""

    def run_it(self, routing, state=None, tick_run=None):
        seen = []

        def fake_run(tick):
            seen.append((d.NAME, tick.me, tick.standing_down, d.MAX_DEV_RUNS))
            if tick_run:
                tick_run(tick)

        ctx = mock.Mock()
        tmp = Path(tempfile.mkdtemp())
        self.addCleanup(__import__("shutil").rmtree, tmp, True)
        self.addCleanup(d.activate, REPO, PROJECT)
        self.state = tmp / "state.json"
        if state:
            self.state.write_text(json.dumps(state))
        patches = [
            mock.patch.dict(d.os.environ, {d.TOKEN_ENV: "tok", "OOMPAH_CREW": "kiro",
                                           "OOMPAH_CONTROL_REPO": "me/deploy"}),
            mock.patch.object(d, "load_routing", lambda control, say: routing),
            mock.patch.object(d, "sync_heartbeat", return_value={}),
            mock.patch.object(d, "STATE_FILE", self.state), mock.patch.object(d, "BASE", tmp),
            mock.patch.object(d, "_now", lambda: NOW), mock.patch.object(d.Tick, "run", fake_run),
            mock.patch.object(d, "MAX_DEV_RUNS", 1),
        ]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        try:
            d.run(ctx)
        except Exception as exc:  # noqa: BLE001
            self.error = exc
        return seen

    def routing(self):
        r = cfg()
        r["harnesses"]["kiro"] = {"max_runs": 2}
        r["projects"] = {"devclef/oxidize": dict(PROJECT), "devclef/off": {"enabled": False},
                         "acme/shop": {}}
        return r

    def test_ticks_each_enabled_project_as_this_crew(self):
        def say(tick):
            tick.say("did something")
        seen = self.run_it(self.routing(), tick_run=say)
        self.assertEqual(seen, [("oxidize", "kiro", False, 2), ("shop", "kiro", False, 2)])

    def test_one_failing_project_does_not_stop_the_next(self):
        def boom(tick):
            if d.NAME == "oxidize":
                raise RuntimeError("clone failed")
        seen = self.run_it(self.routing(), tick_run=boom)
        self.assertEqual([s[0] for s in seen], ["oxidize", "shop"])
        self.assertIn("oxidize: clone failed", str(self.error))

    def test_cooldown_is_kept_across_ticks_and_ends(self):
        later = (NOW + timedelta(minutes=10)).strftime("%Y-%m-%dT%H:%M:%SZ")
        self.assertTrue(all(s[2] for s in self.run_it(self.routing(), {"down_until": later})))
        earlier = (NOW - timedelta(minutes=1)).strftime("%Y-%m-%dT%H:%M:%SZ")
        self.assertFalse(any(s[2] for s in self.run_it(self.routing(), {"down_until": earlier})))

    def test_a_run_out_of_credits_starts_the_cooldown_for_later_projects(self):
        def out(tick):
            if d.NAME == "oxidize":
                tick.stand_down = True
        seen = self.run_it(self.routing(), tick_run=out)
        self.assertEqual([s[2] for s in seen], [False, True])
        until = d.parse_github_time(json.loads(self.state.read_text())["down_until"])
        self.assertEqual(until, NOW + d.COOLDOWN)

    def test_a_run_out_of_credits_on_the_rejoin_tick_still_starts_the_cooldown(self):
        def out(tick):
            tick.stand_down = True
        with mock.patch.object(d, "rejoining", return_value=True):
            seen = self.run_it(self.routing(), tick_run=out)
        self.assertTrue(all(s[2] for s in seen))  # no runs started on the rejoin tick
        self.assertIn("down_until", json.loads(self.state.read_text()))

    def test_a_crew_not_in_the_routing_file_refuses_to_run(self):
        r = self.routing()
        del r["harnesses"]["kiro"]
        self.assertEqual(self.run_it(r), [])
        self.assertIn("does not list", str(self.error))


class ModelCheckAndExplain(unittest.TestCase):
    def routing(self, **defaults):
        routing = cfg(**defaults)
        routing["harnesses"]["claude"]["models"] = ["opus", "sonnet"]
        routing["harnesses"]["kiro"]["models"] = ["auto"]
        routing["harnesses"]["local"]["models"] = ["small"]
        return routing

    def test_check_names_the_key_no_harness_accepts(self):
        with self.assertRaisesRegex(ValueError, r"defaults\.model.*'gpt'.*no harness"):
            d.check_routing(self.routing(model="gpt"))
        bad = self.routing()
        bad["projects"][REPO]["roles"] = {"dev": {"model": "gpt"}}
        with self.assertRaisesRegex(ValueError, rf"projects\.{REPO}\.roles\.dev\.model"):
            d.check_routing(bad)
        with self.assertRaisesRegex(ValueError, r"defaults\.escalation\[0\]\.model"):
            d.check_routing(self.routing(escalation=[{"harness": "claude", "model": "gpt"}]))

    def test_check_rejects_wrong_types_and_accepts_good_models(self):
        for bad in (self.routing(model=3), self.routing(model=""),
                    self.routing(escalation=[{"harness": "claude", "model": 5}])):
            with self.assertRaises(ValueError):
                d.check_routing(bad)
        d.check_routing(self.routing(model="opus", escalation=[{"harness": "claude", "model": "sonnet"}]))

    def run_explain(self, routing, *args):
        import contextlib
        import io
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "routing.json"
            path.write_text(json.dumps(routing))
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                code = d._explain([str(path), REPO, "dev", *args])
        self.assertEqual(code, 0)
        return out.getvalue()

    def test_explain_prints_the_model_beside_each_harness(self):
        routing = self.routing(harness="claude", reviewer="kiro",
                               escalation=[{"harness": "kiro", "fix_runs": 1}])
        text = self.run_explain(routing, "model:opus")
        self.assertIn("claude on opus (first run", text)
        self.assertIn("review:  by kiro", text)  # kiro does not list opus: no model line
        self.assertNotIn("kiro on opus", text)
        routing = self.routing(harness="local", reviewer="claude",
                               escalation=[{"harness": "claude", "fix_runs": 1, "model": "sonnet"}])
        text = self.run_explain(routing, "model:opus")
        self.assertIn("claude on sonnet (1 fix runs)", text)
        self.assertIn("review:  by claude on opus", text)

    def test_explain_prints_both_run_limits_for_each_harness(self):
        routing = self.routing()
        routing["harnesses"]["claude"].update(max_runs=3, max_runs_per_project=2)
        text = self.run_explain(routing)
        self.assertIn("claude: max_runs 3, max_runs_per_project 2", text)
        self.assertIn("local: max_runs 1, max_runs_per_project 1", text)


class SyncLabels(unittest.TestCase):
    def test_one_model_label_per_accepted_model(self):
        sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
        try:
            import sync_labels
        finally:
            sys.path.pop(0)
        routing = {"harnesses": {"a": {"models": ["opus", "sonnet"]}, "b": {"models": ["opus"]}, "c": {}}}
        names = [n for n, _c, _d in sync_labels.labels(routing)]
        self.assertEqual(sorted(n for n in names if n.startswith("model:")), ["model:opus", "model:sonnet"])
        self.assertIn("harness:c", names)
        routing["harnesses"]["c"]["label"] = "x"
        names = [n for n, _c, _d in sync_labels.labels(routing)]
        for key in ("harness", "reviewer", "escalate", "fallback"):
            self.assertIn(f"{key}:x", names)
            self.assertNotIn(f"{key}:c", names)
        self.assertEqual(len(names), len(set(names)))



class Pin(unittest.TestCase):
    """The `oompah` key: the dispatcher release the loader runs."""
    GOOD = {"version": "v0.2.0", "sha256": "a" * 64}

    def cfg(self, pin):
        return {**json.loads(json.dumps(ROUTING)), "oompah": pin}

    def test_good_pin_and_per_crew_override(self):
        d.check_routing(self.cfg(self.GOOD))
        d.check_routing(self.cfg({**self.GOOD, "repo": "me/fork", "crews": {"claude": {"version": "v0.3.0", "sha256": "b" * 64}}}))

    def test_bad_pins_are_refused(self):
        for bad in ({"version": "0.2.0", "sha256": "a" * 64}, {"version": "main", "sha256": "a" * 64},
                    {"version": "v0.2.0", "sha256": "abc"}, {"version": "v0.2.0"}, "v0.2.0",
                    {**self.GOOD, "repo": "not a repo"},
                    {**self.GOOD, "crews": {"nobody": self.GOOD}},
                    {**self.GOOD, "crews": {"claude": {"version": "v1"}}}):
            with self.assertRaises(ValueError, msg=str(bad)):
                d.check_routing(self.cfg(bad))

    def test_heartbeat_carries_the_version(self):
        body = d.heartbeat_body("kiro", NOW, None)
        self.assertIn(f"oompah {d.__version__}", body)
        self.assertIn(f'"version": "{d.__version__}"', body)
        self.assertIn("kiro", d.parse_health([{"body": body, "_trusted": True, "updated_at": "2026-12-20T10:00:00Z"}]))


class ReleaseRouting(unittest.TestCase):
    """A project's `release` block: read by release_config, checked by check_routing."""

    def routing(self, release=None, repo=REPO, pin_repo=None):
        """A fresh minimal routing dict; `release` (if given) goes under projects.<repo>.release."""
        project = dict(PROJECT)
        if release is not None:
            project["release"] = release
        out = {"harnesses": {"local": {}, "kiro": {}, "claude": {}}, "defaults": {}, "projects": {repo: project}}
        if pin_repo:
            out["oompah"] = {"version": "v0.2.0", "sha256": "a" * 64, "repo": pin_repo}
        return out

    def refused(self, cfg, prefix):
        with self.assertRaises(ValueError) as ctx:
            d.check_routing(cfg)
        self.assertTrue(str(ctx.exception).startswith(prefix), str(ctx.exception))

    def test_no_release_block_is_off(self):
        cfg = self.routing()
        self.assertIsNone(d.release_config(cfg, REPO))
        self.assertIsNone(d.release_config(cfg, "devclef/unknown"))
        self.assertIsNone(d.release_config(None, REPO))
        d.check_routing(cfg)

    def test_allowed_false_is_off(self):
        self.assertIsNone(d.release_config(self.routing({"allowed": False}), REPO))
        self.assertIsNone(d.release_config(self.routing({"version_file": "x.py"}), REPO))

    def test_defaults_fill_missing_keys(self):
        cfg = self.routing({"allowed": True, "version_file": "pkg/version.py"})
        d.check_routing(cfg)
        self.assertEqual(d.release_config(cfg, REPO),
                         {**d.RELEASE_DEFAULTS, "allowed": True, "version_file": "pkg/version.py"})

    def test_check_refuses_release_not_an_object(self):
        for bad in ("yes", True, ["allowed"]):
            with self.subTest(bad=bad):
                self.refused(self.routing(bad), f"projects.{REPO}.release must be an object")

    def test_check_refuses_unknown_key(self):
        self.refused(self.routing({"allowed": True, "bump": "minor"}), f"projects.{REPO}.release.bump")

    def test_check_refuses_non_bool_flags(self):
        for key in ("allowed", "auto_after_merge", "rollout"):
            with self.subTest(key=key):
                self.refused(self.routing({key: "true"}), f"projects.{REPO}.release.{key}")

    def test_check_refuses_bad_version_file(self):
        for bad in ("", "/abs", "a/../b", 3):
            with self.subTest(bad=bad):
                self.refused(self.routing({"version_file": bad}), f"projects.{REPO}.release.version_file")

    def test_check_refuses_bad_pattern(self):
        for bad in ("(unclosed", r"^\d+$", r"^(\d+)\.(\d+)$", None):
            with self.subTest(bad=bad):
                self.refused(self.routing({"version_pattern": bad}), f"projects.{REPO}.release.version_pattern")

    def test_check_refuses_tag_format_without_one_version(self):
        for bad in ("release", "{version}-{version}", "v {version}", 1):
            with self.subTest(bad=bad):
                self.refused(self.routing({"tag_format": bad}), f"projects.{REPO}.release.tag_format")
        d.check_routing(self.routing({"tag_format": "release/{version}"}))

    def test_check_refuses_rollout_with_other_tag_format(self):
        self.refused(self.routing({"rollout": True, "tag_format": "release-{version}"}, repo=d.DEFAULT_RELEASE_REPO),
                     f"projects.{d.DEFAULT_RELEASE_REPO}.release.rollout")

    def test_check_refuses_rollout_outside_the_oompah_repo(self):
        self.refused(self.routing({"rollout": True}), f"projects.{REPO}.release.rollout")
        self.refused(self.routing({"rollout": True}, repo=d.DEFAULT_RELEASE_REPO, pin_repo="me/fork"),
                     f"projects.{d.DEFAULT_RELEASE_REPO}.release.rollout")

    def test_check_accepts_rollout_on_the_oompah_repo(self):
        d.check_routing(self.routing({"allowed": True, "rollout": True}, repo=d.DEFAULT_RELEASE_REPO))
        d.check_routing(self.routing({"allowed": True, "rollout": True}, repo="me/fork", pin_repo="me/fork"))
        d.check_routing(self.routing({"rollout": False}))

    def test_example_release_block_is_valid_and_off(self):
        example = json.loads(json.dumps(ROUTING))
        blocks = {repo: p["release"] for repo, p in example["projects"].items() if "release" in p}
        self.assertTrue(blocks, "routing.example.json shows no release block")
        d.check_routing(example)
        for repo, block in blocks.items():
            with self.subTest(repo=repo):
                self.assertLessEqual(set(block), set(d.RELEASE_KEYS))
                self.assertIs(block["allowed"], False)
                self.assertIsNone(d.release_config(example, repo))

    def test_example_routing_file_has_release_off(self):
        import contextlib
        import io
        path = Path(__file__).resolve().parents[1] / "routing.example.json"
        example = json.loads(json.dumps(ROUTING))
        self.assertEqual(example["projects"]["your-org/your-repo"]["release"],
                         {"allowed": False, "version_file": "Cargo.toml",
                          "version_pattern": "^version = \"(\\d+\\.\\d+\\.\\d+)\"$",
                          "tag_format": "v{version}", "lock_file": "Cargo.lock",
                          "lock_package": "your-repo", "release_notes": True})
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = d.main(["check", str(path)])
        self.assertEqual(code, 0)
        self.assertIn("routing.example.json: OK", out.getvalue())
        self.assertIsNone(d.release_config(example, "your-org/your-repo"))

    def test_release_line(self):
        self.assertEqual(d.release_line(self.routing(), REPO), "release: off")
        self.assertEqual(d.release_line(self.routing({"allowed": False}), REPO), "release: off")
        self.assertEqual(d.release_line(self.routing({"allowed": True}), "devclef/unknown"), "release: off")
        self.assertEqual(
            d.release_line(self.routing({"allowed": True}), REPO),
            "release: on (version in oompah_dispatch.py, tag v{version}, tag after merge: no, rollout: no)")
        custom = self.routing({"allowed": True, "version_file": "pkg/version.py", "tag_format": "release-{version}",
                               "auto_after_merge": True, "rollout": True})
        self.assertEqual(
            d.release_line(custom, REPO),
            "release: on (version in pkg/version.py, tag release-{version}, tag after merge: yes, rollout: yes)")

    def test_old_blocks_unchanged_by_new_keys(self):
        oompah = d.DEFAULT_RELEASE_REPO
        cases = (
            (REPO, {"allowed": True},
             "release: on (version in oompah_dispatch.py, tag v{version}, tag after merge: no, rollout: no)"),
            (REPO, {"allowed": True, "version_file": "Cargo.toml",
                    "version_pattern": "^version = \"(\\d+\\.\\d+\\.\\d+)\"$", "tag_format": "release-{version}"},
             "release: on (version in Cargo.toml, tag release-{version}, tag after merge: no, rollout: no)"),
            (REPO, {"allowed": True, "auto_after_merge": True},
             "release: on (version in oompah_dispatch.py, tag v{version}, tag after merge: yes, rollout: no)"),
            (oompah, {"allowed": True, "rollout": True},
             "release: on (version in oompah_dispatch.py, tag v{version}, tag after merge: no, rollout: yes)"),
        )
        for repo, block, line in cases:
            with self.subTest(block=block):
                cfg = self.routing(block, repo=repo)
                d.check_routing(cfg)
                self.assertEqual(d.release_line(cfg, repo), line)
        self.refused(self.routing({"allowed": True, "lock_file": "Cargo.lock", "lock_package": "oxidize",
                                   "release_notes": True, "lock_files": ["Cargo.lock"]}),
                     f"projects.{REPO}.release.lock_files")

    def test_new_keys_default_off(self):
        self.assertEqual(d.RELEASE_KEYS[-3:], ("lock_file", "lock_package", "release_notes"))
        self.assertIsNone(d.RELEASE_DEFAULTS["lock_file"])
        self.assertIsNone(d.RELEASE_DEFAULTS["lock_package"])
        self.assertIs(d.RELEASE_DEFAULTS["release_notes"], False)
        release = d.release_config(self.routing({"allowed": True}), REPO)
        self.assertIsNone(release["lock_file"])
        self.assertIsNone(release["lock_package"])
        self.assertIs(release["release_notes"], False)
        self.assertTrue(d._LOCK_PACKAGE_RE.fullmatch("oompah_dispatch-2"))

    def test_check_refuses_bad_lock_file(self):
        cases = (3, "", "/abs", "a/../b")
        for bad in cases:
            with self.subTest(bad=bad):
                self.refused(self.routing({"lock_file": bad, "lock_package": "pkg"}),
                             f"projects.{REPO}.release.lock_file")
        with self.subTest(case="given version_file"):
            self.refused(self.routing({"version_file": "pkg/version.py", "lock_file": "pkg/version.py",
                                       "lock_package": "pkg"}),
                         f"projects.{REPO}.release.lock_file")
        with self.subTest(case="default version_file"):
            self.refused(self.routing({"lock_file": d.RELEASE_DEFAULTS["version_file"], "lock_package": "pkg"}),
                         f"projects.{REPO}.release.lock_file")

    def test_check_refuses_bad_lock_package(self):
        for bad in (3, "", "bad name", "a/b", None):
            with self.subTest(bad=bad):
                self.refused(self.routing({"lock_file": "uv.lock", "lock_package": bad}),
                             f"projects.{REPO}.release.lock_package")

    def test_check_refuses_lock_key_alone(self):
        self.refused(self.routing({"lock_file": "uv.lock"}), f"projects.{REPO}.release.lock_package")
        self.refused(self.routing({"lock_package": "pkg"}), f"projects.{REPO}.release.lock_file")

    def test_check_refuses_null_lock_keys_and_odd_paths(self):
        where = f"projects.{REPO}.release"
        with self.subTest(case="null lock_file"):
            self.refused(self.routing({"lock_file": None, "lock_package": "pkg"}), f"{where}.lock_file")
        with self.subTest(case="null lock_package"):
            self.refused(self.routing({"lock_file": "uv.lock", "lock_package": None}), f"{where}.lock_package")
        with self.subTest(case="nested relative path"):
            d.check_routing(self.routing({"lock_file": "sub/dir/uv.lock", "lock_package": "pkg"}))
        default = d.RELEASE_DEFAULTS["version_file"]
        with self.subTest(case="lock_file is the default version_file"):
            self.refused(self.routing({"lock_file": default, "lock_package": "pkg"}), f"{where}.lock_file")
        with self.subTest(case="version_file names another file"):
            d.check_routing(self.routing({"version_file": "other/version.py", "lock_file": default,
                                          "lock_package": "pkg"}))

    def test_check_refuses_non_bool_release_notes(self):
        for bad in ("yes", 1, None):
            with self.subTest(bad=bad):
                self.refused(self.routing({"release_notes": bad}), f"projects.{REPO}.release.release_notes")

    def test_check_accepts_lock_and_notes(self):
        d.check_routing(self.routing({"allowed": True, "version_file": "pkg/version.py",
                                      "lock_file": "uv.lock", "lock_package": "my-pkg",
                                      "release_notes": True}))

    def test_release_line_with_lock_and_notes(self):
        base = "release: on (version in oompah_dispatch.py, tag v{version}, tag after merge: no, rollout: no"
        lock = self.routing({"allowed": True, "lock_file": "uv.lock", "lock_package": "my-pkg"})
        self.assertEqual(d.release_line(lock, REPO), base + ", lock file uv.lock (my-pkg))")
        notes = self.routing({"allowed": True, "release_notes": True})
        self.assertEqual(d.release_line(notes, REPO), base + ", release notes: yes)")
        both = self.routing({"allowed": True, "lock_file": "uv.lock", "lock_package": "my-pkg",
                             "release_notes": True})
        self.assertEqual(d.release_line(both, REPO), base + ", lock file uv.lock (my-pkg), release notes: yes)")
        off = self.routing({"allowed": True, "release_notes": False})
        self.assertEqual(d.release_line(off, REPO), base + ")")

    def explain_lines(self, routing):
        """Run explain for REPO/dev on its own routing.json; return the stdout lines."""
        import contextlib
        import io
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "routing.json"
            path.write_text(json.dumps(routing))
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                code = d._explain([str(path), REPO, "dev"])
        self.assertEqual(code, 0)
        return out.getvalue().splitlines()

    def test_explain_prints_release_off(self):
        cases = {"no block": self.routing(),
                 "allowed false": self.routing({"allowed": False}),
                 "repo not in projects": self.routing({"allowed": True}, repo="devclef/other-fake")}
        for name, routing in cases.items():
            with self.subTest(name):
                self.assertEqual(self.explain_lines(routing)[-1], "release: off")

    def test_explain_prints_release_on(self):
        routing = self.routing({"allowed": True, "version_file": "pkg/version.py",
                                "tag_format": "release-{version}", "auto_after_merge": True})
        lines = self.explain_lines(routing)
        want = "release: on (version in pkg/version.py, tag release-{version}, tag after merge: yes, rollout: no)"
        self.assertEqual(lines[-1], want)
        limits = next(i for i, line in enumerate(lines) if line.startswith("limits:"))
        self.assertGreater(lines.index(want), limits)


class DependabotAlertsRouting(unittest.TestCase):
    """The alerts keys of a `dependabot` object: defaults, checks and explain."""

    def cfg(self, bot):
        return {"harnesses": {"local": {}}, "defaults": {"harness": "local"},
                "projects": {REPO: {"dependabot": bot}}}

    def test_defaults(self):
        out = d.dependabot_settings(self.cfg({}), REPO)
        self.assertEqual((out["alerts"], out["alerts_min_severity"], out["alerts_grace_hours"]),
                         ("off", "medium", 24))

    def test_project_overrides_defaults(self):
        cfg = self.cfg({"alerts_grace_hours": 0})
        cfg["defaults"]["dependabot"] = {"alerts": "on", "alerts_min_severity": "low", "alerts_grace_hours": 6}
        out = d.dependabot_settings(cfg, REPO)
        self.assertEqual((out["alerts"], out["alerts_min_severity"], out["alerts_grace_hours"]), ("on", "low", 0))

    def test_valid_values_pass(self):
        good = [{"alerts": "off"}, {"alerts": "on"}, {"alerts_grace_hours": 0}, {"alerts_grace_hours": 168}]
        good += [{"alerts_min_severity": s} for s in ("low", "medium", "high", "critical")]
        for bot in good:
            with self.subTest(bot=bot):
                cfg = self.cfg(bot)
                self.assertIs(d.check_routing(cfg), cfg)

    def test_invalid_values_raise(self):
        where = f"projects.{REPO}.dependabot"
        bad = [({"alerts": "opt-in"}, "alerts must be off or on"),
               ({"alerts": True}, "alerts must be off or on"),
               ({"alerts": None}, "alerts must be off or on"),
               ({"alerts_min_severity": "moderate"}, "alerts_min_severity must be low, medium, high or critical"),
               ({"alerts_min_severity": "HIGH"}, "alerts_min_severity must be low, medium, high or critical"),
               ({"alerts_min_severity": 2}, "alerts_min_severity must be low, medium, high or critical")]
        bad += [({"alerts_grace_hours": v}, "alerts_grace_hours must be a whole number of hours, 0 or more")
                for v in (-1, 1.5, "24", True, False, None)]
        for bot, msg in bad:
            with self.subTest(bot=bot), self.assertRaises(ValueError) as caught:
                d.check_routing(self.cfg(bot))
            self.assertEqual(str(caught.exception), f"{where}.{msg}")

    def explain_line(self, bot):
        import contextlib
        import io
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "routing.json"
            path.write_text(json.dumps(self.cfg(bot)))
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                self.assertEqual(d._explain([str(path), REPO, "dev"]), 0)
        return next(line for line in out.getvalue().splitlines() if line.startswith("dependabot: "))

    def test_explain_alerts_off(self):
        self.assertTrue(self.explain_line({"merge": "on"}).endswith(", alerts off"))
        self.assertTrue(self.explain_line({"alerts": "off", "alerts_grace_hours": 3}).endswith(", alerts off"))

    def test_explain_alerts_on(self):
        self.assertTrue(self.explain_line({"alerts": "on"}).endswith(", alerts on (min medium, grace 24h)"))
        line = self.explain_line({"alerts": "on", "alerts_min_severity": "critical", "alerts_grace_hours": 0})
        self.assertTrue(line.endswith(", alerts on (min critical, grace 0h)"))


if __name__ == "__main__":
    unittest.main()
