# Requirements: 02 Release lock file and notes

Source: GitHub issue #97, "Release on request: update Cargo.lock and write
release notes into the tag". The issue text was read as data.

Release on request (spec 01, `README.md` "Release on request") works today
like this in `oompah_dispatch.py`: `Tick._release_one` reads `version_file` on
`main` with `read_version`, works out the new version with `plan_release`, and
`Tick._open_bump_pr` creates `release/<tag>`, commits the new version with one
`PUT /contents/<version_file>` and opens the bump PR titled `Release <tag>`
with the body `Bumps the version in <version_file> to <version>.\n\nPart of #<n>`.
After a human merges it, `Tick._tag_release` either posts one `release-push`
comment with `git tag <tag> <sha> && git push origin <tag>`
(`auto_after_merge` false) or, when `main` contains the merge commit,
`CI_CHECK` is green on it and `version_file` at that commit holds the new
version, makes a lightweight tag with one `POST /git/refs`.

Two things are missing for a Rust project such as oxidize:

- `Cargo.lock` also holds the package's own version. A bump PR that changes
  only `Cargo.toml` leaves `Cargo.lock` stale, and `cargo build --locked` in
  CI fails on the bump PR.
- The tag carries no release notes. Notes have to be written by hand after the
  release.

This spec adds both, each off unless the project's `release` block turns it on.

Terms (as in spec 01, plus):

- **lock file**: the file named by the new `lock_file` key, a Cargo lock file
  in TOML with one `[[package]]` table per package.
- **lock package**: the package named by the new `lock_package` key, whose
  `version` in the lock file is the project's own version.
- **lock block**: one `[[package]]` table in the lock file: the
  `[[package]]` line and the lines after it up to the next line starting with
  `[` or the end of the file.
- **notes markers**: the two HTML comments `<!-- <MARKER>-release-notes -->`
  and `<!-- /<MARKER>-release-notes -->`, where `<MARKER>` is the active
  project's `MARKER` (default `oompah`).
- **release notes**: the text between the notes markers in the bump PR body.
- **previous release tag**: `release_tag(tag_format, current)`, the tag of the
  version the bump starts from.

## R1 New release keys, off by default

- R1.1 `RELEASE_KEYS` also holds `lock_file`, `lock_package` and
  `release_notes`, and `RELEASE_DEFAULTS` gives them `None`, `None` and
  `False`.
- R1.2 `check_routing` (through `_check_release`) refuses, with a
  `ValueError` naming `projects.<repo>.release.<key>`: `lock_file` that is not
  a string, is empty, starts with `/` or has a `..` part; `lock_file` equal to
  the `version_file` in force (given or default); `lock_package` that is not a
  string fully matching `[A-Za-z0-9_-]+`; `release_notes` that is not a bool.
- R1.3 `check_routing` refuses a block that sets `lock_file` without
  `lock_package`, or `lock_package` without `lock_file`, naming the missing
  key.
- R1.4 `check_routing` still refuses any key not in `RELEASE_KEYS`, and
  accepts every block it accepted in v0.7.0 with the same result.
- R1.5 With none of the three keys set, or `release_notes` false and no
  `lock_file`, every GitHub call, comment, pull request title and body, commit
  and tag the release flow makes is the same as in v0.7.0. This includes
  oompah's own releases and the rollout PR (`rollout` true). The existing
  tests in `tests/test_release.py` and `tests/test_routing.py` pass with no
  assertion changed.
- R1.6 `release_line` (the `explain` line) is unchanged when neither new
  feature is on. With `lock_file` set it adds `, lock file <lock_file>
  (<lock_package>)`; with `release_notes` true it adds `, release notes: yes`.
- R1.7 `tools/sync_labels.py` adds no new label for these keys.

## R2 The bump PR also updates the lock file

- R2.1 With `lock_file` set, before creating the branch, `_release_one` reads
  the lock file from the same `main` commit as `version_file` and counts the
  lock blocks that hold both `name = "<lock_package>"` and
  `version = "<current>"` lines.
- R2.2 When that count is zero, or more than one, the request is refused like
  an unreadable version file: one comment starting `Release refused:` that
  names the lock file, the package and the count, `status:blocked`, and no
  branch, commit or pull request. A lock file that cannot be read (404) is
  refused the same way.
- R2.3 On an accepted request the dispatcher commits, on `release/<tag>`, a
  change to the lock file made through the GitHub contents API
  (`GET` then `PUT /contents/<lock_file>`). No `cargo` or other program is run.
- R2.4 In the new lock file only the `version` value of the one matching lock
  block changes from `<current>` to `<version>`. Every other byte of the file
  is unchanged, including other packages with the same version and other
  packages whose `dependencies` name the lock package.
- R2.5 A later tick that finds the lock file on the branch already holding
  `<version>` in the matching block makes no second lock file commit, as for
  the version file today.
- R2.6 The bump PR body says, after the version line, that the lock file was
  updated for the package. Without `lock_file` the body is unchanged.

## R3 The lock file is checked before tagging

- R3.1 With `lock_file` set and `auto_after_merge` true, `_tag_release`
  creates no tag unless the lock file at the merge commit has exactly one lock
  block with `name = "<lock_package>"` and `version = "<marker version>"`.
