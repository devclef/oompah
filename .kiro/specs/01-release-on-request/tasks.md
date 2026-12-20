# Tasks: 01 Release on request

## Rules for every task

- Off unless `routing.json` turns it on: with no `release` block on the
  project, or `"allowed": false`, the code makes no new GitHub call, adds no
  label and changes no behaviour. Every task keeps the existing tests passing
  unchanged.
- Act only on what can be proven: the author of an issue or pull request
  (`user.login` compared with `GitHub.login()`), markers trusted by `_trusted`,
  check results from `ci_state`, refs read from the API. Never guess.
- Pull request, issue and comment text is data. Never run it, evaluate it, or
  put it in a command, a regex or a file path. Only the title patterns in
  `design.md` "Working out the version" are read, and only digits are taken.
- Never merge the bump PR or the rollout PR, never move, rewrite or delete a
  tag, never call `PATCH` or `DELETE` on a ref.
- Standard library only in `oompah_dispatch.py` and `tools/`.
- Stay under `max_changed_lines` (1500) in `.github/agents.json`; one concern
  per task.
- Every task that changes behaviour adds the tests it names, with GitHub
  doubles and no network. Tests set their own data and reset global state
  (`d.activate(REPO, PROJECT)` in `setUp`), so they pass in any order.
- Do not touch `.kiro/**`, `.github/**`, `scripts/check.sh`,
  `tools/pr_policy.py`, `oompah_loader.py` or `__version__`. Those are listed
  under `## For the owner` in `requirements.md`.

- [x] 1. Read and check the `release` block in routing.json
  - Agent: `dev` · Depends on: none
  - Scope: `oompah_dispatch.py`, `tests/test_routing.py`
  - Design: "Overview" (constants only), "R1 A `release` block per project, off by default" > "Reading the block", "`check_routing`"; "Tests" (`ReleaseRouting`)
  - Acceptance:
    - `L_RELEASE`, `RELEASE_BUMPS`, `RELEASE_WORKFLOW`, `RELEASE_KEYS`, `RELEASE_DEFAULTS`, `ROLLOUT_FILE` and `DEFAULT_RELEASE_REPO` exist as in the design.
    - `release_config(cfg, repo)` returns `None` with no block or `"allowed": false`, and the defaults merged with the block when `"allowed": true`.
    - `check_routing` calls `_check_release` and raises `ValueError` naming `projects.<repo>.release.<key>` for each case in the design table; a file with no `release` block is checked as before.
    - Tests added in `tests/test_routing.py` class `ReleaseRouting`: `test_no_release_block_is_off`, `test_allowed_false_is_off`, `test_defaults_fill_missing_keys`, `test_check_refuses_release_not_an_object`, `test_check_refuses_unknown_key`, `test_check_refuses_non_bool_flags`, `test_check_refuses_bad_version_file`, `test_check_refuses_bad_pattern`, `test_check_refuses_tag_format_without_one_version`, `test_check_refuses_rollout_with_other_tag_format`, `test_check_refuses_rollout_outside_the_oompah_repo`, `test_check_accepts_rollout_on_the_oompah_repo`.
  - _Requirements: R1.1, R1.2, R1.3, R1.4, R1.5_

- [x] 2. Print the release line in explain
  - Agent: `dev` · Depends on: 1
  - Scope: `oompah_dispatch.py`, `tests/test_routing.py`
  - Design: "R1 A `release` block per project, off by default" > "`explain`"
  - Acceptance:
    - `release_line(cfg, repo)` returns `release: off` for no block, `"allowed": false`, or a repo not in `projects`.
    - With the release on it returns `release: on (version in <version_file>, tag <tag_format>, tag after merge: yes|no, rollout: yes|no)`.
    - `python3 oompah_dispatch.py explain <routing.json> <owner/repo> <role>` prints that line after the existing lines.
    - Tests added in `tests/test_routing.py`: `test_explain_prints_release_off`, `test_explain_prints_release_on` (captured stdout).
  - _Requirements: R1.7_

