# RC7 — Independent supervisor and transactional engine updates

Status: SUPERSEDED on 10 December 2026 by `rc7-supervisor-mandate.md` (the release owner's simplified scope). Historical design retained; its deferred security/service features are not RC7 release requirements.
Baseline for this document: rc6 candidate 6ecfea6c7add5f6f3bff852543892602f87f22dd, pending independent review. Implement on the final approved rc6 tree, not by altering the rc6 review branch.

## 1. Motivation and scope

On 10 December 2026 an incorrect quota reset stopped useful work. The remote monitor diagnosed the incident, but the operator could not authorize a local HMAC command or restart the Windows process while away. An approved fix must be deployable unattended without remote desktop access, a new AI session, or exposing the local control key.

A long-lived, independently installed supervisor owns the engine lifecycle and release polling. It remains active when the engine is waiting for quota, blocked, crashed or deliberately stopped. It runs without AI. Consolidate the rc6 watchdog and supervisor so only one parent owns the child lifecycle. No application deployment, project branch merge, plan approval, paid API fallback, or supervisor self-update is in scope.

## 2. Component and storage boundaries

- Stable supervisor/bootstrap: independent installation, entry point, configuration and audit log. Must not import the replaceable engine. Run as an OS-managed service or scheduled task, with bounded restart policy and exclusive OS lock.
- Engine: versioned immutable directory; scheduler, agents, review, validation, Git and task logic run as a child. Explicit interpreter, working directory and absolute instance path. No in-place git pull or replacement of running files.
- Persistent instance: unchanged absolute path; task records, worktrees, plan revision, questions, approvals, quotas, journals and local control identity remain separate from engine binaries.
- Supervisor state: desired state, trusted channel, release sequence, current and previous engine references, pending transaction journal, health and audit. Atomic durable writes.
- Staging/cache: verify untrusted downloads before use; bounded cleanup never removes active, previous usable or pending versions.

Both parent and child need kernel-backed exclusive locks. No duplicate child or supervisor. Retain the rc6 process-registry and Windows Job Object/Linux containment safeguards; PID alone does not establish process identity. Disable conflicting legacy watchdog/restart tasks during migration.

## 3. Release channel and timing

Decision 2026-12-10, human: check for new engine releases **once per hour**, not every five minutes. Default release_poll_seconds=3600, configurable, with an initial check on supervisor startup. Use bounded network timeouts and retry at subsequent polls; no tight retry loops. A network failure must not stop a healthy engine. Health monitoring is independent and frequent (proposed 30 seconds; retain existing heartbeat grace and process checks). Check releases even while the engine is waiting, unhealthy or stopped.

Discover only a locally configured trusted repository and channel. Automatic deployment requires an explicit authorization by the human release authority, independent review for the exact artifact, and a signed release manifest. A new commit, branch, PR, unsigned GitHub release or agent verdict alone cannot authorize an update. Configure trusted publisher identity, public key/verifier and auto-activation opt-in once on the target. The publisher must be able to publish from another machine. Never transfer target control HMAC keys to the publisher or agents.

Use a standard trusted signature mechanism (for example pinned OpenPGP key with gpgv, or signed Git tag verified against a pinned signer); select and test the mechanism before implementation. Do not invent cryptography. Verify signature, release sequence, repository/channel, exact engine commit, artifact SHA-256 and size, supervisor ABI, platform/Python and state schema compatibility. Bind the independent review evidence and activation authorization to the exact release. Reject unsigned, revoked, replayed, downgraded or conflicting releases; a deliberate rollback must be separately authorized with a new release sequence. No arbitrary post-install commands, automatic dependency installation or remote shell. Reject archive traversal, unsafe links, Windows case collisions, unexpected executable files, partial downloads and unapproved origins/redirects. Quarantine bad artifacts by digest.

## 4. Desired state and control

Persist desired RUN, STOPPED or PAUSED/MAINTENANCE independently from the child's exit status. An authenticated operator STOP must survive updates, crashes and parent/host restarts. The parent stays available and may discover and stage releases while stopped, but never restarts a deliberately stopped or protected instance. An internal UPDATE_DRAIN is a distinct lifecycle reason, not an operator STOP. An explicit authorized RUN resumes normal work. Preserve existing HMAC controls, do not bypass questions, safe mode, branch quarantine, budget limits or approvals. Local upgrade commands may be generated only by the trusted supervisor; no remote arbitrary-command interface. Distinguish upgrade, operator stop, unexpected exit, OS shutdown and quota waiting.

## 5. Transactional upgrade

1. Poll trusted channel; fetch candidate to staging while current engine continues its work.
2. Verify manifest, payload, compatibility and authorization. Run bounded preflight on an isolated scratch instance; no production writes, agent sessions, Git push, real instance changes, or secrets in diagnostics.
3. If desired RUN and safe to activate, persist an update journal and request authenticated orderly drain: stop admitting work, finish active safe checkpoints, persist evidence and partial work. Bound the drain deadline; if not safely drained, defer and alert. Never blindly kill an uncertain child or worker. A genuinely crashed engine can be replaced only after verifying termination, process ownership and locks.
4. Verify engine and all owned processes are gone or safely reconciled. Preserve original instance path and local authorization keys. Capture a consistent state checkpoint and recovery evidence; retain worktrees. Never restore an old snapshot over newer work.
5. Atomically select the verified version and launch the child with the existing plan/state. Do not migrate from v2 or recreate approvals. A stopped service remains stopped.
6. Validate exact version/instance identity, startup compatibility, lock ownership, fresh heartbeat, initialized scheduler and state integrity. Quota waiting is not a startup failure. During probation, no new task dispatch, pushes or integrations until readiness is acknowledged; enforce this in engine, not merely by observing heartbeat.
7. Commit activation only after readiness; release dispatch and record old/new versions, release sequence, duration and outcome.
8. On failure, stop candidate safely, quarantine digest and recover previous engine only if state compatibility and irreversible effects permit. No automatic rollback over incompatible schema migrations, new commits, worktree edits or external side effects. If safety cannot be established, retain evidence, park the instance and alert.

RC7 unattended activation is limited to backward-compatible state transitions. Destructive or incompatible migrations require separate operator-controlled procedure. Recover interrupted updates deterministically from the journal after parent/host crash; never allow two engines or lose new work.

## 6. Failure handling and observability

The parent owns restart backoff, persistent bounded restart budget and health checks. Do not confuse quota exhaustion, legitimate long validation or task-local block with a crashed engine. Stale heartbeat while process still owns lock is uncertain: diagnose and alert rather than blindly kill. Support safe-mode and operator maintenance. Separate update events from engine logs; record poll, no update, verified, staged, deferred, drain, activation, rollback, quarantine and hold. Notify only on material changes, failure or recovery, not each successful poll. Never log secrets. Preserve full local history and expose current/available version, last/next poll, pending update and desired state.

## 7. Implementation order and acceptance

- S01: supervisor/engine separation, ownership/locks and desired-state protocol.
- S02: signed release discovery, validation, staging and anti-replay.
- S03: drain/readiness protocol and transactional activation/recovery journal.
- S04: rollback, quarantine, bounded failure recovery and status/alerts.
- S05: Windows deployment/upgrade from approved rc6, independent review and operator runbook.

Automated tests: hourly scheduling with fake clock; startup poll; network loss while engine continues; unsigned/tampered/wrong-channel/replayed releases; unsafe archives; incompatible version/state; download interruption; update while coding/reviewing/validating; quota wait update; operator STOP before/during update; no overlapping child; stale/live process; parent and machine crash at every journal transition; candidate startup failure; safe rollback and unsafe rollback refusal; preservation of all partial files, approvals, plan, task history and HMAC identity; no agent sessions for update. Native Windows tests of Task Scheduler/service, process containment, file locks and upgrade; Linux tests of supported equivalent. Test one actual authorized release from a remote machine to a disposable Windows instance with no local intervention, then review exact candidate.

No deployment before independent review, full regression suite, real CLI preflight, and operator authorization. Document remains a proposal until implementation and review; no changes to rc6.
