"""Tests for the release functions in oompah_dispatch: the pure version functions
and rollout_routing, which sets only oompah.version and oompah.sha256."""
import base64
import json
import re
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import oompah_dispatch as d  # noqa: E402

# RecGH, FakeCrew and make_tick. Imported at load time, by the name `unittest
# discover -s tests` gives it: a later import could pick up the stand-in module
# test_loader puts in sys.modules["oompah_dispatch"].
sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_dispatch as td  # noqa: E402

PATTERN = r'^__version__ = "([^"]+)"'


class ReadVersion(unittest.TestCase):
    def test_one_match_returns_version(self):
        text = 'import os\n__version__ = "1.2.3"\nX = 1\n'
        self.assertEqual(d.read_version(text, PATTERN), ("1.2.3", None))

    def test_no_match_returns_reason(self):
        version, reason = d.read_version("X = 1\n", PATTERN)
        self.assertIsNone(version)
        self.assertTrue(reason)

    def test_two_matches_return_reason(self):
        text = '__version__ = "1.2.3"\n__version__ = "1.2.4"\n'
        version, reason = d.read_version(text, PATTERN)
        self.assertIsNone(version)
        self.assertTrue(reason)

    def test_not_xyz_returns_reason(self):
        for bad in ("1.2", "1.2.3-rc1"):
            with self.subTest(bad=bad):
                text = f'__version__ = "{bad}"\n'
                version, reason = d.read_version(text, PATTERN)
                self.assertIsNone(version)
                self.assertTrue(reason)

    def test_reasons_differ(self):
        none = d.read_version("X = 1\n", PATTERN)[1]
        two = d.read_version('__version__ = "1.0.0"\n__version__ = "1.0.0"\n',
                             PATTERN)[1]
        bad = d.read_version('__version__ = "1.2"\n', PATTERN)[1]
        self.assertEqual(len({none, two, bad}), 3)


class BumpVersion(unittest.TestCase):
    def test_patch(self):
        self.assertEqual(d.bump_version("1.4.2", "patch"), "1.4.3")

    def test_minor(self):
        self.assertEqual(d.bump_version("1.4.2", "minor"), "1.5.0")

    def test_major(self):
        self.assertEqual(d.bump_version("1.4.2", "major"), "2.0.0")


class PlanRelease(unittest.TestCase):
    def test_no_labels_plain_title_is_patch(self):
        self.assertEqual(d.plan_release("1.4.2", set(), "Cut a release"),
                         ("1.4.3", None))

    def test_bump_labels(self):
        cases = {"release:patch": "1.4.3", "release:minor": "1.5.0",
                 "release:major": "2.0.0"}
        for label, want in cases.items():
            with self.subTest(label=label):
                self.assertEqual(
                    d.plan_release("1.4.2", {label, "release"}, "Cut a release"),
                    (want, None))

    def test_title_version(self):
        for title in ("Release v1.2.3", "release 1.2.3"):
            with self.subTest(title=title):
                self.assertEqual(d.plan_release("1.0.9", set(), title),
                                 ("1.2.3", None))

    def test_two_bump_labels_refused(self):
        version, reason = d.plan_release(
            "1.4.2", {"release:patch", "release:minor"}, "Cut a release")
        self.assertIsNone(version)
        self.assertTrue(reason)

    def test_bump_label_and_title_version_refused(self):
        version, reason = d.plan_release("1.0.0", {"release:minor"}, "Release v1.2.3")
        self.assertIsNone(version)
        self.assertTrue(reason)

    def test_title_version_not_greater_refused(self):
        for current in ("1.2.3", "1.2.4", "2.0.0"):
            with self.subTest(current=current):
                version, reason = d.plan_release(current, set(), "Release v1.2.3")
                self.assertIsNone(version)
                self.assertTrue(reason)

    def test_trailing_text_after_version_is_ignored(self):
        self.assertIsNone(d._RELEASE_TITLE_RE.fullmatch("Release v1.2.3 now"))
        self.assertEqual(d.plan_release("1.4.2", set(), "Release v1.2.3 now"),
                         ("1.4.3", None))

    def test_title_without_version_is_patch(self):
        # plan_release takes no body: a version only in body text never counts.
        self.assertEqual(d.plan_release("1.4.2", set(), "Release"),
                         ("1.4.3", None))


class ReplaceVersion(unittest.TestCase):
    def test_only_group_changes(self):
        prefix = "# top\nimport os\n__version__ = \""
        suffix = "\"  # keep\r\nX = 'é'\n"
        text = prefix + "1.2.3" + suffix
        out = d.replace_version(text, PATTERN, "1.3.0")
        self.assertEqual(out, prefix + "1.3.0" + suffix)
        self.assertTrue(out.startswith(prefix))
        self.assertTrue(out.endswith(suffix))
        self.assertEqual(out[len(prefix):len(out) - len(suffix)], "1.3.0")

    def test_zero_matches_raises(self):
        with self.assertRaises(ValueError):
            d.replace_version("X = 1\n", PATTERN, "1.3.0")

    def test_two_matches_raise(self):
        text = '__version__ = "1.2.3"\n__version__ = "1.2.3"\n'
        with self.assertRaises(ValueError):
            d.replace_version(text, PATTERN, "1.3.0")


LOCK_HEAD = "# fake lock\nversion = 3\n\n"
LOCK_OXIDIZE = ('[[package]]\nname = "oxidize"\nversion = "1.4.2"\n'
                'source = "fake"\n\n')
LOCK_OTHER = ('[[package]]\nname = "other"\nversion = "1.4.2"\n'
              'dependencies = [\n "oxidize 1.4.2",\n]\n\n')
LOCK_META = '[metadata]\n"fake" = "x"\n'
LOCK = LOCK_HEAD + LOCK_OXIDIZE + LOCK_OTHER + LOCK_META


class LockFile(unittest.TestCase):
    def test_blocks_offsets_stop_before_metadata(self):
        a = len(LOCK_HEAD)
        b = a + len(LOCK_OXIDIZE)
        c = b + len(LOCK_OTHER)
        self.assertEqual(d.lock_blocks(LOCK), [(a, b), (b, c)])
        self.assertTrue(LOCK[c:].startswith("[metadata]"))

    def test_block_runs_to_end_of_text(self):
        text = LOCK_HEAD + LOCK_OXIDIZE
        self.assertEqual(d.lock_blocks(text), [(len(LOCK_HEAD), len(text))])

    def test_spans_zero_one_two(self):
        self.assertEqual(d.lock_version_spans(LOCK, "oxidize", "9.9.9"), [])
        self.assertEqual(d.lock_version_spans(LOCK, "missing", "1.4.2"), [])
        [(s, e)] = d.lock_version_spans(LOCK, "oxidize", "1.4.2")
        self.assertEqual(LOCK[s:e], "1.4.2")
        self.assertEqual(s, len(LOCK_HEAD) + LOCK_OXIDIZE.index("1.4.2"))
        dup = LOCK_HEAD + LOCK_OXIDIZE + LOCK_OXIDIZE + LOCK_META
        spans = d.lock_version_spans(dup, "oxidize", "1.4.2")
        self.assertEqual(len(spans), 2)
        self.assertTrue(all(dup[s:e] == "1.4.2" for s, e in spans))

    def test_replace_changes_only_one_value(self):
        [(s, e)] = d.lock_version_spans(LOCK, "oxidize", "1.4.2")
        out, why = d.replace_lock_version(LOCK, "oxidize", "1.4.2", "1.5.0")
        self.assertIsNone(why)
        self.assertEqual(out, LOCK[:s] + "1.5.0" + LOCK[e:])
        self.assertIn('name = "other"\nversion = "1.4.2"\n', out)
        self.assertIn(' "oxidize 1.4.2",\n', out)
        self.assertEqual(len(out) - len(LOCK), len("1.5.0") - len("1.4.2"))
        self.assertEqual(d.lock_versions(out, "other"), ["1.4.2"])

    def test_replace_keeps_crlf(self):
        text = LOCK.replace("\n", "\r\n")
        out, why = d.replace_lock_version(text, "oxidize", "1.4.2", "1.10.0")
        self.assertIsNone(why)
        self.assertEqual(out.count("\r\n"), text.count("\r\n"))
        self.assertNotIn("\n", out.replace("\r\n", ""))
        [(s, e)] = d.lock_version_spans(text, "oxidize", "1.4.2")
        self.assertEqual(out, text[:s] + "1.10.0" + text[e:])
        self.assertEqual(len(out) - len(text), 1)

    def test_replace_zero_matches(self):
        out, why = d.replace_lock_version(LOCK, "oxidize", "9.9.9", "1.5.0")
        self.assertIsNone(out)
        self.assertTrue(why.startswith("0 [[package]]"))
        self.assertIn("oxidize", why)
        self.assertIn("9.9.9", why)

    def test_replace_two_matches(self):
        dup = LOCK_HEAD + LOCK_OXIDIZE + LOCK_OXIDIZE + LOCK_META
        out, why = d.replace_lock_version(dup, "oxidize", "1.4.2", "1.5.0")
        self.assertIsNone(out)
        self.assertTrue(why.startswith("2 [[package]]"))
        self.assertIn("oxidize", why)
        self.assertIn("1.4.2", why)

    def test_replace_reason_text(self):
        out, why = d.replace_lock_version(LOCK, "oxidize", "9.9.9", "1.5.0")
        self.assertIsNone(out)
        self.assertEqual(why, "0 [[package]] blocks have name 'oxidize' "
                              "and version 9.9.9; exactly one must.")
        dup = LOCK_HEAD + LOCK_OXIDIZE + LOCK_OXIDIZE + LOCK_META
        out, why = d.replace_lock_version(dup, "oxidize", "1.4.2", "1.5.0")
        self.assertIsNone(out)
        self.assertEqual(why, "2 [[package]] blocks have name 'oxidize' "
                              "and version 1.4.2; exactly one must.")

    def test_only_exact_lines_match(self):
        near_misses = {
            "indented version": LOCK_OXIDIZE.replace(
                'version = "1.4.2"', '  version = "1.4.2"'),
            "version trailing spaces": LOCK_OXIDIZE.replace(
                'version = "1.4.2"\n', 'version = "1.4.2"  \n'),
            "indented name": LOCK_OXIDIZE.replace(
                'name = "oxidize"', '  name = "oxidize"'),
            "header trailing space": LOCK_OXIDIZE.replace(
                "[[package]]\n", "[[package]] \n"),
        }
        for label, block in near_misses.items():
            with self.subTest(label):
                text = LOCK_HEAD + block + LOCK_META
                self.assertEqual(
                    d.lock_version_spans(text, "oxidize", "1.4.2"), [])
                self.assertEqual(d.lock_versions(text, "oxidize"), [])
                out, why = d.replace_lock_version(text, "oxidize", "1.4.2", "1.5.0")
                self.assertIsNone(out)
                self.assertTrue(why.startswith("0 "), why)
        header_text = LOCK_HEAD + near_misses["header trailing space"] + LOCK_META
        self.assertEqual(d.lock_blocks(header_text), [])

    def test_versions_in_order_skip_missing(self):
        no_version = '[[package]]\nname = "oxidize"\nsource = "fake"\n\n'
        newer = LOCK_OXIDIZE.replace("1.4.2", "2.0.0")
        text = LOCK_HEAD + newer + no_version + LOCK_OXIDIZE + LOCK_OTHER
        self.assertEqual(d.lock_versions(text, "oxidize"), ["2.0.0", "1.4.2"])
        self.assertEqual(d.lock_versions(text, "other"), ["1.4.2"])
        self.assertEqual(d.lock_versions(text, "missing"), [])

    def test_dependency_mention_is_not_a_match(self):
        text = LOCK_HEAD + LOCK_OTHER + LOCK_META
        self.assertIn(' "oxidize 1.4.2",', text)
        self.assertEqual(d.lock_version_spans(text, "oxidize", "1.4.2"), [])
        self.assertEqual(d.lock_versions(text, "oxidize"), [])
        out, why = d.replace_lock_version(text, "oxidize", "1.4.2", "1.5.0")
        self.assertIsNone(out)
        self.assertTrue(why.startswith("0 "), why)

    def test_replace_other_bytes_equal(self):
        third = '[[package]]\nname = "third"\nversion = "1.4.2"\n\n'
        base = LOCK_HEAD + LOCK_OXIDIZE + LOCK_OTHER + third + LOCK_META
        for label, text in (("lf", base), ("crlf", base.replace("\n", "\r\n"))):
            with self.subTest(label):
                [(s, e)] = d.lock_version_spans(text, "oxidize", "1.4.2")
                out, why = d.replace_lock_version(
                    text, "oxidize", "1.4.2", "1.5.0")
                self.assertIsNone(why)
                self.assertEqual(out[:s], text[:s])
                self.assertEqual(out[s:s + len("1.5.0")], "1.5.0")
                self.assertEqual(out[s + len("1.5.0"):], text[e:])
                self.assertEqual(d.lock_versions(out, "oxidize"), ["1.5.0"])
                self.assertEqual(d.lock_versions(out, "other"), ["1.4.2"])
                self.assertEqual(d.lock_versions(out, "third"), ["1.4.2"])
                nl = "\r\n" if label == "crlf" else "\n"
                self.assertIn(' "oxidize 1.4.2",' + nl, out)
                self.assertTrue(
                    out.endswith(LOCK_META.replace("\n", nl)))
                self.assertEqual(out.count("\r\n"), text.count("\r\n"))
                if label == "crlf":
                    self.assertNotIn("\n", out.replace("\r\n", ""))


class ReleaseTag(unittest.TestCase):
    def test_placeholder_replaced(self):
        self.assertEqual(d.release_tag("v{version}", "1.2.3"), "v1.2.3")

    def test_no_placeholder_unchanged(self):
        self.assertEqual(d.release_tag("latest", "1.2.3"), "latest")