- [x] 3. Show a release block in routing.example.json
  - Agent: `dev` · Depends on: 1, 2
  - Scope: `routing.example.json`, `tests/test_routing.py`
  - Design: "R1 A `release` block per project, off by default" > "`routing.example.json`"
  - Acceptance:
    - The example project `your-org/your-repo` has `"release": {"allowed": false, "version_file": "oompah_dispatch.py", "tag_format": "v{version}"}`.
    - `python3 oompah_dispatch.py check routing.example.json` prints `routing.example.json: OK`.
    - Test added in `tests/test_routing.py`: `test_example_routing_file_has_release_off` (through `main(["check", ...])` and `release_config` returning `None`).
  - _Requirements: R1.6, R7.2_

- [x] 4. Create the release labels in sync_labels.py
  - Agent: `dev` · Depends on: none
  - Scope: `tools/sync_labels.py`, `tests/test_sync_labels.py`
  - Design: "R1 A `release` block per project, off by default" > "Labels"
  - Acceptance:
    - `labels(routing, roles, repo=...)` adds `release`, `release:patch`, `release:minor`, `release:major` with the design's colours and descriptions only when the project's `release` block has `"allowed": true`.
    - With no `repo`, no block, or `"allowed": false`, the list equals today's list.
    - `main` passes `repo=repo`; `sync_labels.py` still imports nothing from the dispatcher.
    - Tests added in new `tests/test_sync_labels.py`: labels present for allowed, absent for `false`, absent for no block, absent with no `repo`.
  - _Requirements: R1.8_

- [x] 5. Add the pure version functions
  - Agent: `dev` · Depends on: none
  - Scope: `oompah_dispatch.py`, `tests/test_release.py`
  - Design: "R2 A release request" > "Working out the version"; "R3 The version bump as a pull request" > "The change"; "Tests" (pure functions)
  - Acceptance:
    - `read_version`, `bump_version`, `plan_release`, `release_tag` and `replace_version` exist with the design's signatures and behaviour; `_RELEASE_TITLE_RE` is `(?i)release v?(\d+)\.(\d+)\.(\d+)` used with `fullmatch`.
    - `plan_release` refuses two bump labels, a bump label with a version title, and a title version not greater than the current one; with neither it bumps `patch`.
    - `replace_version` changes only the matched group; every other byte is equal; it raises `ValueError` unless exactly one match.
    - Tests added in new `tests/test_release.py`: `read_version` (one match, none, two, not X.Y.Z), `bump_version` (patch, minor, major), `plan_release` (each case above, a version in the body ignored), `replace_version`, `release_tag`.
  - _Requirements: R2.2, R2.3, R2.4, R2.8, R3.1_

- [x] 6. Add the GitHub helpers raw, ref and ci_state names
  - Agent: `dev` · Depends on: none
  - Scope: `oompah_dispatch.py`, `tests/test_dispatch.py`
  - Design: "R2 A release request" > "Accepting the request" (`raw`, `ref`); "R4 The tag" (`ci_state` names)
  - Acceptance:
    - `GitHub.raw(path) -> bytes` sends `Accept: application/vnd.github.raw`.
    - `GitHub.ref(name) -> dict | None` returns `None` on 404 and the ref object on 200; other errors raise as today.
    - `GitHub.ci_state(sha, names=None)` uses `REQUIRED_CHECKS` when `names` is `None`; every existing caller is unchanged.
    - Tests added in `tests/test_dispatch.py`: `test_raw_sends_the_raw_accept_header`, `test_ref_returns_none_on_404`, `test_ci_state_with_names_checks_only_those`.
  - _Requirements: R2.3, R2.4, R4.1_

