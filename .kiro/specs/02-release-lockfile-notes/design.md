# Design: 02 Release lock file and notes

How `requirements.md` is built. One section per requirement, then what stays
and the tests. All code is in `oompah_dispatch.py` (standard library only),
next to the release code of spec 01. Docs are `README.md` and
`routing.example.json`. Tests are `tests/test_release.py` and
`tests/test_routing.py`.

## Overview

Two features, each off unless the project's `release` block turns it on:

| Feature | Turned on by | Where it acts |
|---|---|---|
| Lock file bump | `lock_file` + `lock_package` | `_release_one` (check on `main`), `_open_bump_pr` (second commit), `_tag_release` (check on the merge commit) |
| Release notes | `release_notes: true` | `_open_bump_pr` (draft in the PR body), `_tag_release` (annotated tag, or the notes in the `release-push` comment) |

The flow and its markers stay as in spec 01:

    request ─▶ bump PR open ─▶ bump PR merged ─▶ tag ─▶ Release workflow green ─▶ ...

No new marker kind and no new label. The new code adds GitHub calls only
behind `rel["lock_file"] is not None` or `rel["release_notes"] is True`, so a
block without the new keys makes exactly the calls it makes in v0.7.0.

New pure functions go in the "Release versions (pure; unit tested)" part of
`oompah_dispatch.py`, after `replace_version`. New `Tick` helpers go next to
`_open_bump_pr`.

## R1 New release keys, off by default

### Constants

```python
RELEASE_KEYS = ("allowed", "version_file", "version_pattern", "tag_format",
                "auto_after_merge", "rollout", "lock_file", "lock_package",
                "release_notes")
RELEASE_DEFAULTS = {
    "allowed": False,
    "version_file": "oompah_dispatch.py",
    "version_pattern": r'^__version__ = "(\d+\.\d+\.\d+)"$',
    "tag_format": "v{version}",
    "auto_after_merge": False,
    "rollout": False,
    "lock_file": None,
    "lock_package": None,
    "release_notes": False,
}
_LOCK_PACKAGE_RE = re.compile(r"[A-Za-z0-9_-]+")
```

`release_config` is unchanged: `{**RELEASE_DEFAULTS, **block}` now also fills
the three new keys. Code reads them as `rel["lock_file"]`,
`rel["lock_package"]` and `rel["release_notes"] is True`.

### `_check_release`

`_check_release(where, release, repo, cfg)` keeps its signature and its
existing checks in order. Changes:

1. The bool loop becomes
   `for key in ("allowed", "auto_after_merge", "rollout", "release_notes")`,
   so a non-bool `release_notes` gets
   `f"{where}.release_notes must be true or false"`.
2. After the `tag_format` check and before the `rollout` checks:

```python
if "lock_file" in release:
    v = release["lock_file"]
    if not isinstance(v, str) or not v or v.startswith("/") or ".." in PurePosixPath(v).parts:
        raise ValueError(f"{where}.lock_file must be a path inside the repository")
    if v == release.get("version_file", RELEASE_DEFAULTS["version_file"]):
        raise ValueError(f"{where}.lock_file must not be the version_file")
if "lock_package" in release:
    v = release["lock_package"]
    if not isinstance(v, str) or not _LOCK_PACKAGE_RE.fullmatch(v):
        raise ValueError(f"{where}.lock_package must be a package name "
                         "(letters, digits, _ and -)")
if "lock_file" in release and "lock_package" not in release:
    raise ValueError(f"{where}.lock_package is needed with lock_file")
if "lock_package" in release and "lock_file" not in release:
    raise ValueError(f"{where}.lock_file is needed with lock_package")
```

An explicit `null` for `lock_file` or `lock_package` is refused, because it is
not a string. Every block valid in v0.7.0 has none of the new keys, so it
passes the same checks with the same result (R1.4).

### `release_line`

