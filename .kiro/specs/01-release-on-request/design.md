# Design: 01 Release on request

How `requirements.md` is built. One section per requirement, then the tests.
Everything new lives in `oompah_dispatch.py` (standard library only, as
today), `tools/sync_labels.py`, `routing.example.json`, `README.md` and tests.

## Overview

The release flow is one more step of `Tick.run`, `Tick.release(issues, prs)`,
called right after `self.close_human_merged(issues, prs)` and before the
stand-down check. It starts no Task Runner run, so standing down for credits
does not stop it. It returns at once, with no GitHub call, when
`release_config(self.cfg, REPO)` is `None`.

State is on GitHub, as for every other ticket: the `release` label, the
status labels, and marker comments written with `make_marker` and read with
`latest_marker` / `all_markers`, which trust only comments by the dispatcher's
account (`_trusted`). Each tick moves the oldest request at most one phase on
and returns after its first write:

    request ─▶ bump PR open ─▶ bump PR merged ─▶ tag ─▶ Release workflow green
            ─▶ (rollout false) close request
            ─▶ (rollout true)  rollout PR on control repo ─▶ close request

Who does what:

| Step | Who |
|---|---|
| Change the version in `version_file` (`__version__` for oompah) | the dispatcher, on the `release/<tag>` branch, through the bump PR |
| Merge the bump PR | a human, always |
| Create the tag | the dispatcher when `auto_after_merge` is true; otherwise a human |
| Build and publish the release | the project's `Release` workflow (`.github/workflows/release.yml` for oompah), unchanged |
| Point Crews at the release | the dispatcher opens the rollout PR; a human merges it |

No role agent changes the version. `dev.md` keeps "Don't change
`__version__`" (see `## For the owner` in `requirements.md`).

New module constants, next to the other label constants:

```python
L_RELEASE = "release"
RELEASE_BUMPS = ("patch", "minor", "major")      # release:<bump> labels
RELEASE_WORKFLOW = "Release"                     # the workflow name in release.yml
RELEASE_KEYS = ("allowed", "version_file", "version_pattern",
                "tag_format", "auto_after_merge", "rollout")
RELEASE_DEFAULTS = {
    "allowed": False, "version_file": "oompah_dispatch.py",
    "version_pattern": r'^__version__ = "(\d+\.\d+\.\d+)"$',
    "tag_format": "v{version}", "auto_after_merge": False, "rollout": False,
}
ROLLOUT_FILE = "oompah_dispatch.py"              # what the loader downloads and checks
DEFAULT_RELEASE_REPO = "devclef/oompah"          # same default as oompah_loader.DEFAULT_REPO
```

`import hashlib` is added to the imports (standard library).

Marker kinds, all written on the release request unless noted:

| Kind | Data | Written when |
|---|---|---|
| `release-ignored` | `{}` | a request by another account was refused (R2.1) |
| `release-wait` | `{"behind": n}` | a request waits for the older request `n` (R2.5) |
| `release` | `version`, `tag`, `branch`, `pr`, `crew` | the bump PR was opened (R3.3) |
| `release-ready` | `sha` | on the **bump PR**: green on that head commit (R3.4) |
| `release-ci` | `sha` | bump PR checks failed on that head commit |
| `release-push` | `sha`, `tag` | `auto_after_merge` false: owner told what to tag (R4.3) |
| `release-tag` | `tag`, `sha` | the dispatcher created the tag, or found it on the merge commit (R4.5) |
| `release-rerun` | `run_id`, `attempt` | failed jobs of the Release run were re-run (R5.2) |
| `release-done` | `tag`, `url` | released with `rollout` false (R5.5) |
| `release-rollout` | `tag`, `sha256`, `pr` | rollout PR opened or found (R6.5) |

Images and other projects. Only the pieces named `oompah` are oompah-only: the
rollout (R6) and its `ROLLOUT_FILE`. Bump, tag and workflow watch work on any
project whose version sits on one line of one file and whose workflow named
`Release` runs on the tag push. A project that publishes a container image
(shoebox, slackwatch) sets, for example:

