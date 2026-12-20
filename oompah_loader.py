"""oompah loader: the script cron installed on a Kiro Crew. It runs the dispatcher
release that your deployment repository names, so a new release reaches every
Crew by changing one entry in routing.json.

Crew pins a granted script's body: any change to it needs the secret grant
approved again. So this file is kept small and rarely changes, and the
dispatcher (oompah_dispatch.py) is a separate file it fetches. routing.json says
which one:

    "oompah": {"version": "v0.2.0", "sha256": "<sha-256 of that release's oompah_dispatch.py>"}

Optional: "repo" (default devclef/oompah), and "crews": {"<crew>": {"version", "sha256"}}
to run another release on one Crew first.

Each tick the loader reads that entry from the deployment repository's main
branch, downloads the release once into ~/kiro/oompah/versions/, checks the
SHA-256 and runs it. The checksum is the gate: a file that does not match is
never run. When the entry cannot be read, is not valid, or the download fails,
the last release that ran keeps running and the problem is reported once.

    python3 oompah_loader.py install          copy this file to Crew's crons folder
    python3 oompah_loader.py version          the release this Crew last ran
    python3 oompah_loader.py <command> ...    run a dispatcher command (install-agents,
                                              explain, check) with that release
"""
from __future__ import annotations

import base64
import hashlib
import importlib.util
import json
import os
import re
import shutil
import sys
import urllib.request
from pathlib import Path
from typing import Any

TOKEN_ENV = "OOMPAH_GITHUB_TOKEN"
DEFAULT_REPO = "devclef/oompah"
FILE = "oompah_dispatch.py"
BASE = Path(os.environ.get("OOMPAH_HOME", Path.home() / "kiro" / "oompah"))
VERSIONS = BASE / "versions"
CURRENT = BASE / "current.json"  # {"version", "sha256", "problem"}: the last release that ran
API = "https://api.github.com"


def _one_line(path: Path, env: str) -> str:
    return (os.environ.get(env, "").strip() or (path.read_text().strip() if path.is_file() else ""))


def api(path: str, token: str, accept: str = "application/vnd.github+json") -> bytes:
    req = urllib.request.Request(API + path, headers={
        "Authorization": f"Bearer {token}", "Accept": accept, "User-Agent": "oompah-loader"})
    with urllib.request.urlopen(req, timeout=30) as resp:
        return resp.read()


def wanted(cfg: Any, crew: str) -> dict:
    """The release routing.json names for this Crew: {"repo", "version", "sha256"}."""
    pin = cfg.get("oompah") if isinstance(cfg, dict) else None
    if not isinstance(pin, dict):
        raise ValueError("routing.json has no `oompah` entry naming a release")
    own = (pin.get("crews") or {}).get(crew) if isinstance(pin.get("crews"), dict) else None
    chosen = {**pin, **own} if isinstance(own, dict) else pin
    version, sha, repo = str(chosen.get("version") or ""), str(chosen.get("sha256") or ""), str(
        chosen.get("repo") or DEFAULT_REPO)
    if not re.fullmatch(r"v\d+\.\d+\.\d+|[0-9a-f]{40}", version):
        raise ValueError(f"oompah.version {version!r} is not a release tag like v0.2.0")
    if not re.fullmatch(r"[0-9a-f]{64}", sha):
        raise ValueError("oompah.sha256 is not a 64-character SHA-256")
    if not re.fullmatch(r"[A-Za-z0-9][\w.-]*/[A-Za-z0-9][\w.-]*", repo):
        raise ValueError(f"oompah.repo {repo!r} is not owner/repo")
    return {"repo": repo, "version": version, "sha256": sha}


def path_of(version: str) -> Path:
    return VERSIONS / version / FILE


def verified(version: str, sha: str) -> Path | None:
    """The stored file of a release, only if its checksum is still the expected one."""
    path = path_of(version)
    if path.is_file() and hashlib.sha256(path.read_bytes()).hexdigest() == sha:
        return path
    return None


