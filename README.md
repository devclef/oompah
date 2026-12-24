# oompah

One dispatcher that runs the ticket loop on several [Kiro Crew](https://kiro.dev/docs/crew.md)
instances, one per agent harness, for any number of projects. Which harness
does what is decided by a `routing.json` in a repository of your own and by
labels on the ticket.

Named for the tuba's part: the steady beat underneath that keeps every section
of the band in time and tells each one when to come in.

- `oompah_dispatch.py`: the dispatcher. The same script is installed as a
  script cron on every Crew.
- `routing.example.json`: a starting point for your own `routing.json`.
- `tools/sync_labels.py`: creates the routing labels on a project.

## Your deployment repository

This repository is the framework. Your setup lives in a second repository that
you own, public or private, with two things in it:

- `routing.json` at its root: your harnesses, your default policy and your
  projects. The dispatchers read it from `main` on every tick, so a change takes
  effect within a tick, with nothing to deploy or re-approve. Start from
  `routing.example.json` and check it with
  `python3 oompah_dispatch.py check routing.json`.
- One issue for heartbeats. Put its number in `routing.json` as
  `"control": {"status_issue": N}`.

Each Crew is told which repository that is in `~/kiro/oompah/control`.

## How a ticket is routed

Every ticket has one `agent:<role>` label. Its **policy** is built from layers,
each replacing the keys it names:

    built-in  <  defaults  <  defaults.roles[role]  <  projects[repo]
              <  projects[repo].roles[role]  <  labels on the ticket

| Key | Meaning |
|---|---|
| `harness` | Who does the work: the first run and the first fix runs. |
| `fix_runs` | Fix runs that harness gets before the ticket moves on. |
| `escalation` | `[{"harness": "kiro", "fix_runs": 3}, ...]`, tried in order after that. When the last one is used up the ticket is `status:blocked` for a human. |
| `model` | The model the harness runs. Layers like the other keys; falls back to `harnesses.<name>.model`. A harness with a `models` list accepts only those; `check` fails on any other. Also allowed on an `escalation` step. |
| `review` | `true`: a reviewer run must pass before the merge. `false`: green required checks are the approval. |
| `reviewer` | The harness that reviews. |
| `merge` | `auto`: the dispatcher merges. `human`: it announces the PR and waits. |
| `fallback` | `{"after_minutes": 30, "to": ["local"]}`: who takes over when the routed harness is out of credits or its Crew is silent. An empty `to` waits and tells you. |

Labels that override the policy for one ticket (put them on the issue):

| Label | Effect |
|---|---|
| `harness:<name>` | This harness does the work. |
| `model:<name>` | Run this model, if the harness accepts it (its `models` list names it). Ignored otherwise. |
| `reviewer:<name>` | This harness reviews. |
| `approval:auto` | No review; merges on green checks. |
| `approval:review` | Reviewed by the reviewer harness, then merges. |
| `approval:human` | You merge it. |
| `dependabot:auto` | On a Dependabot PR: the dispatcher may merge it when green and fix it when red. |
| `dependabot:skip` | On a Dependabot PR: the dispatcher leaves it alone. |
| `escalate:<name>` / `escalate:none` | Escalate to this harness only / never escalate. |
| `fallback:<name>` / `fallback:none` | Let this harness take over when the routed one is down / wait and tell me. |
| `fixes-main` | Claim this ticket even while main is red (see below). |

A label that names an unknown harness or mode is ignored.

`harnesses.<name>.label` gives a harness another name in the `harness:`,
`reviewer:`, `escalate:` and `fallback:` labels. Use it when another GitHub app
reacts to the harness's own name in a label: with `"kiro": {"label": "k"}` the
label is `harness:k`, and `tools/sync_labels.py` creates that one. Labels with
the harness's own name keep working, and everything else (policies, the Crew
file) still uses that name. Labels made before are not renamed or removed.

**A red main holds new tickets.** Before claiming a ticket, the dispatcher reads
the CI gate check (`ci_check`) on main's head commit. When it failed, no new dev
run starts, because the Task Runner runs the check command after every step and
each step would fail on tests the ticket never touched. The ticket next in line
gets one comment per main commit saying why, and you are told once. Fix and
review runs on open PRs carry on, so a PR that repairs main can still land. A
ready ticket labelled `fixes-main` is claimed anyway (its dependencies still
apply). A pending check (CI still running) or a failed read does not hold.

To see what a ticket would do without creating it:

    python3 oompah_dispatch.py explain routing.json your-org/your-repo backend-dev harness:claude

### The three situations

