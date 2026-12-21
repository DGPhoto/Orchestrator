# RC8 — backlog from BRIC Release 35 operations on rc7

These are engine changes requested while running a real multi-task release (BRIC Archive 34R2rc35)
on 3.0.0-rc7, 12–13 Dec 2026. The IDs are findings in the BRIC repository's
`review/FINDINGS_INDEX.md`, which holds the evidence and the status. Each item is to be implemented
with tests on this branch. **rc8 is not installed on a running instance until that instance's release
is closed.**

| ID | Area | Requirement | Status on `develop/rc8` |
|---|---|---|---|
| RC86-C01 | quota | Deterministic reset and backoff assertions | Implemented in [R86](RC8-R86.md) with simulated local times. |
| RC86-C02 | tests | Isolate provider CLI and home access | Implemented in R86 with temporary home, fixtures and audit guard. |
| RC86-C03 | tasks | Preserve deferred redevelop through approval | Implemented in [R86](RC8-R86.md) with durable task intent and recovery of publish, refresh and integration journals. |
| RC86-C04 | reload | Make waiting jobs and excessive waits visible | Implemented in R86 with event, status, progress, heartbeat and timed warning. |
| RC86-C09 | configuration | Preserve rc7 disabled values and align schema limits | Implemented in [R88](RC8-R88.md) with startup, reload and boundary tests. |
| C30 | escalation | Progress-aware validation retries. A red result that improves on the previous best is progress, not a failure. Persistent counters; at most 3 consecutive attempts without progress, **no absolute attempt cap** while verified progress continues (human, 18 Dec 2026; supersedes the earlier 8-attempt proposal). Escalate to the reviewer first, the operator last. | Integrated (28fe288, 782263a, 22f771a, ff85b11). Persistent progress tracking and reviewer diagnosis before operator escalation. See [C30B](RC8-C30B.md). Tests include [test_validation_progress_rc8.py](../tests/test_validation_progress_rc8.py), [test_validation_streams_rc8.py](../tests/test_validation_streams_rc8.py), [test_bash_progress_rc8.py](../tests/test_bash_progress_rc8.py), [test_c30b_diagnosis.py](../tests/test_c30b_diagnosis.py). |
| C37 | config | Reload `project.json` without restarting the engine: validate it like `plan apply`, apply it between steps, log the change. | Integrated (d48546d). Reloads worker limits, existing agent commands and validation after active jobs finish. Other changes require restart. Tests include [test_c37_reload.py](../tests/test_c37_reload.py). |
| C38 | logs | Keep one log per validation step, and also append every step to a single stable aggregate file. | Integrated (c582496, 48a2b36). Appends completed steps to `logs/tests-live.log` and retains individual logs. Tests include [test_c38_aggregate.py](../tests/test_c38_aggregate.py). |
| C39 | regate | A `DONE` with no changes on a SHA that is already green and approved must not trigger re-validation and a new gate. | Integrated (bc6fbc3). Reuses green validation and approval only for the same SHA and current mandate. Tests include [test_c39_gate.py](../tests/test_c39_gate.py). |
| C40 | time | Timestamps in ISO-8601 with an explicit offset in `orchestrator.log`, `status` and `progress`. Today they are UTC without a zone marker. | Integrated (891468f). UTC with `Z`. Legacy timestamps without a zone are read as UTC. Tests include [test_c40_timestamps.py](../tests/test_c40_timestamps.py). |
| C44 | review | The review/gate prompt must include the coder's task report: evidence given only in the report is invisible to the gate. | Integrated (4313b73). Includes the configured report excerpt for the candidate SHA. Tests include [test_c44_coder_report.py](../tests/test_c44_coder_report.py). |
| C50 | quota | A reset given as "try again at 3:00 PM" was parsed as the next day when the retry landed just after it, which blocked the coder for hours on a quota that had already reset. | Integrated (40178f9, 22f771a, 440efeb). Rounded resets covered across midnight and New Year. See [original review](reviews/REVIEW-C50-40178f9.md). Native release review pending. Tests include [test_quota_reset_c50.py](../tests/test_quota_reset_c50.py), [test_rc85_review_fixes.py](../tests/test_rc85_review_fixes.py). |
| C51 | quota | Read real limits. Codex: the `rate_limits` field in `~/.codex/sessions/**/*.jsonl` (primary 5 h and secondary weekly, `used_percent`, `resets_at` epoch). Claude: `claude -p "/usage" --output-format json` (session and week % used, reset time; no cost). Show both in `status`, retry 60 s after the exact reset, and don't start a long develop step below a threshold. | Integrated (c8fa150, 1a7fcd8). Provider usage in status, exact reset + 60 s and optional development threshold. Falls back to error parsing and backoff. Tests include [test_c51_limits.py](../tests/test_c51_limits.py). |
| C52 | tasks | Add `task redevelop <T> --reason --as`. After a task mandate (`tasks/*.md`) changes, the command sends the task back to develop. Today suspend/reactivate resumes the queued step, so the stale candidate gets validated (one wasted cycle). | Integrated (c92de1c). Signed operator request returns eligible tasks to development and requires fresh validation and review. Tests include [test_c52_redevelop.py](../tests/test_c52_redevelop.py). |
| C53 | validation | Failed-first fast-fail: when the previous validation of a task had failing tests, the next one runs those tests first. If any fails again, abort the rest of the suite and return to develop with that log. If all pass, run the full suite from the start (this pass does not replace the full run). It counts as a normal attempt under C30. Needs persistent test IDs and a selectable suite. | Integrated (7b11f65). Failed-first retry and isolated parallel execution for [named suites](RC8-TEST-SUITES.md). Opaque commands still require conversion for selective retries. Tests include [test_failed_first_rc8.py](../tests/test_failed_first_rc8.py). |

## R99 — rc8 integration check

The table covers `develop/rc8` through `d48546d`, including the rc8.5 baseline
(`440efeb`). Integration does not imply deployment or native Windows sign-off.

Removed both rc7 workarounds from `tools/interim/`. [C38](RC8-C38.md) replaces
`tests_live.py` with an engine-owned aggregate updated when each step ends.
Stop any external writer before switching to rc8. [C51](RC8-C51.md) replaces
`quota_guard.py` with provider-aware scheduling. When telemetry is unavailable,
the engine parses provider errors and uses the configured backoff as needed.
This repository cleanup leaves existing installations untouched.

Linux verification on 19 Dec 2026 with `python3 -B -m unittest discover -s tests -v`
found 249 tests. 247 passed and two Windows-only tests were skipped (named Job
recovery and NTFS read-only cleanup). No tests or timeouts changed in R99.

## R87 — rc8.7 review follow-up

| ID | Status | Change |
|---|---|---|
| RC87-C01 | Implemented | Shared Bash resolution, resolved path on probe failure, simulated Windows coverage |
| RC87-C02 | Implemented | One warning deadline per uninterrupted wait |
| RC87-C03 | Implemented | Deferred application and dispatch events, explicit conflict response |
| RC87-C04 | Implemented | Mocked default usage request and Python path exclusions |
| RC86-C08 | Implemented | Startup and reload checks with rc7 compatibility coverage |
| RC86-C12 | Documented | Upgrade notes for logs, configuration and Windows service PATH |

See [R87](RC8-R87.md) for verification and native Windows limitations.
