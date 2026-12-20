"""Tests for the pure release version functions in oompah_dispatch."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import oompah_dispatch as d  # noqa: E402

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


class ReleaseTag(unittest.TestCase):
    def test_placeholder_replaced(self):
        self.assertEqual(d.release_tag("v{version}", "1.2.3"), "v1.2.3")

    def test_no_placeholder_unchanged(self):
        self.assertEqual(d.release_tag("latest", "1.2.3"), "latest")


if __name__ == "__main__":
    unittest.main()