class RolloutRouting(unittest.TestCase):
    def test_rollout_routing_changes_only_two_values(self):
        cfg = {
            "harnesses": {"local": {}, "kiro": {}},
            "oompah": {"repo": "example/oompah", "version": "v0.1.0", "sha256": "a" * 64,
                       "crews": ["crew-one", "crew-two"]},
            "projects": {"example/app": {"labels": {"dev": "agent:dev"},
                                         "note": "Grüße, café ✓"}},
            "defaults": {"harness": "local"},
        }
        text = json.dumps(cfg, indent=2, ensure_ascii=False)

        out = d.rollout_routing(text, "v0.2.0", "b" * 64)

        self.assertEqual(out, text.replace('"v0.1.0"', '"v0.2.0"').replace("a" * 64, "b" * 64))
        got = json.loads(out)
        self.assertEqual(got["oompah"]["version"], "v0.2.0")
        self.assertEqual(got["oompah"]["sha256"], "b" * 64)
        self.assertEqual(got["oompah"]["crews"], ["crew-one", "crew-two"])
        self.assertEqual(got["oompah"]["repo"], "example/oompah")
        expected = json.loads(text)
        expected["oompah"]["version"] = "v0.2.0"
        expected["oompah"]["sha256"] = "b" * 64
        self.assertEqual(got, expected)
        self.assertEqual(list(got), list(cfg))
        self.assertEqual(list(got["oompah"]), ["repo", "version", "sha256", "crews"])
        self.assertIn("Grüße, café ✓", out)
        self.assertNotIn("\\u", out)

    def test_rollout_routing_without_oompah_raises(self):
        no_oompah = json.dumps({"harnesses": {"local": {}}, "projects": {}}, indent=2)
        with self.assertRaises(ValueError):
            d.rollout_routing(no_oompah, "v0.2.0", "b" * 64)
        not_object = json.dumps({"oompah": "v0.1.0", "projects": {}}, indent=2)
        with self.assertRaises(ValueError):
            d.rollout_routing(not_object, "v0.2.0", "b" * 64)

    OLD_SHA = "a" * 64
    NEW_SHA = "b" * 64

    def test_compact_one_line_oompah_keeps_every_other_byte(self):
        head = '{\n  "harnesses": {"local": {}, "kiro": {}},\n  "oompah": {"version": '
        mid = ', "sha256": '
        tail = (', "crews": {"kiro": {"version": "v0.0.9", "sha256": "' + "c" * 64 + '"}}},\n'
                '  "projects": {"example/app": {"labels": {"dev": "agent:dev"}}}\n}\n')
        text = head + '"v0.1.0"' + mid + f'"{self.OLD_SHA}"' + tail

        out = d.rollout_routing(text, "v0.2.0", self.NEW_SHA)

        self.assertEqual(out, head + '"v0.2.0"' + mid + f'"{self.NEW_SHA}"' + tail)

    def test_multi_line_oompah_keeps_every_other_byte(self):
        head = '{\r\n\t"oompah" :\r\n\t{\r\n\t\t"sha256"  :  '
        mid = ' ,\r\n\t\t"repo": "example/oompah",\r\n\t\t"version":'
        tail = '\r\n\t},\r\n\t"harnesses": {"local": {}},\r\n\t"projects": {}\r\n}'
        text = head + f'"{self.OLD_SHA}"' + mid + '"v0.1.0"' + tail

        out = d.rollout_routing(text, "v0.2.0", self.NEW_SHA)

        self.assertEqual(out, head + f'"{self.NEW_SHA}"' + mid + '"v0.2.0"' + tail)

    def test_version_and_sha256_elsewhere_stay_unchanged(self):
        project = '{"version": "v0.1.0", "sha256": "' + self.OLD_SHA + '", "harness": "local"}'
        head = ('{"projects": {"example/app": ' + project + '}, "note": {"oompah": '
                '{"version": "v0.1.0", "sha256": "' + self.OLD_SHA + '"}}, "oompah": {"version": ')
        text = head + '"v0.1.0", "sha256": "' + self.OLD_SHA + '"}, "harnesses": {"local": {}}}'

        out = d.rollout_routing(text, "v0.2.0", self.NEW_SHA)

        self.assertEqual(out, head + '"v0.2.0", "sha256": "' + self.NEW_SHA + '"}, "harnesses": {"local": {}}}')
        got = json.loads(out)
        self.assertEqual(got["projects"]["example/app"]["version"], "v0.1.0")
        self.assertEqual(got["note"]["oompah"]["sha256"], self.OLD_SHA)

    def test_unsafe_input_raises_with_the_reason(self):
        sha = f'"{self.OLD_SHA}"'
        cases = {
            "no oompah": ('{"projects": {"oompah": {"version": "v0.1.0", "sha256": ' + sha + '}}}',
                          "no single top-level oompah object"),
            "two oompah": ('{"oompah": {"version": "v0.1.0", "sha256": ' + sha + '}, '
                           '"oompah": {"version": "v0.1.0", "sha256": ' + sha + '}}',
                           "no single top-level oompah object"),
            "version missing": ('{"oompah": {"sha256": ' + sha + '}}',
                                "oompah.version must appear exactly once, found 0"),
            "version twice": ('{"oompah": {"version": "v0.1.0", "version": "v0.1.1", "sha256": ' + sha + '}}',
                              "oompah.version must appear exactly once, found 2"),
            "sha256 not a string": ('{"oompah": {"version": "v0.1.0", "sha256": 5}}',
                                    "oompah.sha256 is not a string"),
            "version null": ('{"oompah": {"version": null, "sha256": ' + sha + '}}',
                             "oompah.version is not a string"),
            "not JSON": ('{"oompah": {"version": "v0.1.0",}}', "not valid JSON"),
        }
        for name, (text, reason) in cases.items():
            with self.subTest(name):
                with self.assertRaises(ValueError) as caught:
                    d.rollout_routing(text, "v0.2.0", self.NEW_SHA)
                self.assertIn(reason, str(caught.exception))


REPO = "devclef/relapp"
PROJECT = {"name": "relapp", "marker": "relapp-dispatch", "role_names": ["dev"]}


def rel_issue(n, *labels, login="bot"):
    return {"number": n, "title": f"Release {n}", "body": "",
            "labels": [{"name": lbl} for lbl in labels], "user": {"login": login}}


def routing(allowed=True, harness=None):
    project = {"release": {"allowed": True}} if allowed else {}
    if harness:
        project["harness"] = harness
    return {"harnesses": {"local": {}, "other": {}}, "projects": {REPO: project}}


class TickRelease(unittest.TestCase):
    """Tick.release queues the open release requests; claim leaves them alone."""

    def setUp(self):
        from unittest import mock
        self.addCleanup(d.activate, "devclef/oxidize", td.PROJECT)
        d.activate(REPO, PROJECT)

        class LogGH(td.RecGH):
            """RecGH that also logs reads, and keeps posted comments so a
            second tick sees the markers the first one wrote."""

            def login(self):
                self.events.append(("login",))
                return "bot"

            def comments(self, n):
                self.events.append(("comments", n))
                return list(self.comments_by.get(n, []))

            def comment(self, n, body):
                super().comment(n, body)
                self.comments_by.setdefault(n, []).append({"body": body, "_trusted": True})

        self.gh = LogGH()
        self.tick, _ = td.make_tick(self.gh)
        self.tick.me = "local"
        self.worked = []
        patcher = mock.patch.object(d.Tick, "_release_one",
                                    lambda tick, issue, rel, prs: self.worked.append(issue["number"]))
        patcher.start()
        self.addCleanup(patcher.stop)

    def comments_of(self, kind):
        return [e for e in self.gh.events if e[0] == "comment" and f'"kind": "{kind}"' in e[2]]

    def writes(self):
        return [e for e in self.gh.events if e[0] not in ("login", "comments")]

    def test_release_off_makes_no_call(self):
        from unittest import mock
        self.tick.cfg = routing(allowed=False)
        self.tick.release([rel_issue(1, "release"), rel_issue(2, "release", login="someone")], [])
        self.assertEqual(self.gh.events, [])
        self.assertEqual(self.worked, [])

        # run() calls release right after close_human_merged.
        order = []
        tick, _ = td.make_tick(self.gh)
        tick.crew = td.FakeCrew()
        tick.standing_down = True  # stop after release: no run starts
        steps = ("finish_dev_runs", "finish_qa_runs", "merge_ready", "close_human_merged", "release")
        patches = [mock.patch.object(d, "ensure_clone", lambda *a: None),
                   mock.patch.object(d, "global_agents_warning", lambda *a: None)]
        patches += [mock.patch.object(tick, s, lambda *a, s=s: order.append(s)) for s in steps]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        tick.run()
        self.assertEqual(order, list(steps))

    def test_request_by_another_account_is_ignored_once(self):
        self.tick.cfg = routing()
        issues = [rel_issue(5, "release", login="someone")]
        self.tick.release(issues, [])
        self.tick.release(issues, [])
        ignored = self.comments_of("release-ignored")
        self.assertEqual(len(ignored), 1)
        self.assertEqual(ignored[0][1], 5)
        self.assertEqual(self.writes(), ignored)  # no label, no other call
        self.assertEqual(self.worked, [])

    def test_only_the_routed_crew_works_the_request(self):
        self.tick.cfg = routing(harness="other")
        issues = [rel_issue(3, "release"), rel_issue(4, "release", login="someone")]
        self.tick.release(issues, [])
        self.assertEqual(self.gh.events, [])
        self.assertEqual(self.worked, [])

        self.tick.me = "other"
        self.tick.release(issues, [])
        self.assertEqual(self.worked, [3])
        self.assertEqual(len(self.comments_of("release-ignored")), 1)

    def test_the_oldest_request_is_worked_and_others_wait_once(self):
        self.tick.cfg = routing()
        issues = [rel_issue(9, "release"), rel_issue(7, "release"), rel_issue(8, "release")]
        self.tick.release(issues, [])
        self.tick.release(issues, [])
        self.assertEqual(self.worked, [7, 7])
        waits = self.comments_of("release-wait")
        self.assertEqual(sorted(e[1] for e in waits), [8, 9])
        self.assertTrue(all("#7" in e[2] for e in waits))
        self.assertEqual(self.writes(), waits)

        # A blocked oldest request is not worked and still holds the queue.
        self.worked.clear()
        self.gh.events.clear()
        self.gh.comments_by.clear()
        blocked = [rel_issue(7, "release", "status:blocked"), rel_issue(8, "release")]
        self.tick.release(blocked, [])
        self.assertEqual(self.worked, [])
        waits = self.comments_of("release-wait")
        self.assertEqual([e[1] for e in waits], [8])
        self.assertIn("#7", waits[0][2])

    def test_claim_skips_release_requests_when_on(self):
        from unittest import mock
        request = rel_issue(11, "release", "agent:dev", "status:ready")
        with mock.patch.object(d, "checkout_base", lambda *a: None), \
                mock.patch.object(d, "dev_spec", lambda *a: "s"):
            self.tick.cfg = routing()
            self.tick.claim([request], [])
            self.tick.crew.start.assert_not_called()
            self.assertEqual(self.gh.has("status", 11), [])

            self.tick.cfg = routing(allowed=False)
            self.tick.claim([request], [])
            self.tick.crew.start.assert_called_once()
            self.assertIn(("status", 11, "status:in-progress", ("status:ready",)), self.gh.events)


class ReleaseGH(td.RecGH):
    """RecGH with the reads _release_one makes held in memory: main's sha, the
    version file's bytes, existing refs and posted comments. No network."""

    def __init__(self, version_text, refs=(), pulls=()):
        super().__init__()
        self.main_sha = "a" * 40
        self.files = {("oompah_dispatch.py", self.main_sha): version_text.encode()}
        self.refs = {r: {"ref": f"refs/{r}", "object": {"sha": "b" * 40}} for r in refs}
        self.pull_list = list(pulls)
        self.bodies = []  # (method, path, body) of every write
        self.ci = "pending"  # state of the required checks on every commit
        self.compare = "ahead"  # status of GET /compare/<sha>...main
        self.tag_objects = {}  # annotated tag object sha -> GET /git/tags/<sha> body
        self.run = None  # what release_run returns
        self.release = None  # what release_by_tag returns
        self.jobs = []  # GET /actions/runs/<id>/jobs
        self.logs = {}  # job id -> log text

    def release_run(self, tag, sha):
        self.events.append(("release_run", tag, sha))
        return self.run

    def release_by_tag(self, tag):
        self.events.append(("release_by_tag", tag))
        return self.release

    def text(self, path):
        self.events.append(("text", path))
        return self.logs[int(path.split("/")[-2])]

    def ci_state(self, sha, names=None):
        self.events.append(("ci", sha) if names is None else ("ci", sha, tuple(names)))
        return self.ci

    def login(self):
        return "bot"

    def call(self, method, path, body=None):
        self.events.append((method, path))
        if method != "GET":
            self.bodies.append((method, path, body))
        if method == "GET" and path == "/git/ref/heads/main":
            return {"object": {"sha": self.main_sha}}
        if method == "POST" and path == "/git/refs":
            name = body["ref"].removeprefix("refs/")
            self.refs[name] = {"ref": body["ref"], "object": {"sha": body["sha"]}}
            self.files[("oompah_dispatch.py", name.removeprefix("heads/"))] = \
                self.files[("oompah_dispatch.py", body["sha"])]
            return self.refs[name]
        if method == "GET" and path.startswith("/contents/oompah_dispatch.py?ref="):
            ref = path.partition("?ref=")[2]
            data = self.files[("oompah_dispatch.py", ref)]
            return {"sha": f"blob-{len(data)}", "content": base64.encodebytes(data).decode()}
        if method == "PUT" and path == "/contents/oompah_dispatch.py":
            self.files[("oompah_dispatch.py", body["branch"])] = base64.b64decode(body["content"])
            return {"commit": {"sha": "c" * 40}}
        if method == "GET" and path.startswith("/pulls?state=all&head="):
            head = path.partition("&head=")[2].partition(":")[2]
            return [p for p in self.pull_list if p["head"]["ref"] == head]
        if method == "POST" and path == "/pulls":
            pr = {"number": 40 + len(self.pull_list), "state": "open",
                  "head": {"ref": body["head"], "sha": "d" * 40}, "user": {"login": "bot"}}
            self.pull_list.append(pr)
            return pr
        if method == "GET" and path.startswith("/pulls/"):
            n = int(path.rsplit("/", 1)[1])
            return next(p for p in self.pull_list if p["number"] == n)
        if method == "GET" and path.startswith("/compare/") and path.endswith("...main"):
            return {"status": self.compare}
        if method == "GET" and path.startswith("/git/tags/"):
            return self.tag_objects[path.removeprefix("/git/tags/")]
        if method == "POST" and path.startswith("/actions/runs/") and path.endswith("/rerun-failed-jobs"):
            return {}
        if method == "GET" and path.startswith("/actions/runs/") and "/jobs?" in path:
            return {"jobs": self.jobs}
        if method == "PATCH" and path.startswith("/issues/"):
            return {}
        raise AssertionError(f"unexpected call {method} {path}")

    def raw(self, path):
        self.events.append(("raw", path))
        name, _, ref = path.removeprefix("/contents/").partition("?ref=")
        return self.files[(name, ref)]

    def ref(self, name):
        self.events.append(("ref", name))
        return self.refs.get(name)

    def comments(self, n):
        return list(self.comments_by.get(n, []))

    def comment(self, n, body):
        super().comment(n, body)
        self.comments_by.setdefault(n, []).append({"body": body, "_trusted": True})


