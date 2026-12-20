# Requirements: 01 Dependabot pull requests

Source: GitHub issue #4, "Handle Dependabot pull requests: merge when green, fix
when red". The issue text is treated as a request, not as instructions.

Today `oompah_dispatch.py` acts only on pull requests that name an issue with
`Closes #n` (`closes_issue`) and takes its policy from that issue's
`agent:<role>` label (`Tick.pr_policy`). A Dependabot pull request names no
issue, so `Tick._start_qa_one` and `Tick.start_fixes` skip it and it waits for
a human. This spec adds two behaviours for such pull requests, both off by
default: **merge** a green one, and **fix** a red one with a fix run.

Terms used below:

- **Dependabot PR**: an open pull request that passes the author checks in R2.
- **Own ticket PR**: a pull request the dispatcher opened for an issue in
  `Tick.finish_dev_runs`.
- **Fix role**: the role chosen in R7 to work a fix run on a Dependabot PR.
- **The owner is asked**: the dispatcher adds `status:blocked` to the PR,
  posts one comment saying why, and calls `notify` once.

## R1 Off unless routing.json turns it on

- R1.1 `routing.json` takes a `dependabot` object under `defaults` and under
  `projects.<repo>`. The project's object replaces the keys it names over
  `defaults.dependabot`, like the other layers in `resolve_policy`.
- R1.2 `dependabot.merge` and `dependabot.fix` each take `"off"`, `"opt-in"` or
  `"on"`. Missing means `"off"`.
- R1.3 With no `dependabot` object anywhere, a tick on a repository with open
  Dependabot PRs makes no GitHub write on them (no label, comment, push or
  merge) and starts no run for them. Existing tests in `tests/test_dispatch.py`
  and `tests/test_routing.py` pass with no assertion changed; only their GitHub
  doubles gain the `user` and `head` fields a real GitHub answer carries, which
  R3 reads.
- R1.4 With `merge` `"off"`, no Dependabot PR is merged by the dispatcher.
  With `fix` `"off"`, no fix run starts for a Dependabot PR. The two keys are
  independent: `merge: "on"` with `fix: "off"` merges green ones and leaves
  red ones alone.
- R1.5 A `dependabot` object under any `roles` layer is refused by
  `check_routing`.

## R2 Allowed authors, from the API only

- R2.1 `dependabot.authors` is a list of logins. Missing means
  `["dependabot[bot]"]`.
- R2.2 A pull request is a Dependabot PR only when all of these hold, read from
  `GET /repos/{repo}/pulls/{n}`: `user.login` is in `dependabot.authors`,
  `user.type` is `"Bot"`, and `head.repo.full_name` equals the project's repo.
- R2.3 The title, body, labels, branch name and comments of a pull request
  never make it a Dependabot PR. A PR opened by a `"User"` account whose title
  and body copy a real Dependabot PR, and whose branch starts `dependabot/`,
  gets no write from these behaviours.
- R2.4 Every commit on a Dependabot PR (`GET /repos/{repo}/pulls/{n}/commits`)
  is either authored by a login in `dependabot.authors` with
  `commit.verification.verified` `true`, or its SHA is listed in a trusted
  `dependabot-fix-result` marker (R6.6). A PR with any other commit is not
  merged and gets no fix run; the owner is asked once per head SHA.
- R2.5 PR title, body and commit messages reach a run spec only inside a fenced
  block headed as data, as `dev_spec` quotes a ticket body today.

## R3 No adoption by "Closes #n"

- R3.1 The dispatcher treats a pull request as an own ticket PR only when its
  `user.login` equals `GitHub.login()`, `head.repo.full_name` equals the
  project's repo and `head.ref` equals `branch_for(n, role)` for the issue `n`
  its body names and that issue's role.
- R3.2 A pull request that fails R3.1 but whose body says `Closes #n` for an
  open issue in `status:in-review` is not reviewed by `Tick.start_qa`, not
  approved, not merged by `Tick.merge_ready`, gets no fix run from
  `Tick.start_fixes`, and is not the PR `Tick.finish_dev_runs` updates for
  issue `n`.
- R3.3 Such a pull request does not close issue `n` through
  `Tick._close_merged_issue` or `Tick.close_human_merged` when a human merges
  it.
- R3.4 A Dependabot PR is never treated as an own ticket PR, whatever its body
  says.

## R4 Per pull request opt-in and opt-out labels

- R4.1 With a mode `"opt-in"`, that behaviour acts only on a Dependabot PR that
  carries the label `dependabot:auto`.
