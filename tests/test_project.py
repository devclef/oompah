"""tools/pr_policy.py and tools/project.py: the per-project kit."""
import contextlib
import io
import json
import re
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
README = Path(__file__).resolve().parents[1] / "README.md"
PROMPTS = Path(__file__).resolve().parents[1] / "templates" / "prompts"
NEVER_STOP_PHRASES = (
    "Never stop to ask a question",
    "When an action is refused",
    "try the allowed alternative",
    "file-write tool (`fs_write`)",
    ".qa/verdict.json",
    "`git add .qa/verdict.json`",
    "`git commit` as separate commands",
    "not chained together",
    "no allowed route exists",
    "record that in the notes or verdict",
)


def readme_agents_example():
    """The one .github/agents.json example in README's "Add a project" section."""
    section = README.read_text().split("## Add a project", 1)[1].split("\n## ", 1)[0]
    blocks = re.findall(r"```json\n(.*?)```", section, re.S)
    if len(blocks) != 1:
        raise AssertionError(f"expected one .github/agents.json example, found {len(blocks)}")
    return section, json.loads(blocks[0])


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


def bot_pr(labels=(), login="dependabot[bot]", kind="Bot", head="me/app", base="me/app"):
    return {"labels": [{"name": n} for n in labels], "user": {"login": login, "type": kind},
            "head": {"repo": {"full_name": head}}, "base": {"repo": {"full_name": base}}}


DEPS = {
    "shared": ["README.md"],
    "roles": {"backend-dev": ["src/**", "Cargo.toml", "Cargo.lock"],
              "frontend-dev": ["web/**", "web/package.json", "web/yarn.lock"]},
    "owner_only": [],
    "max_changed_lines": 10,
}


class DependabotPolicy(unittest.TestCase):
    def test_bump_owned_by_one_role_passes_without_an_issue(self):
        self.assertEqual(pr_policy.evaluate(bot_pr(), None, [f("Cargo.toml"), f("Cargo.lock")], DEPS, "me"), [])
        self.assertEqual(pr_policy.evaluate(bot_pr(), None, [f("web/yarn.lock")], DEPS, "me"), [])

    def test_lockfile_size_is_not_limited_before_a_fix_run(self):
        self.assertEqual(pr_policy.evaluate(bot_pr(), None, [f("Cargo.lock", 900, 900)], DEPS, "me"), [])

    def test_files_of_two_roles_fail(self):
        errors = pr_policy.evaluate(bot_pr(), None, [f("Cargo.lock"), f("web/yarn.lock")], DEPS, "me")
        self.assertIn("No single role", errors[0])

    def test_shared_paths_do_not_count(self):
        self.assertTrue(pr_policy.evaluate(bot_pr(), None, [f("Cargo.lock"), f("README.md")], DEPS, "me"))

    def test_owner_only_paths_fail(self):
        errors = pr_policy.evaluate(bot_pr(), None, [f(".github/workflows/ci.yml")], DEPS, "me")
        self.assertIn("owner-only", errors[0])

    def test_after_a_fix_run_the_role_label_rules_apply(self):
        pr = bot_pr(["agent:backend-dev"])
        self.assertEqual(pr_policy.evaluate(pr, None, [f("Cargo.lock"), f("src/main.rs")], DEPS, "me"), [])
        self.assertIn("outside", pr_policy.evaluate(pr, None, [f("web/a.ts")], DEPS, "me")[0])
        self.assertIn("over the 10-line limit",
                      pr_policy.evaluate(pr, None, [f("src/main.rs", 20)], DEPS, "me")[0])
        two = bot_pr(["agent:backend-dev", "agent:frontend-dev"])
        self.assertIn("at most one", pr_policy.evaluate(two, None, [f("Cargo.lock")], DEPS, "me")[0])

    def test_only_a_listed_bot_from_the_same_repo_counts(self):
        for pr in (bot_pr(login="mallory"), bot_pr(kind="User"), bot_pr(head="fork/app"),
                   {"labels": [], "user": {"login": "dependabot[bot]", "type": "Bot"}}):
            with self.subTest(pr=pr):
                self.assertIn("Closes", pr_policy.evaluate(pr, None, [f("Cargo.lock")], DEPS, "me")[0])

    def test_authors_come_from_agents_json(self):
        other = dict(DEPS, dependabot_authors=["renovate[bot]"])
        self.assertEqual(pr_policy.evaluate(bot_pr(login="renovate[bot]"), None, [f("Cargo.lock")], other, "me"), [])
        self.assertIn("Closes", pr_policy.evaluate(bot_pr(), None, [f("Cargo.lock")], other, "me")[0])


