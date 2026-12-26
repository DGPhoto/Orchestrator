# Changelog

## 4.0.0-rc1 (release candidate)

The product has a new name: **Orkestrator**. Version 4 puts simple commands, a menu, an installer and guides for
beginners on top of the engine of version 3. The steps of the work stay the same: code, checks, independent review,
merge. The notes for users, with the known limits and what comes in rc2, are in
[docs/V4-RELEASE-NOTES.md](docs/V4-RELEASE-NOTES.md).

### New

- **Name.** Orchestrator is now Orkestrator. The repository was renamed from `DGPhoto/Orchestrator` to
  `DGPhoto/Orkestrator`; the earlier address redirects to the new one. The Python package keeps its name:
  `python -m orchestrator` remains valid.
- **Commands.** `ork` (or `orkestrator`) opens a menu. `ork start`, `stop`, `pause`, `resume`, `status`, `log`,
  `questions`, `answer`, `doctor`, `task add`, `settings`, `update`, `version` and `help` do one thing each.
- **Installation** with one file on Windows, macOS and Linux (`install.cmd`, `install.command`, `install.py`), and
  removal that keeps the projects. `ork doctor` checks the computer and says how to fix each problem.
- **Guided project** with `ork new-project`: GitHub, Google Drive for desktop or a folder on this computer. With the
  last two, the project folder always has the latest approved version as normal files, and changes made by hand are
  never overwritten without a question.
- **Readable activity**: `logs/activity.log` in English and local time, also in a window that opens with `ork start`.
- **Autonomy**: `autonomous`, `balanced` or `supervised` says how often your approval is asked.
- **Automatic updates** of an installation, with a return to the version before if the new one does not work.
- **Guides for beginners** in [English](docs/guide/QUICKSTART-EN.md) and [Italian](docs/guide/GUIDA-RAPIDA-IT.md).
- **Default identity** `human`: `--as` is optional.
- **Safer work**: a pause when the disk is almost full, clean-up of old git logs, secrets refused in `env.set`, stronger
  recovery of requests, questions and processes after a sudden stop.

### The role `coder` is now `author`

The AI assistant that does the work is called **author**, because Orkestrator is not only for code.

- Nothing to do: `coder` is still accepted in `project.json` (`roles`), in `plan.json` (`required_roles`) and in the
  options `--coder` and `--coders` (now `--author` and `--authors`). Orkestrator never rewrites your files.
- If you want the new name, replace `roles.coder` with `roles.author`. Tasks under way go on, and the checks and reviews
  already done stay valid. If both names are there with different values, the settings are refused: keep `author`.
- New projects use `author`, also for `templates/author.md` and the assistant names such as `claude-author`. Existing
  names of files, assistants, branches and logs do not change.
- Scripts that read messages: the setting is now shown as `roles.author`, whatever name is in the file.
- An earlier version does not know `author`: before going back to it, write `coder` again. See
  [V50](docs/V4-V50.md).

### Updating from 3.x

What stays the same:

- The projects of 3.x work with version 4 without a conversion: `project.json`, `plan.json`, `state/`, the logs, the
  branches, the keys in `~/.orchestrator/keys` and the settings folder keep their names and formats.
- The commands of 3.x (`python -m orchestrator --instance FOLDER ...`, with `--as`, `supervise`, `plan apply`, ...)
  still exist.
- Without the new `autonomy` setting, a project asks only for the approvals written in its plan, as in 3.x.
- Reviews already done stay valid: the default instructions for the AI assistants did not change.

What changes:

- Messages, questions and logs are in English. Texts already saved keep their words. Correct the scripts that read
  the earlier Italian messages.
- **`env.set` refuses names that look like secrets** (`*_KEY`, `*_TOKEN`, `*_SECRET`, `*_PASSWORD`): a project that has
  one does not start. Move the secret to `env.agent_private`, as explained in
  [docs/RC7-OPERATIONS.md](docs/RC7-OPERATIONS.md). `ork doctor` names the variables.
- The simple commands need to know who gives them. If `project.json` has people but no `governance.default_human`, the
  first `ork` command proposes one and saves it.
- An installation made with `install.py` updates itself if you say yes. A copy of the source code does not.
- **An engine managed by the parent program of 3.x** (`python -m supervisor_runtime --config ...`) takes the highest
  `engine/*` tag, also a release candidate and also a new major version. It will therefore install 4.0.0-rc1 by itself
  after the tag is published. To stay on 3.x, stop that parent program before then.

To use a 3.x project with the new commands (every step and the way back are in section 14 of the
[guide](docs/guide/QUICKSTART-EN.md)):

1. Stop version 3: `python3 -m orchestrator --instance "FOLDER" stop --as NAME`. Wait until `status` says that the
   process is not active. Never let the two versions work on the same project at the same time.
2. Make a backup copy of the whole `FOLDER`. Keep the folder of the 3.x program.
3. Install version 4 in a **new** folder. The installer refuses to write over a 3.x program.
4. Check and start the project: `ork doctor --instance "FOLDER"`, then `ork start --instance "FOLDER"`.
5. To avoid typing `--instance` every time, set `ORCH_INSTANCE` to `FOLDER`.

