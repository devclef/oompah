"""tools/sync_labels.py: the release labels come with an allowed release block."""
import contextlib
import importlib.util
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

TOOL = Path(__file__).resolve().parent.parent / "tools" / "sync_labels.py"
_spec = importlib.util.spec_from_file_location("sync_labels_under_test", TOOL)
sl = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(sl)

RELEASE = [
    ("release", "0052cc", "Cut a release of this project"),
    ("release:patch", "c5def5", "Release: raise the patch version"),
    ("release:minor", "c5def5", "Release: raise the minor version"),
    ("release:major", "c5def5", "Release: raise the major version"),
]


def routing(projects=None):
    out = {"harnesses": {"claude": {"models": ["m1"]}}}
    if projects is not None:
        out["projects"] = projects
    return out


class SyncLabelsRelease(unittest.TestCase):
    def test_release_labels_present_when_allowed(self):
        got = sl.labels(routing({"o/r": {"release": {"allowed": True}}}), ["dev"], repo="o/r")
        for label in RELEASE:
            self.assertEqual(got.count(label), 1, label)

    def test_release_labels_absent_when_allowed_false(self):
        got = sl.labels(routing({"o/r": {"release": {"allowed": False}}}), ["dev"], repo="o/r")
        self.assertEqual(got, sl.labels(routing({"o/r": {}}), ["dev"]))
        self.assertFalse([n for n, _, _ in got if n.startswith("release")])

    def test_release_labels_absent_with_no_block(self):
        got = sl.labels(routing({"o/r": {}}), ["dev"], repo="o/r")
        self.assertFalse([n for n, _, _ in got if n.startswith("release")])

    def test_release_labels_absent_with_no_repo(self):
        got = sl.labels(routing({"o/r": {"release": {"allowed": True}}}), ["dev"])
        self.assertEqual(got, sl.labels(routing(), ["dev"]))

    def test_no_projects_key_does_not_raise(self):
        got = sl.labels(routing(), ["dev"], repo="o/r")
        self.assertFalse([n for n, _, _ in got if n.startswith("release")])

    def test_main_passes_repo(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "routing.json"
            path.write_text(json.dumps(routing({"o/r": {"release": {"allowed": True}}})))
            out = io.StringIO()
            with mock.patch.object(sl, "project_roles", return_value=["dev"]), \
                    mock.patch.object(sl.subprocess, "run") as run, \
                    contextlib.redirect_stdout(out):
                code = sl.main(["o/r", str(path), "--dry-run"])
        self.assertEqual(code, 0)
        self.assertIn("release:minor", out.getvalue())
        run.assert_not_called()

    def test_does_not_import_dispatcher(self):
        imports = [line for line in TOOL.read_text().splitlines()
                   if line.lstrip().startswith(("import ", "from "))]
        self.assertFalse([line for line in imports if "oompah_dispatch" in line])


if __name__ == "__main__":
    unittest.main()