class PromptTemplates(unittest.TestCase):
    def test_every_prompt_template_has_the_never_stop_rule(self):
        for name in ("common.md", "role.md", "qa.md"):
            with self.subTest(template=name):
                text = (PROMPTS / name).read_text()
                for phrase in NEVER_STOP_PHRASES:
                    self.assertIn(phrase, text)

    def test_init_copies_the_rule_into_the_project_prompts(self):
        root = Path(tempfile.mkdtemp())
        with contextlib.redirect_stdout(io.StringIO()):
            project.init(root, "demo", "GUIDE.md")
        prompts = root / ".kiro" / "agents" / "prompts"
        for name in ("common.md", "dev.md", "qa.md"):
            with self.subTest(prompt=name):
                text = (prompts / name).read_text()
                for phrase in NEVER_STOP_PHRASES:
                    self.assertIn(phrase, text)

    def test_generated_agents_carry_the_rule(self):
        root = Path(tempfile.mkdtemp())
        with contextlib.redirect_stdout(io.StringIO()):
            project.init(root, "demo", "GUIDE.md")
        ownership = json.loads((root / ".github" / "agents.json").read_text())
        for role in ("dev", "qa"):
            with self.subTest(role=role):
                prompt = project.build(root, role, ownership)["prompt"]
                for phrase in NEVER_STOP_PHRASES:
                    self.assertIn(phrase, prompt)

    def test_common_prompt_names_every_never_granted_path(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        with contextlib.redirect_stdout(io.StringIO()):
            project.init(root, "demo", "GUIDE.md")
        texts = {"template": (PROMPTS / "common.md").read_text(),
                 "rendered": (root / ".kiro" / "agents" / "prompts" / "common.md").read_text()}
        for where, text in texts.items():
            with self.subTest(prompt=where):
                for path in project.NEVER_GRANTED:
                    self.assertIn(f"`{path}`", text)
                self.assertIn("unless `.github/agents.json` gives that path to your role", text)
                self.assertIn("even if your role is given them", text)


class PausedRunDocs(unittest.TestCase):
    def test_readme_documents_cancellation_slots_retry_and_attempts(self):
        text = README.read_text().lower()
        for phrase in (
            "runs that stop to ask",
            "waiting on input:",
            "does not hold a run",
            "reports the run as `cancelling`",
            "counts against the run limits",
            "again until it disappears",
            "paused by hand",
            "keeps its fix attempt spent",
            "retried once",
            "second, distinct qa run",
            "no replacement run starts",
        ):
            self.assertIn(phrase, text)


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

    def test_init_writes_empty_optional_role_maps(self):
        project.init(self.root, "demo", "CLAUDE.md")
        data = json.loads((self.root / ".github/agents.json").read_text())
        for key in project.ROLE_MAPS:
            self.assertEqual(data[key], {})
        self.assertIsNone(project.validate(data))

    def test_empty_optional_role_maps_do_not_change_generated_agents(self):
        project.init(self.root, "demo", "CLAUDE.md")
        data = json.loads((self.root / ".github/agents.json").read_text())
        without = {key: value for key, value in data.items() if key not in project.ROLE_MAPS}
        for role in ("dev", "qa"):
            self.assertEqual(project.render(self.root, role, data),
                             project.render(self.root, role, without))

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
        for key in project.ROLE_MAPS:
            self.data.pop(key, None)

    def test_absent_keys_leave_the_agent_unchanged(self):
        dev = project.build(self.root, "dev", self.data)
        self.assertNotIn("mcpServers", dev)
        self.assertNotIn("includeMcpJson", dev)
        self.assertEqual(dev["hooks"], {})
        self.assertEqual(dev["tools"], ["fs_read", "fs_write", "execute_bash", "grep", "glob"])
        self.assertEqual(dev["allowedTools"], ["fs_read", "grep", "glob"])

    def test_absent_keys_render_the_legacy_bytes_exactly(self):
        prompts = self.root / ".kiro/agents/prompts"
        (prompts / "dev.md").write_text("DEV\n")
        (prompts / "common.md").write_text("COMMON\n")
        expected = """{
  "name": "dev",
  "description": "Works `agent:dev` tickets inside its own paths.",
  "prompt": "DEV\\n\\nCOMMON\\n",
  "tools": [
    "fs_read",
    "fs_write",
    "execute_bash",
    "grep",
    "glob"
  ],
  "allowedTools": [
    "fs_read",
    "grep",
    "glob"
  ],
  "hooks": {},
  "permissions": {
    "rules": [
      {
        "capability": "fs_read",
        "effect": "allow"
      },
      {
        "capability": "fs_write",
        "match": [
          "README.md",
          "src/**",
          "tests/**"
        ],
        "effect": "allow"
      },
      {
        "capability": "fs_write",
        "match": [
          ".kiro/**",
          ".github/**",
          "scripts/check.sh",
          "CLAUDE.md",
          "AGENTS.md"
        ],
        "effect": "deny"
      },
      {
        "capability": "shell",
        "match": [
          "git status*",
          "git diff*",
          "git log*",
          "git show*",
          "git add *",
          "git commit *",
          "git merge*",
          "git rev-parse*",
          "git ls-files*",
          "ls*",
          "mkdir *",
          "pwd"
        ],
        "effect": "allow"
      },
      {
        "capability": "shell",
        "match": [
          "git push*",
          "git remote*",
          "git config*",
          "git reset*",
          "git checkout main*",
          "gh *",
          "sudo *",
          "kubectl *",
          "env",
          "printenv*",
          "*github.com*",
          "*api.github*",
          "cd *",
          "*&& cd *",
          "*; cd *",
          "pushd *",
          "npm -g*",
          "npm * -g*",
          "npm *--global*",
          "cargo install*",
          "pip install*",
          "*~/*",
          "*$HOME*",
          "*/home/*"
        ],
        "effect": "deny"
      }
    ]
  }
}
"""
        self.assertEqual(project.render(self.root, "dev", self.data), expected)
        with_empty_maps = dict(self.data, mcp={}, hooks={}, role_shell={})
        self.assertEqual(project.render(self.root, "dev", with_empty_maps), expected)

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
            "full": {"command": "uvx", "args": ["mcp-server-fetch"], "timeout": 30,
                    "deny": ["fetch"]},
            "minimal": {"command": "run-server"},
        }}
        dev = project.build(self.root, "dev", data)
        self.assertEqual(dev["mcpServers"], {
            "full": {"command": "uvx", "args": ["mcp-server-fetch"], "timeout": 30},
            "minimal": {"command": "run-server"},
        })
        self.assertEqual(list(dev["mcpServers"]), ["full", "minimal"])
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
            {"capability": "mcp", "match": ["first/*"], "effect": "allow"},
            {"capability": "mcp", "match": ["second/*"], "effect": "allow"},
        ])

    def test_an_mcp_deny_must_be_a_list_of_tool_names(self):
        for deny in ("browser_close", ["ok", 3], [None], None):
            with self.subTest(deny=deny):
                data = dict(self.data)
                data["mcp"] = {"dev": {"srv": {"command": "run", "deny": deny}}}
                with self.assertRaises(ValueError) as caught:
                    project.build(self.root, "dev", data)
                message = str(caught.exception)
                for text in ("mcp", "srv", "dev", "deny"):
                    self.assertIn(text, message)

    def test_mcp_deny_rules_follow_their_server_allow_rule(self):
        data = dict(self.data)
        data["mcp"] = {"dev": {
            "first": {"command": "one", "deny": ["danger", "worse"]},
            "second": {"command": "two"},
            "third": {"command": "three", "deny": ["nope"]},
        }}
        rules = project.build(self.root, "dev", data)["permissions"]["rules"]
        self.assertEqual([rule for rule in rules if rule["capability"] == "mcp"], [
            {"capability": "mcp", "match": ["first/*"], "effect": "allow"},
            {"capability": "mcp", "match": ["first/danger", "first/worse"],
             "effect": "deny"},
            {"capability": "mcp", "match": ["second/*"], "effect": "allow"},
            {"capability": "mcp", "match": ["third/*"], "effect": "allow"},
            {"capability": "mcp", "match": ["third/nope"], "effect": "deny"},
        ])

    def test_mcp_deny_is_omitted_when_empty(self):
        data = dict(self.data)
        data["mcp"] = {"dev": {
            "plain": {"command": "one"},
            "empty": {"command": "two", "deny": []},
        }}
        rules = project.build(self.root, "dev", data)["permissions"]["rules"]
        self.assertEqual([rule for rule in rules if rule["capability"] == "mcp"], [
            {"capability": "mcp", "match": ["plain/*"], "effect": "allow"},
            {"capability": "mcp", "match": ["empty/*"], "effect": "allow"},
        ])

    def test_mcp_rules_have_a_match_and_never_an_exclude(self):
        data = dict(self.data)
        data["mcp"] = {"dev": {"srv": {"command": "run", "deny": ["danger"]}}}
        rules = project.build(self.root, "dev", data)["permissions"]["rules"]
        mcp_rules = [rule for rule in rules if rule["capability"] == "mcp"]
        self.assertTrue(mcp_rules)
        for rule in mcp_rules:
            self.assertTrue(rule.get("match"))
            self.assertNotIn("exclude", rule)
        data["mcp"] = {"dev": {}}
        rules = project.build(self.root, "dev", data)["permissions"]["rules"]
        self.assertFalse([rule for rule in rules if rule["capability"] == "mcp"])

    def test_hooks_are_emitted_only_for_the_configured_role(self):
        dev_hooks = {"stop": [{"command": "echo dev stop"}]}
        qa_hooks = {"stop": [{"command": "echo qa stop"}], "preToolUse": [{"command": "echo pre"}]}
        data = dict(self.data)
        data["hooks"] = {"dev": dev_hooks, "qa": qa_hooks}
        self.assertEqual(project.build(self.root, "dev", data)["hooks"], dev_hooks)
        self.assertEqual(project.build(self.root, "qa", data)["hooks"], qa_hooks)
        data["hooks"] = {"dev": dev_hooks}
        self.assertEqual(project.build(self.root, "dev", data)["hooks"], dev_hooks)
        self.assertEqual(project.build(self.root, "qa", data)["hooks"], {})

    def test_role_shell_is_appended_before_qa_filters_git_writes(self):
        data = dict(self.data)
        data["role_shell"] = {
            "dev": ["make *", "git add bad*", "git commit bad*"],
            "qa": ["make *", "git add bad*", "git commit bad*"],
        }
        dev_shell = project.build(self.root, "dev", data)["permissions"]["rules"][3]["match"]
        qa_shell = project.build(self.root, "qa", data)["permissions"]["rules"][3]["match"]
        self.assertEqual(dev_shell[-3:], ["make *", "git add bad*", "git commit bad*"])
        self.assertIn("make *", qa_shell)
        self.assertNotIn("git add *", qa_shell)
        self.assertNotIn("git add bad*", qa_shell)
        self.assertNotIn("git commit bad*", qa_shell)
        self.assertIn("git add .qa*", qa_shell)
        self.assertEqual(qa_shell.count("git commit *"), 1)

    def test_agents_rejects_an_invalid_map_without_writing(self):
        data = dict(self.data)
        data["mcp"] = {"ghost": {"srv": {"command": "run"}}}
        (self.root / ".github/agents.json").write_text(json.dumps(data))
        self.assertEqual(project.agents(self.root, check=False), 1)
        self.assertFalse((self.root / ".kiro/agents/dev.json").exists())

    def test_agents_failure_names_each_unknown_role_and_its_key(self):
        cases = (
            ("mcp", {"ghost": {"srv": {"command": "run"}}}),
            ("hooks", {"ghost": {"stop": []}}),
            ("role_shell", {"ghost": ["make *"]}),
        )
        for key, config in cases:
            with self.subTest(key=key):
                data = dict(self.data)
                data[key] = config
                (self.root / ".github/agents.json").write_text(json.dumps(data))
                for check in (False, True):
                    result, output = run_agents(self.root, check)
                    self.assertEqual(result, 1)
                    self.assertIn(key, output)
                    self.assertIn("ghost", output)
                self.assertFalse((self.root / ".kiro/agents/dev.json").exists())

    def test_agents_failure_names_a_commandless_server_and_its_role(self):
        data = dict(self.data)
        data["mcp"] = {"dev": {"fetch": {"args": ["mcp-server-fetch"]}}}
        (self.root / ".github/agents.json").write_text(json.dumps(data))
        for check in (False, True):
            result, output = run_agents(self.root, check)
            self.assertEqual(result, 1)
            for text in ("mcp", "dev", "fetch", "command"):
                self.assertIn(text, output)
        self.assertFalse((self.root / ".kiro/agents/dev.json").exists())

    def test_agents_check_detects_each_new_generated_section(self):
        cases = (
            ("mcp", {"dev": {"srv": {"command": "run"}}}),
            ("hooks", {"dev": {"stop": [{"command": "echo stop"}]}}),
            ("role_shell", {"dev": ["make *"]}),
        )
        for key, config in cases:
            with self.subTest(key=key):
                root = Path(tempfile.mkdtemp())
                with contextlib.redirect_stdout(io.StringIO()):
                    project.init(root, "demo", "CLAUDE.md")
                path = root / ".github/agents.json"
                data = json.loads(path.read_text())
                for optional in project.ROLE_MAPS:
                    data.pop(optional, None)
                path.write_text(json.dumps(data))
                self.assertEqual(run_agents(root, check=False)[0], 0)
                self.assertEqual(run_agents(root, check=True)[0], 0)

                data[key] = config
                path.write_text(json.dumps(data))
                result, output = run_agents(root, check=True)
                self.assertEqual(result, 1)
                self.assertIn(".kiro/agents/dev.json", output)
                self.assertNotIn(".kiro/agents/qa.json", output)

                regenerated = json.loads(project.render(root, "dev", data))
                if key == "mcp":
                    self.assertIn("mcpServers", regenerated)
                elif key == "hooks":
                    self.assertIn("stop", regenerated["hooks"])
                else:
                    shell = regenerated["permissions"]["rules"][3]["match"]
                    self.assertIn("make *", shell)
                self.assertEqual(run_agents(root, check=False)[0], 0)
                self.assertEqual(run_agents(root, check=True)[0], 0)


