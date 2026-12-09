# Changelog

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