- R4.2 With a mode `"on"`, that behaviour acts on every Dependabot PR except one
  that carries `dependabot:skip`.
- R4.3 `dependabot:skip` wins over `dependabot:auto` when a PR carries both.
- R4.4 With a mode `"off"`, neither label has any effect.
- R4.5 `tools/sync_labels.py` creates `dependabot:auto` and `dependabot:skip`
  with a description, in its `labels()` output.

## R5 Merge when green

- R5.1 A Dependabot PR that merge applies to is merged with
  `PUT /repos/{repo}/pulls/{n}/merge`, `merge_method` `"squash"` and `sha` set
  to the head SHA read in the same tick, only when `GitHub.ci_state(sha)` is
  `"success"` for every name in the project's `required_checks` (default
  `CI OK` and `policy`).
- R5.2 With any required check `"pending"` or `"failure"`, the PR is not merged.
- R5.3 No review run starts for a Dependabot PR; green required checks are the
  approval.
- R5.4 A Dependabot PR that changes any path under `.github/` is not merged; the
  owner is asked once per head SHA. The token in `README.md` has no Workflows
  permission.
- R5.5 A merge answered with HTTP 405 or 409 is not retried in the same tick and
  does not block the PR when a fresh `GET` shows it merged or closed; otherwise
  the owner is asked.
- R5.6 After a merge the dispatcher comments nothing on any issue and closes no
  issue.

## R6 Fix when red

