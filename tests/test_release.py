"""Release: rollout_routing sets only oompah.version and oompah.sha256."""
import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import oompah_dispatch as d  # noqa: E402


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
        text = json.dumps(cfg, indent=2)

        out = d.rollout_routing(text, "v0.2.0", "b" * 64)

        self.assertTrue(out.endswith("\n"))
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


if __name__ == "__main__":
    unittest.main()