```json
"release": {"allowed": true, "version_file": "pyproject.toml",
            "version_pattern": "^version = \"(\\d+\\.\\d+\\.\\d+)\"$",
            "auto_after_merge": true}
```

and its own `Release` workflow builds and pushes the image on the tag. It
leaves `rollout` false; R1.5 refuses it there. oompah is the first project
turned on; the others need nothing more than this block.

## R1 A `release` block per project, off by default

### Reading the block

```python
def release_config(cfg: dict | None, repo: str) -> dict | None:
    """The project's release settings with defaults filled in, or None when the
    project has no `release` block or `allowed` is not true."""
```

Reads `cfg["projects"][repo]["release"]`, returns
`{**RELEASE_DEFAULTS, **block}` when `block.get("allowed") is True`, else
`None`. It trusts `check_routing` for types: `load_routing` only ever returns
a checked file.

### `check_routing`

A new helper, called from the `for repo, project in cfg["projects"].items()`
loop in `check_routing` when `"release" in project`:

```python
def _check_release(where: str, release: Any, repo: str, cfg: dict) -> None:
```

`where` is `f"projects.{repo}.release"`. Each refusal is a `ValueError` whose
text starts with `f"{where}.{key}"` (or `where` itself for the first one):

| Check | Message starts with |
|---|---|
| `release` not a `dict` | `projects.<repo>.release must be an object` |
| a key not in `RELEASE_KEYS` | `projects.<repo>.release.<key> is not a release key` |
| `allowed`, `auto_after_merge`, `rollout` present and not `bool` | `….<key> must be true or false` |
| `version_file` not a non-empty `str`, starts with `/`, or has a `..` path part (`".." in PurePosixPath(v).parts`) | `….version_file must be a path inside the repository` |
| `version_pattern` not a `str`, `re.compile(v, re.M)` raises `re.error`, or `.groups != 1` | `….version_pattern must be a regex with exactly one group` |
| `tag_format` not a `str`, `count("{version}") != 1`, or the rest (with `{version}` removed) does not fullmatch `[A-Za-z0-9._/-]*` | `….tag_format must contain {version} once` |
| `rollout` true and the effective `tag_format` is not `"v{version}"` | `….rollout needs tag_format v{version}` |
| `rollout` true and `repo != (cfg.get("oompah") or {}).get("repo") or DEFAULT_RELEASE_REPO` | `….rollout is only for the oompah release repository` |

The character check on `tag_format` keeps a tag name a plain ref name: no
spaces or `{`, `}`, `~`, `^`, `:` reach a ref path. Missing keys are allowed
(R1.3). Nothing else in `check_routing` changes; a file with no `release`
block anywhere is checked as before.

### `explain`

`_explain` prints one more line after `if down:`, from:

```python
def release_line(cfg: dict, repo: str) -> str:
```

- `release: off` when `release_config(cfg, repo)` is `None` (also for a repo
  not in `projects`).
- otherwise
  `release: on (version in <version_file>, tag <tag_format>, tag after merge: yes|no, rollout: yes|no)`.

### Labels

`tools/sync_labels.py`: `labels(routing, roles, repo=None)` gets a keyword
`repo`. When `routing["projects"].get(repo, {})` has a `release` dict with
`"allowed": true`, it appends:

| Label | Colour | Description |
|---|---|---|
| `release` | `0052cc` | Cut a release of this project |
| `release:patch` | `c5def5` | Release: raise the patch version |
| `release:minor` | `c5def5` | Release: raise the minor version |
| `release:major` | `c5def5` | Release: raise the major version |

`main` passes `repo=repo`. With no `repo`, or the release off, the list is
exactly what it is today. `sync_labels.py` stays self-contained (it does not
import the dispatcher), so it reads `allowed` itself.

### `routing.example.json`

The example project `your-org/your-repo` gets
`"release": {"allowed": false, "version_file": "oompah_dispatch.py", "tag_format": "v{version}"}`.
`python3 oompah_dispatch.py check routing.example.json` keeps printing
`routing.example.json: OK` (R1.6).

## R2 A release request

### Where it runs

```python
class Tick:
    def release(self, issues: list[dict], prs: list[dict]) -> None:
```