## 3.0.0-rc8 (development candidate)

### Upgrade notes

- Update parsers for `orchestrator.log`. Lines now use ISO-8601 timestamps with an explicit UTC designator (`YYYY-MM-DDTHH:MM:SSZ`) or time zone offset.
- Check agent `quota` settings and `monitoring.config_reload_warn_seconds` before restarting. Invalid types and ranges now prevent startup. Rejected reloads leave the last valid configuration in effect. Omit optional settings to use defaults.
- Keep rc7 settings unchanged. `quota.alarm_after_hours: 0` or `null` disables the quota alarm. With `quota.backoff_seconds: []`, retries without a known reset use 900 seconds each. Omitting the list uses the increasing default schedule. Set `monitoring.config_reload_warn_seconds: 0` to disable the timed warning while retaining pending reload status. See [R88](docs/RC8-R88.md).
- On Windows, put Git for Windows' Bash directory ahead of the WSL launcher in the **service account's PATH**. Restart the service with that environment.

### Correzioni review rc8.7

- RC87-C01 and RC87-C04 align Bash probes with command resolution and cover provider defaults and Python installation paths in isolated tests.
- RC87-C02 keeps the original reload deadline across edits. RC87-C03 reports deferred redevelopment, rejects conflicting requests and logs blocked dispatch once.
- RC86-C08 and RC86-C12 tighten configuration checks and document migration. See [R87](docs/RC8-R87.md).

### Correzioni review rc8.6

- RC86-C01 and RC86-C02 fix time-dependent quota assertions and isolate tests from provider CLIs and personal session files.
- RC86-C03 preserves deferred redevelop requests across review approval and allows interrupted Git operations to recover before redevelopment.
- RC86-C04 reports pending configuration reloads and warns after a configurable delay.
- Validation warns about Windows WSL Bash launchers. Bash tests probe command substitution and relative paths. See [R86](docs/RC8-R86.md).

### Other rc8 changes

- C30B: on first validation stagnation, ask the reviewer for a diagnosis. A usable diagnosis gives the coder another attempt while preserving the best result. Repeated stagnation or an unusable diagnosis escalates to the operator for that task.
- C37: validate and reload worker limits, agent commands and validation settings between jobs. Log accepted and rejected changes and retain the last valid configuration on rejection.
- C38: append completed validation steps to `logs/tests-live.log` while keeping per-step logs.
- C39 and C44: include the candidate's coder report excerpt in review. An unchanged `DONE` can proceed to integration when the same SHA already has green validation and approval under the current mandate.
- C40: display UTC timestamps with an explicit ISO-8601 `Z` in logs, status and progress. Read legacy unzoned times as UTC.
- C51: show Codex and Claude usage and resets in `status`. Schedule retries 60 seconds after the latest blocking reset and optionally defer development below a configured remaining quota. Parser v6 rechecks older waits and falls back to backoff for implausible session times.
- C52: operators can use `task redevelop <T> --reason <reason> --as <operator>` after a mandate change. The task requires fresh validation and review even if the SHA stays unchanged.
- R99: removed the rc7 log and quota helpers under `tools/interim/` now covered by C38 and C51. See the [integration and test record](docs/RC8-BACKLOG.md).

- rc8.5 review follow-up: defer expensive dependency probes while a worker is occupied; retain mandatory fresh checks before dispatch. Avoid rewriting unchanged serialized service snapshots and profiling successful direct validation commands. Native H3 performance gate remains open; unchanged timeouts, profiling helper and native comparison protocol in `docs/RC8-REVIEW-FOLLOWUP.md`.
- C02: handle Windows read-only files in private test-suite cleanup, with narrow one-shot retry and fail-closed handling of sharing/ACL/link errors. Native-only regression included.
- C04: independent C50 review of Claude's original commit with calendar-boundary findings addressed by rc8.3, additional DST/conflicting-evidence coverage; no self-approval of the successor.

- C53: named `test_suite` validation steps, persistent mandate-scoped failed-first retries, mandatory complete rerun before gates, per-case physical work/temp directories and configurable bounded parallelism with exclusive barriers. Process registry context carried into each test worker. Existing opaque command steps remain unchanged; selective retry requires explicit named cases. See `docs/RC8-TEST-SUITES.md`.

- RC8 development continuation (18 Dec): C30 recognizes complete Bash suite summaries on both streams, rejects ambiguous summaries and smaller suites, and measures stagnation against the best observation. The operator reconfirmed no absolute failure cap; three consecutive stagnant validations remain the limit. Regression: ten improving failed attempts across restart, then green validation, review and integration.
- C50 independent follow-up: fix rounded quota resets across local midnight and New Year, preserve bounded fallback and DST ambiguity handling, increment reset parser to 5; two new boundary regressions.