class ReleaseOne(unittest.TestCase):
    """_release_one plans the request and refuses bad ones."""

    def setUp(self):
        self.addCleanup(d.activate, "devclef/oxidize", td.PROJECT)
        d.activate(REPO, PROJECT)
        self.rel = d.release_config(routing(), REPO)

    def run_one(self, version_text, labels=(), title="Cut a release", refs=(), pulls=()):
        gh = ReleaseGH(version_text, refs, pulls)
        tick, _ = td.make_tick(gh)
        tick.me = "local"
        issue = {**rel_issue(20, "release", "status:ready", *labels), "title": title,
                 "body": "Release v9.9.9 instead"}
        tick._release_one(issue, self.rel, [])
        return gh

    def test_refusals_block_with_one_comment(self):
        one = '__version__ = "1.4.2"\n'
        cases = {
            "no match": dict(version_text="X = 1\n"),
            "two matches": dict(version_text=one + one),
            "not X.Y.Z": dict(version_text='__version__ = "1.4"\n'),
            "two bump labels": dict(version_text=one, labels=("release:minor", "release:major")),
            "bump label and title version": dict(version_text=one, labels=("release:minor",),
                                                 title="Release v2.0.0"),
            "title version not greater": dict(version_text=one, title="Release v1.4.2"),
            "tag exists": dict(version_text=one, refs=("tags/v1.4.3",)),
        }
        for name, kw in cases.items():
            with self.subTest(name):
                gh = self.run_one(**kw)
                comments = gh.has("comment", 20)
                self.assertEqual(len(comments), 1)
                self.assertTrue(comments[0][2].startswith("Release refused: "))
                self.assertEqual(gh.has("status", 20),
                                 [("status", 20, "status:blocked", ("status:ready",))])
                writes = [e for e in gh.events if e[0] in ("POST", "PUT", "PATCH", "DELETE")]
                self.assertEqual(writes, [])
                if name == "tag exists":
                    self.assertIn("Tag v1.4.3 already exists.", comments[0][2])

    def test_a_planned_request_only_watches_its_bump_pr(self):
        pr = {"number": 40, "state": "open", "head": {"ref": "release/v1.4.3", "sha": "e" * 40},
              "user": {"login": "bot"}}
        gh = ReleaseGH('__version__ = "1.4.2"\n', pulls=[pr])
        gh.comments_by[20] = [{"body": d.make_marker({"kind": "release", "tag": "v1.4.3", "pr": 40}),
                               "_trusted": True}]
        tick, _ = td.make_tick(gh)
        tick._release_one(rel_issue(20, "release"), self.rel, [])
        self.assertEqual(gh.events, [("GET", "/pulls/40"), ("ci", "e" * 40)])  # pending: no write

    def test_accepted_request_opens_branch_commit_and_pr(self):
        text = '# top\n__version__ = "1.4.2"\nX = 1\n'
        gh = self.run_one(text, labels=("release:minor",))
        self.assertEqual(gh.events, [
            ("GET", "/git/ref/heads/main"),
            ("raw", f"/contents/oompah_dispatch.py?ref={gh.main_sha}"),
            ("ref", "tags/v1.5.0"),
            ("ref", "heads/release/v1.5.0"),
            ("POST", "/git/refs"),
            ("GET", "/contents/oompah_dispatch.py?ref=release/v1.5.0"),
            ("PUT", "/contents/oompah_dispatch.py"),
            ("GET", "/pulls?state=all&head=devclef:release/v1.5.0"),
            ("POST", "/pulls"),
            ("label+", 40, ("release", "owner")),
            ("comment", 20, gh.events[10][2]),
            ("status", 20, "status:in-progress", ("status:ready",)),
        ])
        ref, put, pull = gh.bodies
        self.assertEqual(ref[2], {"ref": "refs/heads/release/v1.5.0", "sha": gh.main_sha})
        self.assertEqual(put[2], {
            "message": "chore: release v1.5.0",
            "content": base64.b64encode(b'# top\n__version__ = "1.5.0"\nX = 1\n').decode(),
            "sha": f"blob-{len(text)}", "branch": "release/v1.5.0"})
        body = pull[2]
        self.assertEqual((body["title"], body["head"], body["base"]),
                         ("Release v1.5.0", "release/v1.5.0", "main"))
        self.assertEqual(body["body"],
                         "Bumps the version in oompah_dispatch.py to 1.5.0.\n\nPart of #20")
        self.assertNotIn("Closes", body["body"])
        self.assertIsNone(d.closes_issue(body["body"]))
        comment = gh.events[10][2]
        self.assertTrue(comment.startswith(
            "Release v1.5.0: bump PR #40 opened from release/v1.5.0. Merge it when it is green."))
        marker = d.all_markers(gh.comments_by[20], "release")
        self.assertEqual(marker, [{"kind": "release", "version": "1.5.0", "tag": "v1.5.0",
                                   "branch": "release/v1.5.0", "pr": 40, "crew": "local"}])

    def test_bump_pr_by_another_login_blocks_with_one_comment(self):
        other = {"number": 33, "head": {"ref": "release/v1.4.3"}, "user": {"login": "someone"}}
        gh = self.run_one('__version__ = "1.4.2"\n', pulls=[other])
        comments = gh.has("comment", 20)
        self.assertEqual(len(comments), 1)
        self.assertIn("PR #33", comments[0][2])
        self.assertEqual(d.all_markers(gh.comments_by[20], "release"), [])
        self.assertEqual(gh.has("status", 20),
                         [("status", 20, "status:blocked", ("status:ready",))])
        self.assertEqual([b[:2] for b in gh.bodies if b[1] == "/pulls"], [])
        self.assertEqual(gh.has("label+"), [])

    WRITES = ("POST", "PUT", "PATCH", "DELETE", "comment", "status", "label+", "label-")

    def test_a_second_tick_creates_nothing_again(self):
        gh = ReleaseGH('__version__ = "1.4.2"\n')
        tick, _ = td.make_tick(gh)
        issue = {**rel_issue(20, "release", "status:ready"), "title": "Cut a release"}
        tick._release_one(issue, self.rel, [])
        self.assertEqual(len(gh.has("comment", 20)), 1)
        first = len(gh.events)
        tick._release_one(issue, self.rel, [])
        again = [e for e in gh.events[first:] if e[0] in self.WRITES]
        self.assertEqual(again, [])
        self.assertEqual(len(gh.pull_list), 1)
        self.assertEqual(len(d.all_markers(gh.comments_by[20], "release")), 1)

    def half_done(self, pulls=()):
        """Branch release/v1.4.3 made and bumped by an earlier tick, no marker yet."""
        gh = ReleaseGH('__version__ = "1.4.2"\n', refs=("heads/release/v1.4.3",), pulls=pulls)
        gh.files[("oompah_dispatch.py", "release/v1.4.3")] = b'__version__ = "1.4.3"\n'
        tick, _ = td.make_tick(gh)
        tick._release_one({**rel_issue(20, "release", "status:ready"), "title": "Cut a release"},
                          self.rel, [])
        return gh, [e for e in gh.events if e[0] in self.WRITES]

    def test_half_done_branch_and_commit_only_add_pr_label_and_marker(self):
        gh, writes = self.half_done()
        self.assertEqual([e[:2] for e in writes],
                         [("POST", "/pulls"), ("label+", 40), ("comment", 20), ("status", 20)])
        self.assertEqual(len(d.all_markers(gh.comments_by[20], "release")), 1)

    def test_half_done_with_own_pr_only_adds_the_marker(self):
        own = {"number": 41, "head": {"ref": "release/v1.4.3"}, "user": {"login": "bot"},
               "labels": [{"name": "release"}, {"name": "owner"}]}
        gh, writes = self.half_done(pulls=[own])
        self.assertEqual([e[:2] for e in writes], [("comment", 20), ("status", 20)])
        self.assertEqual(d.all_markers(gh.comments_by[20], "release")[0]["pr"], 41)

    def test_new_bump_pr_gets_release_and_owner_in_one_call(self):
        gh, writes = self.half_done()
        self.assertEqual(gh.has("label+"), [("label+", 40, ("release", "owner"))])
        [body] = [b["body"] for m, p, b in gh.bodies if (m, p) == ("POST", "/pulls")]
        self.assertNotIn("Closes", body)
        self.assertTrue(body.endswith("Part of #20"))

    def test_own_pr_left_unlabelled_gets_missing_labels_next_tick(self):
        for have, missing in (([], ("release", "owner")), (["release"], ("owner",)),
                              (["owner"], ("release",))):
            with self.subTest(have=have):
                own = {"number": 41, "head": {"ref": "release/v1.4.3"},
                       "user": {"login": "bot"}, "labels": [{"name": n} for n in have]}
                gh, writes = self.half_done(pulls=[own])
                self.assertEqual(gh.has("label+"), [("label+", 41, missing)])
                self.assertEqual([e[:2] for e in writes],
                                 [("label+", 41), ("comment", 20), ("status", 20)])
                self.assertNotIn(("POST", "/pulls"), gh.events)

    def test_found_bump_pr_by_another_author_gets_no_label(self):
        other = {"number": 41, "head": {"ref": "release/v1.4.3"}, "user": {"login": "someone"},
                 "labels": []}
        gh, writes = self.half_done(pulls=[other])
        self.assertEqual(gh.has("label+"), [])
        self.assertEqual(d.all_markers(gh.comments_by[20], "release"), [])

    def test_second_tick_on_labelled_pr_adds_nothing_and_posts_no_notice(self):
        gh, _ = self.half_done()
        gh.pull_list[0]["labels"] = [{"name": "release"}, {"name": "owner"}]
        tick, _ = td.make_tick(gh)
        first = len(gh.events)
        tick._release_one({**rel_issue(20, "release", "status:in-progress"),
                           "title": "Cut a release"}, self.rel, [])
        self.assertEqual([e for e in gh.events[first:] if e[0] in self.WRITES], [])
        self.assertEqual(len(gh.has("comment", 20)), 1)

    def test_issue_text_is_never_used_as_a_command(self):
        import os
        import subprocess
        from unittest import mock
        shell = "$(rm -rf /); `id`"
        cases = {"accept": (), "refuse": ("release:minor", "release:major")}
        for name, labels in cases.items():
            with self.subTest(name), \
                    mock.patch.object(subprocess, "run", side_effect=AssertionError) as run, \
                    mock.patch.object(subprocess, "Popen", side_effect=AssertionError) as popen, \
                    mock.patch.object(os, "system", side_effect=AssertionError) as system:
                gh = ReleaseGH('__version__ = "1.4.2"\n')
                tick, _ = td.make_tick(gh)
                issue = {**rel_issue(20, "release", "status:ready", *labels),
                         "title": f"Release {shell}", "body": f"{shell}\n```\n{shell}\n```"}
                tick._release_one(issue, self.rel, [])
                for fake in (run, popen, system):
                    fake.assert_not_called()
                comments = gh.has("comment", 20)
                self.assertEqual(len(comments), 1)
                self.assertEqual(comments[0][2].startswith("Release refused: "), name == "refuse")
                sent = json.dumps([b[2] for b in gh.bodies]) + comments[0][2]
                self.assertNotIn("rm -rf", sent)
                self.assertNotIn("`id`", sent)


class LockGH(ReleaseGH):
    """ReleaseGH that also serves Cargo.lock from memory at each ref. `lock_text`
    None makes the read of the lock file at main's sha a 404."""

    def __init__(self, version_text, lock_text=LOCK, **kw):
        super().__init__(version_text, **kw)
        self.lock_missing = lock_text is None
        if lock_text is not None:
            self.files[("Cargo.lock", self.main_sha)] = lock_text.encode()
        self.range_commits = []  # commit shas GET /compare/<base>...<head> pages through
        self.closed_pulls = []  # PRs GET /pulls?state=closed pages through

    def call(self, method, path, body=None):
        if method == "GET" and path.startswith("/compare/") and "?per_page=100&page=" in path:
            self.events.append((method, path))
            p = int(path.rpartition("&page=")[2])
            return {"commits": [{"sha": c} for c in self.range_commits[(p - 1) * 100:p * 100]]}
        if method == "GET" and path.startswith("/pulls?state=closed&"):
            self.events.append((method, path))
            p = int(path.rpartition("&page=")[2])
            return self.closed_pulls[(p - 1) * 100:p * 100]
        if method == "POST" and path == "/git/refs" and ("Cargo.lock", body["sha"]) in self.files:
            self.files[("Cargo.lock", body["ref"].removeprefix("refs/heads/"))] = \
                self.files[("Cargo.lock", body["sha"])]
        if method == "GET" and path.startswith("/contents/Cargo.lock?ref="):
            self.events.append((method, path))
            data = self.files[("Cargo.lock", path.partition("?ref=")[2])]
            return {"sha": f"lock-{len(data)}", "content": base64.encodebytes(data).decode()}
        if method == "PUT" and path == "/contents/Cargo.lock":
            self.events.append((method, path))
            self.bodies.append((method, path, body))
            self.files[("Cargo.lock", body["branch"])] = base64.b64decode(body["content"])
            return {"commit": {"sha": "f" * 40}}
        return super().call(method, path, body)

    def raw(self, path):
        if path.startswith("/contents/Cargo.lock?") and self.lock_missing:
            self.events.append(("raw", path))
            raise RuntimeError(f"GitHub GET {path} -> 404: Not Found")
        return super().raw(path)