```python
def release_line(cfg: dict, repo: str) -> str:
    release = release_config(cfg, repo)
    if release is None:
        return "release: off"
    extra = ""
    if release["lock_file"] is not None:
        extra += f", lock file {release['lock_file']} ({release['lock_package']})"
    if release["release_notes"] is True:
        extra += ", release notes: yes"
    return (f"release: on (version in {release['version_file']}, tag {release['tag_format']}, "
            f"tag after merge: {'yes' if release['auto_after_merge'] is True else 'no'}, "
            f"rollout: {'yes' if release['rollout'] is True else 'no'}{extra})")
```

With neither feature on, `extra` is empty and the line is byte-equal to
v0.7.0 (R1.6).

### Labels

`tools/sync_labels.py` is not changed (R1.7).

### Off means off (R1.5)

Each new GitHub call sits behind one of two guards:

- `rel["lock_file"] is not None`: the lock read in `_release_one`, the lock
  GET/PUT in `_open_bump_pr`, the lock read in `_tag_release`.
- `rel["release_notes"] is True`: the compare and pulls reads in
  `_open_bump_pr`, the `GET /pulls/<pr>` and `POST /git/tags` in
  `_tag_release`.

The bump PR body is built by `bump_pr_body` (R2.6), which returns the v0.7.0
string when both are off. The existing tests in `tests/test_release.py` and
`tests/test_routing.py` run unchanged; `ReleaseGH` raises on any call it does
not expect, so a stray new call fails them.

## R2 The bump PR also updates the lock file

### Pure functions

A lock block is the `[[package]]` line and the lines after it up to the next
line starting with `[`, or the end of the text. Lines are compared without
their line ending (`line.rstrip("\r\n")`), and nothing else is stripped.