1. `rel = release_config(self.cfg, REPO)`; `None` → return (R1.2).
2. `requests = sorted((i for i in issues if L_RELEASE in label_names(i)), key=number)`.
   `issues` already excludes pull requests (`Tick.run`), so the bump PR,
   which carries the `release` label, is never a request.
3. Keep only requests this Crew handles:
   `policy = self.policy(issue)`; `self.takes(policy["harness"], policy)`
   (R2.6). The request has no `agent:<role>` label, so `issue_role` is `None`
   and the policy comes from `defaults` and `projects[REPO]`, with any
   `harness:` label on the request. Every Crew computes the same answer.
4. Author check (R2.1): `(issue.get("user") or {}).get("login") == self.gh.login()`.
   Otherwise, unless `all_markers(comments, "release-ignored")` is non-empty,
   comment once:
   `Ignored: only issues opened by the dispatcher's account start a release.`
   plus the marker. No label, branch, PR or tag. Ignored requests are left
   out of the queue.
5. The first remaining request is worked by `self._release_one(issue, rel, prs)`.
   Each later one gets one `release-wait` comment,
   `Waiting for the release in #<first> to finish.`, unless it already has
   one (R2.5). A blocked oldest request still holds the queue: the owner
   closes it or removes `status:blocked`.
6. Errors: a `RuntimeError` from any call goes through
   `self.transient(f"#{n}: release", exc)`; when it is not transient,
   `self.block(n, f"The dispatcher could not work this release: {http_reason(exc)}. Needs a human.", label_names(issue))`.

A request labelled `status:blocked` is not worked further (step 5 returns
for it) until a human removes the label.

### Claim stays away (R2.7)

`Tick.claim`'s inner `mine(issue)` returns `False` for an issue labelled
`release` when `release_config(self.cfg, REPO)` is not `None`. Without the
`agent:<role>` label `pick_next_issue` already skips it; the guard covers a
request someone also gave an `agent:` label. Projects with the release off
are untouched.

### Working out the version

Pure functions, unit tested:

```python
_RELEASE_TITLE_RE = re.compile(r"(?i)release v?(\d+)\.(\d+)\.(\d+)")

def read_version(text: str, pattern: str) -> tuple[str | None, str | None]:
    """(version, None) when `pattern` (re.M) matches `text` exactly once and its
    group is X.Y.Z; (None, reason) otherwise."""

def bump_version(current: str, part: str) -> str:
    """'1.4.2', 'minor' -> '1.5.0'."""

def plan_release(current: str, labels: set[str], title: str) -> tuple[str | None, str | None]:
    """(new version, None) or (None, refusal reason) from the labels and the title."""

def release_tag(tag_format: str, version: str) -> str:
    return tag_format.replace("{version}", version)
```

`plan_release`:

- `bumps = sorted(labels & {f"release:{b}" for b in RELEASE_BUMPS})`;
  `m = _RELEASE_TITLE_RE.fullmatch(title.strip())`.
- more than one bump label → refuse; a bump label and `m` → refuse.
- `m` → the named version; it must compare greater than `current` as a tuple
  of ints, else refuse. One bump label → `bump_version`. Neither → `patch`.

The body is never read (R2.2, R2.8). The title is only matched against
`_RELEASE_TITLE_RE`; the three numbers are the only thing taken from it and
they go through `int()`. No text from an issue, comment or PR reaches a
shell, `git`, a regex or a file.

### Accepting the request

In `_release_one`, with no `release` marker yet:

1. `main_sha = GET {r}/git/ref/heads/main` → `object.sha`.
2. `text = self.gh.raw(self.gh.r(f"/contents/{quote(version_file)}?ref={main_sha}")).decode()`
   (R2.3).
3. `read_version(text, version_pattern)`; a reason → block (R2.4).
4. `plan_release(current, label_names(issue), issue["title"])`; a reason →
   block.
5. `tag = release_tag(tag_format, version)`;
   `GET {r}/git/ref/tags/{tag}` answers 200 → block `Tag <tag> already exists.`
   (R2.4). 404 → go on.

