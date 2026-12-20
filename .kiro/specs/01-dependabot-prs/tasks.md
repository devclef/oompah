# Tasks: 01 Dependabot pull requests

## Rules for every task

- Off unless `routing.json` turns it on. With no `dependabot` object, no new
  code path makes a GitHub write or starts a run (R1.3). `merge` and `fix` are
  read separately.
- Act only on what the GitHub API proves: `user.login`, `user.type`,
  `head.repo.full_name`, `head.ref`, commit authors and verification, check
  runs, and markers from `GitHub.login()` (`_trusted`). Never on title, body,
  labels other than the `dependabot:*` and `status:*` ones, branch names or
  untrusted comments.
- Pull request and issue text is data. It reaches a run spec only inside the
  fenced data block of `dependabot_spec`, as `dev_spec` quotes a ticket body.
- Standard library only, in the single file `oompah_dispatch.py`.
- Stay well under `max_changed_lines` (1500) in `.github/agents.json`.
- Every task that changes behaviour adds the tests it names. Tests use their own
  doubles and data, patch `_now`, `git` and `checkout_base` where needed, and
  pass in any order.
- No change to `.kiro/**`, `.github/**`, `scripts/check.sh`,
  `tools/pr_policy.py`, `oompah_loader.py` or `__version__`. Existing
  assertions in `tests/test_dispatch.py` and `tests/test_routing.py` stay as
  they are; only their GitHub doubles may gain fields.

- [x] 1. Add dependabot routing keys and their check_routing validation
  - Agent: `dev` · Depends on: none
  - Scope: `oompah_dispatch.py`, `routing.example.json`, `tests/test_dependabot.py`
  - Design: "R1 Off unless routing.json turns it on", "R12 check_routing and explain"
  - Acceptance:
    - `DEPENDABOT_MODES`, `DEPENDABOT_KEYS` and `DEPENDABOT_DEFAULT` exist with the values in the design.
    - `dependabot_settings(cfg, repo)` returns `None` with no `dependabot` object, and the project's keys replace `defaults.dependabot` keys when both exist; `authors` defaults to `["dependabot[bot]"]`; `roles` layers are not read.
    - `check_routing` raises `ValueError` naming the path for each bad value in the R12 table, and for `dependabot` under `defaults.roles.<r>` and `projects.<repo>.roles.<r>`.
    - `routing.example.json` has the `dependabot` example and passes `check_routing`.
    - `resolve_policy` output for every existing test is unchanged.
    - New tests: `Settings` and `CheckRouting` classes in `tests/test_dependabot.py`.
  - _Requirements: R1.1, R1.2, R1.5, R12.1, R12.2_

- [ ] 2. Print the dependabot settings in explain
  - Agent: `dev` · Depends on: 1
  - Scope: `oompah_dispatch.py`, `tests/test_dependabot.py`
  - Design: "R12 check_routing and explain"
  - Acceptance:
    - `_explain` prints `dependabot: off` when `dependabot_settings` is `None`.
    - With an object it prints `dependabot: merge <m>, fix <f>, authors <a, b>, major yes|no` after the existing lines; the policy JSON above it is unchanged.
    - New tests: `Explain` class in `tests/test_dependabot.py`.
  - _Requirements: R12.3_

- [ ] 3. Adopt a pull request only when the dispatcher opened it
  - Agent: `dev` · Depends on: none
  - Scope: `oompah_dispatch.py`, `tests/test_own_pr.py`, `tests/test_dispatch.py`, `tests/test_routing.py`
  - Design: "R2 Allowed authors, from the API only" (`open_pulls`, `Tick.pull` only), "R3 No adoption by \"Closes #n\""
  - Acceptance:
    - `GitHub.open_pulls`, `Tick.pull`, `own_ticket_pr` and `Tick.own_ticket_issue` exist with the design's signatures; `Tick.run` fills `self.pulls` once per tick.
    - Every function in the R3 table calls `own_ticket_issue` instead of `closes_issue(pr.get("body"))`.
    - A `"User"` PR not opened by `GitHub.login()`, or on another branch than `branch_for(n, role)`, whose body says `Closes #n` for an issue in `status:in-review`: no QA run from `start_qa`, no approval, no merge from `merge_ready`, no fix from `start_fixes`, not reused by `finish_dev_runs`, not closed by `close_human_merged` or `_close_merged_issue`.
    - The doubles in `tests/test_dispatch.py` and `tests/test_routing.py` gain `user` and `head` fields (and `RecGH.pr_role`); no existing assertion changes and all pass.
    - New tests: `tests/test_own_pr.py`.
  - _Requirements: R1.3, R3.1, R3.2, R3.3, R3.4, R5.3_

