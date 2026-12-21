# RC7 — Supervisor & Release Manager: simplified mandate

Decision by the human release owner, 10 December 2026. Supersedes the preliminary design at
1626ad8. RC6 6ecfea6 is NOT approved and will not be promoted separately.
The RC7 development branch includes the RC6 code and fixes its independent
review findings.

## Scope

Prioritize continuity and remote release publication. A manually started,
long-lived stdlib-only parent runs in the operator's existing Windows login, with
existing Git/Claude/Codex credentials. It does not import the engine or use
AI. No Windows service, scheduled task, boot persistence, parent auto-update,
separate key, signature infrastructure, anti-replay/downgrade policy or
advanced archive integrity/quarantine subsystem in RC7.

Only release-owner-created Git tags `engine/<numeric-semver>[-rcN]` in the configured
trusted repository authorize release discovery. Configure a GitHub tag
ruleset restricting creation, update and deletion to the release owner before enabling
automatic updates. No agent may publish these tags. Tags are the trust
boundary in this version; compromise of the repository/account is an
accepted deferred security risk. No arbitrary remote commands.

Check at startup and every 3600 seconds; engine health every 30 seconds.
Fetch tags to local bare mirror and stage using git archive, separate
version directories, never pull into running code. Network failure does
not stop a healthy engine. No auto dependency installation.

## Lifecycle

Exclusive supervisor and engine OS locks; existing worker containment
and recovery retained. Parent persists RUN, STOPPED or MAINTENANCE,
activation journal, active/available release, transaction nonce, and
restart budget. Authenticated engine STOP survives update and crash;
parent continues polling while stopped. An explicit local --run
authorizes restart of the stopped engine. Parent Ctrl+C requests
MANUAL_DRAIN and preserves temporary maintenance intent; next manual
launch resumes. UPDATE_DRAIN is internal and never changes STOP into RUN.
Forced console/OS termination may interrupt orderly drain; recover
the journal on next manual launch. No guarantee of recovery while
the entire Windows session/parent is off.

New release: stage while current engine runs; stop dispatching, wait for
active jobs to complete or their configured timeouts, verify engine exit
and empty worker registry, then start candidate on unchanged instance.
If uncertain, defer and alert; do not kill an unverified process.
Probation initializes the engine with dispatch inhibited, verifies installed
plan, state, heartbeat, OS lock, runtime version and transaction nonce.
Commit ACTIVE durably before any scheduler dispatch. A failed candidate
is not repeated each hour; rollback to prior engine only before successful
probation, and only without incompatible state changes. After probation,
a release change is manual. Unattended RC7 engine releases must maintain
backward-compatible state schema 1; destructive/incompatible migrations
remain separate. No state snapshot overwrite. Parent crash recovery uses
persisted journal. Six consecutive short crashes park the engine; quota
wait is not a crash. Report status/changes in manager/state.json and events.jsonl.

## Review corrections

Restore retry immediately when a previously valid reset elapsed during
handling. Honor configured 10-second backoff. Reject bare retry counters;
parse both month-day and day-month weekly dates without mistaking day
15 for clock hour 15. Explicit UTF-8 bytes for fake agent. Keep old parser
incident repair and protocol normalization.

## Acceptance

Full Linux and native Windows suites, exact SHA independent Claude review.
Fake-clock and real local Git tests for hourly polling, network loss,
development/validation/quota drain, STOP before/during swap, journal
recovery and rollback. Real Windows tag published remotely to disposable
instance without local intervention. Verify actual provider CLI and
Windows Job Objects. First RC5-to-RC7 start must be attended, with complete
backup, no migration from v2, no fresh plan, no edits to state files.
T03, T04 and ST01 partial work and all authorizations preserved.
Only the release owner authorizes installation and release.
