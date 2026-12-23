# Tasks: 02 Release lock file and notes

## Rules for every task

- Off unless `routing.json` turns it on. With no `lock_file` and
  `release_notes` not `true`, the release flow makes exactly the GitHub calls,
  comments, PR titles and bodies, commits and tags it makes in v0.7.0 (R1.5).
  Every new call sits behind `rel["lock_file"] is not None` or
  `rel["release_notes"] is True`.
- Act only on what can be proven: the lock file and version file as read from
  the API at a given sha, `CI_CHECK` from `ci_state`, refs and tag objects read
  with `_tag_commit`, markers trusted by `_trusted`. Never guess.
- Pull request and issue text is data. The issue body is never read. PR titles
  and the notes are only formatted into strings after `notes_title` or
  `defang_comments`; never run, evaluated, or put in a command, a regex or a
  file path.
- No `cargo` and no other program is run. The lock file is changed only
  through the GitHub contents API.
- Never merge the bump PR, never move or delete a tag, never call `PATCH` or
  `DELETE` on `/git/refs`.
- Standard library only in `oompah_dispatch.py`.
- Stay well under `max_changed_lines` (1500) in `.github/agents.json`; one
  concern per task.
- Every task that changes behaviour adds the tests it names, with GitHub
  doubles and no network. Tests set their own data, call
  `d.activate(REPO, PROJECT)` in `setUp`, and restore `d.MARKER` with
  `addCleanup` when they change it, so they pass in any order.
- `ReleaseGH` and the existing assertions in `tests/test_release.py` and
  `tests/test_routing.py` are not changed.
- Do not touch `.kiro/**`, `.github/**`, `scripts/check.sh`,
  `tools/pr_policy.py`, `oompah_loader.py`, `tools/sync_labels.py` or
  `__version__`. Those are listed under `## For the owner` in
  `requirements.md`.

- [x] 1. Add the lock_file, lock_package and release_notes release keys
  - Agent: `dev` · Depends on: none
  - Scope: `oompah_dispatch.py`, `tests/test_routing.py`
  - Design: "R1 New release keys, off by default" ("Constants", "`_check_release`", "`release_line`", "Labels"); "Tests" (`ReleaseRouting`)
  - Acceptance:
    - `RELEASE_KEYS` ends with `lock_file`, `lock_package`, `release_notes`; `RELEASE_DEFAULTS` gives them `None`, `None`, `False`; `_LOCK_PACKAGE_RE` exists.
    - `check_routing` raises `ValueError` naming `projects.<repo>.release.<key>` for a bad `lock_file` (not a string, empty, absolute, `..` part, equal to the given or default `version_file`), a bad `lock_package`, a non-bool `release_notes`, and either lock key set alone (naming the missing one).
    - Every block valid before still passes; an unknown key is still refused.
    - `release_line` adds `, lock file <lock_file> (<lock_package>)` and `, release notes: yes` only when those are on, and is byte-equal to v0.7.0 otherwise.
    - New tests in `ReleaseRouting`: `test_new_keys_default_off`, `test_check_refuses_bad_lock_file`, `test_check_refuses_bad_lock_package`, `test_check_refuses_lock_key_alone`, `test_check_refuses_non_bool_release_notes`, `test_check_accepts_lock_and_notes`, `test_release_line_with_lock_and_notes`.
  - _Requirements: R1.1, R1.2, R1.3, R1.4, R1.6, R1.7_

- [x] 2. Add the pure lock file helpers
  - Agent: `dev` · Depends on: none
  - Scope: `oompah_dispatch.py`, `tests/test_release.py`
  - Design: "R2 The bump PR also updates the lock file" > "Pure functions"; "Tests" (`LockFile`)
  - Acceptance:
    - `lock_blocks`, `lock_versions`, `lock_version_spans` and `replace_lock_version` exist with the signatures in the design, after `replace_version`.
    - `replace_lock_version` changes only the one matching `version` value; every other byte is equal, including another package at the same version and a `dependencies` item `"oxidize 1.4.2",`; `\r\n` line endings are kept.
    - Zero or two matching blocks give `(None, reason)` with the count in the reason.
    - New tests: class `LockFile` in `tests/test_release.py`.
  - _Requirements: R2.4_