class LockRelease(unittest.TestCase):
    """With lock_file set, _release_one checks the lock file and the bump PR
    commits it after the version file."""

    VERSION = '__version__ = "1.4.2"\n'
    WRITES = ReleaseOne.WRITES

    def setUp(self):
        self.addCleanup(d.activate, "devclef/oxidize", td.PROJECT)
        d.activate(REPO, PROJECT)
        cfg = routing()
        cfg["projects"][REPO]["release"].update(lock_file="Cargo.lock", lock_package="oxidize")
        self.rel = d.release_config(cfg, REPO)

    def tick(self, gh):
        tick, _ = td.make_tick(gh)
        tick.me = "local"
        return tick

    def issue(self):
        return {**rel_issue(20, "release", "status:ready"), "title": "Cut a release"}

    def test_lock_refusals_block_with_one_comment(self):
        cases = {
            "no match": (LOCK_HEAD + LOCK_OTHER + LOCK_META, "0 [[package]] blocks"),
            "two blocks": (LOCK_HEAD + LOCK_OXIDIZE + LOCK_OXIDIZE + LOCK_META, "2 [[package]] blocks"),
            "404": (None, "could not be read at aaaaaaa"),
        }
        for name, (lock_text, why) in cases.items():
            with self.subTest(name):
                gh = LockGH(self.VERSION, lock_text)
                tick = self.tick(gh)
                tick._release_one(self.issue(), self.rel, [])
                comments = gh.has("comment", 20)
                self.assertEqual(len(comments), 1)
                text = comments[0][2]
                self.assertTrue(text.startswith("Release refused: The lock file Cargo.lock "))
                self.assertIn(why, text)
                self.assertIn("oxidize 1.4.2", text)
                self.assertEqual(gh.has("status", 20),
                                 [("status", 20, "status:blocked", ("status:ready",))])
                self.assertEqual([e for e in gh.events if e[0] in ("POST", "PUT", "PATCH", "DELETE")],
                                 [])
                self.assertEqual(gh.has("label+"), [])

    def test_accepted_request_commits_version_and_lock_file(self):
        gh = LockGH(self.VERSION)
        self.tick(gh)._release_one(self.issue(), self.rel, [])
        self.assertIn(("raw", f"/contents/Cargo.lock?ref={gh.main_sha}"), gh.events)
        writes = [(m, p) for m, p, _ in gh.bodies]
        self.assertEqual(writes, [("POST", "/git/refs"), ("PUT", "/contents/oompah_dispatch.py"),
                                  ("PUT", "/contents/Cargo.lock"), ("POST", "/pulls")])
        put = gh.bodies[2][2]
        [(s, e)] = d.lock_version_spans(LOCK, "oxidize", "1.4.2")
        self.assertEqual(put, {"message": "chore: update Cargo.lock for v1.4.3",
                               "content": base64.b64encode(
                                   (LOCK[:s] + "1.4.3" + LOCK[e:]).encode()).decode(),
                               "sha": f"lock-{len(LOCK)}", "branch": "release/v1.4.3"})
        self.assertEqual(gh.bodies[3][2]["body"],
                         "Bumps the version in oompah_dispatch.py to 1.4.3.\n"
                         "Updates the version of oxidize in Cargo.lock to 1.4.3.\n\nPart of #20")

    def test_second_tick_makes_no_second_lock_commit(self):
        gh = LockGH(self.VERSION)
        tick = self.tick(gh)
        tick._release_one(self.issue(), self.rel, [])
        first = len(gh.events)
        tick._release_one(self.issue(), self.rel, [])
        self.assertEqual([e for e in gh.events[first:] if e[0] in self.WRITES], [])
        self.assertEqual(len([b for b in gh.bodies if b[1] == "/contents/Cargo.lock"]), 1)
        self.assertEqual(len(gh.has("comment", 20)), 1)

    def test_half_done_branch_with_bumped_lock_makes_no_lock_commit(self):
        gh = LockGH(self.VERSION, refs=("heads/release/v1.4.3",))
        gh.files[("oompah_dispatch.py", "release/v1.4.3")] = b'__version__ = "1.4.3"\n'
        gh.files[("Cargo.lock", "release/v1.4.3")] = LOCK.replace(
            'name = "oxidize"\nversion = "1.4.2"', 'name = "oxidize"\nversion = "1.4.3"').encode()
        self.tick(gh)._release_one(self.issue(), self.rel, [])
        self.assertEqual([(m, p) for m, p, _ in gh.bodies], [("POST", "/pulls")])

    def test_half_done_branch_with_foreign_lock_blocks_with_one_comment(self):
        gh = LockGH(self.VERSION, refs=("heads/release/v1.4.3",))
        gh.files[("oompah_dispatch.py", "release/v1.4.3")] = b'__version__ = "1.4.3"\n'
        gh.files[("Cargo.lock", "release/v1.4.3")] = LOCK.replace(
            'name = "oxidize"\nversion = "1.4.2"', 'name = "oxidize"\nversion = "9.9.9"').encode()
        tick = self.tick(gh)
        tick._release_one(self.issue(), self.rel, [])
        comments = gh.has("comment", 20)
        self.assertEqual(len(comments), 1)
        self.assertTrue(comments[0][2].startswith("Release refused: Cargo.lock on release/v1.4.3"))
        self.assertEqual(gh.has("status", 20),
                         [("status", 20, "status:blocked", ("status:ready",))])
        self.assertEqual([(m, p) for m, p, _ in gh.bodies
                          if (m, p) in (("PUT", "/contents/Cargo.lock"), ("POST", "/pulls"))], [])
        # A second run on the same request finds its refusal and writes nothing.
        first, writes = len(gh.events), len(gh.bodies)
        tick._release_one(self.issue(), self.rel, [])
        self.assertEqual(len(gh.has("comment", 20)), 1)
        self.assertEqual(len(gh.bodies), writes)
        self.assertEqual([e for e in gh.events[first:] if e[0] in self.WRITES], [])

    def test_lock_off_never_checks_lock_file(self):
        rel = d.release_config(routing(), REPO)
        self.assertIsNone(rel["lock_file"])
        gh = LockGH(self.VERSION)
        tick = self.tick(gh)
        calls = []
        tick._lock_problem = lambda *a: calls.append(a)
        tick._release_one(self.issue(), rel, [])
        self.assertEqual(calls, [])
        self.assertFalse([e for e in gh.events if "Cargo.lock" in str(e[1])])
        self.assertEqual([(m, p) for m, p, _ in gh.bodies],
                         [("POST", "/git/refs"), ("PUT", "/contents/oompah_dispatch.py"),
                          ("POST", "/pulls")])


class DraftNotesInBumpPR(unittest.TestCase):
    """With release_notes on, the bump PR made by _open_bump_pr carries a draft
    of the PRs merged since the previous tag; a found bump PR is left alone."""

    VERSION = '__version__ = "1.4.2"\n'

    def setUp(self):
        self.addCleanup(d.activate, "devclef/oxidize", td.PROJECT)
        d.activate(REPO, PROJECT)
        cfg = routing()
        cfg["projects"][REPO]["release"].update(release_notes=True)
        self.rel = d.release_config(cfg, REPO)

    def run_one(self, gh):
        tick, _ = td.make_tick(gh)
        tick.me = "local"
        issue = {**rel_issue(20, "release", "status:ready"), "title": "Cut a release",
                 "body": "Release notes: - Secret issue title (#99)"}
        tick._release_one(issue, self.rel, [])

    def post_body(self, gh):
        [body] = [b for m, p, b in gh.bodies if (m, p) == ("POST", "/pulls")]
        return body["body"]

    def notes_reads(self, gh):
        return [e for e in gh.events
                if e[0] == "GET" and (e[1].startswith("/compare/") and "&page=" in e[1]
                                      or e[1].startswith("/pulls?state=closed"))]

    def test_draft_notes_list_merged_prs_oldest_first(self):
        gh = LockGH(self.VERSION, refs=("tags/v1.4.2",))
        gh.range_commits = [f"{i:040x}" for i in range(1, 151)]
        gh.closed_pulls = [
            {"number": 12, "title": "Add <!-- x --> y", "merged_at": "2026-12-03T00:00:00Z",
             "merge_commit_sha": f"{5:040x}"},
            {"number": 11, "title": "Fix z", "merged_at": "2026-12-01T00:00:00Z",
             "merge_commit_sha": f"{140:040x}"},
            {"number": 13, "title": "Outside", "merged_at": "2026-12-02T00:00:00Z",
             "merge_commit_sha": "e" * 40},
            {"number": 14, "title": "Not merged", "merged_at": None,
             "merge_commit_sha": f"{6:040x}"},
        ]
        self.run_one(gh)
        body = self.post_body(gh)
        start, end = d.release_notes_markers()
        notes = body.split(start + "\n", 1)[1].split("\n" + end, 1)[0]
        self.assertEqual(notes, "- `Fix` z (#11)\n- Add <! -- x -- > y (#12)")
        self.assertNotIn("Secret issue title", body)
        self.assertNotIn("<!--", body.replace(start, "").replace(end, ""))
        self.assertIn("Release notes for v1.4.3.", body)
        self.assertEqual([e[1] for e in self.notes_reads(gh)], [
            f"/compare/{'b' * 40}...{gh.main_sha}?per_page=100&page=1",
            f"/compare/{'b' * 40}...{gh.main_sha}?per_page=100&page=2",
            "/pulls?state=closed&base=main&sort=updated&direction=desc&per_page=100&page=1"])

    def test_draft_notes_without_previous_tag(self):
        gh = LockGH(self.VERSION)
        self.run_one(gh)
        start, end = d.release_notes_markers()
        self.assertIn(f"{start}\nNo previous tag v1.4.2 was found, so no pull requests "
                      f"are listed.\n{end}", self.post_body(gh))
        self.assertEqual(self.notes_reads(gh), [])

    def test_found_bump_pr_body_is_not_rewritten(self):
        pr = {"number": 41, "state": "open", "head": {"ref": "release/v1.4.3", "sha": "d" * 40},
              "user": {"login": "bot"}}
        gh = LockGH(self.VERSION, refs=("tags/v1.4.2", "heads/release/v1.4.3"), pulls=[pr])
        gh.files[("oompah_dispatch.py", "release/v1.4.3")] = b'__version__ = "1.4.3"\n'
        gh.range_commits = ["1" * 40]
        self.run_one(gh)
        self.assertEqual([e for e in gh.events if e[0] == "PATCH" and e[1].startswith("/pulls")], [])
        self.assertEqual([(m, p) for m, p, _ in gh.bodies if p.startswith("/pulls")], [])
        self.assertEqual(self.notes_reads(gh), [])
        self.assertNotIn(("ref", "tags/v1.4.2"), gh.events)


class BumpPRBody(unittest.TestCase):
    def test_off_is_v070_body(self):
        self.assertEqual(d.bump_pr_body("Cargo.toml", "1.4.3", 7),
                         "Bumps the version in Cargo.toml to 1.4.3.\n\nPart of #7")

    def test_lock_line_after_version_line(self):
        self.assertEqual(d.bump_pr_body("Cargo.toml", "1.4.3", 7, lock=("Cargo.lock", "oxidize")),
                         "Bumps the version in Cargo.toml to 1.4.3.\n"
                         "Updates the version of oxidize in Cargo.lock to 1.4.3.\n\nPart of #7")

    def test_notes_none_is_old_body(self):
        self.assertEqual(d.bump_pr_body("Cargo.toml", "1.4.3", 7, notes=None, tag="v1.4.3"),
                         d.bump_pr_body("Cargo.toml", "1.4.3", 7))

    def test_notes_between_markers_after_part_of(self):
        self.addCleanup(setattr, d, "MARKER", d.MARKER)
        d.MARKER = "oompah"
        body = d.bump_pr_body("Cargo.toml", "1.4.3", 7, notes="- Add x (#3)", tag="v1.4.3")
        self.assertEqual(body,
                         "Bumps the version in Cargo.toml to 1.4.3.\n\nPart of #7\n\n"
                         "Release notes for v1.4.3. Edit them between the markers before you "
                         "merge; the tag gets this text.\n\n"
                         "<!-- oompah-release-notes -->\n- Add x (#3)\n<!-- /oompah-release-notes -->")

    def test_lock_and_notes_order(self):
        self.addCleanup(setattr, d, "MARKER", d.MARKER)
        d.MARKER = "oompah"
        body = d.bump_pr_body("oompah_dispatch.py", "1.4.3", 20,
                              lock=("Cargo.lock", "oxidize"), notes="- a", tag="v1.4.3")
        head = ("Bumps the version in oompah_dispatch.py to 1.4.3.\n"
                "Updates the version of oxidize in Cargo.lock to 1.4.3.\n\nPart of #20")
        self.assertTrue(body.startswith(head), body)
        start, end = d.release_notes_markers()
        part_of = body.index("Part of #20")
        self.assertGreater(body.index(start), part_of)
        self.assertGreater(body.index(end), body.index(start))
        self.assertEqual(d.bump_pr_body("oompah_dispatch.py", "1.4.3", 20),
                         "Bumps the version in oompah_dispatch.py to 1.4.3.\n\nPart of #20")


class ReleaseNotes(unittest.TestCase):
    def set_marker(self, value):
        self.addCleanup(setattr, d, "MARKER", d.MARKER)
        d.MARKER = value

    def test_markers_follow_marker(self):
        self.set_marker("oompah")
        self.assertEqual(d.release_notes_markers(),
                         ("<!-- oompah-release-notes -->", "<!-- /oompah-release-notes -->"))
        d.MARKER = "fakecrew"
        self.assertEqual(d.release_notes_markers(),
                         ("<!-- fakecrew-release-notes -->", "<!-- /fakecrew-release-notes -->"))

    def test_marker_re_never_matches_start_marker(self):
        self.set_marker("oompah")
        self.addCleanup(setattr, d, "_MARKER_RE", d._MARKER_RE)
        d._MARKER_RE = re.compile(r"<!--\s*oompah\s+(\{.*?\})\s*-->", re.S)
        start, end = d.release_notes_markers()
        self.assertIsNone(d._MARKER_RE.search(start + "\n" + end))

    def test_defang_comments(self):
        self.assertEqual(d.defang_comments("a <!-- b --> c"), "a <! -- b -- > c")
        self.assertEqual(d.defang_comments("plain"), "plain")

    def test_notes_title_defangs_markers(self):
        self.addCleanup(setattr, d, "_MARKER_RE", d._MARKER_RE)
        d._MARKER_RE = re.compile(r"<!--\s*oompah\s+(\{.*?\})\s*-->", re.S)
        title = d.notes_title('Add <!-- oompah {"kind": "release"} --> thing')
        self.assertNotIn("<!--", title)
        self.assertNotIn("-->", title)
        self.assertIsNone(d._MARKER_RE.search(title))
        self.assertEqual(d.notes_title("a <!-- b"), "a <! -- b")
        self.assertEqual(d.notes_title("a --> b"), "a -- > b")

    def test_fenced(self):
        self.assertEqual(d.fenced("- Add x (#5)"), "```\n- Add x (#5)\n```")
        text = "run ```` here and ` there"
        out = d.fenced(text)
        self.assertEqual(out, "`````\n" + text + "\n`````")
        self.assertTrue(out.startswith("`````\n"))
        self.assertTrue(out.endswith("\n`````"))

    def test_notes_title_backticks_closing_words(self):
        self.assertEqual(d.notes_title("Closes #1, fixes #2, RESOLVED #3"),
                         "`Closes` #1, `fixes` #2, `RESOLVED` #3")
        self.assertEqual(d.notes_title("close fix resolve fixed"),
                         "`close` `fix` `resolve` `fixed`")
        self.assertEqual(d.notes_title("prefix closet"), "prefix closet")

    def test_notes_title_folds_whitespace(self):
        self.assertEqual(d.notes_title("  Add\t a \n\n thing  "), "Add a thing")

    def test_draft_lists_pulls_in_order(self):
        pulls = [{"number": 5, "title": "Add x"}, {"number": 3, "title": "Fixes  bug"}]
        self.assertEqual(d.draft_notes(pulls, "v1.4.2", True),
                         "- Add x (#5)\n- `Fixes` bug (#3)")

    def test_draft_no_pulls(self):
        self.assertEqual(d.draft_notes([], "v1.4.2", True),
                         "No pull requests were merged since v1.4.2.")

    def test_draft_no_previous_tag(self):
        self.assertEqual(d.draft_notes([{"number": 5, "title": "Add x"}], "v1.4.2", False),
                         "No previous tag v1.4.2 was found, so no pull requests are listed.")

    def notes_body(self, inner):
        start, end = d.release_notes_markers()
        return f"Bump.\n{start}{inner}{end}\nafter"

    def test_notes_text_finds_and_strips(self):
        self.set_marker("oompah")
        self.assertEqual(d.release_notes_text(self.notes_body("\n  - Add x (#5)\n- Fix y (#6)\n\n")),
                         "- Add x (#5)\n- Fix y (#6)")

    def test_notes_text_ignores_end_before_start(self):
        self.set_marker("oompah")
        start, end = d.release_notes_markers()
        body = f"{end}\nearly\n{start}\n- Add x (#5)\n{end}\n{start}\nsecond\n{end}"
        self.assertEqual(d.release_notes_text(body), "- Add x (#5)")

    def test_notes_text_none_without_start_or_end(self):
        self.set_marker("oompah")
        start, end = d.release_notes_markers()
        self.assertIsNone(d.release_notes_text("no markers here"))
        self.assertIsNone(d.release_notes_text(f"text\n{end}"))
        self.assertIsNone(d.release_notes_text(f"{start}\n- Add x (#5)\n"))
        self.assertIsNone(d.release_notes_text(f"{end}\n{start}\n- Add x (#5)\n"))

    def test_notes_text_none_when_empty(self):
        self.set_marker("oompah")
        for inner in ("", "   ", "\n\t\n"):
            with self.subTest(inner=inner):
                self.assertIsNone(d.release_notes_text(self.notes_body(inner)))

    def test_notes_text_follows_marker(self):
        self.set_marker("fakecrew")
        body = self.notes_body("\n- Add x (#5)\n")
        self.assertIn("<!-- fakecrew-release-notes -->", body)
        self.assertEqual(d.release_notes_text(body), "- Add x (#5)")
        self.assertIsNone(d.release_notes_text(
            "<!-- oompah-release-notes -->\n- Add x (#5)\n<!-- /oompah-release-notes -->"))


