"""oompah_loader.py: which release runs, and what happens when it cannot be had."""
import base64
import hashlib
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import oompah_loader as loader  # noqa: E402

GOOD = b"__version__ = 'x'\nRAN = []\ndef run(ctx):\n    RAN.append(ctx)\ndef main(args):\n    return 7\n"
SHA = hashlib.sha256(GOOD).hexdigest()


class Wanted(unittest.TestCase):
    def test_pin_and_per_crew_override(self):
        cfg = {"oompah": {"version": "v0.2.0", "sha256": "a" * 64,
                          "crews": {"claude": {"version": "v0.3.0", "sha256": "b" * 64}}}}
        self.assertEqual(loader.wanted(cfg, "local"),
                         {"repo": "devclef/oompah", "version": "v0.2.0", "sha256": "a" * 64})
        self.assertEqual(loader.wanted(cfg, "claude")["version"], "v0.3.0")
        self.assertEqual(loader.wanted({"oompah": {**cfg["oompah"], "repo": "me/fork"}}, "local")["repo"], "me/fork")

    def test_bad_pins(self):
        for cfg in ({}, {"oompah": "v0.2.0"}, {"oompah": {"version": "main", "sha256": "a" * 64}},
                    {"oompah": {"version": "v0.2.0", "sha256": "short"}},
                    {"oompah": {"version": "v0.2.0", "sha256": "a" * 64, "repo": "../x"}}):
            with self.assertRaises(ValueError, msg=str(cfg)):
                loader.wanted(cfg, "local")


class Resolve(unittest.TestCase):
    def setUp(self):
        self.home = Path(tempfile.mkdtemp())
        for name, value in (("BASE", self.home), ("VERSIONS", self.home / "versions"),
                            ("CURRENT", self.home / "current.json")):
            patch = mock.patch.object(loader, name, value)
            patch.start()
            self.addCleanup(patch.stop)
        self.routing = {"oompah": {"version": "v0.2.0", "sha256": SHA}}
        self.file = GOOD
        self.calls = []

    def api(self, path, token, accept="application/vnd.github+json"):
        self.calls.append(path)
        if "routing.json" in path:
            if self.routing is None:
                raise OSError("GitHub is down")
            return json.dumps({"content": base64.b64encode(json.dumps(self.routing).encode()).decode()}).encode()
        return self.file

    def resolve(self):
        with mock.patch.object(loader, "api", self.api):
            return loader.resolve("tok", "local", "me/config")

    def test_downloads_once_and_records_it(self):
        path, version, problem = self.resolve()
        self.assertEqual((version, problem), ("v0.2.0", None))
        self.assertEqual(path.read_bytes(), GOOD)
        self.assertEqual(loader.read_current()["version"], "v0.2.0")
        self.resolve()
        self.assertEqual(sum("oompah_dispatch.py" in c for c in self.calls), 1)  # second tick: no download
        self.assertIn("/repos/devclef/oompah/contents/oompah_dispatch.py?ref=v0.2.0", self.calls[1])

    def test_wrong_checksum_is_never_run(self):
        self.file = b"evil = True\n"
        with self.assertRaises(RuntimeError) as caught:
            self.resolve()
        self.assertIn("not running it", str(caught.exception))
        self.assertFalse(loader.path_of("v0.2.0").exists())

    def test_keeps_the_last_release_when_the_new_one_is_bad(self):
        self.resolve()
        self.routing = {"oompah": {"version": "v0.3.0", "sha256": "f" * 64}}
        self.file = b"something else\n"
        path, version, problem = self.resolve()
        self.assertEqual(version, "v0.2.0")
        self.assertEqual(path.read_bytes(), GOOD)
        self.assertIn("still running v0.2.0", problem)

    def test_keeps_the_last_release_when_routing_cannot_be_read(self):
        self.resolve()
        self.routing = None
        self.assertEqual(self.resolve()[1], "v0.2.0")
        self.routing = {"defaults": {}}
        self.assertIn("no `oompah` entry", self.resolve()[2])

    def test_a_tampered_stored_file_is_downloaded_again(self):
        self.resolve()
        loader.path_of("v0.2.0").write_text("tampered\n")
        path, _version, problem = self.resolve()
        self.assertIsNone(problem)
        self.assertEqual(path.read_bytes(), GOOD)

    def test_a_tampered_last_release_is_not_a_fallback(self):
        self.resolve()
        loader.path_of("v0.2.0").write_text("tampered\n")
        self.routing = None
        with self.assertRaises(RuntimeError):
            self.resolve()

    def test_run_reports_a_problem_once_and_runs_the_release(self):
        ctx = mock.Mock()
        env = {"OOMPAH_GITHUB_TOKEN": "tok", "OOMPAH_CREW": "local", "OOMPAH_CONTROL_REPO": "me/config"}
        with mock.patch.object(loader, "api", self.api), mock.patch.dict("os.environ", env):
            loader.run(ctx)
            ctx.notify.assert_not_called()
            self.assertEqual(sys.modules["oompah_dispatch"].RAN, [ctx])
            self.routing = None
            loader.run(ctx)
            loader.run(ctx)
            self.assertEqual(ctx.notify.call_count, 1)  # said once, not every tick
            self.routing = {"oompah": {"version": "v0.2.0", "sha256": SHA}}
            loader.run(ctx)
            self.assertEqual(ctx.notify.call_count, 2)  # and once when it clears
            self.assertIn("back on the release", ctx.notify.call_args.args[0])

    def test_run_needs_the_token(self):
        with mock.patch.dict("os.environ", {"OOMPAH_GITHUB_TOKEN": ""}), self.assertRaises(RuntimeError):
            loader.run(mock.Mock())

    def test_cli_passes_commands_to_the_last_release(self):
        self.assertEqual(loader.main(["install-agents"]), 1)  # nothing has run yet
        self.resolve()
        self.assertEqual(loader.main(["install-agents"]), 7)


if __name__ == "__main__":
    unittest.main()
