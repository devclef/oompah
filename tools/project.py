#!/usr/bin/env python3
"""Set a project up for the loop and keep its agent files current.

    python3 tools/project.py init <project dir> [--name NAME] [--guide FILE]
        Write what is missing: .github/agents.json, the pr-policy workflow,
        the common and qa prompts, a prompt stub per role, scripts/check.sh.
        Existing files are left alone. Then edit agents.json and the prompts.

    python3 tools/project.py agents <project dir>           # write .kiro/agents/<role>.json
    python3 tools/project.py agents <project dir> --check   # fail when they are stale

.kiro/agents/<role>.json is generated from .github/agents.json (paths per
role) and .kiro/agents/prompts/ (<role>.md + common.md, inlined, because some
harnesses do not read `file://` resources). The dispatcher's `install-agents`
copies them to each Crew under the name <project>-<role>.

agents.json keys read here, besides `roles` and `shared`:
  descriptions  {role: one line}; a default is used when missing
  shell         commands every role may run, e.g. ["cargo *", "npm *"]
  owner_only    extra paths no role may change
  mcp           {role: {server: {command, args, timeout, deny}}}; MCP servers
                a role gets; deny lists tool names of that server it may not call
  hooks         {role: hooks object}; emitted into that role's agent file as is
  role_shell    {role: [command patterns]}; extra shell for one role
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

TEMPLATES = Path(__file__).resolve().parents[1] / "templates"
OWNER_ONLY = [".kiro/**", ".github/**", "scripts/check.sh", "CLAUDE.md", "AGENTS.md"]
# Never given to any role, whatever agents.json says: .github/agents.json and
# .github/workflows/pr-policy.yml are the rules a PR is checked by, and
# .kiro/agents/*.json are the generated agent files that carry the permission
# rules. tools/pr_policy.py may import this list.
NEVER_GRANTED = [".github/agents.json", ".github/workflows/pr-policy.yml", ".kiro/agents/*.json"]
# A sample name for each NEVER_GRANTED pattern, so a role pattern such as
# .kiro/agents/** is caught even though it does not match "*.json" itself.
NEVER_GRANTED_SAMPLES = [".kiro/agents/dev.json"]
GIT_SHELL = [
    "git status*", "git diff*", "git log*", "git show*", "git add *", "git commit *",
    "git merge*", "git rev-parse*", "git ls-files*", "ls*", "mkdir *", "pwd",
]
DENY_SHELL = [
    "git push*", "git remote*", "git config*", "git reset*", "git checkout main*",
    "gh *", "sudo *", "kubectl *", "env", "printenv*", "*github.com*", "*api.github*",
    "cd *", "*&& cd *", "*; cd *", "pushd *", "npm -g*", "npm * -g*",
    "npm *--global*", "cargo install*", "pip install*", "*~/*", "*$HOME*", "*/home/*",
]
ROLE_MAPS = ("mcp", "hooks", "role_shell")


def never_granted_hit(pattern: str) -> str | None:
    """The NEVER_GRANTED path a role pattern would match, or None."""
    # Imported here so tools/pr_policy.py can later import this module back.
    from pr_policy import glob_to_regex

    regex = glob_to_regex(pattern)
    for path in NEVER_GRANTED + NEVER_GRANTED_SAMPLES:
        if path == pattern or regex.match(path):
            return path
    return None


def validate(ownership: dict) -> None:
    """Reject per-role maps that name an unknown role or an unusable MCP server.

    `qa` is implicit: agents.json need not list it under `roles`.
    """
    known = set(ownership.get("roles") or {}) | {"qa"}
    granted = [("shared", p) for p in ownership.get("shared") or []]
    for role, paths in (ownership.get("roles") or {}).items():
        granted += [(role, p) for p in paths or []]
    for role, pattern in granted:
        hit = never_granted_hit(pattern)
        if hit:
            raise ValueError(f"roles: {role!r} path {pattern!r} covers {hit!r}, which no role may be given")
    for key in ROLE_MAPS:
        value = ownership.get(key)
        if value is None:
            continue
        if not isinstance(value, dict):
            raise ValueError(f"{key}: expected an object keyed by role")
        for role, config in value.items():
            if role not in known:
                raise ValueError(f"{key}: role {role!r} is not in roles or the implicit 'qa' role")
            if key == "mcp":
                if not isinstance(config, dict):
                    raise ValueError(f"mcp: role {role!r} must be an object keyed by server")
                for name, server in config.items():
                    if not isinstance(server, dict) or "command" not in server:
                        raise ValueError(f"mcp: server {name!r} for role {role!r} has no command")
                    deny = server.get("deny")
                    if "deny" in server and (
                        not isinstance(deny, list)
                        or not all(isinstance(tool, str) for tool in deny)
                    ):
                        raise ValueError(
                            f"mcp: server {name!r} for role {role!r} deny must be "
                            "a list of tool names"
                        )
            elif key == "hooks":
                if not isinstance(config, dict):
                    raise ValueError(f"hooks: role {role!r} must be an object")
            elif not isinstance(config, list) or not all(isinstance(s, str) for s in config):
                raise ValueError(f"role_shell: role {role!r} must be a list of command patterns")


def mcp_server(spec: dict) -> dict:
    """The part of an agents.json MCP server entry that an agent file carries."""
    server = {"command": spec["command"]}
    if "args" in spec:
        server["args"] = spec["args"]
    if "timeout" in spec:
        server["timeout"] = spec["timeout"]
    return server


def prompt_text(root: Path, role: str) -> str:
    prompts = root / ".kiro" / "agents" / "prompts"
    return (prompts / f"{role}.md").read_text().rstrip() + "\n\n" + (prompts / "common.md").read_text()


def under(path: str, entry: str) -> bool:
    """True if path equals the OWNER_ONLY entry or lies under its folder."""
    return path == entry or (entry.endswith("/**") and path.startswith(entry[:-2]))


def owner_only_deny(granted: list, extras: list) -> list:
    """The OWNER_ONLY part of a role's fs_write deny list.

    A deny rule beats an allow rule, so an entry the role is given a path
    under is dropped and only the NEVER_GRANTED paths under it stay denied, in
    its place. .kiro/** is the exception kept from before: it is replaced at
    the end, after the owner_only extras, by .kiro/agents/**, or by
    .kiro/agents/*.json when the role is given a path under .kiro/agents/
    (such as the prompts).
    """
    deny, tail = [], []
    for entry in OWNER_ONLY:
        if not any(under(p, entry) for p in granted):
            deny.append(entry)
        elif entry == ".kiro/**":
            agents = any(under(p, ".kiro/agents/**") for p in granted)
            tail = [".kiro/agents/*.json" if agents else ".kiro/agents/**"]
        else:
            deny += [p for p in NEVER_GRANTED if under(p, entry) and p not in deny]
    deny += extras
    return deny + [p for p in tail if p not in deny]


def build(root: Path, role: str, ownership: dict) -> dict:
    validate(ownership)
    role_shell = list((ownership.get("role_shell") or {}).get(role) or [])
    shell = list(ownership.get("shell") or []) + GIT_SHELL + role_shell
    if role == "qa":
        write = [".qa/**"]
        shell = [s for s in shell if not s.startswith(("git add", "git commit"))]
        shell += ["git add .qa*", "git commit *", "git fetch origin*", "git merge-base*"]
        description = "Independent reviewer: checks a PR against its ticket, writes .qa/verdict.json."
    else:
        write = sorted(set(ownership["roles"][role] + list(ownership.get("shared") or [])))
        description = f"Works `agent:{role}` tickets inside its own paths."
    description = (ownership.get("descriptions") or {}).get(role) or description
    deny = owner_only_deny(
        [] if role == "qa" else ownership["roles"][role],
        list(ownership.get("owner_only") or []),
    )
    servers = {
        name: mcp_server(spec)
        for name, spec in ((ownership.get("mcp") or {}).get(role) or {}).items()
    }
    hooks = (ownership.get("hooks") or {}).get(role)
    spec = {
        "name": role,
        "description": description,
        "prompt": prompt_text(root, role),
    }
    if servers:
        spec["mcpServers"] = servers
    spec["tools"] = ["fs_read", "fs_write", "execute_bash", "grep", "glob"]
    spec["allowedTools"] = ["fs_read", "grep", "glob"]
    spec["hooks"] = hooks if hooks is not None else {}
    if servers:
        spec["includeMcpJson"] = False
        spec["tools"] += [f"@{name}" for name in servers]
        spec["allowedTools"] += [f"@{name}" for name in servers]
    rules = [
        {"capability": "fs_read", "effect": "allow"},
        {"capability": "fs_write", "match": write, "effect": "allow"},
        {"capability": "fs_write", "match": deny, "effect": "deny"},
        {"capability": "shell", "match": shell, "effect": "allow"},
        {"capability": "shell", "match": DENY_SHELL, "effect": "deny"},
    ]
    if servers:
        configured = (ownership.get("mcp") or {}).get(role) or {}
        for name in servers:
            rules.append({"capability": "mcp", "match": [f"{name}/*"], "effect": "allow"})
            denied = configured[name].get("deny") or []
            if denied:
                # A deny beats an allow, so list the refused tools right after
                # the server's allow rule.
                rules.append({
                    "capability": "mcp",
                    "match": [f"{name}/{tool}" for tool in denied],
                    "effect": "deny",
                })
    spec["permissions"] = {"rules": rules}
    return spec


def render(root: Path, role: str, ownership: dict) -> str:
    return json.dumps(build(root, role, ownership), indent=2) + "\n"


def agents(root: Path, check: bool) -> int:
    ownership = json.loads((root / ".github" / "agents.json").read_text())
    try:
        validate(ownership)
    except ValueError as exc:
        print(f"invalid .github/agents.json: {exc}")
        return 1
    stale = []
    for role in [*ownership["roles"], "qa"]:
        path = root / ".kiro" / "agents" / f"{role}.json"
        text = render(root, role, ownership)
        if check:
            if not path.exists() or path.read_text() != text:
                stale.append(str(path.relative_to(root)))
        else:
            path.write_text(text)
    if stale:
        print("Agent files out of date; run tools/project.py agents:", *stale, sep="\n  ")
        return 1
    return 0


def init(root: Path, name: str, guide: str) -> int:
    def fill(text: str) -> str:
        return text.replace("{{project}}", name).replace("{{guide}}", guide)

    def put(rel: str, text: str, mode: int = 0o644) -> None:
        path = root / rel
        if path.exists():
            print(f"kept     {rel}")
            return
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
        path.chmod(mode)
        print(f"wrote    {rel}")

    put(".github/agents.json", fill((TEMPLATES / "agents.json").read_text()))
    put(".github/workflows/pr-policy.yml", (TEMPLATES / "pr-policy.yml").read_text())
    put("scripts/check.sh", fill((TEMPLATES / "check.sh").read_text()), 0o755)
    for prompt in ("common.md", "qa.md"):
        put(f".kiro/agents/prompts/{prompt}", fill((TEMPLATES / "prompts" / prompt).read_text()))
    ownership = json.loads((root / ".github" / "agents.json").read_text())
    for role, paths in ownership["roles"].items():
        put(f".kiro/agents/prompts/{role}.md", fill((TEMPLATES / "prompts" / "role.md").read_text())
            .replace("{{role}}", role).replace("{{paths}}", ", ".join(f"`{p}`" for p in paths)))
    return 0


def main(argv: list[str]) -> int:
    if len(argv) < 2 or argv[0] not in ("init", "agents"):
        print(__doc__)
        return 2
    root = Path(argv[1]).resolve()
    if argv[0] == "agents":
        return agents(root, "--check" in argv)
    opt = dict(zip(argv[2::2], argv[3::2]))
    return init(root, opt.get("--name") or root.name, opt.get("--guide") or "CLAUDE.md")


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