Blocking is `self.block(n, reason, label_names(issue))`: one comment, the
`status:blocked` label, a notification.

New `GitHub` method, the same request the loader makes:

```python
def raw(self, path: str) -> bytes:
    """A file's bytes from the contents API (Accept: application/vnd.github.raw)."""
```

and a helper that turns a 404 into `None`:

```python
def ref(self, name: str) -> dict | None:
    """GET /git/ref/<name> (e.g. 'tags/v1.2.3'); None when it does not exist."""
```

## R3 The version bump as a pull request

### The change

```python
def replace_version(text: str, pattern: str, new: str) -> str:
    """`text` with the one group of `pattern` (re.M) replaced by `new`;
    every other character unchanged. Raises ValueError unless exactly one match."""
```

It splices `text[:m.start(1)] + new + text[m.end(1):]`.

### GitHub calls, in order

Branch `release/<tag>`, all through `self.gh.call`, none of them retried
(`GitHub.call` retries only GET, DELETE and label POSTs):

1. `self.gh.ref(f"heads/release/{tag}")`. Absent →
   `POST {r}/git/refs {"ref": "refs/heads/release/<tag>", "sha": main_sha}`.
2. `GET {r}/contents/{version_file}?ref=release/<tag>` → blob `sha`; if the
   decoded content still holds the old version,
   `PUT {r}/contents/{version_file}` with
   `{"message": "chore: release <tag>", "content": b64(replace_version(...)), "sha": blob_sha, "branch": "release/<tag>"}`.
3. `GET {r}/pulls?state=all&head=<owner>:release/<tag>`; none →
   `POST {r}/pulls {"title": "Release <tag>", "head": "release/<tag>", "base": "main", "body": ...}`
   with body
   `Bumps the version in <version_file> to <version>.\n\nPart of #<n>`
   (never `Closes`, so `closes_issue` finds nothing and GitHub does not close
   the request). Then `self.gh.add_labels(pr, L_RELEASE)`.
   A found PR whose `user.login` is not `self.gh.login()` → block: the
   dispatcher acts only on its own PR.
4. Comment on the request:
   `Release <tag>: bump PR #<pr> opened from release/<tag>. Merge it when it is green.`
   plus `make_marker({"kind": "release", "version": ..., "tag": ..., "branch": ..., "pr": ..., "crew": self.me})`,
   then `self.gh.set_status(n, L_PROGRESS, L_READY)`.

Each step checks for what is there first, so a tick or Crew that stopped
halfway, or a second Crew, creates nothing twice (R3.5). Once the `release`
marker exists every later tick reads version, tag and PR from it and never
plans again.

### Watching the bump PR

With a `release` marker: `pr = GET {r}/pulls/{marker["pr"]}`.

- Open: `sha = pr["head"]["sha"]`; `state = self.gh.ci_state(sha)`.
  - `success` and no `marker_comments(pr comments, "release-ready", sha)` →
    comment on the bump PR
    `The required checks are green on <sha7>. Ready for a human to merge.`
    plus marker, and `self.notify(...)` (R3.4).
  - `failure` and no `release-ci` marker for `sha` on the request → one
    comment on the request naming the checks from `self.gh.failed_checks(sha)`
    (names only). No block: a human fixes the branch.
  - `pending` → nothing.
- Closed, `merged` false → block the request:
  `Bump PR #<pr> was closed without merging.` (R3.6).
- Merged → R4 with `merge_sha = pr["merge_commit_sha"]`.

The dispatcher never merges it (R3.4). `_merge_one` gets a guard at its top,
after reading `full`: when `full["head"]["ref"]` starts with `release/` or
`oompah/rollout-`, return without merging. The bump PR never gets
`status:qa-passed` anyway; the guard holds even if someone adds it.

Note: `REQUIRED_CHECKS` defaults to `("CI OK", "policy")`. The `policy` check
fails on the bump PR until the owner changes `tools/pr_policy.py` or labels
the PR `owner` (`## For the owner`). Until then R3.4's ready comment does not
appear; nothing else depends on it.

## R4 The tag

With the bump PR merged and `merge_sha` known:

1. `existing = self.gh.ref(f"tags/{tag}")`. When present, resolve its commit:
   `object.type == "commit"` → `object.sha`; `"tag"` (annotated) →
   `GET {r}/git/tags/{object.sha}` → `object.sha`.
   - Equal to `merge_sha` → write `release-tag` (if not there) and go to R5.
   - Different → block `Tag <tag> exists on <sha7>, not on the merge commit <sha7>. The dispatcher never moves a tag.` (R4.4).
2. Absent, `auto_after_merge` false → one `release-push` comment (marker
   with `sha`): ``Bump PR merged as <sha7>. Tag it to release: `git tag <tag> <merge_sha> && git push origin <tag>`.``
   Then wait; a later tick finds the tag in step 1 (R4.3).
3. Absent, `auto_after_merge` true. Create the tag only when all hold (R4.1):
   - `GET {r}/compare/{merge_sha}...main` → `status` in
     `("identical", "ahead")`: `main` contains the commit.
   - `self.gh.ci_state(merge_sha, (CI_CHECK,))` is `success`. `pending` →
     wait (R4.2). `failure` → block `Checks failed on <sha7>; no tag.`
   - `read_version(self.gh.raw(.../contents/<version_file>?ref=<merge_sha>), pattern)`
     equals the new version; else block.
   Then `POST {r}/git/refs {"ref": f"refs/tags/{tag}", "sha": merge_sha}` (a
   lightweight tag), and a `release-tag` comment
   `Tagged <tag> on <sha7>.` with `{"tag", "sha"}` (R4.5).
   A 422 (it appeared meanwhile) → re-run step 1 on the next tick.

`ci_state` gains an optional argument:

```python
def ci_state(self, sha: str, names: tuple[str, ...] | None = None) -> str:
```

`None` means `REQUIRED_CHECKS`, so every existing caller is unchanged. The
merge commit is checked on `(CI_CHECK,)` because PR-only checks such as
`policy` never run on a push to `main` and would stay pending for ever.

The dispatcher calls only `POST /git/refs` for tags. It never calls
`PATCH /git/refs/...` or `DELETE /git/refs/...` on a tag or a branch it did
not create, and never with `force` (R4.4).

## R5 When the release workflow fails

With the tag on `merge_sha`:

```python
def release_run(self, tag: str, sha: str) -> dict | None:   # on GitHub
    """The newest run of RELEASE_WORKFLOW for this tag push, or None."""
```

`GET {r}/actions/runs?head_sha=<sha>&event=push&per_page=100`, keep runs with
`name == RELEASE_WORKFLOW` and `head_branch == tag`, newest by `created_at`.

- `None` or `status != "completed"` → wait (R5.1).
- `conclusion == "success"` → `GET {r}/releases/tags/{tag}`; 404 → wait one
  more tick, then the same check again (the release is created by the last
  step). Found → R5.5 or R6.
- Failure, no `release-rerun` marker →
  `POST {r}/actions/runs/{id}/rerun-failed-jobs` and a comment
  `Release workflow failed on <tag>; re-running its failed jobs once.` with
  `{"kind": "release-rerun", "run_id": id, "attempt": run["run_attempt"]}` (R5.2).
- Failure with a `release-rerun` marker and `run["run_attempt"] > marker["attempt"]`
  → for each job of `GET {r}/actions/runs/{id}/jobs?per_page=100` with
  `conclusion == "failure"`: `failed_steps(job)` and
  `log_tail(self.gh.text(f".../actions/jobs/{job_id}/logs"))`, as
  `ci_failure_logs` builds them; then `self.block(n, ...)`, which comments,
  labels `status:blocked` and notifies (R5.3). The tag stays.

R5.4: R6 runs only from the success branch above, after the release was read.

R5.5, `rollout` false: comment
`Released <tag>: <release html_url>` with `release-done`, then
`self.gh.remove_label(n, L_PROGRESS)` and
`PATCH {r}/issues/{n} {"state": "closed", "state_reason": "completed"}`.

## R6 The rollout PR on the deployment repository

```python
def rollout_routing(text: str, tag: str, sha256: str) -> str:
    """routing.json text with oompah.version and oompah.sha256 set; every other
    key and value as it was. Raises ValueError when there is no `oompah` object."""
```