class ReadmeAgentsExample(unittest.TestCase):
    """The .github/agents.json example in README.md's "Add a project" section."""

    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        with contextlib.redirect_stdout(io.StringIO()):
            project.init(self.root, "demo", "CLAUDE.md")
        self.section, self.example = readme_agents_example()

    def test_example_documents_all_three_optional_keys(self):
        for key in project.ROLE_MAPS:
            self.assertIn(key, self.example)
        self.assertIn("Crew image must provide", self.section)
        self.assertIn("`playwright-mcp`", self.section)

    def test_example_is_valid(self):
        self.assertIsNone(project.validate(self.example))

    def test_example_gives_qa_the_playwright_mcp_server(self):
        qa = project.build(self.root, "qa", self.example)
        self.assertEqual(qa["mcpServers"], {
            "playwright": {
                "command": "playwright-mcp",
                "args": ["--headless", "--isolated", "--executable-path", "/usr/bin/chromium"],
            }
        })
        self.assertIs(qa["includeMcpJson"], False)
        self.assertEqual(qa["tools"][-1], "@playwright")
        self.assertEqual(qa["allowedTools"][-1], "@playwright")
        self.assertEqual(qa["permissions"]["rules"][-2:], [
            {"capability": "mcp", "match": ["playwright/*"], "effect": "allow"},
            {"capability": "mcp", "match": ["playwright/browser_close"],
             "effect": "deny"},
        ])

    def test_example_hooks_and_role_shell_reach_only_their_role(self):
        dev = project.build(self.root, "dev", self.example)
        self.assertEqual(dev["hooks"], self.example["hooks"]["dev"])
        qa_shell = project.build(self.root, "qa", self.example)["permissions"]["rules"][3]["match"]
        dev_shell = dev["permissions"]["rules"][3]["match"]
        for pattern in self.example["role_shell"]["qa"]:
            self.assertIn(pattern, qa_shell)
            self.assertNotIn(pattern, dev_shell)