- **A feature request that needs a spec.** Open an issue with `agent:spec-author`
  and `status:ready`. The spec harness writes `requirements.md`, `design.md` and
  `tasks.md` and the dispatcher opens the PR. When that PR merges, the project's
  spec sync opens one ticket per task, and those go to the dev harness. A task
  already ticked in `tasks.md` and with no matching issue is treated as done,
  so spec sync opens no ticket for it. Who writes the spec and how it is
  approved is `defaults.roles.spec-author`; change it per ticket with
  `harness:` and `approval:` labels.
  To route the task tickets from the request, label it `tasks:<label>`: the
  spec sync puts `<label>` on every ticket it opens from that spec. A request
  labelled `harness:claude`, `model:opus`, `tasks:harness:kiro` and
  `tasks:model:amazon-ergo` has its spec written by Claude on Opus and its
  tasks worked by Kiro on Ergo. The project needs a `spec-author` role and
  `templates/spec-sync.yml` as `.github/workflows/spec-sync.yml`.
- **A ticket that keeps failing.** After `fix_runs` fix runs the next harness
  in `escalation` takes the PR branch and the failure history. After the last
  one, you are asked.
  When GitHub reports that a PR conflicts with `main`, the dispatcher requests
  an automatic fix run that merges `main` and resolves the conflicts; a
  successful fix goes back through QA, while an empty or unfinished conflict
  fix is blocked for a human.
  The dispatcher also does this before review. A `needs-qa` PR whose
  required checks never start because GitHub reports it can't merge
  (`mergeable: false`) gets `status:changes-requested`, one conflict
  feedback comment per head commit, and the conflict fix run. The same
  applies to a `qa-passed` PR waiting on checks. A PR GitHub has not
  checked yet (`mergeable: null`) keeps waiting.
- **Different harnesses for different roles.** Set `harness` under
  `defaults.roles.<role>` or `projects.<repo>.roles.<role>`.

Per-harness model: `harnesses.<name>.model` is written into the role agents
installed on that Crew (`install-agents`, below). `null` leaves the harness's own
default.

Run limits: `harnesses.<name>.max_runs_per_project` (a whole number, at least 1,
default 1) caps the dev, fix and QA runs that Crew has in flight for one project.
`harnesses.<name>.max_runs` (default 1) caps the Crew's total across all enabled
projects. A run starts only when both allow it. `explain` prints both.

### Runs that stop to ask

Every start asks Task Runner for `auto_approve: true`. Crew refuses auto-approval
for runs started by its cron, so every run comes back with `auto_approve: false`.
The dispatcher therefore tells each spec it writes that no step may set
`requires_approval` or `force_approval`. A refused run with no such step
finishes normally, and nothing is posted for the refusal alone.
If a refused run is still held at such a step, the dispatcher treats it as
stopped and cancels it. It posts one comment on the issue (dev and fix runs) or
PR (QA and Dependabot fix runs) that names the step and carries the
`paused-input` and `auto-approve-refused` markers.

Auto-approval does not widen a role's permissions. The role rules in
`.github/agents.json` still limit the run: path ownership, `shell` and
`role_shell` commands, and MCP `deny` entries. The policy check still rejects a
PR that changes a path outside the role.

A run whose Task Runner status is `paused` and whose `task_details` contain a step
error starting exactly `Waiting on input:` has stopped to ask a question. Only the
Crew named by that run's marker handles it. That Crew cancels the newest copy of
the run and posts one `paused-input` marker comment quoting the first line of the
question. The marker makes a later tick skip the comment; cancellation is also
requested only once per tick. A run stopped at an approval gate is handled the
same way, and its one comment describes both the refusal and the gate: it carries
the `paused-input` marker and, when no earlier refusal comment exists, the
`auto-approve-refused` marker too.

While Task Runner still reports such a run as `paused`, it does not hold a run
slot. The dispatcher also ignores its old status label for the rest of that tick.
Once Task Runner reports the run as `cancelling`, it counts against the run limits
again until it disappears. A run paused by hand has no `Waiting on input:` error:
it is left alone and keeps counting against the run limits. An approval-waiting
run holds no slot either, because the dispatcher is cancelling it.

A stopped dev run is a failure, and its issue becomes `status:blocked`. A stopped
fix run also keeps its fix attempt spent: no `dev-result` marker refunds it. A
stopped QA review is retried once: the PR goes back to `needs-qa` for one
replacement review. A second, distinct QA run stopped on input or at an approval
gate blocks the PR, with one `paused-input-block` owner comment saying that a
human must answer.

No replacement run starts until Task Runner no longer reports the cancelled run,
so the same item cannot have two runs at once. If a label write failed, a later
tick finishes the same stopped-run outcome before it starts a replacement. The
`paused-input` and `paused-input-block` markers keep its comments and notices from
being posted twice.