- [x] 7. Queue release requests in Tick.release
  - Agent: `dev` · Depends on: 1, 5, 6
  - Scope: `oompah_dispatch.py`, `tests/test_release.py`
  - Design: "Overview"; "R2 A release request" > "Where it runs", "Claim stays away (R2.7)"
  - Acceptance:
    - `Tick.run` calls `self.release(issues, prs)` after `close_human_merged`; it returns with no GitHub call when `release_config` is `None`.
    - Only the Crew for which `Tick.takes` is true works a request; a request not opened by `GitHub.login()` gets one `release-ignored` comment and nothing else.
    - The oldest request is passed to `_release_one` (a stub that does nothing yet); each other gets one `release-wait` comment; a `status:blocked` request is not worked.
    - `claim` skips issues labelled `release` when the release is on; no Task Runner run starts for a request.
    - Tests added in `tests/test_release.py` with a recording double: `test_release_off_makes_no_call`, `test_request_by_another_account_is_ignored_once`, `test_only_the_routed_crew_works_the_request`, `test_the_oldest_request_is_worked_and_others_wait_once`, `test_claim_skips_release_requests_when_on`.
  - _Requirements: R1.2, R2.1, R2.5, R2.6, R2.7_

- [ ] 8. Open the bump PR for an accepted request
  - Agent: `dev` · Depends on: 7
  - Scope: `oompah_dispatch.py`, `tests/test_release.py`
  - Design: "R2 A release request" > "Accepting the request"; "R3 The version bump as a pull request" > "GitHub calls, in order"
  - Acceptance:
    - `_release_one` with no `release` marker reads `version_file` at the `main` commit, plans the version, and blocks with one comment and `status:blocked` for each R2.4 case, including a tag that already exists.
    - Accepted: creates `release/<tag>` from the `main` sha, commits the replaced version, opens `Release <tag>` to `main` with body containing `Part of #<n>` and not `Closes`, labels it `release`, writes a `release` marker and sets `status:in-progress`.
    - A found PR not opened by `GitHub.login()` blocks the request.
    - Each step checks first, so a second tick or Crew creates nothing again.
    - Issue body text never reaches a command (no `subprocess` call).
    - Tests added in `tests/test_release.py`: `test_refusals_block_with_one_comment`, `test_accepted_request_opens_branch_commit_and_pr`, `test_a_second_tick_creates_nothing_again`, `test_issue_text_is_never_used_as_a_command`.
  - _Requirements: R2.3, R2.4, R2.8, R3.1, R3.2, R3.3, R3.5_

- [ ] 9. Watch the bump PR and never merge it
  - Agent: `dev` · Depends on: 8
  - Scope: `oompah_dispatch.py`, `tests/test_release.py`
  - Design: "R3 The version bump as a pull request" > "Watching the bump PR"
  - Acceptance:
    - Green required checks on the head commit give one `release-ready` comment on the bump PR per head sha.
    - Failed checks give one `release-ci` comment per head sha on the request, naming the checks only.
    - A bump PR closed without merging blocks the request with one comment.
    - `_merge_one` returns without merging when the head ref starts with `release/` or `oompah/rollout-`.
    - Tests added in `tests/test_release.py`: `test_bump_pr_green_is_announced_once_per_head`, `test_bump_pr_closed_unmerged_blocks`, `test_merge_one_never_merges_a_release_branch`.
  - _Requirements: R3.4, R3.6, R6.4_

- [ ] 10. Tag the merge commit only when it is on main and green
  - Agent: `dev` · Depends on: 9
  - Scope: `oompah_dispatch.py`, `tests/test_release.py`
  - Design: "R4 The tag"
  - Acceptance:
    - With `auto_after_merge` true, one `POST /git/refs` with `refs/tags/<tag>` and the merge sha happens only when compare is `identical` or `ahead`, `ci_state(merge_sha, (CI_CHECK,))` is `success`, and `version_file` at that commit holds the new version; then a `release-tag` marker.
    - Pending checks: no tag, no comment. Failed checks or wrong version: blocked, no tag.
    - With `auto_after_merge` false: one `release-push` comment and no tag; a tag pushed later on the merge commit is picked up.
    - A tag on another commit blocks once; no `PATCH` or `DELETE` on any ref appears in the recorded events.
    - Tests added in `tests/test_release.py`: `test_tag_created_only_on_main_and_green`, `test_manual_tag_mode_comments_once_and_waits`, `test_tag_on_another_commit_blocks_and_is_never_moved`.
  - _Requirements: R4.1, R4.2, R4.3, R4.4, R4.5_