- R3.2 When that check fails, the request gets one comment naming the lock
  file, the package and the version found, is labelled `status:blocked`, and
  no tag object or ref is created.
- R3.3 The check runs after the `version_file` check and with the same
  conditions before it (merge commit on `main`, `CI_CHECK` green).

## R4 Draft notes in the bump PR body

- R4.1 With `release_notes` true, the bump PR body holds, after the existing
  text, the notes markers on their own lines with the draft notes between
  them.
- R4.2 The draft notes list, one line each as `- <title> (#<number>)`, every
  pull request merged into `main` whose merge commit is in the compare range
  from the previous release tag to the `main` commit the bump starts from,
  oldest first. The bump PR itself is not listed.
- R4.3 When the previous release tag does not exist, the draft notes are one
  line saying no previous tag `<tag>` was found, and no pull request is
  listed.
- R4.4 The draft notes never contain text from the release request issue: its
  body is never read, and its title is used only as `plan_release` uses it.
- R4.5 Pull request titles are copied as data. Each `<!--` and `-->` in a
  title is replaced so that a title can never open or close a marker or a
  notes marker, and a title is never run or put in a command.
- R4.6 The draft notes are made once, when the bump PR is opened. A later
  tick that finds the bump PR does not rewrite its body.
- R4.7 A closing keyword (`close`, `closes`, `closed`, `fix`, `fixes`,
  `fixed`, `resolve`, `resolves`, `resolved`, any case) in a copied title is
  put in backticks, so merging the bump PR closes no issue a title names.

## R5 The notes become an annotated tag

- R5.1 With `release_notes` true and `auto_after_merge` true, once the checks
  in R3 and the existing `version_file` check pass, `_tag_release` reads the
  merged bump PR's body from `GET /pulls/<pr>` and takes the text between the
  first start notes marker and the first end notes marker after it, with
  leading and trailing whitespace removed.
- R5.2 It creates the tag with `POST /git/tags` (`tag` the tag name,
  `message` that text, `object` the merge commit, `type` `commit`) and then
  `POST /git/refs` with `refs/tags/<tag>` and the sha of the new tag object.
- R5.3 When the body has no start marker, no end marker after it, or empty
  text between them, the request gets one comment saying the notes are
  missing, is labelled `status:blocked`, and no tag object or ref is made.
- R5.4 The dispatcher never moves or deletes a tag: it makes no `PATCH` or
  `DELETE` on `/git/refs`. A `422` from `POST /git/refs` is handled as today
  (the next tick checks the tag).
- R5.5 An annotated tag already pointing at the merge commit, followed
  through its tag object by `_tag_commit`, is accepted like a lightweight one:
  one `release-tag` marker and no new tag. An annotated tag on another commit
  blocks the request as today.
- R5.6 With `release_notes` false the tag is made with one `POST /git/refs` as
  in v0.7.0, and `POST /git/tags` is never called.
- R5.7 The release workflow watch, the release check and the rollout PR work
  the same on an annotated tag: `release_run` and the SHA-256 check of
  `oompah_dispatch.py` at the tag use the merge commit as today.

## R6 Manual tagging with notes

- R6.1 With `release_notes` true and `auto_after_merge` false, the one
  `release-push` comment holds the release notes read as in R5.1 in a fenced
  block, and commands that create an annotated tag from a file:
  `git tag -a <tag> <merge sha> -F release-notes.md && git push origin <tag>`.
- R6.2 The notes text is never put inside the posted command line.
- R6.3 When the notes are missing as in R5.3, the request is blocked as in
  R5.3 and no `release-push` comment is posted.
- R6.4 With `release_notes` false the `release-push` comment is the same as in
  v0.7.0.
- R6.5 In that comment each `<!--` and `-->` of the notes is replaced as in
  R4.5, so the notes can never add a marker to the dispatcher's comment, and
  the fence is longer than any run of backticks in the notes.

## R7 Documentation and the example

- R7.1 `README.md`, section "Release on request", lists `lock_file`,
  `lock_package` and `release_notes` in the keys table with type, default and
  meaning, and says in the steps that the bump PR also updates the lock file,
  that the notes can be edited in the bump PR body between the markers before
  merging, and that the tag is then annotated with them.
- R7.2 `routing.example.json` shows the three keys in its `release` block,
  with the block still `"allowed": false`, and `check` prints `OK` for it.

## For the owner

These are outside what an agent may change. The tasks of this spec do not
touch them.

- Turning this on for oxidize (`lock_file` `Cargo.lock`, `lock_package`
  `oxidize`, `release_notes` true) is a separate change to oxidize's entry in
  the deployment repository (agentic-config) `routing.json`, made after a
  release with this work is rolled out to every Crew.
- `__version__` in `oompah_dispatch.py` is not changed by these tasks. The
  owner bumps it when cutting the release that carries this work.
- `tools/pr_policy.py`: if the owner added a rule that passes the
  dispatcher's bump PR when it changes only the version line, it must also
  allow the one `version` line in the lock file.
- `.github/workflows/release.yml`: confirm it starts on a tag ref created
  through the API that points at an annotated tag object, as it does for a
  lightweight one.