It `json.loads` the text, sets the two values on the top-level `oompah`
object, and returns `json.dumps(cfg, indent=2, ensure_ascii=False) + "\n"`.
Key order is kept (dicts keep insertion order). It then checks
`json.loads(new)` equals the old object with only those two values changed,
so `oompah.crews`, `oompah.repo` and everything else are untouched (R6.2).

`Tick._rollout(issue, rel, release)`:

1. A `release-rollout` marker on the request → just close the request (R6.6).
2. `control = GitHub(self.token, control_repo())`.
   `branch = f"oompah/rollout-{tag}"`. `control.ref(f"heads/{branch}")` or an
   existing PR from `GET {c}/pulls?state=all&head=<owner>:{branch}` → write
   the marker with that PR number, comment, close; open nothing (R6.6).
3. SHA-256 (R6.1): `data = self.gh.raw(self.gh.r(f"/contents/{ROLLOUT_FILE}?ref={tag}"))`,
   the request `oompah_loader.ensure` makes, and
   `sha = hashlib.sha256(data).hexdigest()`. As a cross-check, the release
   asset named `oompah_dispatch.py` from `release["assets"]` is downloaded
   with a new `GitHub.asset(asset_id) -> bytes`
   (`GET {r}/releases/assets/{id}`, `Accept: application/octet-stream`, the
   302 followed without the token, as `GitHub.text` does). Bytes that differ,
   or no such asset → block; no PR.
4. `got = control.call("GET", control.r("/contents/routing.json?ref=main"))`;
   `new = rollout_routing(b64decode(got["content"]).decode(), tag, sha)`;
   `check_routing(json.loads(new))`. A `ValueError` → block
   `The new routing.json does not pass check: <error>. No rollout PR.` (R6.3).
5. `main_sha = control.ref("heads/main")["object"]["sha"]`;
   `POST {c}/git/refs {"ref": f"refs/heads/{branch}", "sha": main_sha}`;
   `PUT {c}/contents/routing.json {"message": f"Run oompah {tag} on every Crew", "content": b64(new), "sha": got["sha"], "branch": branch}`;
   `POST {c}/pulls {"title": f"Run oompah {tag} on every Crew", "head": branch, "base": "main", "body": body}`
   with body `Release: <html_url>\nRequest: <REPO>#<n>\n\nSets oompah.version to <tag> and oompah.sha256 to <sha>. Merge it yourself; the dispatcher never merges this PR.`
6. Comment on the request `Rollout PR: <control>#<pr>` with
   `{"kind": "release-rollout", "tag", "sha256", "pr"}`, remove
   `status:in-progress`, close as completed (R6.5).

R6.4: the dispatcher never calls `PUT /pulls/{n}/merge` on the control
repository. If the control repository is also listed under `projects`, the
`_merge_one` guard on `oompah/rollout-` holds, and the PR never gets
`status:qa-passed`.

R1.5 already refuses `rollout` for any repo other than the oompah release
repository, so `ROLLOUT_FILE` is always the dispatcher.

## R7 Documentation and the example

`README.md` gets a section `## Release on request`, after "Releases and
upgrades", with: the `release` keys and defaults (a table like the policy
table), the four labels, the steps from request to rollout PR (the diagram in
the Overview), the failed-workflow path (one re-run, then blocked with the
log), that the bump PR and the rollout PR are always merged by a human, and
that `rollout` needs Contents RW and Pull requests RW on the deployment
repository. "Set up a Crew" mentions those two grants as needed only for
`rollout`. "To cut a release" keeps the manual steps and points to the new
section. The example block is in `## R1` above.

## What stays as it is

- `oompah_loader.py`, `.github/workflows/release.yml`, `tools/pr_policy.py`,
  `.github/**`, `__version__`.
- Every project without an allowed `release` block: no new GitHub call, no
  new label from `sync_labels.py`, `claim` unchanged.
- `ci_state` with one argument, `merge_ready` for agent PRs, `claim`,
  markers of the existing kinds, the routing policy layers.