Models in more detail: a harness may list the models it accepts in `models`
(no list: any). Each accepted model gets its own agent, named
`<project>-<role>--<model>`. An escalation step may set `model` to run a stronger
model on that step, and a fallback harness uses its own model, because a model
that the first harness accepts may not exist on the next. A `model:` label holds
for review and fix runs too, but each run recomputes the model for the harness it
runs on, so the label drops out where that harness does not accept it.

## Dependabot pull requests

The dispatcher can merge green Dependabot PRs and start fix runs on red ones.
This is off unless `routing.json` has a `dependabot` object. Put it under
`defaults` or `projects.<repo>`; the keys a project names replace the same keys
in `defaults.dependabot`. `check_routing` refuses a `dependabot` object under any
`roles` layer, and any key not in the table below.

| Key | Values | Default | What it does |
|---|---|---|---|
| `merge` | `"off"`, `"opt-in"`, `"on"` | `"off"` | Merge a Dependabot PR when its checks pass. |
| `fix` | `"off"`, `"opt-in"`, `"on"` | `"off"` | Start a fix run when its checks fail. |
| `authors` | non-empty list of logins | `["dependabot[bot]"]` | Bot accounts whose PRs count as Dependabot PRs. |
| `major` | `true`, `false` | `false` | Also merge and fix major-version bumps. |
| `workflows` | `true`, `false` | `false` | Also merge plain action bumps in `.github/workflows/` (see below). |
| `alerts` | `"off"`, `"on"` | `"off"` | Open tickets for open Dependabot alerts that have no pull request. |
| `alerts_min_severity` | `"low"`, `"medium"`, `"high"`, `"critical"` | `"medium"` | Lowest alert severity that gets a ticket. |
| `alerts_grace_hours` | whole number, `0` or more | `24` | Hours an alert waits for Dependabot's own PR before it gets a ticket. |

`merge` and `fix` are read separately: `merge: "on"` with `fix: "off"` merges
green PRs and leaves red ones alone. A PR counts as a Dependabot PR only when
GitHub reports its author in `authors` with account type `Bot` and its branch in
the project's own repository; its title, body, branch name and labels never make
it one.

Two labels choose per pull request:

- `dependabot:auto` opts a PR in. A mode set to `"opt-in"` acts only on PRs with
  this label.
- `dependabot:skip` opts a PR out. A mode set to `"on"` acts on every Dependabot
  PR except those with this label. `dependabot:skip` wins when a PR has both.

With a mode `"off"`, neither label does anything for it.

Each Crew keeps a Dependabot metadata cache in its own state directory. An
entry is keyed by repository and head SHA with a fingerprint of the PR's
labels. Commit lists, changed files and completed check-run results are reused
across ticks while the head and labels are unchanged. A new head replaces the
old entry, and a label change makes the dispatcher read the metadata again.
Pending checks are always read again. The cache is per Crew, so it never
directs another Crew's work.

Example, matching `routing.example.json`:

```json
"projects": {
  "your-org/your-repo": {
    "dependabot": {
      "merge": "opt-in",
      "fix": "opt-in",
      "major": false,
      "workflows": false,
      "alerts": "on",
      "alerts_min_severity": "high",
      "alerts_grace_hours": 24
    }
  }
}
```

`explain` prints the merged settings for the repo, for example
`dependabot: merge opt-in, fix opt-in, authors dependabot[bot], major no, workflows no, alerts on (min high, grace 24h)`
(`alerts off` when `alerts` is `"off"`), or
`dependabot: off` when no layer has a `dependabot` object.

### Action bumps in workflow files

With `workflows: true`, a Dependabot PR that changes `.github/` is merged only
when it is a plain action bump. Every changed `.github/` file must be a modified
file under `.github/workflows/` with a patch from GitHub. Every removed and added
line must be `uses: owner/repo[/path]@ref`, optionally a list item, with an
optional `# version` comment. Removed and added lines pair one-to-one on the
same action path, and only the ref and comment change. Anything else (another
line, a new or removed action, a file outside `.github/workflows/`, a missing
patch) makes the dispatcher ask a human, once per head commit: a
`dependabot-ask` comment with why `workflows` that names the file or line. The
verdict is cached per head SHA, so the patches are read once. The dispatcher's
token needs Workflows read and write for these merges.

### Alerts without a pull request

Some Dependabot alerts never get a PR, for example when a lock-file entry
has no manifest line to bump. With `alerts: "on"` (default `"off"`) the
dispatcher opens a ticket for them. `alerts_min_severity` (default
`"medium"`) and `alerts_grace_hours` (default `24`) set which alerts count.

- **Hourly read.** Only the Crew that routing sends the project's work to
  reads alerts, at most once an hour per repo. The time of the last read is
  kept in that Crew's state file. It reads every page of
  `GET /repos/<repo>/dependabot/alerts?state=open`.