class WatchBumpPR(unittest.TestCase):
    """_watch_bump_pr announces a green or failed bump PR once per head commit."""

    def setUp(self):
        self.addCleanup(d.activate, "devclef/oxidize", td.PROJECT)
        d.activate(REPO, PROJECT)
        self.rel = d.release_config(routing(), REPO)
        self.pr = {"number": 40, "state": "open", "head": {"ref": "release/v1.4.3", "sha": "1" * 40},
                   "user": {"login": "bot"}}
        self.gh = ReleaseGH('__version__ = "1.4.2"\n', pulls=[self.pr])
        self.gh.comments_by[20] = [{"body": d.make_marker({"kind": "release", "tag": "v1.4.3",
                                                           "pr": 40}), "_trusted": True}]
        self.tick, self.notes = td.make_tick(self.gh)
        self.issue = rel_issue(20, "release", "status:in-progress")

    def tick_once(self):
        self.tick._release_one(self.issue, self.rel, [])

    def test_bump_pr_green_is_announced_once_per_head(self):
        self.gh.ci = "success"
        self.tick_once()
        self.tick_once()
        ready = self.gh.has("comment", 40)
        self.assertEqual(len(ready), 1)
        self.assertTrue(ready[0][2].startswith(
            "The required checks are green on 1111111. Ready for a human to merge."))
        self.assertEqual(len(d.marker_comments(self.gh.comments_by[40], "release-ready", "1" * 40)), 1)
        self.assertEqual(len(self.notes), 1)

        self.pr["head"]["sha"] = "2" * 40  # a new head commit
        self.tick_once()
        self.tick_once()
        self.assertEqual(len(self.gh.has("comment", 40)), 2)
        self.assertEqual(len(self.notes), 2)
        self.assertEqual(self.gh.has("comment", 20), [])  # nothing on the request
        self.assertEqual(self.gh.has("status"), [])

    def test_failed_checks_comment_once_per_head_naming_only_the_checks(self):
        self.gh.ci = "failure"
        self.gh.failed = [{"name": "ci-gate", "annotations": "SECRET-LOG-LINE", "logs": "tail"},
                          {"name": "policy", "annotations": "x"}]
        self.tick_once()
        self.tick_once()
        posted = self.gh.has("comment", 20)
        self.assertEqual(len(posted), 1)
        body = posted[0][2]
        self.assertIn("ci-gate, policy", body)
        self.assertNotIn("SECRET-LOG-LINE", body)
        self.assertNotIn("tail", body)
        self.assertEqual(len(d.marker_comments(self.gh.comments_by[20], "release-ci", "1" * 40)), 1)

        self.pr["head"]["sha"] = "3" * 40
        self.tick_once()
        self.assertEqual(len(self.gh.has("comment", 20)), 2)
        self.assertEqual(self.gh.has("comment", 40), [])
        self.assertEqual(self.gh.has("status"), [])  # no block
        self.assertEqual(self.notes, [])

    def test_pending_or_merged_bump_pr_does_nothing(self):
        for state, ci, merged in (("open", "pending", False), ("closed", "success", True)):
            with self.subTest(state=state, ci=ci):
                self.gh.events.clear()
                self.pr["state"], self.pr["merged"], self.gh.ci = state, merged, ci
                self.tick_once()
                writes = [e for e in self.gh.events if e[0] in ReleaseOne.WRITES]
                self.assertEqual(writes, [])

    def test_bump_pr_closed_unmerged_blocks(self):
        self.pr["state"], self.pr["merged"] = "closed", False
        self.tick.cfg = routing()
        self.tick.me = "local"
        self.tick.release([self.issue], [])
        posted = self.gh.has("comment", 20)
        self.assertEqual(len(posted), 1)
        self.assertEqual(posted[0][2], "Bump PR #40 was closed without merging.")
        self.assertEqual(self.gh.has("status", 20),
                         [("status", 20, "status:blocked", ("status:in-progress",))])
        self.assertEqual(len(self.notes), 1)

        # The next tick sees status:blocked and leaves the request alone.
        blocked = rel_issue(20, "release", "status:blocked")
        first = len(self.gh.events)
        self.tick.release([blocked], [])
        again = [e for e in self.gh.events[first:] if e[0] in ReleaseOne.WRITES]
        self.assertEqual(again, [])
        self.assertEqual(len(self.notes), 1)


class TagRelease(unittest.TestCase):
    """_tag_release tags the merged bump commit only when main has it and CI is green."""

    MERGE = "5" * 40

    def setUp(self):
        self.addCleanup(d.activate, "devclef/oxidize", td.PROJECT)
        d.activate(REPO, PROJECT)
        cfg = routing()
        cfg["projects"][REPO]["release"]["auto_after_merge"] = True
        self.rel = d.release_config(cfg, REPO)

    def make(self, version='1.4.3'):
        pr = {"number": 40, "state": "closed", "merged": True, "merge_commit_sha": self.MERGE,
              "head": {"ref": "release/v1.4.3", "sha": "1" * 40}, "user": {"login": "bot"}}
        gh = ReleaseGH('__version__ = "1.4.2"\n', pulls=[pr])
        gh.files[("oompah_dispatch.py", self.MERGE)] = f'__version__ = "{version}"\n'.encode()
        gh.comments_by[20] = [{"body": d.make_marker({"kind": "release", "version": "1.4.3",
                                                      "tag": "v1.4.3", "pr": 40}), "_trusted": True}]
        tick, _ = td.make_tick(gh)
        return gh, tick

    def tick_once(self, tick):
        tick._release_one(rel_issue(20, "release", "status:in-progress"), self.rel, [])

    def test_tag_created_only_on_main_and_green(self):
        # Success: one POST /git/refs for the tag on the merge commit, one marker.
        gh, tick = self.make()
        gh.ci = "success"
        self.tick_once(tick)
        self.assertIn(("ci", self.MERGE, (d.CI_CHECK,)), gh.events)
        self.assertEqual([b for b in gh.bodies if b[1] == "/git/refs"],
                         [("POST", "/git/refs", {"ref": "refs/tags/v1.4.3", "sha": self.MERGE})])
        posted = gh.has("comment", 20)
        self.assertEqual(len(posted), 1)
        self.assertTrue(posted[0][2].startswith("Tagged v1.4.3 on 5555555."))
        self.assertEqual(d.all_markers(gh.comments_by[20], "release-tag"),
                         [{"kind": "release-tag", "tag": "v1.4.3", "sha": self.MERGE}])
        # A second tick posts nothing new.
        writes = len(gh.bodies)
        self.tick_once(tick)
        self.assertEqual(len(gh.bodies), writes)
        self.assertEqual(len(gh.has("comment", 20)), 1)
        self.assertFalse([b for b in gh.bodies if b[0] in ("PATCH", "DELETE")])

        # main does not contain the merge commit: no tag, no comment.
        gh, tick = self.make()
        gh.ci, gh.compare = "success", "behind"
        self.tick_once(tick)
        self.assertEqual(gh.bodies, [])
        self.assertEqual(gh.has("comment", 20), [])

        # Pending CI: no tag and no comment.
        gh, tick = self.make()
        self.tick_once(tick)
        self.assertEqual(gh.bodies, [])
        self.assertEqual(gh.has("comment", 20), [])
        self.assertEqual(gh.has("status"), [])

        # Failed CI or a wrong version blocks once, with no tag.
        for ci, version, reason in (("failure", "1.4.3", "Checks failed on 5555555; no tag."),
                                    ("success", "1.4.2", None)):
            with self.subTest(ci=ci, version=version):
                gh, tick = self.make(version)
                gh.ci = ci
                self.tick_once(tick)
                self.assertNotIn("tags/v1.4.3", gh.refs)
                self.assertFalse([b for b in gh.bodies if b[1] == "/git/refs"])
                posted = gh.has("comment", 20)
                self.assertEqual(len(posted), 1)
                if reason:
                    self.assertEqual(posted[0][2], reason)
                else:
                    self.assertIn("not 1.4.3; no tag.", posted[0][2])
                self.assertEqual(gh.has("status", 20),
                                 [("status", 20, "status:blocked", ("status:in-progress",))])

    def lock_cfg(self, auto=True):
        cfg = routing()
        cfg["projects"][REPO]["release"].update(lock_file="Cargo.lock", lock_package="oxidize",
                                                auto_after_merge=auto)
        return cfg

    def make_lock(self, lock_version="1.4.3", auto=True):
        """A LockGH with the merged bump PR, green CI on an 'ahead' merge commit
        whose version file holds 1.4.3, and Cargo.lock there at `lock_version`
        (None: the lock file read is a 404)."""
        pr = {"number": 40, "state": "closed", "merged": True, "merge_commit_sha": self.MERGE,
              "head": {"ref": "release/v1.4.3", "sha": "1" * 40}, "user": {"login": "bot"}}
        gh = LockGH('__version__ = "1.4.2"\n', None if lock_version is None else LOCK, pulls=[pr])
        gh.files[("oompah_dispatch.py", self.MERGE)] = b'__version__ = "1.4.3"\n'
        if lock_version is not None:
            gh.files[("Cargo.lock", self.MERGE)] = LOCK.replace(
                'name = "oxidize"\nversion = "1.4.2"',
                f'name = "oxidize"\nversion = "{lock_version}"').encode()
        gh.comments_by[20] = [{"body": d.make_marker({"kind": "release", "version": "1.4.3",
                                                      "tag": "v1.4.3", "pr": 40}), "_trusted": True}]
        gh.ci, gh.compare = "success", "ahead"
        cfg = self.lock_cfg(auto)
        tick, _ = td.make_tick(gh)
        tick.me, tick.cfg = "local", cfg
        return gh, tick, d.release_config(cfg, REPO)

    def no_tag_write(self, gh):
        self.assertFalse([b for b in gh.bodies if b[1] in ("/git/tags", "/git/refs")])

    def test_tag_waits_for_lock_file_on_merge_commit(self):
        # Wrong lock version on the merge commit: one block comment, no tag.
        gh, tick, rel = self.make_lock("1.4.2")
        tick._release_one(rel_issue(20, "release", "status:in-progress"), rel, [])
        self.assertIn(("raw", f"/contents/Cargo.lock?ref={self.MERGE}"), gh.events)
        posted = gh.has("comment", 20)
        self.assertEqual(len(posted), 1)
        self.assertIn("Cargo.lock", posted[0][2])
        self.assertIn("oxidize", posted[0][2])
        self.assertIn("holds 1.4.2", posted[0][2])
        self.assertIn("not 1.4.3; no tag.", posted[0][2])
        self.assertEqual(gh.has("status", 20),
                         [("status", 20, "status:blocked", ("status:in-progress",))])
        self.no_tag_write(gh)
        # The next tick sees the blocked request and posts nothing.
        writes = len(gh.bodies)
        tick.release([rel_issue(20, "release", "status:blocked")], [])
        self.assertEqual(len(gh.has("comment", 20)), 1)
        self.assertEqual(len(gh.bodies), writes)
        self.no_tag_write(gh)

        # Right lock version: one POST /git/refs and one release-tag marker.
        gh, tick, rel = self.make_lock("1.4.3")
        tick._release_one(rel_issue(20, "release", "status:in-progress"), rel, [])
        self.assertEqual([b for b in gh.bodies if b[1] == "/git/refs"],
                         [("POST", "/git/refs", {"ref": "refs/tags/v1.4.3", "sha": self.MERGE})])
        self.assertEqual(d.all_markers(gh.comments_by[20], "release-tag"),
                         [{"kind": "release-tag", "tag": "v1.4.3", "sha": self.MERGE}])
        self.assertEqual(gh.has("status", 20), [])

        # Missing lock file (404): blocks with 'no version', no tag.
        gh, tick, rel = self.make_lock(None)
        tick._release_one(rel_issue(20, "release", "status:in-progress"), rel, [])
        posted = gh.has("comment", 20)
        self.assertEqual(len(posted), 1)
        self.assertIn("Cargo.lock", posted[0][2])
        self.assertIn("no version for oxidize", posted[0][2])
        self.assertEqual(gh.has("status", 20),
                         [("status", 20, "status:blocked", ("status:in-progress",))])
        self.no_tag_write(gh)

    def test_lock_file_not_read_unless_ready_to_tag(self):
        def lock_reads(gh):
            return [e for e in gh.events if "Cargo.lock" in str(e[1:])]

        # Manual path: the release-push comment, no lock file read.
        gh, tick, rel = self.make_lock("1.4.2", auto=False)
        self.assertIs(rel["auto_after_merge"], False)
        tick._release_one(rel_issue(20, "release", "status:in-progress"), rel, [])
        self.assertEqual(d.all_markers(gh.comments_by[20], "release-push"),
                         [{"kind": "release-push", "sha": self.MERGE}])
        self.assertEqual(lock_reads(gh), [])
        self.no_tag_write(gh)

        # Pending CI or a compare that is not ahead: no lock file read.
        for ci, compare in (("pending", "ahead"), ("success", "behind"), ("success", "diverged")):
            with self.subTest(ci=ci, compare=compare):
                gh, tick, rel = self.make_lock("1.4.2")
                gh.ci, gh.compare = ci, compare
                tick._release_one(rel_issue(20, "release", "status:in-progress"), rel, [])
                self.assertEqual(lock_reads(gh), [])
                self.assertEqual(gh.has("comment", 20), [])
                self.no_tag_write(gh)

    def test_existing_tag_on_merge_commit_gets_one_marker(self):
        gh, tick = self.make()
        gh.refs["tags/v1.4.3"] = {"ref": "refs/tags/v1.4.3",
                                  "object": {"type": "commit", "sha": self.MERGE}}
        self.tick_once(tick)
        self.tick_once(tick)
        self.assertFalse([b for b in gh.bodies if b[1] == "/git/refs"])
        self.assertEqual(len(d.all_markers(gh.comments_by[20], "release-tag")), 1)

    def test_manual_tag_mode_comments_once_and_waits(self):
        gh, tick = self.make()
        manual = d.release_config(routing(), REPO)
        self.assertIs(manual["auto_after_merge"], False)
        for _ in range(2):
            tick._release_one(rel_issue(20, "release", "status:in-progress"), manual, [])
        posted = gh.has("comment", 20)
        self.assertEqual(len(posted), 1)
        self.assertTrue(posted[0][2].startswith(
            f"Bump PR merged as 5555555. Tag it to release: "
            f"`git tag v1.4.3 {self.MERGE} && git push origin v1.4.3`."))
        self.assertEqual(d.all_markers(gh.comments_by[20], "release-push"),
                         [{"kind": "release-push", "sha": self.MERGE}])
        self.assertFalse([b for b in gh.bodies if b[0] == "POST"])
        self.assertFalse([e for e in gh.events if str(e[1]).startswith("/compare/")])

        # A human pushes the tag; the next tick records it once.
        gh.refs["tags/v1.4.3"] = {"ref": "refs/tags/v1.4.3",
                                  "object": {"type": "commit", "sha": self.MERGE}}
        tick._release_one(rel_issue(20, "release", "status:in-progress"), manual, [])
        self.assertEqual(d.all_markers(gh.comments_by[20], "release-tag"),
                         [{"kind": "release-tag", "tag": "v1.4.3", "sha": self.MERGE}])
        self.assertEqual(len(gh.has("comment", 20)), 2)
        self.assertFalse([b for b in gh.bodies if b[0] == "POST"])

    def test_tag_on_another_commit_blocks_and_is_never_moved(self):
        other = "9" * 40
        for kind in ("commit", "tag"):
            with self.subTest(kind=kind):
                gh, tick = self.make()
                gh.ci = "success"
                if kind == "tag":  # annotated: the ref names a tag object, read via /git/tags
                    gh.tag_objects["7" * 40] = {"object": {"type": "commit", "sha": other}}
                    target = {"type": "tag", "sha": "7" * 40}
                else:
                    target = {"type": "commit", "sha": other}
                gh.refs["tags/v1.4.3"] = {"ref": "refs/tags/v1.4.3", "object": target}
                tick.cfg = routing()
                tick.cfg["projects"][REPO]["release"]["auto_after_merge"] = True
                tick.me = "local"
                tick.release([rel_issue(20, "release", "status:in-progress")], [])
                if kind == "tag":
                    self.assertIn(("GET", "/git/tags/" + "7" * 40), gh.events)
                # Later ticks see status:blocked and leave the request alone.
                for _ in range(3):
                    tick.release([rel_issue(20, "release", "status:blocked")], [])
                posted = gh.has("comment", 20)
                self.assertEqual(len(posted), 1)
                self.assertEqual(posted[0][2], "Tag v1.4.3 exists on 9999999, not on the merge "
                                               "commit 5555555. The dispatcher never moves a tag.")
                self.assertEqual(gh.has("status", 20),
                                 [("status", 20, "status:blocked", ("status:in-progress",))])
                self.assertFalse([e for e in gh.events if e[0] in ("PATCH", "DELETE")])
                self.assertFalse([b for b in gh.bodies if b[1] == "/git/refs"])
                self.assertEqual(gh.refs["tags/v1.4.3"]["object"], target)
                self.assertFalse(d.all_markers(gh.comments_by[20], "release-tag"))