class NeverGranted(unittest.TestCase):
    """No role, qa or shared may be given a path in project.NEVER_GRANTED."""

    def assert_rejected(self, ownership, pattern):
        with self.assertRaises(ValueError) as caught:
            project.validate(ownership)
        self.assertIn(pattern, str(caught.exception))

    def test_the_list_names_the_policy_rules_and_agent_files(self):
        self.assertEqual(project.NEVER_GRANTED, [
            ".github/agents.json", ".github/workflows/pr-policy.yml", ".kiro/agents/*.json"])

    def test_agents_json_is_rejected(self):
        self.assert_rejected({"roles": {"dev": ["src/**", ".github/agents.json"]}},
                             ".github/agents.json")

    def test_the_pr_policy_workflow_is_rejected(self):
        self.assert_rejected({"roles": {"dev": [".github/workflows/pr-policy.yml"]}},
                             ".github/workflows/pr-policy.yml")

    def test_the_agent_files_pattern_is_rejected(self):
        self.assert_rejected({"roles": {"dev": [".kiro/agents/*.json"]}}, ".kiro/agents/*.json")

    def test_github_folder_is_rejected(self):
        self.assert_rejected({"roles": {"dev": [".github/**"]}}, ".github/**")

    def test_workflows_folder_is_rejected(self):
        self.assert_rejected({"roles": {"dev": [".github/workflows/**"]}}, ".github/workflows/**")

    def test_kiro_folder_is_rejected(self):
        self.assert_rejected({"roles": {"dev": [".kiro/**"]}}, ".kiro/**")

    def test_kiro_agents_folder_is_rejected(self):
        self.assert_rejected({"roles": {"dev": [".kiro/agents/**"]}}, ".kiro/agents/**")

    def test_one_agent_file_is_rejected(self):
        self.assert_rejected({"roles": {"dev": [".kiro/agents/dev.json"]}}, ".kiro/agents/dev.json")

    def test_qa_and_shared_are_checked_too(self):
        self.assert_rejected({"roles": {"dev": ["src/**"], "qa": [".github/**"]}}, ".github/**")
        self.assert_rejected({"shared": [".kiro/**"], "roles": {"dev": ["src/**"]}}, ".kiro/**")

    def test_ci_check_script_and_prompts_may_be_granted(self):
        project.validate({
            "shared": ["README.md"],
            "roles": {"dev": ["src/**", ".github/workflows/ci.yml", "scripts/check.sh",
                              ".kiro/agents/prompts/**", ".kiro/specs/**"]},
        })