- C50 (rc8.2): a provider clock time that has just passed ("try again at 3:00 PM", "resets 3pm", "resets Dec 13, 5pm") is treated as an imminent reset, retried after 60 s, instead of the same time tomorrow or next year. Grace window 30 min; beyond it the previous behaviour is unchanged. Reset parser version 4, so waits persisted by version 3 are re-parsed on restart. 6 regression tests, red without the fix. See the C04 review above.
- RC8 independent review follow-up (rc8.1 development revision): recognize pnpm lifecycle markers on stderr as well as stdout, without treating concatenated capture files as a timeline. Deduplicate mirrored diagnostics, reject conflicting summaries and marker sequences. Add 14 regression tests, synthetic Windows-style stream fixture and read-only local replay helper. Actual Windows-log replay and native review still required.

- Replace the absolute consecutive validation-failure limit with a persistent high-water stagnation budget. Preserve legacy configuration/state compatibility. Recognize progress through outer steps, restricted serial pnpm child scripts and strict reductions of identifiable Biome/TypeScript/Vitest diagnostics. No validation shortcut or promotion on failure.
- Retry transient PermissionError on manager/state.json reads (N2). Suppress GCM interactive prompts in the parent release poll (N4). Avoid stale prolonged quota-wait alarms during an active retry.
- Add focused regressions including five failed validations followed by successful review/integration and task-local stagnation with independent work. Native Windows/full lifecycle review pending; N1 uncertain spawn recovery deferred.

## 3.0.0-rc7 (development candidate)

- Independent manual parent, hourly trusted Git tag checks, versioned staging, asynchronous release polling, managed startup probation, graceful drain, persistent desired state and transaction journal, bounded crash recovery and pre-activation rollback. No service, scheduled task, signatures or automatic parent updates in this scope.

- Address independent rc6 review: a valid reset that elapsed during result handling triggers immediate retry; honor configured positive backoff including 10 s; reject bare retry counters and parse weekly month/day dates. Re-evaluate old parser versions; keep permanent and disabled services unchanged. Fake agent explicitly consumes and produces UTF-8 bytes.
- RC6 is not approved; full review and native regression gates apply to rc7.

## 3.0.0-rc6

- Fix quota reset parsing: explicit reset evidence only, timezone-aware parsing, reject implausible dates and repair legacy waits under the coordinator lock. Regression for credential expiry mistaken for quota reset; valid weekly waits are retained.

- Normalize and validate code/review responses in adapters, prefer native JSON schemas where supported, reject conflicting/absent protocol states without a global STOP.
- Persist original responses, partial-work fingerprints and task-local protocol recovery state. Separate configurable protocol budget from implementation/agent errors. Format-only recovery uses a scratch directory, not the coding checkout; review evidence cannot be manufactured or rewritten.
- Only authenticated operator STOP is classified as voluntary shutdown; external interrupts remain recoverable abnormalities. Existing safety modes are unchanged.
- Add parser, provider and end-to-end recovery regressions. Real provider CLI and native Windows tests remain gates.

## 3.0.0-rc5

- R1: unique, exclusively created per-invocation process logs, including Git calls sharing a directory. On rc4 two overlapping calls at the same timestamp could return each other's output. Reproduced deterministically; the connection to the native Windows incident awaits independent confirmation.
- R1: verify branch and exact HEAD after bootstrap switch; report the actual switch and failing query output, exit status and log paths. No retry that ignores integrity errors; different branches remain eligible for parallel bootstrap.
- R2: write both adapter test scripts explicitly as UTF-8.
- N1: preserve strict plan-revision/task/stage approval binding pending an explicit governance decision.
- Independent native Windows full suite, actual agent CLIs and Task Scheduler nested Job checks remain release gates.

## 3.0.0-rc4

- F1/F3: gate payload launch on durable registration; Windows named Job Objects track and terminate the complete process tree. Recover previous verified groups/Jobs automatically, hold ambiguous task-local records and add authenticated reconciliation.
- F2: drain Linux process groups with a bounded grace period before cleanup; keep successful and timeout outcomes intact when cleanup succeeds. Clear process-caused safe mode once reconciled.
- F6: serialize process-marker I/O, skip in-memory live markers and retry transient sharing violations.
- F4: persist answer-journal replay failures without entering a supervisor restart loop; provide explicit retry/archive commands.
- F5: bind human approvals to task, stage and installed revision.
- F7: expose detailed adapter-test failure diagnostics; original Windows-only intermittent failure remains to be reproduced.
- Extend the real coordinator-crash test to Windows and add process lifecycle and recovery regressions. Native Windows and real agent CLI validation remain pending.

## 3.0.0-rc3

- Bind validation and review to the task mandate as well as candidate SHA.
- Persist process records, answer journal and STOP state; refuse unsafe recovery.
- Reserve scopes and budget before dispatch; check installed plan hash and dependencies.
- Fail closed on empty validation, limit malformed agent responses, fix local-only integration.
- Preserve service disable and quota state, expose budget waits, reject duplicate branches.
- Confirm migration scope changes and preserve relevant quota state; revalidate unintegrated candidates.
- Propagate cancellation and timeouts, guard promotions in safe mode.
- Add 24 regression tests.

## 3.0.0-rc2

Generic engine and adapters imported from the original release candidate for comparison. Not an approved release.

- Handle worker process markers disappearing normally during a concurrent registry scan.