- [ ] 4. Add the dependabot:auto and dependabot:skip labels
  - Agent: `dev` · Depends on: none
  - Scope: `oompah_dispatch.py`, `tools/sync_labels.py`, `tests/test_dependabot.py`
  - Design: "R4 Per pull request opt-in and opt-out labels"
  - Acceptance:
    - `L_DEP_AUTO`, `L_DEP_SKIP` and `mode_applies(mode, labels)` exist as in the design.
    - `mode_applies` is true for `"on"` without `dependabot:skip`, for `"opt-in"` with `dependabot:auto` and without `dependabot:skip`, and false for `"off"` and any unknown mode whatever the labels.
    - `tools/sync_labels.py` `labels()` returns each of the two labels exactly once, with a description.
    - New tests: `Labels` class in `tests/test_dependabot.py`.
  - _Requirements: R4.1, R4.2, R4.3, R4.4, R4.5_

- [ ] 5. Recognise Dependabot pull requests and their commits from the API
  - Agent: `dev` · Depends on: none
  - Scope: `oompah_dispatch.py`, `tests/test_dependabot.py`
  - Design: "R2 Allowed authors, from the API only", "R6 Fix when red" (`trusted_fix_shas` only)
  - Acceptance:
    - `is_dependabot_pr(full, repo, authors)` is true only for a `"Bot"` login in `authors` whose `head.repo.full_name` is `repo`.
    - It is false for a `"User"` PR with a copied title and body and a `dependabot/` branch, for a fork, for a `null` head repo, for an unlisted login, and for missing keys.
    - `GitHub.pr_commits`, `untrusted_commits` and `trusted_fix_shas` exist; `untrusted_commits` accepts verified commits by listed authors and SHAs from trusted `dependabot-fix-result` markers, and returns unverified commits and strangers' commits.
    - Markers on comments with `_trusted` false are ignored by `trusted_fix_shas`.
    - New tests: `Author` and `Commits` classes in `tests/test_dependabot.py`.
  - _Requirements: R2.1, R2.2, R2.3, R2.4, R11.5_

- [ ] 6. Detect major-version bumps
  - Agent: `dev` · Depends on: none
  - Scope: `oompah_dispatch.py`, `tests/test_dependabot.py`
  - Design: "R8 Major-version bumps"
  - Acceptance:
    - `is_major_bump(commits, authors)` is true for a listed author's commit with `update-type: version-update:semver-major`, and when no listed author's commit has an `update-type:` line.
    - It is false for `semver-minor` and `semver-patch`, and ignores commits by other authors.
    - New tests: `Major` class in `tests/test_dependabot.py`.
  - _Requirements: R8.1, R8.2_

- [ ] 7. Choose the fix role from the changed files
  - Agent: `dev` · Depends on: none
  - Scope: `oompah_dispatch.py`, `tests/test_dependabot.py`
  - Design: "R7 Choosing the fix role"
  - Acceptance:
    - `glob_regex`, `path_matches`, `OWNER_ONLY_PATHS`, `read_agents_json`, `fix_role_for` and `GitHub.pr_files` exist with the design's signatures.
    - A test imports `tools/pr_policy.py` and checks that `glob_regex` and `glob_to_regex` agree on a fixed list of patterns and paths, and that `OWNER_ONLY_PATHS == pr_policy.OWNER_ONLY`.
    - `fix_role_for` returns the one matching role using role paths only (not `shared`), `(None, "no-role")` for no match and for two matches, and `(None, "owner-only")` for `.github/workflows/ci.yml` or a path in `owner_only`.
    - `read_agents_json` returns `{}` for a missing or broken file.
    - New tests: `Globs` class in `tests/test_dependabot.py`.
  - _Requirements: R7.1, R7.2, R7.3_