- **Filters.** An alert counts when its severity is at or above
  `alerts_min_severity` (an unknown severity is dropped), it has been open for
  at least `alerts_grace_hours`, and no open Dependabot PR changes its
  manifest file.
- **Grouping.** Alerts are grouped by ecosystem, package and manifest path.
  Each group gets one ticket.
- **Ticket.** The title names the package and the highest first patched
  version of the group (or says none is published yet). The body lists every
  alert: number, GHSA ID, severity, vulnerable range and first patched
  version. It says what the dispatcher can read in the manifest that stops
  Dependabot (an npm `resolutions` pin, or a lock-file-only entry), the scope
  and what to do. A hidden `dependabot-alerts` marker holds the repo,
  ecosystem, package, manifest path and alert numbers.
- **Role.** When exactly one role owns the manifest path, the ticket gets
  `agent:<role>` and `status:ready`. With no owner, several owners or an
  owner-only path, it gets `owner` and waits for you.
- **Update and close.** The dispatcher only touches issues it opened in this
  repo with a well-formed marker. A new alert in a group is added to the open
  ticket's body and marker, with one comment naming the new alerts. When every
  alert on a ticket is fixed or dismissed, and no PR closes the ticket and it
  is not `status:in-progress`, the dispatcher closes it with one comment.
- **What the agent does.** The agent first checks whether the vulnerable code
  is built or shipped. If it is not, or no fixing version fits the current
  version limits, it changes no code and writes its findings; the run makes
  no commits and the ticket is blocked for you. Otherwise it updates the
  package and keeps the lock file in step. Agents never dismiss an alert.
- **Token.** The token needs read access to Dependabot alerts. On a 403 or
  404 the dispatcher logs the reason once per repo per dispatcher run and
  skips alerts for that repo.

### When a Dependabot PR needs a human

The dispatcher adds `status:blocked` to a Dependabot PR (and removes
`status:in-progress`) when it will not go on alone. That happens when:

- a commit on the PR is not from a listed author, or is not verified;
- the PR changes `.github/` and would be merged, and `workflows` is false or
  the change is not a plain action bump (the comment names the file or line);
- only the `policy` check failed, so a fix run cannot help;
- no single role owns every changed file, or a changed file is owner-only;
- the PR does not merge cleanly with `main`, so a fix run cannot reproduce CI;
- every fix tier has used its `fix_runs`;
- a fix run failed or resumed as another agent, or two fix runs on the same
  head commit made no commits;
- a fix run stopped at an approval gate because Task Runner refused
  auto-approval;
- the fix commits could not go to the PR's own Dependabot branch;
- the merge, or the start of a fix run, failed with an error.

The PR gets one comment saying why, ending in "Needs a human. Remove
`status:blocked` to let the dispatcher try again.", with a `dependabot-ask`
marker for the head commit. The dispatcher also sends a notice. It asks at most
once per head commit: a new commit from Dependabot can be asked about again.

A major-version bump with `major: false` is different. It gets one comment per
PR saying it is left to you, and no `status:blocked`. The dispatcher never
merges or fixes it.

To retry, fix the cause, then remove `status:blocked` from the PR. The
dispatcher looks at the PR again on its next tick. If the same problem is still
there on the same head commit, it skips the PR without a second comment. Fix
runs are counted per PR across head commits, so once every tier is used up, a
new fix run starts only when `routing.json` gives a tier more `fix_runs`. Two
empty fix runs block only their own head commit.

### For the owner

These need changes no role may make (`tools/pr_policy.py`, `.github/**` and
`oompah_loader.py` are owner-only):