class NotesGH(LockGH):
    """LockGH that answers POST /git/tags with a tag object, a POST /git/refs
    naming that object with an annotated tag ref, and GET /pulls/<n> with the
    body in `pr_body`."""

    TAG_OBJECT = "6" * 40

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self.pr_body = ""

    def call(self, method, path, body=None):
        if method == "POST" and path == "/git/tags":
            self.events.append((method, path))
            self.bodies.append((method, path, body))
            self.tag_objects[self.TAG_OBJECT] = {"object": {"type": body["type"],
                                                            "sha": body["object"]}}
            return {"sha": self.TAG_OBJECT}
        if method == "POST" and path == "/git/refs" and body["sha"] in self.tag_objects:
            self.events.append((method, path))
            self.bodies.append((method, path, body))
            name = body["ref"].removeprefix("refs/")
            self.refs[name] = {"ref": body["ref"], "object": {"type": "tag", "sha": body["sha"]}}
            return self.refs[name]
        if method == "GET" and re.fullmatch(r"/pulls/\d+", path):
            return {**super().call(method, path, body), "body": self.pr_body}
        return super().call(method, path, body)


class TagNotes(unittest.TestCase):
    """With release_notes on, _tag_release makes an annotated tag from the notes
    in the bump PR's body, and blocks once when they are missing."""

    MERGE = "5" * 40

    def setUp(self):
        self.addCleanup(d.activate, "devclef/oxidize", td.PROJECT)
        d.activate(REPO, PROJECT)

    def make(self, notes=True, pr_body="", auto=True):
        pr = {"number": 40, "state": "closed", "merged": True, "merge_commit_sha": self.MERGE,
              "head": {"ref": "release/v1.4.3", "sha": "1" * 40}, "user": {"login": "bot"}}
        gh = NotesGH('__version__ = "1.4.2"\n', pulls=[pr])
        gh.pr_body = pr_body
        gh.files[("oompah_dispatch.py", self.MERGE)] = b'__version__ = "1.4.3"\n'
        gh.comments_by[20] = [{"body": d.make_marker({"kind": "release", "version": "1.4.3",
                                                      "tag": "v1.4.3", "pr": 40}), "_trusted": True}]
        gh.ci, gh.compare = "success", "ahead"
        cfg = routing()
        cfg["projects"][REPO]["release"].update(auto_after_merge=auto, release_notes=notes)
        tick, _ = td.make_tick(gh)
        tick.me, tick.cfg = "local", cfg
        return gh, tick, d.release_config(cfg, REPO)

    def tick_once(self, tick, rel):
        tick._release_one(rel_issue(20, "release", "status:in-progress"), rel, [])

    def tag_writes(self, gh):
        return [b for b in gh.bodies if b[1] in ("/git/tags", "/git/refs")]

    def assert_no_ref_change(self, gh):
        self.assertFalse([e for e in gh.events
                          if e[0] in ("PATCH", "DELETE") and "/git/refs" in str(e[1])])

    def notes_body(self, inner):
        start, end = d.release_notes_markers()
        return f"Bumps the version.\n\n{start}{inner}{end}"

    def test_annotated_tag_from_notes(self):
        gh, tick, rel = self.make(pr_body=self.notes_body("\n- Add x (#5)\n- Fix y (#6)\n"))
        self.tick_once(tick, rel)
        self.assertIn(("GET", "/pulls/40"), gh.events)
        self.assertEqual(self.tag_writes(gh), [
            ("POST", "/git/tags", {"tag": "v1.4.3", "message": "- Add x (#5)\n- Fix y (#6)\n",
                                   "object": self.MERGE, "type": "commit"}),
            ("POST", "/git/refs", {"ref": "refs/tags/v1.4.3", "sha": NotesGH.TAG_OBJECT})])
        posted = gh.has("comment", 20)
        self.assertEqual(len(posted), 1)
        self.assertTrue(posted[0][2].startswith("Tagged v1.4.3 on 5555555."))
        self.assertEqual(d.all_markers(gh.comments_by[20], "release-tag"),
                         [{"kind": "release-tag", "tag": "v1.4.3", "sha": self.MERGE}])
        writes = len(gh.bodies)
        self.tick_once(tick, rel)
        self.assertEqual(len(gh.bodies), writes)
        self.assertEqual(len(gh.has("comment", 20)), 1)
        self.assert_no_ref_change(gh)

    def test_missing_notes_block_without_tag(self):
        start, end = d.release_notes_markers()
        cases = {"no start": f"Bump.\n- Add x (#5)\n{end}",
                 "no end": f"Bump.\n{start}\n- Add x (#5)\n",
                 "empty": self.notes_body("\n  \n")}
        for name, body in cases.items():
            with self.subTest(name):
                gh, tick, rel = self.make(pr_body=body)
                self.tick_once(tick, rel)
                posted = gh.has("comment", 20)
                self.assertEqual(len(posted), 1)
                self.assertEqual(posted[0][2],
                                 f"The release notes are missing from bump PR #40: write them "
                                 f"between `{start}` and `{end}` in its body. No tag.")
                self.assertEqual(gh.has("status", 20),
                                 [("status", 20, "status:blocked", ("status:in-progress",))])
                self.assertEqual(self.tag_writes(gh), [])
                # The next tick sees status:blocked and posts nothing more.
                tick.release([rel_issue(20, "release", "status:blocked")], [])
                self.assertEqual(len(gh.has("comment", 20)), 1)
                self.assertEqual(len(gh.has("status", 20)), 1)
                self.assertEqual(self.tag_writes(gh), [])
                self.assertFalse(d.all_markers(gh.comments_by[20], "release-tag"))
                self.assert_no_ref_change(gh)

    def test_notes_off_makes_lightweight_tag(self):
        gh, tick, rel = self.make(notes=False, pr_body=self.notes_body("\n- Add x (#5)\n"))
        self.assertIs(rel["release_notes"], False)
        self.tick_once(tick, rel)
        self.assertEqual(self.tag_writes(gh),
                         [("POST", "/git/refs", {"ref": "refs/tags/v1.4.3", "sha": self.MERGE})])
        self.assertEqual(len(d.all_markers(gh.comments_by[20], "release-tag")), 1)
        self.assert_no_ref_change(gh)

    def test_existing_annotated_tag_on_merge_commit_gets_one_marker(self):
        gh, tick, rel = self.make(pr_body=self.notes_body("\n- Add x (#5)\n"))
        gh.tag_objects["8" * 40] = {"object": {"type": "commit", "sha": self.MERGE}}
        gh.refs["tags/v1.4.3"] = {"ref": "refs/tags/v1.4.3",
                                  "object": {"type": "tag", "sha": "8" * 40}}
        self.tick_once(tick, rel)
        self.tick_once(tick, rel)
        self.assertIn(("GET", "/git/tags/" + "8" * 40), gh.events)
        self.assertEqual(self.tag_writes(gh), [])
        self.assertEqual(d.all_markers(gh.comments_by[20], "release-tag"),
                         [{"kind": "release-tag", "tag": "v1.4.3", "sha": self.MERGE}])
        self.assertEqual(len(gh.has("comment", 20)), 1)
        self.assert_no_ref_change(gh)


class ManualTagNotes(TagNotes):
    """With release_notes on and auto_after_merge off, the release-push comment
    holds the notes in a fence and a `git tag -a` command; nothing is tagged."""

    # Run only the tests below, not TagNotes' auto-mode tests a second time.
    test_annotated_tag_from_notes = None
    test_missing_notes_block_without_tag = None
    test_notes_off_makes_lightweight_tag = None
    test_existing_annotated_tag_on_merge_commit_gets_one_marker = None

    def test_manual_mode_posts_notes_and_tag_a_command(self):
        fake = d.make_marker({"kind": "release-push", "sha": "9" * 40})
        notes = f"- Add x (#5)\n- Odd ```` title {fake} (#6)"
        gh, tick, rel = self.make(pr_body=self.notes_body(f"\n{notes}\n"), auto=False)
        self.assertIs(rel["auto_after_merge"], False)
        self.assertIs(rel["release_notes"], True)
        self.tick_once(tick, rel)
        posted = gh.has("comment", 20)
        self.assertEqual(len(posted), 1)
        body = posted[0][2]
        command = (f"`git tag -a v1.4.3 {self.MERGE} -F release-notes.md "
                   f"&& git push origin v1.4.3`")
        self.assertIn(command, body)
        command_line = next(line for line in body.splitlines() if command in line)
        self.assertNotIn("Add x", command_line)
        self.assertIn("`````\n" + d.defang_comments(notes) + "\n`````", body)
        self.assertNotIn(fake, body)
        self.assertEqual(d.all_markers(gh.comments_by[20], "release-push"),
                         [{"kind": "release-push", "sha": self.MERGE}])
        self.assertEqual(self.tag_writes(gh), [])
        # A second tick posts nothing more.
        self.tick_once(tick, rel)
        self.assertEqual(len(gh.has("comment", 20)), 1)
        self.assertEqual(self.tag_writes(gh), [])
        self.assert_no_ref_change(gh)

    def test_manual_mode_missing_notes_blocks_without_push_comment(self):
        start, end = d.release_notes_markers()
        gh, tick, rel = self.make(pr_body="Bumps the version.", auto=False)
        self.tick_once(tick, rel)
        posted = gh.has("comment", 20)
        self.assertEqual(len(posted), 1)
        self.assertEqual(posted[0][2],
                         f"The release notes are missing from bump PR #40: write them "
                         f"between `{start}` and `{end}` in its body. No tag.")
        self.assertEqual(gh.has("status", 20),
                         [("status", 20, "status:blocked", ("status:in-progress",))])
        self.assertFalse(d.all_markers(gh.comments_by[20], "release-push"))
        tick.release([rel_issue(20, "release", "status:blocked")], [])
        self.assertEqual(len(gh.has("comment", 20)), 1)
        self.assertEqual(self.tag_writes(gh), [])

    def test_manual_mode_notes_off_is_v070_comment(self):
        gh, tick, rel = self.make(notes=False, pr_body=self.notes_body("\n- Add x (#5)\n"),
                                  auto=False)
        self.tick_once(tick, rel)
        posted = gh.has("comment", 20)
        self.assertEqual(len(posted), 1)
        self.assertEqual(posted[0][2],
                         f"Bump PR merged as 5555555. Tag it to release: "
                         f"`git tag v1.4.3 {self.MERGE} && git push origin v1.4.3`.\n\n"
                         + d.make_marker({"kind": "release-push", "sha": self.MERGE}))
        self.assertEqual(self.tag_writes(gh), [])


