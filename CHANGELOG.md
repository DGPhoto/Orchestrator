# Changelog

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
