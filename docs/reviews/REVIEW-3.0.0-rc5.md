## Independent review — Orchestrator 3.0.0-rc5

**Reviewed SHA:** `bd180fdfbfa942b3c6ca1d46ffd2b8775b0a979b` (`release/3.0.0-rc5`, compared against reviewed rc4 `07da2e0`)
**Reviewer:** Claude (independent; I did not author rc5). Read-only review: no code changes, merges, installations, migrations or changes to the running Oktaware v2. Windows runs used temporary clones in `%TEMP%` on David's PC.
**Verdict: APPROVED**, as a technical review gate for this candidate. This is **not** a deployment or migration authorisation: the release gates under "Not covered" remain open, and David decides.

### Evidence

| Check | Result |
| --- | --- |
| Full suite, fresh clone of the exact SHA, Linux (Python 3.13, Git 2.43) | **94 run: 93 OK, 1 skipped** (Windows-only), 0 failures/errors (353 s) |
| Full suite, fresh clone of the exact SHA, **native Windows 11** (Python 3.12.2, Git 2.44.0.windows.1) | **94 run: 91 OK, 3 skipped** (Linux-only process-group tests), **0 failures/errors**, exit 0 (931 s). The rc4 failures `test_h3_threaded_end_to_end_with_parallel_workers` and `test_56_adapter_differences` now pass. |
| `test_h3` parallel workers repeated on native Windows (4 tasks, `development: 2`, two integration branches bootstrapped concurrently, 4× time budget) | **3/3 PASS** (51.8 s, 57.6 s, 50.9 s). T1–T4 all DONE, service `WAITING_TASKS`. |
| Real coordinator crash on native Windows (`TerminateProcess` during an agent round, then restart) | **Pass.** `windows-job` marker; no registered process alive after the crash; unattended restart; T1 DONE, `process_holds: []` |
| Real coordinator crash on Linux (`kill -9`, then restart) | **Pass.** Surviving group drained, partial work committed, T1 DONE, no operator action |
| rc3/rc4 reproductions rerun (short-lived child, timeout kill) | **No regression:** 0/30 and 0/30 false residuals; step continues, no SAFE_MODE |

### R1 root cause: independently confirmed

I forced the same clock tick (`procs.stamp` patched to a constant) for two threads running `git branch --show-current` on different repositories, with a **shared log directory**, which is the `logs/git/_integration` situation:

| Code | Correct outputs | Another command's output returned |
| --- | --- | --- |
| rc4 `07da2e0` | 47/80 | **33/80** |
| rc5 `bd180fd` | 80/80 | **0/80** |

This explains the native Windows incident. The Windows clock resolution makes identical `stamp()` values likely, and two concurrent bootstraps share `_integration`. It also explains why my rc4 stress test missed it: it used a separate log directory per thread.

The defect was broader than bootstrap. In rc2–rc4, any two concurrent Git calls sharing a log directory could silently read each other's output. That includes the main thread's dependency check (`contains`) running at the same time as an integration job. The rc5 fix (UUID per invocation, exclusive `xb` creation, result kept local to each `Git` call) removes the mechanism. `switch_verified` adds a branch **and exact HEAD** check before any publish or adoption, with full evidence in the error.

### Previous findings

| ID | Status |
| --- | --- |
| R1 concurrent bootstrap on Windows | **Fixed and verified**: root cause reproduced and fixed, 3/3 native Windows passes, full Windows suite green |
| R2 `test_56` encoding | **Fixed**, passes on Windows |
| F1–F7 (rc3) | Remain fixed; their tests pass on both platforms, plus the real crash tests above |
| N1 strict approval binding | Unchanged by design, pending David's governance decision (not a defect) |

### Code review of the rc5 diff

No issues found in:
- `gitops._run_result` / `switch_verified` / `require_branch` evidence;
- the four `switch_verified` call sites (integration with and without a remote branch, task clone, reports clone; the reports clone now pins `origin/<integration>` to an explicit SHA);
- the `run_process` log naming.

No other place I checked writes a timestamp-only file name to a directory shared between concurrent threads: agent job directories, validation logs and gate reports are per task or written under the clone lock.

### Not covered (release gates before deployment)

- Real Claude Code / Codex CLIs (including their real quota and error messages) were not exercised.
- Nested Job Objects under a supervisor started by Windows Task Scheduler.
- Linux descendants that deliberately escape their process group (documented limitation).
- Same-user OS isolation: accepted temporary risk per David's instruction.

### Decision

**APPROVED** for 3.0.0-rc5 at the reviewed SHA as an independent technical gate. No merge, deployment or Oktaware migration is implied; those require David's decision after the gates above.

---

Archived verbatim from [Claude's independent review in PR #3](https://github.com/DGPhoto/Orchestrator/pull/3#issuecomment-7569385086) (published 2026-12-09T23:31:54Z). Only line endings and trailing whitespace normalized. Archival commit by ChatGPT; reviewed candidate SHA remains unchanged. This record does not authorize merge, deployment or migration.