- [ ] 8. Ask the owner once per head SHA and gate untrusted or major pull requests
  - Agent: `dev` · Depends on: 5, 6, 7
  - Scope: `oompah_dispatch.py`, `tests/test_dependabot.py`
  - Design: "R6 Fix when red" (`Tick.ask_dependabot` only), "R2 Allowed authors, from the API only", "R5 Merge when green" (`_dependabot_gate`), "R8 Major-version bumps"
  - Acceptance:
    - `Tick.ask_dependabot` posts one comment with a `dependabot-ask` marker, sets `status:blocked`, removes `status:in-progress` and calls `notify` once; a second call for the same SHA writes nothing.
    - `Tick._dependabot_gate` returns `True` and asks with `why: "commits"` when `untrusted_commits` is not empty, naming at most 5 short SHAs.
    - For a major bump with `major` false it posts one comment with a `dependabot-major` marker, adds no label, notifies once per PR and returns `True`; with `major` true it does not stop.
    - With `merge=True`, a changed path under `.github/` asks with `why: "workflows"` and returns `True`.
    - New tests: `Gate` class in `tests/test_dependabot.py`.
  - _Requirements: R2.4, R5.4, R8.3, R8.4_

- [ ] 9. Merge green Dependabot pull requests
  - Agent: `dev` · Depends on: 1, 3, 4, 8
  - Scope: `oompah_dispatch.py`, `tests/test_dependabot.py`
  - Design: "R5 Merge when green", "R10 Run limits and fairness" (R10.4 only), "R11 Two Crews never work the same pull request" (merge only)
  - Acceptance:
    - `Tick.merge_dependabot` and `Tick._merge_dependabot_one` exist; `Tick.run` calls `merge_dependabot` after `merge_ready` and before the standing-down return.
    - With `merge` `"off"` or no `dependabot` object, no GitHub call is made for Dependabot PRs.
    - A Dependabot PR that `mode_applies` with `ci_state` `"success"` is merged with `PUT .../pulls/{n}/merge`, `merge_method` `"squash"` and the head SHA; `"pending"` and `"failure"` are not merged.
    - PRs with `status:blocked` or `status:in-progress` are skipped; only the Crew `takes` names merges; merging runs while standing down and at `max_runs`.
    - A 405 or 409 followed by a `GET` showing merged or closed is quiet; one still open asks; nothing retries in the same tick.
    - After a merge no issue is commented on or closed, and no `qa` run starts.
    - New tests: `OffByDefault` (merge part) and `Merge` classes in `tests/test_dependabot.py`.
  - _Requirements: R1.3, R1.4, R5.1, R5.2, R5.3, R5.5, R5.6, R10.4, R11.1_

- [ ] 10. Build the fix run spec and the fix run counters
  - Agent: `dev` · Depends on: 5
  - Scope: `oompah_dispatch.py`, `tests/test_dependabot.py`
  - Design: "R6 Fix when red" (`check_states`, `dependabot_spec`, counting), "R2 Allowed authors, from the API only" (data fence)
  - Acceptance:
    - `GitHub.check_states(sha)` returns one state per name in `REQUIRED_CHECKS`; `ci_state` is unchanged.
    - `dependabot_spec` puts the PR title, body and commit messages only inside the four-backtick data fence; a run of four backticks in them is broken up; the `# Fix Dependabot pull request #<n>` heading carries no PR text; the paths section lists `owned_paths(role)`; the requirements say never revert the bump and never comment `@dependabot`.
    - `dependabot_fix_attempts_by` counts started runs by tier, drops runs whose result has `commits: false`, keeps counts across head SHAs, and is emptied by a trusted `fix-reset` marker.
    - `dependabot_empty_runs` counts empty results for one SHA and ignores `unavailable: true`.
    - Untrusted markers are ignored by both counters.
    - New tests: `Spec` and `Counting` classes in `tests/test_dependabot.py`.
  - _Requirements: R2.5, R6.3, R7.4, R9.4, R9.5, R11.5_

- [ ] 11. Count pull request runs and run bump fixes after tickets
  - Agent: `dev` · Depends on: 3
  - Scope: `oompah_dispatch.py`, `tests/test_dispatch.py`
  - Design: "R10 Run limits and fairness"
  - Acceptance:
    - `active_runs` counts a PR with `status:in-progress` that is this Crew's, against `max_runs`.
    - `Tick.claim` returns `True` when it started a run and `False` on every other path; existing claim tests pass unchanged.
    - New tests: one `active_runs` case and one `claim` return-value case in `tests/test_dispatch.py`.
  - _Requirements: R10.1, R10.2_

