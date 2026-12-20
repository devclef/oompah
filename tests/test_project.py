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


class PerRoleConfig(unittest.TestCase):
    """The optional mcp, hooks and role_shell maps in .github/agents.json."""

    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        project.init(self.root, "demo", "CLAUDE.md")
        self.data = json.loads((self.root / ".github/agents.json").read_text())

    def test_absent_keys_leave_the_agent_unchanged(self):
        dev = project.build(self.root, "dev", self.data)
        self.assertNotIn("mcpServers", dev)
        self.assertNotIn("includeMcpJson", dev)
        self.assertEqual(dev["hooks"], {})
        self.assertEqual(dev["tools"], ["fs_read", "fs_write", "execute_bash", "grep", "glob"])
        self.assertEqual(dev["allowedTools"], ["fs_read", "grep", "glob"])

    def test_unknown_roles_are_rejected_with_the_key_and_role(self):
        for key, config in (("mcp", {"ghost": {}}), ("hooks", {"ghost": {}}),
                            ("role_shell", {"ghost": []})):
            data = dict(self.data)
            data[key] = config
            with self.assertRaises(ValueError) as caught:
                project.build(self.root, "dev", data)
            self.assertIn(key, str(caught.exception))
            self.assertIn("ghost", str(caught.exception))

    def test_qa_is_an_implicit_role_for_the_optional_maps(self):
        data = dict(self.data)
        data.update(mcp={"qa": {"srv": {"command": "run"}}},
                    hooks={"qa": {"stop": [{"command": "true"}]}},
                    role_shell={"qa": ["make *"]})
        qa = project.build(self.root, "qa", data)
        self.assertEqual(qa["mcpServers"], {"srv": {"command": "run"}})
        self.assertEqual(qa["hooks"], {"stop": [{"command": "true"}]})
        self.assertIn("make *", qa["permissions"]["rules"][3]["match"])

    def test_an_mcp_server_without_a_command_is_rejected(self):
        data = dict(self.data)
        data["mcp"] = {"dev": {"fetch": {"args": ["mcp-server-fetch"]}}}
        with self.assertRaises(ValueError) as caught:
            project.build(self.root, "dev", data)
        message = str(caught.exception)
        self.assertIn("fetch", message)
        self.assertIn("dev", message)
        self.assertIn("command", message)

    def test_mcp_servers_render_full_and_minimal_entries(self):
        data = dict(self.data)
        data["mcp"] = {"dev": {
            "full": {"command": "uvx", "args": ["mcp-server-fetch"], "timeout": 30},
            "minimal": {"command": "run-server"},
        }}
        dev = project.build(self.root, "dev", data)
        self.assertEqual(dev["mcpServers"], {
            "full": {"command": "uvx", "args": ["mcp-server-fetch"], "timeout": 30},
            "minimal": {"command": "run-server"},
        })
        self.assertIs(dev["includeMcpJson"], False)

    def test_mcp_tools_and_permissions_keep_their_order(self):
        data = dict(self.data)
        data["mcp"] = {"dev": {
            "first": {"command": "one"},
            "second": {"command": "two"},
        }}
        dev = project.build(self.root, "dev", data)
        self.assertEqual(dev["tools"][-2:], ["@first", "@second"])
        self.assertEqual(dev["allowedTools"][-2:], ["@first", "@second"])
        self.assertEqual(dev["permissions"]["rules"][-2:], [
            {"capability": "mcp", "match": ["first/*", "second/*"], "effect": "allow"},
            {"capability": "mcp", "match": ["*"],
             "exclude": ["first/*", "second/*"], "effect": "deny"},
        ])

    def test_mcp_rules_never_have_an_empty_match(self):
        data = dict(self.data)
        data["mcp"] = {"dev": {"srv": {"command": "run"}}}
        rules = project.build(self.root, "dev", data)["permissions"]["rules"]
        mcp_rules = [rule for rule in rules if rule["capability"] == "mcp"]
        self.assertTrue(mcp_rules)
        for rule in mcp_rules:
            self.assertTrue(rule.get("match"))
        data["mcp"] = {"dev": {}}
        rules = project.build(self.root, "dev", data)["permissions"]["rules"]
        self.assertFalse([rule for rule in rules if rule["capability"] == "mcp"])

    def test_hooks_are_emitted_only_for_the_configured_role(self):
        hooks = {"stop": [{"command": "echo stop"}], "preToolUse": [{"command": "echo pre"}]}
        data = dict(self.data)
        data["hooks"] = {"dev": hooks}
        self.assertEqual(project.build(self.root, "dev", data)["hooks"], hooks)
        self.assertEqual(project.build(self.root, "qa", data)["hooks"], {})

    def test_role_shell_is_appended_before_qa_filters_git_writes(self):
        data = dict(self.data)
        data["role_shell"] = {"dev": ["make *"], "qa": ["make *", "git add bad*", "git commit bad*"]}
        dev_shell = project.build(self.root, "dev", data)["permissions"]["rules"][3]["match"]
        qa_shell = project.build(self.root, "qa", data)["permissions"]["rules"][3]["match"]
        self.assertEqual(dev_shell[-1], "make *")
        self.assertIn("make *", qa_shell)
        self.assertNotIn("git add bad*", qa_shell)
        self.assertNotIn("git commit bad*", qa_shell)
        self.assertIn("git add .qa*", qa_shell)
        self.assertIn("git commit *", qa_shell)

    def test_agents_rejects_an_invalid_map_without_writing(self):
        data = dict(self.data)
        data["mcp"] = {"ghost": {"srv": {"command": "run"}}}
        (self.root / ".github/agents.json").write_text(json.dumps(data))
        self.assertEqual(project.agents(self.root, check=False), 1)
        self.assertFalse((self.root / ".kiro/agents/dev.json").exists())


if __name__ == "__main__":
    unittest.main()
