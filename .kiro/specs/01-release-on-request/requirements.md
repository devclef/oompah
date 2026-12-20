# Requirements: 01 Release on request

Source: GitHub issue #5, "Cut a release when the project is set up for it".

Today a release is cut by hand (`README.md`, "Releases and upgrades"): the owner
sets `__version__` in `oompah_dispatch.py`, merges, and pushes a tag `vX.Y.Z`;
`.github/workflows/release.yml` checks the tag against `__version__` and
publishes the release; the owner then edits `oompah.version` and
`oompah.sha256` in the deployment repository's `routing.json`.

This spec lets the dispatcher do those steps for a project whose `routing.json`
entry turns it on, one step per tick, with the state on GitHub as labels and
marker comments, as for every other ticket.

Terms:

- **project**: a key of `projects` in `routing.json`, made active by
  `activate(repo, project)`.
- **release request**: an open issue on the project with the `release` label.
- **bump PR**: the pull request that changes the version in the project's
  version file.
- **control repository**: the deployment repository that `control_repo()`
  names and that holds `routing.json`.
- **rollout PR**: the pull request on the control repository that points every
  Crew at the new release.
- **the dispatcher's account**: the login `GitHub.login()` returns for
  `OOMPAH_GITHUB_TOKEN`.

## R1 A `release` block per project, off by default

- R1.1 A project entry may hold a `release` object with these keys and no
  others: `allowed` (bool), `version_file` (path string), `version_pattern`
  (regex string), `tag_format` (string), `auto_after_merge` (bool), `rollout`
  (bool).
- R1.2 With no `release` block, or with `"allowed": false`, the dispatcher
  takes no release action on that project: no comment, label, branch, pull
  request or tag, even when an issue carries the `release` label.
- R1.3 Missing keys take these defaults: `allowed` false, `version_file`
  `"oompah_dispatch.py"`, `version_pattern`
  `'^__version__ = "(\d+\.\d+\.\d+)"$'`, `tag_format` `"v{version}"`,
  `auto_after_merge` false, `rollout` false.
- R1.4 `check_routing` refuses, with a `ValueError` naming
  `projects.<repo>.release.<key>`: a `release` that is not an object; an
  unknown key; `allowed`, `auto_after_merge` or `rollout` that is not a bool;
  `version_file` that is empty, absolute or contains `..`;
  `version_pattern` that does not compile or does not have exactly one group;
  `tag_format` that does not contain `{version}` exactly once.
- R1.5 `check_routing` refuses `"rollout": true` when `tag_format` is not
  `"v{version}"`, or when the project's `owner/repo` is not the release
  repository of the `oompah` entry (`oompah.repo`, default `devclef/oompah`).
- R1.6 `python3 oompah_dispatch.py check routing.json` prints `OK` for
  `routing.example.json`, whose example project has a `release` block with
  `"allowed": false`.
- R1.7 `python3 oompah_dispatch.py explain <routing.json> <owner/repo> <role>`
  prints one more line, `release: off` when the project has no allowed release,
  otherwise `release: on (version in <version_file>, tag <tag_format>, tag after
  merge: yes|no, rollout: yes|no)`.
- R1.8 `tools/sync_labels.py` creates the labels `release`, `release:patch`,
  `release:minor` and `release:major` on a project whose release is allowed,
  and not on any other project.

## R2 A release request

- R2.1 A release request is acted on only when its author
  (`issue.user.login`) is the dispatcher's account. A request by anyone else
  gets one comment saying it was ignored and why, and nothing else.
- R2.2 The bump comes only from labels and the title, never from the issue
  body: `release:patch`, `release:minor` or `release:major` raises that part of
  the current version (lower parts reset to 0); a title that fully matches
  `(?i)release v?(\d+)\.(\d+)\.(\d+)` names the version. With neither,
  the bump is `patch`.
- R2.3 The current version is the one group of `version_pattern` matched in
  `version_file` as read from the project's `main` branch.
- R2.4 The request is refused with one comment, and labelled `status:blocked`,
  when: more than one `release:<bump>` label is set; a bump label and a
  version title are both given; the named version is not strictly greater than
  the current version; the pattern matches `version_file` zero or several
  times; or the tag for the new version already exists.
- R2.5 Only one release request per project is worked at a time, the oldest
  by issue number. Others get one comment saying they wait for it.
- R2.6 Exactly one Crew works a request: the one for which `Tick.takes`
  returns true for the harness `Tick.policy(issue)` resolves for that issue.
- R2.7 A release request never starts a Task Runner run, and `claim` never
  picks it (it carries no `agent:<role>` label).
- R2.8 Issue titles, bodies, comments and pull request text are never run,
  evaluated, or copied into a command; only the patterns in R2.2 are read from
  the title.

## R3 The version bump as a pull request

- R3.1 For an accepted request the dispatcher creates the branch
  `release/<tag>` from the current `main` commit and commits one change on it:
  the matched version in `version_file` replaced by the new version, every
  other byte of the file unchanged.
- R3.2 It opens a pull request from that branch to `main` titled
  `Release <tag>`, whose body says `Part of #<request>` and never
  `Closes #<request>`, labelled `release`.
- R3.3 It writes a marker comment of kind `release` on the request recording
  the version, tag, branch and pull request number, and sets the request to
  `status:in-progress`.