class WatchRelease(unittest.TestCase):
    """_watch_release waits, re-runs a failed Release run once, then blocks with logs."""

    MERGE = "5" * 40
    RERUN = "/actions/runs/77/rerun-failed-jobs"

    def setUp(self):
        self.addCleanup(d.activate, "devclef/oxidize", td.PROJECT)
        d.activate(REPO, PROJECT)
        self.rel = d.release_config(routing(), REPO)

    def make(self):
        pr = {"number": 40, "state": "closed", "merged": True, "merge_commit_sha": self.MERGE,
              "head": {"ref": "release/v1.4.3", "sha": "1" * 40}, "user": {"login": "bot"}}
        gh = ReleaseGH('__version__ = "1.4.2"\n', pulls=[pr])
        gh.comments_by[20] = [
            {"body": d.make_marker({"kind": "release", "version": "1.4.3", "tag": "v1.4.3",
                                    "pr": 40}), "_trusted": True},
            {"body": d.make_marker({"kind": "release-tag", "tag": "v1.4.3", "sha": self.MERGE}),
             "_trusted": True}]
        tick, notes = td.make_tick(gh)
        return gh, tick, notes

    def tick_once(self, tick, status="status:in-progress"):
        tick._release_one(rel_issue(20, "release", status), self.rel, [])

    @staticmethod
    def fake_run(status="completed", conclusion="failure", attempt=1):
        return {"id": 77, "status": status, "conclusion": conclusion, "run_attempt": attempt}

    def test_failed_release_run_is_rerun_once_then_blocks_with_log(self):
        gh, tick, notes = self.make()
        gh.run = self.fake_run()
        self.tick_once(tick)
        self.tick_once(tick)  # same failed attempt: the marker stops a second re-run
        self.assertEqual([b[:2] for b in gh.bodies], [("POST", self.RERUN)])
        self.assertEqual(d.all_markers(gh.comments_by[20], "release-rerun"),
                         [{"kind": "release-rerun", "run_id": 77, "attempt": 1}])
        posted = gh.has("comment", 20)
        self.assertEqual(len(posted), 1)
        self.assertTrue(posted[0][2].startswith(
            "Release workflow failed on v1.4.3; re-running its failed jobs once."))
        self.assertEqual(gh.has("status"), [])

        # The re-run fails too: block once with each failed job's steps and log tail.
        gh.run = self.fake_run(attempt=2)
        gh.jobs = [
            {"id": 5, "name": "build", "conclusion": "failure",
             "steps": [{"name": "Compile", "conclusion": "failure"}]},
            {"id": 6, "name": "lint", "conclusion": "success", "steps": []},
            {"id": 7, "name": "publish", "conclusion": "failure",
             "steps": [{"name": "Upload", "conclusion": "failure"}]}]
        gh.logs = {5: "ok\n##[error]compile broke\n", 7: "ok\n##[error]upload denied\n"}
        self.tick_once(tick)
        tick.cfg, tick.me = routing(), "local"  # later ticks see status:blocked and skip it
        for _ in range(2):
            tick.release([rel_issue(20, "release", "status:blocked")], [])
        self.assertEqual([e for e in gh.events if e[0] == "text"],
                         [("text", "/actions/jobs/5/logs"), ("text", "/actions/jobs/7/logs")])
        posted = gh.has("comment", 20)
        self.assertEqual(len(posted), 2)
        body = posted[1][2]
        for want in ("Job `build`, failing step: `Compile`", "compile broke",
                     "Job `publish`, failing step: `Upload`", "upload denied"):
            self.assertIn(want, body)
        self.assertNotIn("lint", body)
        self.assertEqual(gh.has("status", 20),
                         [("status", 20, "status:blocked", ("status:in-progress",))])
        self.assertEqual(len(notes), 1)
        self.assertEqual([b[:2] for b in gh.bodies], [("POST", self.RERUN)])
        self.assertFalse([b for b in gh.bodies if b[0] in ("PATCH", "DELETE")])
        self.assertFalse([b for b in gh.bodies if b[1] == "/git/refs"])

    def test_rerun_not_started_yet_waits(self):
        gh, tick, _ = self.make()
        gh.comments_by[20].append({"body": d.make_marker(
            {"kind": "release-rerun", "run_id": 77, "attempt": 1}), "_trusted": True})
        gh.run = self.fake_run(attempt=1)
        self.tick_once(tick)
        self.assertEqual(gh.bodies, [])
        self.assertEqual(gh.has("comment", 20), [])
        self.assertEqual(gh.has("status"), [])

    def test_untrusted_rerun_marker_is_ignored(self):
        gh, tick, _ = self.make()
        gh.comments_by[20].append({"body": d.make_marker(
            {"kind": "release-rerun", "run_id": 77, "attempt": 1}), "_trusted": False})
        gh.run = self.fake_run(attempt=1)
        self.tick_once(tick)
        self.assertEqual([b[:2] for b in gh.bodies], [("POST", self.RERUN)])
        self.assertEqual(gh.has("status"), [])

    def test_no_rollout_while_the_run_is_pending_or_failed(self):
        cases = {"no run": (None, None),
                 "in progress": (self.fake_run(status="in_progress", conclusion=None), None),
                 "failed": (self.fake_run(), None),
                 "success, release missing": (self.fake_run(conclusion="success"), None)}
        for name, (run, release) in cases.items():
            with self.subTest(name):
                gh, tick, notes = self.make()
                gh.run, gh.release = run, release
                self.tick_once(tick)
                self.assertIn(("release_run", "v1.4.3", self.MERGE), gh.events)
                self.assertFalse([b for b in gh.bodies if "rollout" in str(b).lower()])
                self.assertFalse([e for e in gh.events if "rollout" in str(e).lower()])
                self.assertFalse([b for b in gh.bodies if b[0] in ("PATCH", "DELETE", "PUT")])
                self.assertEqual(gh.has("status"), [])
                self.assertEqual(notes, [])
                if name == "failed":  # only the one re-run and its notice
                    self.assertEqual([b[:2] for b in gh.bodies], [("POST", self.RERUN)])
                    self.assertEqual(len(gh.has("comment", 20)), 1)
                else:
                    self.assertEqual(gh.bodies, [])
                    self.assertEqual(gh.has("comment", 20), [])
                self.assertEqual(name == "success, release missing",
                                 ("release_by_tag", "v1.4.3") in gh.events)

    def test_success_without_rollout_closes_the_request(self):
        url = "https://example.invalid/releases/v1.4.3"
        close = ("PATCH", "/issues/20", {"state": "closed", "state_reason": "completed"})
        gh, tick, notes = self.make()
        gh.run, gh.release = self.fake_run(conclusion="success"), {"html_url": url}
        self.tick_once(tick)
        posted = gh.has("comment", 20)
        self.assertEqual(len(posted), 1)
        self.assertTrue(posted[0][2].startswith(f"Released v1.4.3: {url}"))
        self.assertEqual(d.all_markers(gh.comments_by[20], "release-done"),
                         [{"kind": "release-done", "tag": "v1.4.3"}])
        self.assertEqual(gh.has("label-", 20), [("label-", 20, "status:in-progress")])
        self.assertEqual(gh.bodies, [close])
        self.assertEqual(gh.has("status"), [])

        # A second tick on the closed request posts and changes nothing.
        done = {**rel_issue(20, "release"), "state": "closed"}
        tick._release_one(done, self.rel, [])
        self.assertEqual(len(gh.has("comment", 20)), 1)
        self.assertEqual(len(gh.has("label-", 20)), 1)
        self.assertEqual(gh.bodies, [close])

        # A request still open with the marker (the close failed) is only closed.
        self.tick_once(tick)
        self.assertEqual(len(gh.has("comment", 20)), 1)
        self.assertEqual(gh.bodies, [close, close])

    def test_a_tag_marker_for_another_commit_is_not_watched(self):
        gh, tick, _ = self.make()
        gh.comments_by[20][1] = {"body": d.make_marker(
            {"kind": "release-tag", "tag": "v1.4.3", "sha": "8" * 40}), "_trusted": True}
        gh.run = self.fake_run()
        self.tick_once(tick)
        self.assertFalse([e for e in gh.events if e[0] == "release_run"])
        self.assertEqual(gh.bodies, [])


class ControlGH:
    """The deployment repository: main's sha, routing.json on main, and the writes
    a rollout makes, recorded. No network."""

    def __init__(self, routing_text):
        self.repo = "devclef/deploy"
        self.routing = routing_text.encode()
        self.events = []  # (method, path, body) of every call
        self.branches = set()  # branches made by POST /git/refs
        self.pulls = []  # PRs made by POST /pulls

    LOGIN = "oompah-bot"

    def login(self):
        return self.LOGIN

    def add_labels(self, number, *labels):
        self.events.append(("labels", number, labels))
        for p in self.pulls:
            if p["number"] == number:
                p.setdefault("labels", []).extend({"name": lbl} for lbl in labels)

    def r(self, p):
        return f"/repos/{self.repo}{p}"

    def ref(self, name):
        self.events.append(("ref", name))
        if name == "heads/main":
            return {"object": {"sha": "e" * 40}}
        return {"object": {"sha": "e" * 40}} if name.removeprefix("heads/") in self.branches else None

    def call(self, method, path, body=None):
        self.events.append((method, path, body))
        if method == "GET" and path == self.r("/contents/routing.json?ref=main"):
            return {"sha": "routing-blob", "content": base64.encodebytes(self.routing).decode()}
        if method == "GET" and path.startswith(self.r("/pulls?state=all&head=devclef:")):
            head = path.partition("&head=devclef:")[2]
            return [p for p in self.pulls if p["head"]["ref"] == head]
        if method == "GET" and path.startswith(self.r("/pulls/")):
            number = int(path.rpartition("/")[2])
            found = [p for p in self.pulls if p["number"] == number]
            if not found:
                raise RuntimeError(f"GitHub GET {path} -> 404: Not Found")
            return found[0]
        if method == "POST" and path == self.r("/git/refs"):
            self.branches.add(body["ref"].removeprefix("refs/heads/"))
            return {"ref": body["ref"]}
        if method == "PUT" and path == self.r("/contents/routing.json"):
            return {"commit": {"sha": "f" * 40}}
        if method == "POST" and path == self.r("/pulls"):
            self.pulls.append({"number": 9 + len(self.pulls), "head": {"ref": body["head"]},
                               "user": {"login": self.LOGIN}, "labels": [], "body": body["body"]})
            return self.pulls[-1]
        raise AssertionError(f"unexpected control call {method} {path}")

    def writes(self):
        return [e for e in self.events if e[0] not in ("GET", "ref")]