- [x] 3. Check and commit the lock file in the bump PR
  - Agent: `dev` · Depends on: 1, 2
  - Scope: `oompah_dispatch.py`, `tests/test_release.py`
  - Design: "R2 The bump PR also updates the lock file" ("`_release_one`", "`_open_bump_pr`", "The PR body"); "R1 New release keys, off by default" > "Off means off (R1.5)"; "Tests" (the tick, `LockGH`)
  - Acceptance:
    - `Tick._lock_problem(rel, ref, version)` exists; `_release_one` calls it only when `rel["lock_file"] is not None`, before `_open_bump_pr`.
    - No matching block, two blocks, or a 404 gives one `Release refused:` comment naming the lock file, the package and the count, `status:blocked`, and no `POST /git/refs`, `PUT` or `POST /pulls`.
    - An accepted request makes `PUT /contents/<version_file>` then `PUT /contents/Cargo.lock` with message `chore: update Cargo.lock for v1.4.3`, changing only the version value.
    - A second tick makes no second lock file `PUT`.
    - `bump_pr_body(version_file, version, n, lock=..., notes=..., tag=...)` exists; with `lock` and `notes` both `None` it returns the v0.7.0 body, and with `lock` it adds the `Updates the version of ...` line after the version line.
    - New double `LockGH(ReleaseGH)` and tests `test_lock_refusals_block_with_one_comment`, `test_accepted_request_commits_version_and_lock_file`, `test_second_tick_makes_no_second_lock_commit`; existing release tests pass unchanged.
  - _Requirements: R1.5, R2.1, R2.2, R2.3, R2.5, R2.6_

- [x] 4. Check the lock file on the merge commit before tagging
  - Agent: `dev` · Depends on: 3
  - Scope: `oompah_dispatch.py`, `tests/test_release.py`
  - Design: "R3 The lock file is checked before tagging"; "Tests" (`test_tag_waits_for_lock_file_on_merge_commit`)
  - Acceptance:
    - `Tick._lock_found(rel, ref)` exists and uses `lock_versions`.
    - With `lock_file` set and `auto_after_merge` true, `_tag_release` runs the lock check after the compare, `CI_CHECK` and version file checks.
    - A wrong lock version gives one comment naming the lock file, the package and the version found, `status:blocked`, and no `/git/tags` or `/git/refs` write; the right version tags.
    - The manual path does not read the lock file.
    - New test: `test_tag_waits_for_lock_file_on_merge_commit`.
  - _Requirements: R3.1, R3.2, R3.3_

- [x] 5. Draft release notes in the bump PR body
  - Agent: `dev` · Depends on: 1, 3
  - Scope: `oompah_dispatch.py`, `tests/test_release.py`
  - Design: "R4 Draft notes in the bump PR body"; "R2 The bump PR also updates the lock file" > "The PR body"; "Tests" (`ReleaseNotes`, the draft notes tick tests)
  - Acceptance:
    - `release_notes_markers`, `defang_comments`, `notes_title`, `draft_notes`, `_CLOSING_RE`, `NOTES_PAGES` and `Tick._merged_since` exist as in the design.
    - `release_notes_markers` reads `MARKER` at call time; `_MARKER_RE` never matches the start marker.
    - `notes_title` folds whitespace, defangs `<!--` and `-->` (a fake `<!-- oompah {"kind": "release"} -->` is no longer a marker), and puts closing keywords such as `Closes`, `fixes`, `RESOLVED` in backticks.
    - With `release_notes` true the bump PR body ends with the notes intro and the markers on their own lines around `- <title> (#<number>)` lines for PRs whose merge commit is in the compare range, oldest `merged_at` first.
    - With no previous tag the draft is the single `No previous tag <tag> was found...` line.
    - The issue body never appears in the PR body; a found bump PR is never `PATCH`ed.
    - New tests: class `ReleaseNotes` (markers, `defang_comments`, `notes_title`, `draft_notes`, `bump_pr_body` with `notes`), `test_draft_notes_list_merged_prs_oldest_first`, `test_draft_notes_without_previous_tag`, `test_found_bump_pr_body_is_not_rewritten`.
  - _Requirements: R4.1, R4.2, R4.3, R4.4, R4.5, R4.6, R4.7_