def ensure(pin: dict, token: str) -> Path:
    """The release's dispatcher file, downloaded on first use. Refuses a file whose
    checksum is not the one routing.json gives."""
    have = verified(pin["version"], pin["sha256"])
    if have:
        return have
    data = api(f"/repos/{pin['repo']}/contents/{FILE}?ref={pin['version']}", token,
               "application/vnd.github.raw")
    got = hashlib.sha256(data).hexdigest()
    if got != pin["sha256"]:
        raise ValueError(f"{pin['repo']}@{pin['version']} {FILE} has SHA-256 {got}, "
                         f"not the {pin['sha256']} that routing.json names; not running it")
    path = path_of(pin["version"])
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_bytes(data)
    tmp.replace(path)
    return path


def read_current() -> dict:
    try:
        return json.loads(CURRENT.read_text())
    except (OSError, ValueError):
        return {}


def write_current(data: dict) -> None:
    BASE.mkdir(parents=True, exist_ok=True)
    CURRENT.write_text(json.dumps(data, indent=2) + "\n")


def resolve(token: str, crew: str, control: str) -> tuple[Path, str, str | None]:
    """(dispatcher file, version, problem). The release routing.json names; when that
    cannot be had, the last one that ran, with the problem to report."""
    last = read_current()
    try:
        got = json.loads(api(f"/repos/{control}/contents/routing.json?ref=main", token))
        pin = wanted(json.loads(base64.b64decode(got["content"])), crew)
        path = ensure(pin, token)
    except Exception as exc:  # noqa: BLE001 - whatever is wrong, keep the loop on the last good release
        path = verified(str(last.get("version") or ""), str(last.get("sha256") or ""))
        if not path:
            raise RuntimeError(f"no dispatcher release to run: {exc}") from exc
        return path, last["version"], f"{exc}; still running {last['version']}"
    write_current({"version": pin["version"], "sha256": pin["sha256"], "problem": last.get("problem")})
    return path, pin["version"], None


def load(path: Path) -> Any:
    spec = importlib.util.spec_from_file_location("oompah_dispatch", path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module  # dataclasses look their module up here
    spec.loader.exec_module(module)
    return module


def cli() -> str:
    return f"python3 {Path(__file__).resolve()}"


def run(ctx: Any) -> None:
    token = os.environ.get(TOKEN_ENV, "")
    if not token:
        raise RuntimeError(f"{TOKEN_ENV} is not set; approve the secret grant on the Schedule page")
    crew = _one_line(BASE / "crew", "OOMPAH_CREW")
    control = _one_line(BASE / "control", "OOMPAH_CONTROL_REPO")
    if not crew or not re.fullmatch(r"[\w.-]+/[\w.-]+", control):
        raise RuntimeError(f"write this Crew's name to {BASE / 'crew'} and owner/repo of the "
                           f"deployment repository to {BASE / 'control'}")
    path, version, problem = resolve(token, crew, control)
    last = read_current()
    if problem != last.get("problem"):  # say it once, and once more when it clears
        write_current({**last, "problem": problem})
        note = f"oompah loader on `{crew}`: " + (problem or f"back on the release routing.json names ({version})")
        print(note)
        try:
            ctx.notify(note)
        except Exception:  # noqa: BLE001 - a failed notice must not stop the tick
            pass
    os.environ["OOMPAH_CLI"] = cli()
    load(path).run(ctx)


def _install() -> None:
    dest = Path(os.environ.get("KIROCREW_HOME", Path.home() / ".kiro" / "crew")) / "crons"
    dest.mkdir(parents=True, exist_ok=True)
    target = dest / "oompah_loader.py"
    if Path(__file__).resolve() != target.resolve():
        shutil.copyfile(__file__, target)
    print(f"Installed {target}. Any change to this file needs the secret grant re-approved; "
          "a new dispatcher release does not.")


def main(args: list[str]) -> int:
    if args == ["install"]:
        _install()
        return 0
    if not args or args[0] in ("-h", "--help"):
        print(__doc__)
        return 0
    last = read_current()
    path = verified(str(last.get("version") or ""), str(last.get("sha256") or ""))
    if args == ["version"]:
        print(last.get("version") or "none yet: the loader has not ticked")
        return 0
    if not path:
        print("No dispatcher release here yet: let the loader tick once first.")
        return 1
    os.environ["OOMPAH_CLI"] = cli()
    return int(load(path).main(args) or 0)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