```python
def lock_blocks(text: str) -> list[tuple[int, int]]:
    """(start, end) character offsets of every lock block in `text`: from the
    start of a line equal to `[[package]]` to the start of the next line that
    starts with `[`, or len(text)."""

def lock_versions(text: str, package: str) -> list[str]:
    """The `version` value of every lock block whose `name = "<package>"` line
    is present, in file order. A block with no `version = "..."` line adds
    nothing."""

def lock_version_spans(text: str, package: str, version: str) -> list[tuple[int, int]]:
    """(start, end) offsets of the version value (inside the quotes) of every
    lock block that has both a line equal to `name = "<package>"` and a line
    equal to `version = "<version>"`."""

def replace_lock_version(text: str, package: str, current: str,
                         new: str) -> tuple[str | None, str | None]:
    """(new text, None) when exactly one lock block has `name = "<package>"`
    and `version = "<current>"`: that one value replaced by `new`, every other
    character unchanged. (None, reason) otherwise."""
```

`replace_lock_version` reason, with `k = len(lock_version_spans(...))`:

    f"{k} [[package]] blocks have name {package!r} and version {current}; exactly one must."

Only exact lines match. A `dependencies` entry such as `"oxidize 1.4.2",` is a
quoted array item, never a `name =` or `version =` line, so it is never
changed (R2.4). Another package at the same version has a different `name`
line, so its block does not match.

### `_release_one`

After the existing tag-exists check and before `_open_bump_pr`:

```python
if rel["lock_file"] is not None:
    reason = self._lock_problem(rel, main_sha, current)
    if reason is not None:
        self.block(n, f"Release refused: {reason}", names)
        return None
```

```python
def _lock_problem(self, rel: dict, ref: str, version: str) -> str | None:
    """Why the lock file at `ref` does not have exactly one lock block for
    rel["lock_package"] at `version`, or None. A 404 is a reason; any other
    error is raised."""
```

It reads the file with
`self.gh.raw(self.gh.r(f"/contents/{urllib.parse.quote(lock_file)}?ref={ref}"))`,
the same call as the version file. A `RuntimeError` with `-> 404` gives
`f"The lock file {lock_file} could not be read at {ref[:7]}."`. Otherwise it
counts `lock_version_spans(text, package, version)`. A count other than one
gives
`f"The lock file {lock_file} has {k} [[package]] blocks for {package} {version}; it must have exactly one."`
(R2.2). `block` posts that one comment and sets `status:blocked`. No branch,
commit or PR is made, because this runs before `_open_bump_pr`.

### `_open_bump_pr`

The signature stays
`_open_bump_pr(self, issue, rel, main_sha, current, version, tag)`. After the
version file step and before the PR lookup:

```python
lock = rel["lock_file"]
if lock is not None:
    lpath = urllib.parse.quote(lock)
    blob = self.gh.call("GET", self.gh.r(f"/contents/{lpath}?ref={urllib.parse.quote(branch)}"))
    text = base64.b64decode(blob["content"]).decode()
    new, reason = replace_lock_version(text, rel["lock_package"], current, version)
    if new is not None:
        self.gh.call("PUT", self.gh.r(f"/contents/{lpath}"),
                     {"message": f"chore: update {lock} for {tag}",
                      "content": base64.b64encode(new.encode()).decode(),
                      "sha": blob["sha"], "branch": branch})
    elif len(lock_version_spans(text, rel["lock_package"], version)) != 1:
        self.block(n, f"Release refused: {lock} on {branch}: {reason}", names)
        return
```

GitHub calls, in order, for an accepted request with `lock_file` set:

1. `POST /git/refs` `refs/heads/release/<tag>` (when missing, as today).
2. `GET /contents/<version_file>?ref=release/<tag>`, then
   `PUT /contents/<version_file>` with `chore: release <tag>` (as today).
3. `GET /contents/<lock_file>?ref=release/<tag>`, then
   `PUT /contents/<lock_file>` with `chore: update <lock_file> for <tag>`.
   The GET after step 2 returns the branch's current blob `sha`, which the
   PUT needs.
4. The PR lookup, `POST /pulls` and label, the `release` marker (as today).

Two commits on the branch, one per file. No program is run (R2.3). A later
tick finds the lock block already at `<version>`, so `replace_lock_version`
returns a reason, the span count is one, and nothing is written (R2.5). A
branch where neither holds (someone changed the lock file there) is blocked
with no PR.

### The PR body

```python
def bump_pr_body(version_file: str, version: str, n: int, *,
                 lock: tuple[str, str] | None = None,
                 notes: str | None = None, tag: str = "") -> str:
    """The bump PR body. `lock` is (lock_file, lock_package); `notes` is the
    draft from draft_notes. With both None it is the v0.7.0 body."""
```

With both `None`:

    Bumps the version in <version_file> to <version>.

    Part of #<n>

With `lock` set, one line after the version line (R2.6):

    Bumps the version in <version_file> to <version>.
    Updates the version of <lock_package> in <lock_file> to <version>.

    Part of #<n>

With `notes` set, after `Part of #<n>` (R4.1):

    Part of #<n>

    Release notes for <tag>. Edit them between the markers before you merge; the tag gets this text.

    <!-- oompah-release-notes -->
    <notes>
    <!-- /oompah-release-notes -->

`_open_bump_pr` calls it as
`bump_pr_body(vfile, version, n, lock=(lock, rel["lock_package"]) if lock else None, notes=draft, tag=tag)`.

## R3 The lock file is checked before tagging

In `_tag_release`, auto path, right after the existing version file check
and before any tag write:

```python
if rel["lock_file"] is not None:
    if self._lock_problem(rel, merge_sha, marker["version"]) is not None:
        found = self._lock_found(rel, merge_sha)
        self.block(n, f"The lock file {rel['lock_file']} on {sha7} holds "
                      f"{found or 'no version'} for {rel['lock_package']}, "
                      f"not {marker.get('version')}; no tag.", self.labels_for(issue))
        return
```

```python
def _lock_found(self, rel: dict, ref: str) -> str:
    """The lock package's versions in the lock file at `ref`, joined with
    ", "; "" when the file is missing (404) or names no such block."""
```

`_lock_found` uses `lock_versions`. It runs only on the failure path, so the
happy path reads the lock file once. The check comes after the compare
(`main` contains the merge commit), the `CI_CHECK` state and the version file
check, so it has the same conditions before it (R3.3). `release()` skips a
request labelled `status:blocked`, so the block comment is posted once
(R3.2). The manual path (`auto_after_merge` false) does not read the lock
file.

## R4 Draft notes in the bump PR body

### Markers

```python
def release_notes_markers() -> tuple[str, str]:
    """The start and end notes markers for the active project's MARKER."""
    return f"<!-- {MARKER}-release-notes -->", f"<!-- /{MARKER}-release-notes -->"
```

It reads the module global `MARKER` at call time, so `activate` and tests
that set `d.MARKER` get the right strings. The start marker
`<!-- oompah-release-notes -->` has no JSON part, so `_MARKER_RE`
(`<!--\s*oompah\s+(\{.*?\})\s*-->`) never matches it. It is also different
from `NOTES_START` (`<!-- oompah-notes -->`).

### Making titles safe

```python
_CLOSING_RE = re.compile(r"(?i)\b(close[sd]?|fix(?:e[sd])?|resolve[sd]?)\b")

def defang_comments(text: str) -> str:
    """`text` with each "<!--" replaced by "<! --" and then each "-->" by "-- >"."""

def notes_title(title: str) -> str:
    """A PR title made safe for the notes: whitespace runs become one space,
    defang_comments is applied, and each closing keyword is put in backticks."""
```

`notes_title` does `" ".join(title.split())`, then `defang_comments`, then
`_CLOSING_RE.sub(r"`\1`", ...)`. A title can then never open or close a
marker or a notes marker (R4.5), and never closes an issue when the bump PR
merges (R4.7). Titles are only formatted into a string; nothing runs them.

### The draft

```python
def draft_notes(pulls: list[dict], previous_tag: str, found: bool) -> str:
    """The draft notes: one `- <notes_title(title)> (#<number>)` line per pull
    request, in the order given. With found False, the single line
    `No previous tag <previous_tag> was found, so no pull requests are listed.`
    With found True and no pull requests, `No pull requests were merged since <previous_tag>.`"""
```

```python
NOTES_PAGES = 5  # at most 5 pages of 100 for each read below

def _merged_since(self, base_sha: str, head_sha: str) -> list[dict]:
    """Pull requests merged into main whose merge_commit_sha is in the compare
    range base_sha...head_sha, oldest merged_at first (number breaks ties)."""
```

`_merged_since` makes these calls:

1. `GET /compare/<base_sha>...<head_sha>?per_page=100&page=<p>` for
   `p = 1 .. NOTES_PAGES`, stopping at a page with fewer than 100
   `commits`. It collects the commit shas. The base commit is not in the
   range, so the previous bump PR is never listed.
2. `GET /pulls?state=closed&base=main&sort=updated&direction=desc&per_page=100&page=<p>`
   for `p = 1 .. NOTES_PAGES`, stopping at a short page. It keeps pull
   requests with `merged_at` set and `merge_commit_sha` in the set.

A pull request merged into the range was updated at or after its merge, so
it is among the most recently updated. The bound of 500 commits and 500
pull requests keeps one tick's calls small; anything past it is left for the
human to add while editing the notes.

In `_open_bump_pr`, only in the branch that makes the PR (`not found`), and
only with `rel["release_notes"] is True`:

```python
previous = release_tag(rel["tag_format"], current)
base = self._tag_commit(previous)
pulls = self._merged_since(base, main_sha) if base is not None else []
draft = draft_notes(pulls, previous, base is not None)
```

`_tag_commit` follows an annotated previous tag to its commit. The issue body
is never read; the title is read only by `plan_release`, as today (R4.4). The
bump PR is open, not merged, so it is never in the list (R4.2). A later tick
that finds the PR skips this code and never PATCHes the PR (R4.6).

## R5 The notes become an annotated tag

### Reading the notes

```python
def release_notes_text(body: str) -> str | None:
    """The text between the first start notes marker and the first end notes
    marker after it, stripped. None when either is missing or the text is empty."""
```

```python
def _notes_or_block(self, issue: dict, marker: dict) -> str | None:
    """The release notes of the merged bump PR, read with one GET /pulls/<pr>.
    Missing notes block the request once and give None."""
```

`_notes_or_block` calls `self.gh.call("GET", self.gh.r(f"/pulls/{marker['pr']}"))`
directly, not `self.pull`, so the body is the one the PR has now. On `None`
it calls:

    self.block(n, f"The release notes are missing from bump PR #{pr}: write them "
                  f"between `{start}` and `{end}` in its body. No tag.", self.labels_for(issue))

### `_tag_release`, auto path

After the version file check (spec 01) and the lock check (R3):

```python
if rel["release_notes"] is True:
    notes = self._notes_or_block(issue, marker)
    if notes is None:
        return
    try:
        obj = self.gh.call("POST", self.gh.r("/git/tags"),
                           {"tag": tag, "message": notes + "\n",
                            "object": merge_sha, "type": "commit"})
        self.gh.call("POST", self.gh.r("/git/refs"),
                     {"ref": f"refs/tags/{tag}", "sha": obj["sha"]})
    except RuntimeError as exc:
        ...  # the same 422 handling as today
else:
    ...  # the v0.7.0 POST /git/refs with "sha": merge_sha
```

- `POST /repos/{o}/{r}/git/tags` makes the tag object. `tagger` is left out,
  so GitHub uses the token's account. The message is the notes as read plus
  one newline.
- `POST /repos/{o}/{r}/git/refs` points `refs/tags/<tag>` at the tag object's
  `sha` (R5.2).
- A `422` from the ref POST is handled as today: say it and return; the next
  tick reads the tag with `_tag_commit` (R5.4). A tag object left with no ref
  is harmless and is not cleaned up.
- After both calls, the same `Tagged <tag> on <sha7>.` comment with the
  `release-tag` marker as today.

The existing code before the POST stays: `_tag_commit(tag)` already follows
an annotated tag through `GET /git/tags/<sha>`, so one already on the merge
commit gets one `release-tag` marker, and one on another commit blocks
(R5.5). No new code makes `PATCH` or `DELETE` on `/git/refs`. With
`release_notes` false the `else` branch is the v0.7.0 code, and
`POST /git/tags` is never called (R5.6).

`_watch_release`, `release_run(tag, merge_sha)`, `_rollout` and
`_close_released` are not changed. They use `merge_sha` from the marker and
read `oompah_dispatch.py` at `ref=<tag>`, which GitHub resolves through an
annotated tag to the commit (R5.7).

## R6 Manual tagging with notes

In `_tag_release`, the `auto_after_merge` false branch becomes:

```python
if rel.get("auto_after_merge") is not True:
    if marker_comments(self.gh.comments(n), "release-push", merge_sha):
        return
    if rel["release_notes"] is True:
        notes = self._notes_or_block(issue, marker)
        if notes is None:
            return
        self.gh.comment(n, manual_tag_comment(tag, merge_sha, notes)
                           + make_marker({"kind": "release-push", "sha": merge_sha}))
    else:
        ...  # the v0.7.0 comment, unchanged (R6.4)
    self.say(...)
    return
```

```python
def fenced(text: str) -> str:
    """`text` in a fenced block whose fence is one backtick longer than the
    longest run of backticks in it, and at least three."""

def manual_tag_comment(tag: str, sha: str, notes: str) -> str:
    """The release-push text for release_notes on, without the marker."""
```

`manual_tag_comment` returns:

    Bump PR merged as <sha7>. Tag it with these release notes: save the text below as `release-notes.md`, then run `git tag -a <tag> <sha> -F release-notes.md && git push origin <tag>`.

    <fenced(defang_comments(notes))>

followed by a blank line before the marker. The command holds only the tag
name and the sha, never the notes (R6.2). The notes are defanged and fenced
(R6.5). Missing notes block once and post no `release-push` comment (R6.3).
`release()` skips the blocked request after that.

## R7 Documentation and the example

### `README.md`, section "Release on request"

- Three rows added to the keys table, after `rollout`:

| Key | Type | Default | Meaning |
|---|---|---|---|
| `lock_file` | path | none | A Cargo lock file whose `[[package]]` block for `lock_package` holds the same version. The bump PR changes that one `version` line too. Set it with `lock_package`. |
| `lock_package` | string | none | The package name in `lock_file` (letters, digits, `_`, `-`). Set it with `lock_file`. |
| `release_notes` | bool | `false` | `true`: the bump PR body holds draft notes from the PRs merged since the previous tag, and the tag is annotated with them. |

- Step 3 adds: with `lock_file` set, the bump PR also updates the version in
  the lock file, with no `cargo` run; a lock file without exactly one block
  for the package at the current version blocks the request.
- Step 3 adds: with `release_notes` on, the bump PR body lists the merged
  PRs between `<!-- oompah-release-notes -->` and
  `<!-- /oompah-release-notes -->`; edit the text there before merging.
- Step 5 adds: with `release_notes` on, the tag is annotated with that text
  (`auto_after_merge` on), or the comment gives the notes and a
  `git tag -a ... -F release-notes.md` command. Missing notes block the
  request. With `lock_file` set, the tag also waits for the lock file at the
  merge commit to hold the new version.

### `routing.example.json`

The `your-org/your-repo` block, a Rust project, becomes:

```json
"release": {
  "allowed": false,
  "version_file": "Cargo.toml",
  "version_pattern": "^version = \"(\\d+\\.\\d+\\.\\d+)\"$",
  "tag_format": "v{version}",
  "lock_file": "Cargo.lock",
  "lock_package": "your-repo",
  "release_notes": true
}
```

`allowed` stays `false`. `test_example_release_block_is_valid_and_off` and
`test_example_routing_file_has_release_off` keep passing: every key is in
`RELEASE_KEYS` and `check` prints `OK` (R7.2).

## What stays as it is

- A human always merges the bump PR; `merge_one` still skips `release/`
  branches. The dispatcher never moves or deletes a tag.
- `_tag_commit`, `read_version`, `replace_version`, `plan_release`,
  `release_tag`, `_watch_bump_pr`, `_watch_release`, `_rollout`,
  `_close_released`, `release()`, the marker kinds and their data.
- The issue body is never read. The issue title is read only by
  `plan_release`.
- With none of the new keys set, every call, comment, PR title and body,
  commit and tag is as in v0.7.0, including oompah's own releases and the
  rollout PR.
- `oompah_loader.py`, `tools/sync_labels.py`, `tools/pr_policy.py`,
  `.github/**`, `__version__`.

## Tests

All with GitHub doubles; no network and no `cargo`. Each test builds its own
data, calls `d.activate(REPO, PROJECT)` in `setUp` and restores with
`addCleanup`, as the existing release tests do. Tests that need another
`MARKER` set `d.MARKER` and restore it with `addCleanup`.

`tests/test_routing.py`, class `ReleaseRouting`, new cases:

- `test_new_keys_default_off`: `release_config` fills `lock_file` and
  `lock_package` with `None` and `release_notes` with `False`.
- `test_check_refuses_bad_lock_file`: `""`, `"/abs"`, `"a/../b"`, `3`, `None`,
  and equal to `version_file` (given, and the default `oompah_dispatch.py`).
- `test_check_refuses_bad_lock_package`: `""`, `"a b"`, `"a/b"`, `3`.
- `test_check_refuses_lock_key_alone`: `lock_file` alone names
  `lock_package`; `lock_package` alone names `lock_file`.
- `test_check_refuses_non_bool_release_notes`.
- `test_check_accepts_lock_and_notes`: a full block passes.
- `test_release_line_with_lock_and_notes`: both suffixes; the v0.7.0 line
  with neither.

`tests/test_release.py`, pure functions:

- `LockFile`: `lock_blocks` on a file with a `[metadata]` table;
  `lock_version_spans` counts 0, 1, 2; `replace_lock_version` changes only the
  one value (all other bytes equal, including another package at the same
  version and a `dependencies` line `"oxidize 1.4.2",`); `\r\n` line endings
  kept; zero and two matches give a reason; `lock_versions` lists versions.
- `ReleaseNotes`: `release_notes_markers` with `MARKER` `oompah` and another
  value; `release_notes_text` finds the text, strips it, ignores an end marker
  before the start, and gives `None` for no start, no end and empty text;
  `defang_comments`; `notes_title` defangs `<!--`, `-->` and a fake
  `<!-- oompah {"kind": "release"} -->`, backticks `Closes`/`fixes`/`RESOLVED`,
  folds whitespace; `draft_notes` for listed PRs, no PRs and no previous tag;
  `fenced` with a run of four backticks; `bump_pr_body` with neither feature
  equals the v0.7.0 body, with `lock` adds one line, with `notes` puts the
  markers on their own lines after `Part of #n`.

`tests/test_release.py`, the tick. A new double `LockGH(ReleaseGH)` answers
`GET`/`PUT /contents/Cargo.lock`, `raw` for `Cargo.lock`,
`GET /compare/<a>...<b>?per_page=100&page=<p>`,
`GET /pulls?state=closed&...`, and `POST /git/tags` (returns a tag object
`sha`), and hands every other call to `ReleaseGH`. `ReleaseGH` and the
existing tests are not changed.

- `test_lock_refusals_block_with_one_comment`: no block, two blocks, 404;
  each one `Release refused:` comment naming the file and package,
  `status:blocked`, and no `POST /git/refs`, `PUT` or `POST /pulls`.
- `test_accepted_request_commits_version_and_lock_file`: two PUTs in order,
  the lock PUT message `chore: update Cargo.lock for v1.4.3`, only the
  version line changed, body has the lock line.
- `test_second_tick_makes_no_second_lock_commit`.
- `test_tag_waits_for_lock_file_on_merge_commit`: wrong version blocks once
  naming the version found, no `/git/tags` or `/git/refs` write; right
  version tags.
- `test_draft_notes_list_merged_prs_oldest_first`: only PRs whose merge commit
  is in the compare range, in `merged_at` order; the issue body (with a title
  and `<!--`) is not in the PR body.
- `test_draft_notes_without_previous_tag`.
- `test_found_bump_pr_body_is_not_rewritten`: no `PATCH /pulls/...`.
- `test_annotated_tag_from_notes`: `POST /git/tags` with tag, message
  (notes + newline), object merge sha, type `commit`, then `POST /git/refs`
  with the tag object sha; one `release-tag` marker.
- `test_missing_notes_block_without_tag`: no start, no end, empty; one
  comment, `status:blocked`, no `/git/tags` or `/git/refs` write.
- `test_notes_off_makes_lightweight_tag`: no `POST /git/tags`.
- `test_manual_mode_posts_notes_and_tag_a_command`: one `release-push`
  comment with the fenced notes and the `git tag -a ... -F release-notes.md`
  line; the notes are not in the command; a fake marker in the notes is
  defanged and `all_markers` finds only the `release-push` marker; missing
  notes block with no `release-push` comment.
- `test_existing_annotated_tag_on_merge_commit_gets_one_marker`.