1. **The policy check passes Dependabot PRs.** `tools/pr_policy.py` needs no
   `Closes #n` from a PR whose author is in `dependabot_authors` in
   `.github/agents.json` (default `dependabot[bot]`), with account type `Bot`
   and its branch in the same repository. Before a fix run, every changed file
   must be owned by exactly one role (shared paths don't count) and none may be
   owner-only; the size limit is not applied. Once the dispatcher adds the
   `agent:<role>` label with the first fix run, the usual rules for that role
   apply.
2. **Add the project's `.github/dependabot.yml`.** Only you can add it. To opt
   PRs in one by one, its `labels:` can add `dependabot:auto`.
3. **Make CI work on Dependabot PRs.** GitHub runs `pull_request` workflows for
   Dependabot with a read-only token and no Actions secrets. A project whose
   `CI OK` needs secrets stays red until you change `.github/workflows`.
4. **Check the token's permissions.** Merging a PR that changes
   `.github/workflows` needs Workflows read and write on the token. With
   `workflows: false` (the default) the dispatcher leaves such PRs to you. Set
   `workflows: true` only once the token has that permission. With
   `alerts: "on"`, the token also needs Dependabot alerts read access.
5. **Cut the release yourself.** `oompah_loader.py` needs no change. A release
   with this feature is cut by you (`__version__`, tag), not by a task.

## How the Crews stay out of each other's way

State is on GitHub: status labels and hidden marker comments. Every run's marker
names the Crew that started it, and only that Crew finishes it. For everything
else (claiming, starting a fix or a review, merging) each Crew computes the same
policy and acts only when the answer is its own name.

An older release wrote the status label before the run marker, so a tick that
died in between left an item in progress with no marker; a deleted marker comment
does the same. When no run of the project is live, only the Crew that routing
gives such an item to recovers it, returning a `status:in-progress` issue with no
dev marker to `status:ready` or a dispatcher PR in `status:qa-running` with no QA
marker for its head to `needs-qa`, and the recovery notice carries its own marker
(with the head SHA for QA), so a retry does not post it twice.

Each Crew writes a heartbeat comment to the status issue (`control.status_issue`)
every few minutes. The comment carries the last completed tick's counts and
duration: how many of the enabled projects the tick started and how many seconds
it took, so a tick that stopped at its `tick_budget_secs` budget shows which
projects it left for the next tick. It also carries the tick's GitHub read counts:
how many GETs returned 200 and how many returned 304 (not modified), so the
conditional-request cache's savings are visible. A harness counts as down when
its Crew has been silent for longer than `fallback.after_minutes`, or when a run
of its failed with an out-of-credits or rate-limit error; that Crew then stands
down for an hour (`COOLDOWN`), and the run does not count as an attempt. A Claude
Task Runner error carrying `'errorKind': 'rate_limit'` counts as such an error.

A Claude usage limit can also show up only as a planning failure ("Failed to
decompose spec into tasks"). A QA run that fails this way without writing a
verdict does not request changes: the PR goes back to `needs-qa`, up to
`MAX_RUN_RETRIES` (2) times per head commit, each with one `qa-retry` marker per
run. After that the PR is blocked for a human. Each Crew also keeps a planning
failure streak in its local state file, across all its projects. Two planning
failures in a row, with no run getting past planning between them, count as an
unavailable harness: the ticket or review is queued again, the Crew stands down
for `COOLDOWN`, `down_until` is set, and `fallback` applies. The notice says
planning failed twice in a row on this Crew, likely a usage limit (none was
confirmed).

### GitHub rate limit

All Crews use the same GitHub token, so they share the token owner's
5,000-requests-per-hour limit. Reads are conditional: when GitHub answers a GET
that carries a cached ETag with `304 Not Modified`, the read does not count
against that limit. The ETag cache lives under `BASE` (`BASE/etags`, with `BASE`
defaulting to `~/kiro/oompah`) and can be deleted at any time. The next reads
simply fetch full responses and rebuild it.

## Set up a Crew

All Crews use the same GitHub account's token, with access to your deployment
repository (Contents R, Issues RW) and to every project (Contents RW, Pull requests RW,
Issues RW, Actions RW, Checks R, Metadata R). Only when a project turns on
`rollout` in its `release` block does the token also need Contents RW and Pull
requests RW on the deployment repository (see
[Release on request](#release-on-request)).

1. Name the Crew and point it at your deployment repository, in its pod:
   ```bash
   mkdir -p ~/kiro/oompah
   echo kiro > ~/kiro/oompah/crew                       # a key of `harnesses` in routing.json
   echo your-org/your-deployment > ~/kiro/oompah/control
   ```
2. Task Runner settings, then restart the gateway:
   ```bash
   kirocrew config set taskrunner.test_command '["bash", "scripts/check.sh"]'
   kirocrew config set taskrunner.max_parallel_steps 1
   kirocrew config set agent.dangerously_skip_permissions true
   ```
3. Install the loader and its cron, and name a release in your `routing.json`
   (see "Releases and upgrades"):
   ```bash
   python3 oompah_loader.py install
   kirocrew cron add oompah "agent loop dispatcher" \
     --script ~/.kiro/crew/crons/oompah_loader.py:run --every 60 --timeout 120 --timeout-secs 130
   ```

   The script's own limit is `--timeout` (30 seconds when omitted), `--timeout-secs` must cover it plus 5 seconds, and an existing cron must be removed and added again to change `--timeout`, which requires its secret grant to be approved again.

   A tick starts projects for at most `harnesses.<crew>.tick_budget_secs`
   seconds, timed from the start of the tick. The default is 20 seconds, and
   `check` refuses anything that is not a whole number of at least 5 seconds.
   Projects take turns: a tick starts with the project after the last one the
   previous tick started, and when the budget runs out the projects not reached
   wait for the next tick. Keep the budget below the cron's `--timeout`, because
   a project a tick has already started is always allowed to finish.
4. Add the token under **Settings → Secrets**, have a Crew chat file a secret
   request for the `oompah` job mapping `OOMPAH_GITHUB_TOKEN` to it, and
   approve it under **Schedule → oompah → Secrets**. Only a change to the
   loader needs the grant approved again; a new dispatcher release does not.
5. After the first tick has cloned the projects, install the role agents from a
   terminal (Crew seals `~/.kiro/agents` from crons):
   `python3 ~/.kiro/crew/crons/oompah_loader.py install-agents`.
   Run it again when a project's agents or a harness's model change; the
   dispatcher logs "global agents need refreshing" until you do.

## Releases and upgrades

What a Crew runs as its script cron is `oompah_loader.py`, a small file that
rarely changes. The dispatcher is a release it fetches. Your deployment
repository says which one, in `routing.json`:

    "oompah": {"version": "v0.2.0", "sha256": "<sha-256 of that release's oompah_dispatch.py>"}

Each release's notes give that entry ready to paste. To upgrade every Crew,
change it and merge: each Crew downloads the release on its next tick, checks
the SHA-256 and runs it. To go back, restore the old entry. No file is copied to
a Crew and no secret grant is approved again.

- `"crews": {"claude": {"version": "v0.3.0", "sha256": "..."}}` inside the entry
  runs another release on one Crew, to try it there first.
- `"repo": "you/oompah"` takes releases from a fork.
- A file whose checksum does not match is never run. When the entry can't be
  read, isn't valid or the download fails, the Crew keeps running the last
  release it ran and tells you once.
- Each Crew's heartbeat comment says which release it is on.

This moves the gate. Crew's secret grant now pins only the loader, so what
stops changed dispatcher code from using your token is that entry: protect the
deployment repository's `main` branch and merge changes to it yourself.

Commands on a Crew go through the loader, with the release it last ran:
`python3 ~/.kiro/crew/crons/oompah_loader.py install-agents` (also `version`,
`explain`, `check`).

To cut a release: set `__version__` in `oompah_dispatch.py`, merge, and push a
tag `vX.Y.Z`. The release workflow checks the tag against `__version__` and
publishes the file and its checksum. The dispatcher can do this for you on
request: see [Release on request](#release-on-request).

## Release on request

The dispatcher can cut a release when you ask for one in an issue. It is off
unless the project's entry in `routing.json` has a `release` block with
`"allowed": true`. With no block, or `"allowed": false`, the dispatcher makes
no release call and adds no release label.

| Key | Type | Default | Meaning |
|---|---|---|---|
| `allowed` | bool | `false` | `true` turns release on request on for this project. |
| `version_file` | path | `oompah_dispatch.py` | The file holding the version, inside the repository. |
| `version_pattern` | regex | `^__version__ = "(\d+\.\d+\.\d+)"$` | Finds the version in `version_file`. Exactly one group, matching `X.Y.Z`. |
| `tag_format` | string | `v{version}` | The tag name. Contains `{version}` exactly once. |
| `auto_after_merge` | bool | `false` | `true`: the dispatcher creates the tag. `false`: it tells you the `git tag` and `git push` commands. |
| `rollout` | bool | `false` | `true`: open the rollout PR on the deployment repository. Only for the oompah repo (`oompah.repo`, default `devclef/oompah`), with `tag_format` `v{version}`. |
| `lock_file` | path | none | A Cargo lock file whose `[[package]]` block for `lock_package` holds the same version. The bump PR changes that one `version` line too. Set it with `lock_package`. |
| `lock_package` | string | none | The package name in `lock_file` (letters, digits, `_`, `-`). Set it with `lock_file`. |
| `release_notes` | bool | `false` | `true`: the bump PR body holds draft notes from the PRs merged since the previous tag, and the tag is annotated with them. |

Any other key is refused by `check`. `routing.example.json` shows the block,
turned off.

`tools/sync_labels.py` adds four labels to a project with release turned on:

| Label | Meaning |
|---|---|
| `release` | Cut a release of this project. Put it on the request issue. |
| `release:patch` | Raise the patch version (`1.4.2` → `1.4.3`). The default. |
| `release:minor` | Raise the minor version (`1.4.2` → `1.5.0`). |
| `release:major` | Raise the major version (`1.4.2` → `2.0.0`). |

Instead of a bump label, the title `Release vX.Y.Z` names the version; it must
be higher than the current one. A bump label together with such a title, or
two bump labels, blocks the request.

From request to rollout PR:

    request ─▶ bump PR open ─▶ bump PR merged ─▶ tag ─▶ Release workflow green
            ─▶ (rollout false) close request
            ─▶ (rollout true)  rollout PR on the deployment repository ─▶ close request

1. Open an issue labelled `release` from the dispatcher's account. Issues
   opened by any other account get one `Ignored` comment and nothing else.
   The body is never read. Only the oldest request is worked; later ones
   wait.
2. The dispatcher reads the current version from `version_file` on `main`
   and works out the new one. A version it can't read, or a tag that already
   exists, blocks the request.
3. It opens the bump PR from `release/<tag>`, changing only the version, and
   comments when its checks go green or fail. With `lock_file` set, the bump
   PR also updates the version in the lock file, with no `cargo` run. A lock
   file without exactly one block for the package at the current version
   blocks the request. With `release_notes` on, the bump PR body lists the
   merged PRs between `<!-- oompah-release-notes -->` and
   `<!-- /oompah-release-notes -->`. Edit the text there before merging.
4. A human merges the bump PR.
5. The dispatcher tags the merge commit only when `main` contains it, the CI
   check is green on it and its version file holds the new version
   (`auto_after_merge` on). Otherwise it posts the commands and waits for
   you to push the tag. It never moves or deletes a tag. With `release_notes`
   on, the tag is annotated with that text (`auto_after_merge` on).
   Otherwise the comment gives the notes and a
   `git tag -a ... -F release-notes.md` command. Missing notes block the
   request. With `lock_file` set, the tag also waits for the lock file at
   the merge commit to hold the new version.
6. The project's `Release` workflow runs on the tag and publishes the
   release.
7. With `rollout` off, the dispatcher comments `Released <tag>: <url>` and
   closes the request. With `rollout` on, it checks the SHA-256 of
   `oompah_dispatch.py` at the tag against the release asset, then opens
   one rollout PR from `oompah/rollout-<tag>` on the deployment repository.
   It changes only the values of `oompah.version` and `oompah.sha256` in
   `routing.json`, every other byte stays, and the result must pass `check`
   first. Then it closes the request.

When the `Release` workflow fails, the dispatcher re-runs its failed jobs
once. If that run fails too, it blocks the request with each failed job's
step and log tail. The tag stays.

The dispatcher never merges the bump PR or the rollout PR. A human always
merges both.

The bump PR carries the labels `release` and `owner`. The rollout PR carries
`owner` on the deployment repository. Their bodies say `Part of #n` or
`Request: owner/repo#n` on purpose, so the request stays open until the
dispatcher closes it. Without `Closes`, `tools/pr_policy.py` passes them only
with `owner` from a trusted author. The dispatcher adds `owner` only to PRs
its own login opened, also on a later tick if a run stopped before the label
was added. It still never merges them.

`rollout` needs the token to have Contents RW and Pull requests RW on the
deployment repository.

## Add a project

1. In a clone of the project: `python3 tools/project.py init <project dir>`.
   It writes what is missing and keeps what is there:
   - `.github/agents.json`: the paths each role may change. Edit it first.
     `shell` lists the commands roles may run, `owner_only` extra paths no
     role may touch.
   - `.kiro/agents/prompts/`: `common.md`, `qa.md` and one file per role.
   - `scripts/check.sh`: the checks a step must pass. Write the project's own.
   - `.github/workflows/pr-policy.yml`: the `policy` check. It runs
     `tools/pr_policy.py` from this repo against the project's `agents.json`
     as it is on the PR's base.
2. `python3 tools/project.py agents <project dir>` writes
   `.kiro/agents/<role>.json`. Run it again after any change to `agents.json`
   or a prompt; `--check` fails when they are stale.
3. The project's CI needs one check that is green only when everything passed,
   named `CI OK` (or name yours in `required_checks`), in a workflow named
   `CI` (or `ci_workflow`).
4. Add it under `projects` in `routing.json`. Useful keys: `name`,
   `required_checks`, `ci_workflow`, `targeted_checks`, `guide`, `enabled`,
   `release`.
   - `projects.<repo>.release` is off unless it has `"allowed": true`. Keys
     and defaults: `allowed` (`false`), `version_file` (`oompah_dispatch.py`),
     `version_pattern` (`^__version__ = "(\d+\.\d+\.\d+)"$`, one group),
     `tag_format` (`v{version}`), `auto_after_merge` (`false`), `rollout`
     (`false`). `tag_format` must contain exactly one `{version}`. `rollout`
     needs `tag_format` `v{version}` and works only on the oompah repo
     (`oompah.repo`, default `devclef/oompah`). Any other key is refused.
     The dispatcher watches the bump PR it opens on `release/<tag>`: one
     comment per head commit when its checks go green or fail, and a block on
     the request when the PR is closed unmerged. It never merges a
     `release/` or `oompah/rollout-` branch; a human does. Once it is merged
     with `auto_after_merge` on, the dispatcher tags the merge commit only
     when `main` contains it, the CI check is green on it and its version
     file holds the new version, then posts one `Tagged <tag> on <sha>.`
     comment. Failed checks or a wrong version block the request. It only
     creates tags, never moves or deletes one. With `auto_after_merge` off,
     it posts one comment per merge commit with the `git tag` and
     `git push` commands, and records the tag once a human pushes it. A tag
     that already exists on another commit blocks the request.

     Once the tag is recorded, the dispatcher watches the `Release` workflow
     run for it. A missing or unfinished run waits. A failed run gets its
     failed jobs re-run once. If that fails too, it blocks the request with
     each failed job's step and log tail, and leaves the tag. With `rollout`
     off, once the run is green and the release exists, it posts one
     `Released <tag>: <url>` comment, drops `status:in-progress` and closes
     the request as completed. With `rollout` on, it first checks that the
     SHA-256 of `oompah_dispatch.py` at the tag matches the release asset of
     that name, then opens one rollout PR on the control repository
     (`OOMPAH_CONTROL_REPO` or `~/kiro/oompah/control`) from `oompah/rollout-<tag>`. The PR sets
     `oompah.version` and `oompah.sha256` in its `routing.json` by editing
     those two string values in place, and the result must pass
     `check_routing` first. A missing or differing asset, a file where the
     two values cannot be replaced safely (no top-level `oompah` object, a
     key missing or repeated in it, a value that is not a string) or a
     failing check blocks the request and writes nothing. The dispatcher never
     merges the rollout PR; a human does. It opens it at most once: a
     `release-rollout` marker on the request, or an existing branch or PR,
     means it only records it and closes the request.
5. `python3 tools/sync_labels.py owner/repo path/to/routing.json`
6. Give the token access to it, then run `install-agents` on each Crew.

`.github/agents.json` may carry three optional maps, keyed by role (`qa` is
implicit, so it needs no entry under `roles`):

- `mcp`: `{role: {server: {"command": ..., "args": [...], "timeout": ...,
  "deny": [...]}}}`. The role's generated agent gets those MCP servers.
  `command` and `args` are what the Crew runs to start one; `timeout` is
  optional. `deny` is an optional list of that server's tool names to refuse.
- `hooks`: `{role: {...}}`, a hooks object emitted into that role's generated
  agent file as is.
- `role_shell`: `{role: ["<command pattern>", ...]}`, extra shell commands the
  role may run on top of `shell`.

One `.github/agents.json` using all three, giving `qa` a `playwright` MCP
server:

```json
{
  "roles": {
    "dev": ["src/**", "tests/**"]
  },
  "mcp": {
    "qa": {
      "playwright": {
        "command": "playwright-mcp",
        "args": ["--headless", "--isolated", "--executable-path", "/usr/bin/chromium"],
        "deny": ["browser_close"]
      }
    }
  },
  "hooks": {
    "dev": {
      "stop": [{"command": "scripts/check.sh"}]
    }
  },
  "role_shell": {
    "qa": ["npx playwright *"]
  }
}
```

The Crew image must provide the `playwright-mcp` command, and the Chromium at
the path `args` names. The generated `qa` agent then lists the server under
`mcpServers` and grants its tools. A server's `deny` list names the tools it
must not call: the generated agent gets a deny rule for `<server>/<tool>`
right after that server's allow rule.

A role can be given CI, check and prompt files, which are owner-only by
default:

- List the paths under the role in `roles`, for example
  `.github/workflows/ci.yml`, `scripts/check.sh` or `.kiro/agents/prompts/**`.
  The role's generated agent then may write them.
- Some files are never given to any role: `NEVER_GRANTED` in
  `tools/project.py`, which is `.github/agents.json`,
  `.github/workflows/pr-policy.yml` and `.kiro/agents/*.json`. They are the
  rules a PR is checked by and the agent files that carry the permissions.
  `python3 tools/project.py` refuses any role or `shared` path that names or
  covers one, so `.github/**`, `.kiro/**` and `.kiro/agents/**` are refused
  too.
- After a role changes a prompt, the owner runs
  `python3 tools/project.py agents <project dir>` to regenerate
  `.kiro/agents/*.json`, then `install-agents` on each Crew.

Agents are installed as `<project>-<role>` so projects don't collide on a Crew.
Every Crew runs one check command for all projects
(`taskrunner.test_command`), so each project keeps it at `scripts/check.sh`,
and the Crew's image needs the tools that script calls.

## Add a harness

Start a Crew on it, add it under `harnesses`, set it up as above, run
`tools/sync_labels.py` on each project, and name it wherever you want it used.

## Tests

    python3 -m unittest discover -s tests -q