LEGACY_AGENTS = Path(__file__).resolve().parent / "fixtures" / "legacy_agents"


class GrantedOwnerOnlyDeny(unittest.TestCase):
    """A role given a path under an OWNER_ONLY entry keeps only NEVER_GRANTED denied."""

    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        prompts = self.root / ".kiro/agents/prompts"
        prompts.mkdir(parents=True)
        for role in ("dev", "qa", "spec-author"):
            (prompts / f"{role}.md").write_text(role.upper() + "\n")
        (prompts / "common.md").write_text("COMMON\n")
        self.data = {
            "shared": ["README.md"],
            "roles": {"dev": ["src/**"], "spec-author": [".kiro/specs/**"]},
            "owner_only": ["tools/pr_policy.py"],
        }

    def deny(self, paths):
        data = dict(self.data, roles={"dev": paths})
        return project.build(self.root, "dev", data)["permissions"]["rules"][2]["match"]

    def test_ci_and_check_script_grants_deny_only_the_policy_rules(self):
        deny = self.deny(["src/**", ".github/workflows/ci.yml", "scripts/check.sh"])
        self.assertNotIn(".github/**", deny)
        self.assertNotIn("scripts/check.sh", deny)
        self.assertIn(".github/agents.json", deny)
        self.assertIn(".github/workflows/pr-policy.yml", deny)
        self.assertEqual(deny, [
            ".kiro/**", ".github/agents.json", ".github/workflows/pr-policy.yml",
            "CLAUDE.md", "AGENTS.md", "tools/pr_policy.py"])

    def test_a_prompts_grant_denies_only_the_agent_files(self):
        deny = self.deny(["src/**", ".kiro/agents/prompts/**"])
        self.assertIn(".kiro/agents/*.json", deny)
        self.assertNotIn(".kiro/agents/**", deny)
        self.assertNotIn(".kiro/**", deny)
        self.assertIn("tools/pr_policy.py", deny)

    def test_ungranted_roles_and_qa_render_the_legacy_bytes(self):
        for role in ("dev", "qa", "spec-author"):
            with self.subTest(role=role):
                expected = (LEGACY_AGENTS / f"{role}.json").read_text()
                self.assertEqual(project.render(self.root, role, self.data), expected)
                self.assertEqual(json.dumps(project.build(self.root, role, self.data), indent=2)
                                 + "\n", expected)


def run_agents(root, check):
    output = io.StringIO()
    with contextlib.redirect_stdout(output):
        result = project.agents(root, check=check)
    return result, output.getvalue()


if __name__ == "__main__":
    unittest.main()