- The routing file format: `release` is a new optional key of a project
  entry; `resolve_policy` ignores it (`_policy_layer` reads only policy keys).

## Tests

All with GitHub doubles; no network. Each test builds its own data and calls
`d.activate(REPO, PROJECT)` in `setUp`, as `tests/test_routing.py` does.

`tests/test_routing.py`, class `ReleaseRouting`:

- `test_no_release_block_is_off`, `test_allowed_false_is_off`,
  `test_defaults_fill_missing_keys` (`release_config`).
- `test_check_refuses_release_not_an_object`, `test_check_refuses_unknown_key`,
  `test_check_refuses_non_bool_flags` (each of the three),
  `test_check_refuses_bad_version_file` (empty, `/abs`, `a/../b`),
  `test_check_refuses_bad_pattern` (does not compile, no group, two groups),
  `test_check_refuses_tag_format_without_one_version`,
  `test_check_refuses_rollout_with_other_tag_format`,
  `test_check_refuses_rollout_outside_the_oompah_repo`,
  `test_check_accepts_rollout_on_the_oompah_repo` (default and `oompah.repo`).
  Each asserts the message names `projects.<repo>.release.<key>`.
- `test_example_routing_file_has_release_off` (R1.6, via `main(["check", ...])`).
- `test_explain_prints_release_off` and `test_explain_prints_release_on`
  (captured stdout).

`tests/test_release.py` (new), pure functions:

- `read_version`: one match, none, two, group not X.Y.Z.
- `bump_version`: patch, minor, major reset lower parts.
- `plan_release`: default patch; each bump label; title `Release v1.2.3` and
  `release 1.2.3`; two bump labels refused; label plus title refused; title
  version not greater refused; a version in the body is ignored.
- `replace_version`: only the group changes; the rest is byte-equal.
- `release_tag`, `rollout_routing` (only two values change; `crews` and `repo`
  kept; no `oompah` → `ValueError`).

`tests/test_release.py`, the tick, with a recording double like `RecGH` in
`tests/test_dispatch.py` (writes as `events`, `login()` returns `"bot"`):

- `test_release_off_makes_no_call` (no block; `allowed` false).
- `test_request_by_another_account_is_ignored_once`.
- `test_only_the_routed_crew_works_the_request`.
- `test_the_oldest_request_is_worked_and_others_wait_once`.
- `test_refusals_block_with_one_comment` (each R2.4 case, tag exists).
- `test_accepted_request_opens_branch_commit_and_pr` (title, `Part of #n`,
  `release` label, marker, `status:in-progress`).
- `test_a_second_tick_creates_nothing_again` (marker, branch and PR present).
- `test_bump_pr_green_is_announced_once_per_head`.
- `test_bump_pr_closed_unmerged_blocks`.
- `test_merge_one_never_merges_a_release_branch`.
- `test_tag_created_only_on_main_and_green` (compare `behind` → no tag;
  pending → no tag; failure → blocked; version mismatch → blocked; all good →
  one `POST /git/refs` with `refs/tags/<tag>` and the merge sha).
- `test_manual_tag_mode_comments_once_and_waits`.
- `test_tag_on_another_commit_blocks_and_is_never_moved` (no PATCH or DELETE
  on any ref in `events`).
- `test_failed_release_run_is_rerun_once_then_blocks_with_log`.
- `test_no_rollout_while_the_run_is_pending_or_failed`.
- `test_success_without_rollout_closes_the_request`.
- `test_rollout_pr_sets_version_and_sha256` (SHA-256 of the fake bytes;
  branch, title, body; `check_routing` run).
- `test_rollout_refused_when_asset_differs`.
- `test_rollout_refused_when_new_routing_fails_check`.
- `test_rollout_opened_at_most_once`.
- `test_issue_text_is_never_used_as_a_command` (a body with backticks and
  `$(…)` and a version: no `subprocess` call, version from labels only).
- `test_claim_skips_release_requests_when_on`.

`tests/test_sync_labels.py` (new): `labels(routing, roles, repo=...)` holds
the four release labels for a project with `"allowed": true`, and not for one
with `false`, with no block, or with no `repo`.