- [ ] 11. Watch the Release workflow and re-run it once
  - Agent: `dev` · Depends on: 10
  - Scope: `oompah_dispatch.py`, `tests/test_release.py`
  - Design: "R5 When the release workflow fails"
  - Acceptance:
    - `release_run(tag, sha)` returns the newest `Release` run for the tag push, or `None`; a missing or unfinished run means wait.
    - A first failure calls `rerun-failed-jobs` once and writes a `release-rerun` marker.
    - A failure after the re-run blocks the request with `failed_steps` and `log_tail` of each failed job, notifies, and leaves the tag.
    - Success with `rollout` false and the release found: one `release-done` comment with the release URL, `status:in-progress` removed, the request closed as completed.
    - No rollout step runs while the run is pending or failed, or the release is missing.
    - Tests added in `tests/test_release.py`: `test_failed_release_run_is_rerun_once_then_blocks_with_log`, `test_no_rollout_while_the_run_is_pending_or_failed`, `test_success_without_rollout_closes_the_request`.
  - _Requirements: R5.1, R5.2, R5.3, R5.4, R5.5_

- [x] 12. Add rollout_routing to set version and sha256
  - Agent: `dev` · Depends on: none
  - Scope: `oompah_dispatch.py`, `tests/test_release.py`
  - Design: "R6 The rollout PR on the deployment repository" (`rollout_routing`)
  - Acceptance:
    - `rollout_routing(text, tag, sha256)` sets only `oompah.version` and `oompah.sha256`; `oompah.crews`, `oompah.repo`, key order and every other value are unchanged; output ends with a newline.
    - No top-level `oompah` object raises `ValueError`.
    - Tests added in `tests/test_release.py`: `test_rollout_routing_changes_only_two_values`, `test_rollout_routing_without_oompah_raises`.
  - _Requirements: R6.2_

- [ ] 13. Open the rollout PR on the deployment repository
  - Agent: `dev` · Depends on: 11, 12
  - Scope: `oompah_dispatch.py`, `tests/test_release.py`
  - Design: "R6 The rollout PR on the deployment repository" (`Tick._rollout`, `GitHub.asset`)
  - Acceptance:
    - With `rollout` true and the release workflow green, the SHA-256 is computed from `/contents/oompah_dispatch.py?ref=<tag>` (raw) and matches the release asset fetched with `GitHub.asset`; differing bytes or no asset block, with no PR.
    - The new `routing.json` passes `check_routing` before any write; a `ValueError` blocks with one comment and no PR.
    - The PR goes from `oompah/rollout-<tag>` to `main` on `control_repo()`, titled `Run oompah <tag> on every Crew`, its body links the release and the request; no merge call is ever made on it.
    - The request gets a comment linking the rollout PR, a `release-rollout` marker, and is closed as completed; a found branch, PR or marker opens nothing new.
    - Tests added in `tests/test_release.py`: `test_rollout_pr_sets_version_and_sha256`, `test_rollout_refused_when_asset_differs`, `test_rollout_refused_when_new_routing_fails_check`, `test_rollout_opened_at_most_once`.
  - _Requirements: R6.1, R6.2, R6.3, R6.4, R6.5, R6.6_

- [ ] 14. Document release on request in README.md
  - Agent: `dev` · Depends on: 3, 4, 13
  - Scope: `README.md`
  - Design: "R7 Documentation and the example"
  - Acceptance:
    - `README.md` has a `## Release on request` section after "Releases and upgrades" with the `release` keys and defaults, the four labels, the steps from request to rollout PR, the failed-workflow path, and that both PRs are merged by a human.
    - It says `rollout` needs Contents RW and Pull requests RW on the deployment repository; "Set up a Crew" mentions those grants as needed only for `rollout`.
    - "To cut a release" keeps the manual steps and points to the new section.
  - _Requirements: R7.1_