class Rollout(unittest.TestCase):
    """_rollout checks the SHA-256 and the new routing.json, then opens one PR (R6)."""

    MERGE = "5" * 40
    TAG = "v1.4.3"
    URL = "https://example.invalid/releases/v1.4.3"
    CODE = b"# fake dispatcher v1.4.3\n"

    def setUp(self):
        from unittest import mock
        self.addCleanup(d.activate, "devclef/oxidize", td.PROJECT)
        d.activate(REPO, PROJECT)
        self.rel = {**d.release_config(routing(), REPO), "rollout": True}
        self.control = ControlGH(Path(__file__).resolve().parents[1]
                                 .joinpath("routing.example.json").read_text())
        for target, value in (("GitHub", lambda token, repo=None: self.control),
                              ("control_repo", lambda: "devclef/deploy")):
            patcher = mock.patch.object(d, target, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def make(self, asset=CODE, assets=None):
        gh = WatchRelease.make(self)[0]
        gh.files[("oompah_dispatch.py", self.TAG)] = self.CODE
        gh.asset_bytes = {31: asset}

        def fetch(asset_id):
            gh.events.append(("asset", asset_id))
            return gh.asset_bytes[asset_id]

        gh.asset = fetch
        gh.run = WatchRelease.fake_run(conclusion="success")
        gh.release = {"tag_name": self.TAG, "html_url": self.URL,
                      "assets": [{"id": 31, "name": "oompah_dispatch.py"}] if assets is None else assets}
        tick, notes = td.make_tick(gh)
        return gh, tick, notes

    def tick_once(self, tick):
        tick._release_one(rel_issue(20, "release", "status:in-progress"), self.rel, [])

    def assert_refused(self, gh, notes, reason):
        posted = gh.has("comment", 20)
        self.assertEqual(len(posted), 1)
        self.assertIn(reason, posted[0][2])
        self.assertEqual(gh.has("status", 20),
                         [("status", 20, "status:blocked", ("status:in-progress",))])
        self.assertEqual(len(notes), 1)
        self.assertEqual(self.control.writes(), [])
        self.assertEqual(gh.bodies, [])

    def test_rollout_pr_sets_version_and_sha256(self):
        import hashlib
        sha = hashlib.sha256(self.CODE).hexdigest()
        gh, tick, notes = self.make()
        self.tick_once(tick)
        writes = self.control.writes()
        self.assertEqual([w[:2] for w in writes],
                         [("POST", "/repos/devclef/deploy/git/refs"),
                          ("PUT", "/repos/devclef/deploy/contents/routing.json"),
                          ("POST", "/repos/devclef/deploy/pulls"),
                          ("labels", 9)])
        self.assertEqual(writes[3], ("labels", 9, ("owner",)))
        self.assertEqual(writes[0][2], {"ref": f"refs/heads/oompah/rollout-{self.TAG}", "sha": "e" * 40})
        put = writes[1][2]
        self.assertEqual((put["branch"], put["sha"]), (f"oompah/rollout-{self.TAG}", "routing-blob"))
        new = json.loads(base64.b64decode(put["content"]))
        self.assertEqual(new["oompah"], {"version": self.TAG, "sha256": sha})
        old = json.loads(self.control.routing)
        self.assertEqual({k: v for k, v in new.items() if k != "oompah"},
                         {k: v for k, v in old.items() if k != "oompah"})
        pr = writes[2][2]
        self.assertEqual((pr["head"], pr["base"], pr["title"]),
                         (f"oompah/rollout-{self.TAG}", "main", f"Run oompah {self.TAG} on every Crew"))
        self.assertIn(f"Release: {self.URL}", pr["body"])
        self.assertIn(f"Request: {REPO}#20", pr["body"])
        self.assertNotIn("Closes", pr["body"])
        self.assertIn(sha, pr["body"])
        posted = gh.has("comment", 20)
        self.assertEqual(len(posted), 1)
        self.assertTrue(posted[0][2].startswith("Rollout PR: devclef/deploy#9"))
        self.assertEqual(d.all_markers(gh.comments_by[20], "release-rollout"),
                         [{"kind": "release-rollout", "tag": self.TAG, "sha256": sha, "pr": 9}])
        self.assertEqual(gh.has("label-", 20), [("label-", 20, "status:in-progress")])
        self.assertEqual(gh.bodies, [("PATCH", "/issues/20", {"state": "closed", "state_reason": "completed"})])
        self.assertIn(("asset", 31), gh.events)
        self.assertEqual(gh.has("status"), [])
        self.assertEqual(notes, [])
        every = [e[1] for e in self.control.events if len(e) > 1] + [e[1] for e in gh.events if len(e) > 1]
        self.assertFalse([p for p in every if "/merge" in str(p)])

    def test_rollout_refused_when_asset_differs(self):
        cases = {"bytes differ": dict(asset=b"something else\n"),
                 "no asset": dict(assets=[{"id": 32, "name": "oompah_loader.py"}])}
        for name, kw in cases.items():
            with self.subTest(name):
                self.control.events.clear()
                gh, tick, notes = self.make(**kw)
                self.tick_once(tick)
                self.assert_refused(gh, notes, "No rollout PR.")
                self.assertFalse([e for e in self.control.events if "routing.json" in e[1]])

    def test_rollout_opened_at_most_once(self):
        branch = f"oompah/rollout-{self.TAG}"
        marker = d.make_marker({"kind": "release-rollout", "tag": self.TAG, "pr": 9})
        posts = {"/pulls": 0, "/git/refs": 0}
        comments = 0
        for name in ("marker", "branch and PR", "twice"):
            with self.subTest(name):
                self.control = ControlGH(self.control.routing.decode())
                gh, tick, notes = self.make()
                if name == "marker":
                    gh.comments_by[20].append({"body": marker, "_trusted": True})
                if name == "branch and PR":
                    self.control.branches.add(branch)
                    self.control.pulls.append({"number": 12, "head": {"ref": branch}})
                self.tick_once(tick)
                if name == "twice":
                    self.tick_once(tick)
                for path in posts:
                    posts[path] += len([w for w in self.control.writes()
                                        if w[:2] == ("POST", self.control.r(path))])
                found = d.all_markers(gh.comments_by.get(20, []), "release-rollout")
                comments += len(gh.has("comment", 20))
                self.assertEqual(len(found), 1)
                self.assertEqual(found[0]["pr"], {"marker": 9, "branch and PR": 12, "twice": 9}[name])
                self.assertIn(("PATCH", "/issues/20", {"state": "closed", "state_reason": "completed"}),
                              gh.bodies)
                if name != "twice":
                    self.assertEqual(self.control.writes(), [])
                    self.assertNotIn(("asset", 31), gh.events)
                self.assertEqual(notes, [])
        self.assertEqual(posts, {"/pulls": 1, "/git/refs": 1})
        self.assertEqual(comments, 2)  # the branch-found marker and the one real opening

    def found_pull(self, login, labels=()):
        branch = f"oompah/rollout-{self.TAG}"
        self.control.branches.add(branch)
        self.control.pulls.append({"number": 12, "head": {"ref": branch}, "user": {"login": login},
                                   "labels": [{"name": lbl} for lbl in labels],
                                   "body": f"Request: {REPO}#20"})

    def assert_no_merge(self, gh):
        every = [e[1] for e in self.control.events if len(e) > 1] + [e[1] for e in gh.events if len(e) > 1]
        self.assertFalse([p for p in every if "/merge" in str(p)])

    def test_rollout_pr_stopped_before_label_gets_owner_next_tick(self):
        # Open stopped after POST /pulls: the PR exists, no label, no marker yet.
        self.found_pull(ControlGH.LOGIN)
        gh, tick, notes = self.make()
        self.tick_once(tick)
        self.assertEqual(self.control.writes(), [("labels", 12, ("owner",))])
        self.assertEqual(len(gh.has("comment", 20)), 1)
        self.assertEqual(len(d.all_markers(gh.comments_by[20], "release-rollout")), 1)
        self.tick_once(tick)  # the marker is there now: only closes again
        self.assertEqual(self.control.writes(), [("labels", 12, ("owner",))])
        self.assertEqual(len(gh.has("comment", 20)), 1)
        self.assert_no_merge(gh)
        self.assertEqual(notes, [])

    def test_rollout_pr_with_owner_or_by_another_author_gets_no_label(self):
        for name, (login, labels) in {"other author": ("someone-else", ()),
                                      "already labelled": (ControlGH.LOGIN, ("owner",))}.items():
            with self.subTest(name):
                self.control = ControlGH(self.control.routing.decode())
                self.found_pull(login, labels)
                gh, tick, notes = self.make()
                self.tick_once(tick)
                self.assertEqual(self.control.writes(), [])
                self.assertEqual(len(gh.has("comment", 20)), 1)
                self.assert_no_merge(gh)

    def test_marker_path_labels_only_the_dispatchers_pr(self):
        marker = d.make_marker({"kind": "release-rollout", "tag": self.TAG, "pr": 12})
        cases = {"own, unlabelled": (ControlGH.LOGIN, [("labels", 12, ("owner",))]),
                 "other author": ("someone-else", []),
                 "PR gone": (None, [])}
        for name, (login, want) in cases.items():
            with self.subTest(name):
                self.control = ControlGH(self.control.routing.decode())
                if login:
                    self.found_pull(login)
                gh, tick, notes = self.make()
                gh.comments_by[20].append({"body": marker, "_trusted": True})
                self.tick_once(tick)
                self.assertEqual(self.control.writes(), want)
                self.assertEqual(gh.has("comment", 20), [])
                self.assertIn(("PATCH", "/issues/20", {"state": "closed", "state_reason": "completed"}),
                              gh.bodies)
                self.assertNotIn(("asset", 31), gh.events)
                self.assert_no_merge(gh)

    def test_rollout_refused_when_new_routing_fails_check(self):
        bad = json.loads(self.control.routing)
        bad["oompah"]["crews"] = {"ghost": {"version": "v0.2.0", "sha256": "0" * 64}}
        self.control.routing = json.dumps(bad).encode()
        gh, tick, notes = self.make()
        self.tick_once(tick)
        self.assert_refused(gh, notes, "The new routing.json does not pass check: "
                                       "oompah.crews names unknown harness ghost. No rollout PR.")

    def test_rollout_refused_when_compact_routing_fails_check(self):
        sha = "0" * 64
        self.control.routing = ('{"harnesses": {"local": {}},\n"oompah": {"version": "v0.2.0", '
                                f'"sha256": "{sha}"}},\n"projects": {{"devclef/app": '
                                '{"harness": "ghost"}}}\n').encode()
        gh, tick, notes = self.make()
        self.tick_once(tick)
        self.assert_refused(gh, notes, "The new routing.json does not pass check: ")
        self.assertNotIn("cannot be updated safely", gh.has("comment", 20)[0][2])

    def test_rollout_refused_when_values_cannot_be_replaced_safely(self):
        sha = '"' + "0" * 64 + '"'
        rest = '"harnesses": {"local": {}}, "projects": {}'
        cases = {
            "oompah missing": ("{" + rest + "}", "no single top-level oompah object"),
            "version twice": ('{"oompah": {"version": "v0.2.0", "version": "v0.2.1", "sha256": '
                              + sha + "}, " + rest + "}",
                              "oompah.version must appear exactly once, found 2"),
            "sha256 not a string": ('{"oompah": {"version": "v0.2.0", "sha256": 7}, ' + rest + "}",
                                    "oompah.sha256 is not a string"),
        }
        for name, (text, reason) in cases.items():
            with self.subTest(name):
                self.control = ControlGH(text)
                gh, tick, notes = self.make()
                self.tick_once(tick)
                self.assert_refused(gh, notes, f"routing.json cannot be updated safely: {reason}. "
                                               "No rollout PR.")
                self.assertEqual([e[:2] for e in self.control.events if e[0] not in ("ref",)],
                                 [("GET", self.control.r("/pulls?state=all&head=devclef:"
                                                         f"oompah/rollout-{self.TAG}")),
                                  ("GET", self.control.r("/contents/routing.json?ref=main"))])


class MergeGuard(unittest.TestCase):
    """_merge_one never merges a release or rollout branch (R3.4, R6.4)."""

    def test_merge_one_never_merges_a_release_branch(self):
        from unittest import mock
        for ref in ("release/v1.2.3", "oompah/rollout-v1.2.3"):
            with self.subTest(ref=ref):
                gh = td.RecGH()
                real = gh.call

                def call(method, path, body=None, real=real, ref=ref):
                    if method == "GET" and path == "/pulls/1":
                        gh.events.append((method, path))
                        pr = td.fake_pr(1)
                        return {**pr, "state": "open", "head": {**pr["head"], "ref": ref}}
                    return real(method, path, body)

                gh.call = call
                tick, notes = td.make_tick(gh)
                pr = td.pr_item(1, "status:qa-passed")
                with mock.patch.object(d, "AUTO_MERGE", True), \
                        mock.patch.object(tick, "own_ticket_issue", return_value={"number": 101}):
                    tick._merge_one(pr, {})
                self.assertEqual(gh.events, [("GET", "/pulls/1")])  # no merge, no write
                self.assertEqual(notes, [])

    def test_merge_ready_skips_owner_labelled_release_pr(self):
        """The bump PR carries "owner"; with qa:passed too, merge_ready still never merges it."""
        from unittest import mock
        gh = td.RecGH()
        real = gh.call

        def call(method, path, body=None):
            if method == "GET" and path == "/pulls/1":
                gh.events.append((method, path))
                pr = td.fake_pr(1)
                return {**pr, "state": "open", "user": {"login": "bot"},
                        "head": {**pr["head"], "ref": "release/v1.2.3"}}
            return real(method, path, body)

        gh.call = call
        tick, notes = td.make_tick(gh)
        pr = td.pr_item(1, "status:qa-passed", "owner", "release")
        with mock.patch.object(d, "AUTO_MERGE", True), \
                mock.patch.object(tick, "pr_policy", return_value={}), \
                mock.patch.object(tick, "approver", return_value="kiro"), \
                mock.patch.object(tick, "takes", return_value=True), \
                mock.patch.object(tick, "own_ticket_issue", return_value={"number": 101}):
            tick.merge_ready([pr])
        self.assertEqual(gh.events, [("GET", "/pulls/1")])  # no merge, no write
        self.assertEqual(notes, [])


def wf_run(run_id, created, name=d.RELEASE_WORKFLOW, branch="v1.2.3", event="push"):
    return {"id": run_id, "name": name, "head_branch": branch, "event": event,
            "created_at": created}


class ReleaseLookup(unittest.TestCase):
    """GitHub.release_run and GitHub.release_by_tag: one read each, nothing written."""

    def run_lookup(self, runs):
        from unittest import mock
        gh = d.GitHub("tok", "o/r")
        with mock.patch.object(gh, "call", return_value={"workflow_runs": runs}) as call:
            got = gh.release_run("v1.2.3", "abc123")
        self.assertEqual([c.args[:2] for c in call.call_args_list],
                         [("GET", "/repos/o/r/actions/runs?head_sha=abc123&event=push&per_page=100")])
        return got

    def test_release_run_picks_the_newest_matching_run(self):
        runs = [wf_run(1, "2026-01-01T00:00:00Z"), wf_run(3, "2026-01-03T00:00:00Z"),
                wf_run(2, "2026-01-02T00:00:00Z")]
        self.assertEqual(self.run_lookup(runs)["id"], 3)

    def test_release_run_skips_other_workflows_branches_and_events(self):
        runs = [wf_run(1, "2026-01-01T00:00:00Z"),
                wf_run(2, "2026-01-05T00:00:00Z", name="CI"),
                wf_run(3, "2026-01-05T00:00:00Z", branch="main"),
                wf_run(4, "2026-01-05T00:00:00Z", event="workflow_dispatch")]
        self.assertEqual(self.run_lookup(runs)["id"], 1)

    def test_release_run_none_when_nothing_matches(self):
        self.assertIsNone(self.run_lookup([]))
        self.assertIsNone(self.run_lookup([wf_run(2, "2026-01-05T00:00:00Z", name="CI"),
                                           wf_run(3, "2026-01-05T00:00:00Z", branch="v9.9.9")]))

    def test_release_by_tag_returns_release_or_none_on_404(self):
        from unittest import mock
        gh = d.GitHub("tok", "o/r")
        path = "/repos/o/r/releases/tags/v1.2.3"
        missing = RuntimeError(f"GitHub GET {path} -> 404: Not Found")
        with mock.patch.object(gh, "call", side_effect=missing) as call:
            self.assertIsNone(gh.release_by_tag("v1.2.3"))
        self.assertEqual([c.args[:2] for c in call.call_args_list], [("GET", path)])
        with mock.patch.object(gh, "call", return_value={"tag_name": "v1.2.3"}):
            self.assertEqual(gh.release_by_tag("v1.2.3"), {"tag_name": "v1.2.3"})
        denied = RuntimeError(f"GitHub GET {path} -> 403: Forbidden")
        with mock.patch.object(gh, "call", side_effect=denied):
            with self.assertRaises(RuntimeError):
                gh.release_by_tag("v1.2.3")


class GitHubAsset(unittest.TestCase):
    """GitHub.asset asks the API with the token, then fetches the redirect without it."""

    def test_asset_bytes_come_back_and_token_stays_off_the_redirect(self):
        import io
        import urllib.error
        from unittest import mock

        gh = d.GitHub("fake-token", "o/r")
        api_seen, host_seen = [], []
        location = "https://objects.example.test/fake-asset?sig=fake"

        class Opener:
            def open(self, req, timeout=60):
                api_seen.append(req)
                raise urllib.error.HTTPError(req.full_url, 302, "Found",
                                             {"Location": location}, io.BytesIO(b""))

        class Resp:
            def read(self):
                return b"\x00fake asset bytes\xff"

            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

        def fake_urlopen(req, timeout=60):
            host_seen.append(req)
            return Resp()

        with mock.patch.object(d.urllib.request, "build_opener", lambda *h: Opener()), \
                mock.patch.object(d.urllib.request, "urlopen", fake_urlopen):
            out = gh.asset(42)

        self.assertEqual(out, b"\x00fake asset bytes\xff")
        self.assertEqual(len(api_seen), 1)
        self.assertEqual(api_seen[0].full_url,
                         "https://api.github.com/repos/o/r/releases/assets/42")
        self.assertEqual(api_seen[0].get_header("Accept"), "application/octet-stream")
        self.assertEqual(api_seen[0].get_header("Authorization"), "Bearer fake-token")
        self.assertEqual(len(host_seen), 1)
        self.assertEqual(host_seen[0].full_url, location)
        self.assertIsNone(host_seen[0].get_header("Authorization"))
        self.assertNotIn("fake-token", repr(host_seen[0].header_items()))


if __name__ == "__main__":
    unittest.main()