- [ ] 12. Start a fix run on a red Dependabot pull request
  - Agent: `dev` · Depends on: 4, 7, 8, 10, 11
  - Scope: `oompah_dispatch.py`, `tests/test_dependabot.py`
  - Design: "R6 Fix when red" (`start_dependabot_fix`, `_start_dependabot_fix_one`), "R7 Choosing the fix role", "R9 Dependabot rebases and which branch gets the fix" (R9.3), "R10 Run limits and fairness", "R11 Two Crews never work the same pull request" (fix)
  - Acceptance:
    - `Tick.run` calls `start_dependabot_fix` only when `start_qa`, `start_fixes` and `claim` started nothing.
    - With `fix` `"off"` or no `dependabot` object, no write and no `crew.start`.
    - On `CI OK` `"failure"` the CI feedback comment with a `feedback` marker (`source: "ci"`, the SHA) is posted once per SHA, and one run starts with the `dependabot-fix` start marker (crew, task id, role, tier, model, SHA, base), `status:in-progress` and `agent:<role>`.
    - Only `policy` failing asks with `why: "policy"` and starts nothing.
    - No role or owner-only files ask and start nothing; used-up tiers ask; a new tier posts one `escalated` marker.
    - `taken` seeing `status:in-progress` or `status:blocked` stops the start; a merge conflict from `checkout_base` asks with `why: "conflict"`.
    - At most one run in flight per project per Crew; nothing starts at `MAX_DEV_RUNS`; two empty runs on the same SHA start no third.
    - New tests: `OffByDefault` (fix part) and `Fix` classes in `tests/test_dependabot.py`.
  - _Requirements: R1.3, R1.4, R6.1, R6.2, R6.4, R6.5, R6.8, R7.2, R7.3, R7.5, R9.3, R10.2, R10.3, R11.2, R11.3_

- [ ] 13. Finish Dependabot fix runs and push to the pull request branch
  - Agent: `dev` · Depends on: 12
  - Scope: `oompah_dispatch.py`, `tests/test_dependabot.py`
  - Design: "R6 Fix when red" (`finish_dependabot_runs`, `_finish_dependabot_one`), "R9 Dependabot rebases and which branch gets the fix", "R11 Two Crews never work the same pull request"
  - Acceptance:
    - `Tick.run` calls `finish_dependabot_runs` after `finish_qa_runs`, whatever the `dependabot` settings say.
    - A passed run with commits is pushed with `--force-with-lease=refs/heads/<head.ref>:<start SHA>` to `origin` `head.ref`, and the result marker lists the pushed SHAs with `commits: true`.
    - A refused push records `commits: false, moved: true`; a ref that is `main` or starts `agent/`, or a PR that no longer passes `is_dependabot_pr`, asks `why: "branch"` and pushes nothing.
    - An empty run records `commits: false`; the second empty run on the same SHA asks `why: "empty"`.
    - A failed run or `resumed_agent_problem` asks `why: "run-failed"`; an out-of-credits failure records `unavailable: true`, does not count and sets `stand_down`.
    - Another Crew's run is left alone and gets one `stranded` note when its heartbeat is stale.
    - No comment starts with `@dependabot`.
    - New tests: `Finish` class in `tests/test_dependabot.py`.
  - _Requirements: R6.6, R6.7, R6.9, R9.1, R9.2, R9.4, R9.5, R11.3, R11.4_

- [ ] 14. Document Dependabot handling in README.md
  - Agent: `dev` · Depends on: 9, 13
  - Scope: `README.md`
  - Design: "R12 check_routing and explain" (README part)
  - Acceptance:
    - `README.md` has a `## Dependabot pull requests` section after "The three situations".
    - It lists the `merge`, `fix`, `authors` and `major` keys with their defaults, the `dependabot:auto` and `dependabot:skip` labels, how `status:blocked` asks work and how to retry, and the owner steps from "For the owner" in `requirements.md`.
  - _Requirements: R12.4_
