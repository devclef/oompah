"""tools/pr_policy.py and tools/project.py: the per-project kit."""
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import pr_policy  # noqa: E402
import project  # noqa: E402

OWNERSHIP = {
    "shared": ["README.md"],
    "roles": {"dev": ["src/**", "tests/**"], "spec-author": [".kiro/specs/**"]},
    "owner_only": ["tools/pr_policy.py"],
    "exclude_from_size": ["Cargo.lock"],
    "max_changed_lines": 10,
}


def f(name, add=1, rem=0):
    return {"filename": name, "additions": add, "deletions": rem}


class Policy(unittest.TestCase):
    def test_owned_and_shared_paths_pass(self):
        self.assertEqual(pr_policy.check_files("dev", [f("src/a/b.rs"), f("README.md")], OWNERSHIP), [])

    def test_outside_paths_fail(self):
        errors = pr_policy.check_files("dev", [f("docs/x.md")], OWNERSHIP)
        self.assertIn("outside `dev`'s owned paths", errors[0])

    def test_owner_only_paths_fail_even_inside_a_role_folder(self):
        for path in (".github/workflows/ci.yml", "scripts/check.sh", "tools/pr_policy.py", ".kiro/agents/qa.json"):
            self.assertIn("owner-only", pr_policy.check_files("dev", [f(path)], OWNERSHIP)[0])

    def test_a_role_given_an_owner_only_path_may_use_it(self):
        self.assertEqual(pr_policy.check_files("spec-author", [f(".kiro/specs/01-x/tasks.md")], OWNERSHIP), [])
        self.assertTrue(pr_policy.check_files("spec-author", [f(".kiro/agents/qa.json")], OWNERSHIP))

    def test_size_limit_skips_excluded_files(self):
        self.assertEqual(pr_policy.check_files("dev", [f("src/a.rs", 6, 4)], OWNERSHIP), [])
        self.assertIn("over the 10-line limit", pr_policy.check_files("dev", [f("src/a.rs", 6, 5)], OWNERSHIP)[0])

    def test_evaluate(self):
        issue = {"number": 3, "labels": [{"name": "agent:dev"}]}
        pr = {"labels": [], "user": {"login": "bot"}}
        self.assertEqual(pr_policy.evaluate(pr, issue, [f("src/a.rs")], OWNERSHIP, "me"), [])
        self.assertIn("Closes", pr_policy.evaluate(pr, None, [], OWNERSHIP, "me")[0])
        unknown = {"number": 3, "labels": [{"name": "agent:nobody"}]}
        self.assertIn("exactly one known", pr_policy.evaluate(pr, unknown, [], OWNERSHIP, "me")[0])
        owner_pr = {"labels": [{"name": "owner"}], "user": {"login": "me"}}
        self.assertEqual(pr_policy.evaluate(owner_pr, None, [f(".github/x")], OWNERSHIP, "me"), [])
        stranger = {"labels": [{"name": "owner"}], "user": {"login": "x"}, "author_association": "NONE"}
        self.assertTrue(pr_policy.evaluate(stranger, None, [f(".github/x")], OWNERSHIP, "me"))


class Project(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp())

    def test_init_then_agents(self):
        self.assertEqual(project.init(self.root, "demo", "GUIDE.md"), 0)
        common = (self.root / ".kiro/agents/prompts/common.md").read_text()
        self.assertIn("every demo role agent", common)
        self.assertIn("`GUIDE.md`", common)
        self.assertNotIn("{{", common + (self.root / ".kiro/agents/prompts/dev.md").read_text())
        self.assertEqual(project.agents(self.root, check=True), 1)  # not generated yet
        self.assertEqual(project.agents(self.root, check=False), 0)
        self.assertEqual(project.agents(self.root, check=True), 0)
        dev = json.loads((self.root / ".kiro/agents/dev.json").read_text())
        rules = dev["permissions"]["rules"]
        self.assertEqual(rules[1]["match"], ["README.md", "src/**", "tests/**"])
        self.assertIn(".github/**", rules[2]["match"])
        self.assertIn("git push*", rules[4]["match"])
        qa = json.loads((self.root / ".kiro/agents/qa.json").read_text())
        self.assertEqual(qa["permissions"]["rules"][1]["match"], [".qa/**"])
        self.assertNotIn("git add *", qa["permissions"]["rules"][3]["match"])

    def test_init_keeps_existing_files(self):
        (self.root / "scripts").mkdir()
        (self.root / "scripts/check.sh").write_text("mine\n")
        project.init(self.root, "demo", "CLAUDE.md")
        self.assertEqual((self.root / "scripts/check.sh").read_text(), "mine\n")

    def test_shell_and_owner_only_come_from_agents_json(self):
        project.init(self.root, "demo", "CLAUDE.md")
        path = self.root / ".github/agents.json"
        data = json.loads(path.read_text())
        data.update(shell=["cargo *"], owner_only=["tools/x.py"], descriptions={"dev": "Does dev."})
        path.write_text(json.dumps(data))
        dev = project.build(self.root, "dev", data)
        self.assertEqual(dev["description"], "Does dev.")
        self.assertIn("cargo *", dev["permissions"]["rules"][3]["match"])
        self.assertIn("tools/x.py", dev["permissions"]["rules"][2]["match"])


if __name__ == "__main__":
    unittest.main()