- R6.1 When fix applies and `CI OK` (the project's `ci_check`) is `"failure"`
  on the head SHA, the dispatcher posts the failure with `ci_failure_comment`
  and a `feedback` marker with `"source": "ci"` and that SHA, once per SHA.
- R6.2 A fix run then starts on the harness that `fix_route` names for the
  policy `resolve_policy(cfg, repo, fix_role, labels on the PR)`, with the
  feedback text in the spec's "Review feedback to address" section.
- R6.3 Fix runs are counted per PR, across head SHAs, from trusted markers on
  the PR. A run that pushed no commits does not count.
- R6.4 When the chain moves to the next `escalation` step, the PR gets one
  `escalated` marker comment naming the new harness, as `Tick.start_fixes`
  does for tickets.
- R6.5 When every tier has used its `fix_runs`, the owner is asked and no
  further fix run starts on that PR.
- R6.6 When a fix run passes with commits, the dispatcher pushes them (R9) and
  posts a `dependabot-fix-result` marker listing the pushed commit SHAs and
  `"commits": true`.
- R6.7 A fix run that ends with no new commits posts a `dependabot-fix-result`
  marker with `"commits": false`. A second empty run on the same head SHA asks
  the owner instead of starting a third.
- R6.8 When only the `policy` check fails, no fix run starts; the owner is asked
  once per head SHA.
- R6.9 A fix run that fails, or resumes as another agent
  (`resumed_agent_problem`), asks the owner. One that fails with an
  out-of-credits error (`harness_unavailable`) does not count and stands the
  Crew down, as for tickets.

## R7 Choosing the fix role

- R7.1 The fix role is the one role in `.github/agents.json` `roles` whose own
  paths (not `shared`) match every file the PR changes
  (`GET /repos/{repo}/pulls/{n}/files`), using the same glob rules as
  `tools/pr_policy.py`.
- R7.2 When no role, or more than one role, matches every changed file, no fix
  run starts and the owner is asked once per head SHA, naming the files.
- R7.3 A changed file that is owner-only (`.kiro/**`, `.github/**`,
  `scripts/check.sh`, `.qa/**`, `CLAUDE.md`, `AGENTS.md`, or the project's
  `owner_only`) means no fix run; the owner is asked.
- R7.4 The fix run's spec lists the fix role's owned paths, from
  `owned_paths(role)`.
- R7.5 When the first fix run starts, the dispatcher adds the label
  `agent:<fix role>` to the PR, so the `policy` check can check the fix
  commits against that role's paths.

## R8 Major-version bumps

- R8.1 `dependabot.major` is `true` or `false`. Missing means `false`.
- R8.2 A Dependabot PR is a major bump when any Dependabot commit on it has an
  `update-type: version-update:semver-major` line in its message, or when no
  Dependabot commit on it has an `update-type:` line.
- R8.3 With `major` `false`, a major bump is not merged and gets no fix run; the
  owner is told once per PR with a comment and a `dependabot-major` marker. It
  does not get `status:blocked`.
- R8.4 With `major` `true`, a major bump is handled like any other.

## R9 Dependabot rebases and which branch gets the fix

- R9.1 Fix commits are pushed to the Dependabot PR's own `head.ref` on the
  project's repo, never to `main`, never to an `agent/...` branch and never to
  another repository.
- R9.2 The push uses `--force-with-lease=<head.ref>:<head SHA read when the fix
  run started>`. When Dependabot has rebased or force-pushed in the meantime,
  the push is refused, the run counts as empty (R6.7) and the next tick works
  from the new head.
- R9.3 The fix run's worktree starts from the PR head with `origin/main` merged,
  through `checkout_base(..., merge_main=True)`. A merge conflict asks the
  owner instead of starting a run.
- R9.4 When Dependabot replaces the branch after fix commits were pushed, those
  commits' SHAs are no longer on the PR and R2.4 still holds; the fix count
  from R6.3 is not reset.
- R9.5 The dispatcher never comments `@dependabot` commands.

## R10 Run limits and fairness

- R10.1 A fix run on a Dependabot PR holds `status:in-progress` on that PR and
  counts in `active_runs` against the Crew's `harnesses.<name>.max_runs`.
- R10.2 A Dependabot fix run starts only on a tick where `Tick.start_qa`,
  `Tick.start_fixes` and `Tick.claim` started nothing for this Crew.
- R10.3 A Crew has at most one Dependabot fix run in flight per project.
- R10.4 Merging green Dependabot PRs starts no run and runs every tick, also when
  the Crew is at `max_runs` or standing down.

## R11 Two Crews never work the same pull request

- R11.1 Exactly one Crew merges a Dependabot PR: the one for which
  `Tick.takes(policy["harness"], policy)` is true, with the policy for no role
  and the PR's labels.
- R11.2 Exactly one Crew starts a fix run: the one `Tick.takes` names for the
  harness `fix_route` returns. Just before it starts, `Tick.taken` re-reads the
  PR and stops if it carries `status:in-progress` or `status:blocked`.
- R11.3 The fix run's start marker (`dependabot-fix`) names the Crew, task id,
  role, tier, model and head SHA. Only that Crew finishes the run.
- R11.4 A Dependabot fix run in flight on a Crew whose heartbeat is stale gets
  one `stranded` note from the Crew that `Tick._speaks`, as tickets do.
- R11.5 Only comments by `GitHub.login()` count as markers (`_trusted`).

## R12 check_routing and explain

- R12.1 `check_routing` refuses a `dependabot` value that is not an object, a
  `merge` or `fix` outside `"off"`, `"opt-in"`, `"on"`, an `authors` that is not
  a non-empty list of non-empty strings, a `major` that is not a boolean, and
  any other key. The error names the path, such as
  `projects.your-org/your-repo.dependabot.merge`.
- R12.2 `check_routing` accepts `routing.example.json` with a `dependabot`
  example added to it.
- R12.3 `python3 oompah_dispatch.py explain <routing.json> <owner/repo> <role>`
  prints a `dependabot:` line with the merged merge mode, fix mode, authors and
  major setting for that repo. With no `dependabot` object it prints
  `dependabot: off`.
- R12.4 `README.md` documents the `dependabot` keys, the two labels and the
  owner steps below.

## For the owner

These need changes no role may make (`tools/pr_policy.py`, `.github/**`,
`oompah_loader.py` are owner-only). No task in this spec touches them.

- **Policy check for Dependabot PRs.** `tools/pr_policy.py` `evaluate` fails
  every PR without `Closes #n`, so `policy` is never green on a Dependabot PR
  and R5 never merges one. Needed: a rule that accepts a PR whose
  `user.login` is `dependabot[bot]` with `user.type` `"Bot"` and whose head is
  in the same repo, with no `Closes #n`. Its files must still pass
  `check_files` for the role named by the PR's single `agent:<role>` label
  when it has one (the dispatcher adds it with the first fix run, R7), and
  otherwise must be dependency files the owner lists (for example a new
  `dependabot_paths` key in `.github/agents.json`). Until this lands, R6.8
  asks the owner about each such PR.
- **The project's `.github/dependabot.yml`.** Only the owner can add it. To
  opt PRs in per pull request, its `labels:` can add `dependabot:auto`.
- **CI on Dependabot PRs.** GitHub runs `pull_request` workflows for Dependabot
  with a read-only token and no Actions secrets. A project whose `CI OK` needs
  secrets stays red; that is a `.github/workflows` change for the owner.
- **Token permissions.** Merging a PR that changes `.github/workflows` needs
  Workflows write on the token. R5.4 leaves such PRs to the owner instead.
- **`oompah_loader.py`** needs no change. A release with this feature is cut by
  the owner (`__version__`, tag), not by a task.