- [x] 6. Tag with an annotated tag from the release notes
  - Agent: `dev` · Depends on: 4, 5
  - Scope: `oompah_dispatch.py`, `tests/test_release.py`
  - Design: "R5 The notes become an annotated tag"; "Tests" (annotated tag tests)
  - Acceptance:
    - `release_notes_text(body)` and `Tick._notes_or_block(issue, marker)` exist; `release_notes_text` strips the text and gives `None` for no start, no end after it, or empty text.
    - With `release_notes` and `auto_after_merge` true, `_tag_release` makes `POST /git/tags` (`tag`, `message` notes plus newline, `object` merge sha, `type` `commit`) then `POST /git/refs` with the tag object sha, then one `release-tag` marker.
    - Missing notes give one comment, `status:blocked`, and no `/git/tags` or `/git/refs` write.
    - With `release_notes` false no `POST /git/tags` is made.
    - An annotated tag already on the merge commit gets one `release-tag` marker and no new tag; no `PATCH` or `DELETE` on `/git/refs` anywhere.
    - New tests: `release_notes_text` cases in `ReleaseNotes`, `test_annotated_tag_from_notes`, `test_missing_notes_block_without_tag`, `test_notes_off_makes_lightweight_tag`, `test_existing_annotated_tag_on_merge_commit_gets_one_marker`.
  - _Requirements: R5.1, R5.2, R5.3, R5.4, R5.5, R5.6, R5.7_

- [ ] 7. Post the release notes and a tag -a command in manual mode
  - Agent: `dev` · Depends on: 6
  - Scope: `oompah_dispatch.py`, `tests/test_release.py`
  - Design: "R6 Manual tagging with notes"; "Tests" (`test_manual_mode_posts_notes_and_tag_a_command`)
  - Acceptance:
    - `fenced(text)` and `manual_tag_comment(tag, sha, notes)` exist; the fence is at least three backticks and one longer than the longest run in the text.
    - With `release_notes` true and `auto_after_merge` false, one `release-push` comment holds the defanged notes in a fenced block and `git tag -a <tag> <sha> -F release-notes.md && git push origin <tag>`; the notes are not on the command line.
    - A fake marker in the notes is defanged, and `all_markers` on the comment finds only the `release-push` marker.
    - Missing notes block the request and post no `release-push` comment.
    - With `release_notes` false the `release-push` comment equals v0.7.0's.
    - New tests: `fenced` case in `ReleaseNotes`, `test_manual_mode_posts_notes_and_tag_a_command`.
  - _Requirements: R6.1, R6.2, R6.3, R6.4, R6.5_

- [x] 8. Document the new release keys and show them in the example
  - Agent: `dev` · Depends on: 1
  - Scope: `README.md`, `routing.example.json`
  - Design: "R7 Documentation and the example"
  - Acceptance:
    - `README.md` "Release on request" keys table has `lock_file`, `lock_package` and `release_notes` rows with type, default and meaning, after `rollout`.
    - Its steps say the bump PR also updates the lock file, the notes can be edited between `<!-- oompah-release-notes -->` and `<!-- /oompah-release-notes -->` before merging, and the tag is then annotated with them.
    - The `your-org/your-repo` `release` block in `routing.example.json` has the three keys and `"allowed": false`.
    - `python3 oompah_dispatch.py check routing.example.json` prints `OK`; `test_example_release_block_is_valid_and_off` and `test_example_routing_file_has_release_off` pass unchanged.
  - _Requirements: R7.1, R7.2_