- R3.4 The bump PR is never merged by the dispatcher. When its required checks
  (`REQUIRED_CHECKS`) are green on its head commit, the dispatcher comments
  once per head commit that it is ready for a human merge.
- R3.5 A second Crew or a later tick that finds the marker, the branch or the
  pull request already there creates none of them again.
- R3.6 When the bump PR is closed without merging, the request gets one
  comment and is labelled `status:blocked`.

## R4 The tag

- R4.1 With `"auto_after_merge": true`, after the bump PR merges, the
  dispatcher creates the tag `<tag>` on the bump PR's merge commit, and only
  when all of these hold: the commit is on `main` (the compare of that commit
  to `main` is `identical` or `ahead`), `ci_state` of that commit is
  `success`, and `version_file` at that commit holds the new version.
- R4.2 While the checks on the merge commit are pending, it creates no tag and
  tries again on a later tick. When they fail, the request gets one comment and
  is labelled `status:blocked`, and no tag is created.
- R4.3 With `"auto_after_merge": false`, after the bump PR merges, the
  dispatcher comments once on the request with the commit and the tag to push,
  and creates no tag. It goes on to R5 when the tag exists.
- R4.4 The dispatcher never moves, rewrites or deletes a tag. When the tag
  already exists on the merge commit it goes on; when it exists on any other
  commit it comments once, labels the request `status:blocked` and stops.
- R4.5 The tag created is recorded in a marker of kind `release-tag` with its
  name and commit.

## R5 When the release workflow fails

- R5.1 After the tag exists, the dispatcher reads the runs of the `Release`
  workflow for that tag each tick until one has finished.
- R5.2 When that run fails, the dispatcher re-runs its failed jobs once, and
  records that in a marker of kind `release-rerun`.
- R5.3 When the run fails again after the re-run, the request gets one
  comment with the failed steps and the end of their log (as
  `failed_steps` and `log_tail` give it), is labelled `status:blocked`, and the
  owner is notified. The tag stays where it is.
- R5.4 No rollout PR is opened while the release for the tag is missing or its
  workflow run has not succeeded.
- R5.5 When the workflow succeeds and `rollout` is false, the request gets a
  comment linking the release and is closed as completed.

## R6 The rollout PR on the deployment repository

- R6.1 With `"rollout": true`, after the release workflow succeeds, the
  dispatcher reads `oompah_dispatch.py` at the tag with the same request the
  loader makes (`/contents/oompah_dispatch.py?ref=<tag>`, raw), and computes
  its SHA-256.
- R6.2 It opens, on the control repository, a pull request from the branch
  `oompah/rollout-<tag>` to `main` titled `Run oompah <tag> on every Crew`.
  The only change is to `routing.json`: `oompah.version` set to the tag and
  `oompah.sha256` set to that SHA-256. Every other value, including
  `oompah.crews` and `oompah.repo`, is unchanged.
- R6.3 The changed `routing.json` passes `check_routing` before the pull
  request is opened; when it does not, no pull request is opened, the request
  gets one comment and is labelled `status:blocked`.
- R6.4 The rollout PR is `merge: human`: the dispatcher never merges it,
  whatever `routing.json` says about merging.
- R6.5 The rollout PR's body links the release and the request, and the
  request gets a comment linking the rollout PR, a marker of kind
  `release-rollout`, and is closed as completed.
- R6.6 A rollout PR is opened at most once per tag: a later tick or another
  Crew that finds the branch or the marker opens none.

## R7 Documentation and the example

- R7.1 `README.md` has a section on releasing on request: the `release` keys
  and defaults, the labels, the steps from request to rollout PR, what happens
  when the workflow fails, and that the token needs Contents RW and Pull
  requests RW on the deployment repository for `rollout`.
- R7.2 `routing.example.json` shows a `release` block on its example project
  with `"allowed": false`.

## For the owner

These need changes to paths no agent may change. The tasks of this spec do not
touch them.

- `.kiro/agents/prompts/dev.md` (and `templates/prompts/` if the owner wants
  the same line in other projects): keep "Don't change `__version__`" and add
  that only the dispatcher's release bump PR changes the version file.
- `tools/pr_policy.py`: the bump PR is opened by the dispatcher on a
  `release/<tag>` branch with no `agent:<role>` label, so today it fails the
  `policy` check. Add a rule that passes a PR from `release/v*` opened by the
  dispatcher's account that changes only the configured version line, or
  decide that the owner labels it `owner` by hand before merging.
- `.github/workflows/release.yml`: it stays the publisher. Confirm it runs on
  a tag created through the API with the owner's token (a tag created with the
  workflow `GITHUB_TOKEN` would not start it).
- `.github/agents.json`: no change is needed for the tasks; review that
  `max_changed_lines` (1500) still fits.
- `oompah_loader.py`: no change. The rollout PR uses the same fetch the loader
  makes, so the SHA-256 it writes is the one `ensure` checks.
- Token: grant Contents RW and Pull requests RW on the deployment repository
  (today Contents R, Issues RW) before turning `rollout` on, and protect its
  `main` branch so the rollout PR needs your merge.
- `__version__`: unchanged by these tasks; the first release made this way
  bumps it.
