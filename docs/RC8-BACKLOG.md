# RC8 — backlog from BRIC Release 35 operations on rc7

These are engine changes requested while running a real multi-task release (BRIC Archive 34R2rc35)
on 3.0.0-rc7, 12–13 Dec 2026. The IDs are findings in the BRIC repository's
`review/FINDINGS_INDEX.md`, which holds the evidence and the status. Each item is to be implemented
with tests on this branch. **rc8 is not installed on a running instance until that instance's release
is closed.**

| ID | Area | Requirement | Status on `develop/rc8` |
|---|---|---|---|
| C30 | escalation | Progress-aware validation retries. A red result that improves on the previous best is progress, not a failure. Persistent counters; at most 3 consecutive attempts without progress, **no absolute attempt cap** while verified progress continues (David, 18 Dec 2026; supersedes the earlier 8-attempt proposal). Escalate to the reviewer first, the operator last. | Bash summary and monotone stagnation implemented; reviewer-first diagnostic escalation remains open. See `RC8-VALIDATION.md`. |
| C37 | config | Reload `project.json` without restarting the engine: validate it like `plan apply`, apply it between steps, log the change. | open |
| C38 | logs | Keep one log per validation step, and also append every step to a single stable aggregate file. | open; interim `tools/interim/tests_live.py` |
| C39 | regate | A `DONE` with no changes on a SHA that is already green and approved must not trigger re-validation and a new gate. | open |
| C40 | time | Timestamps in ISO-8601 with an explicit offset in `orchestrator.log`, `status` and `progress`. Today they are UTC without a zone marker. | open |
| C44 | review | The review/gate prompt must include the coder's task report: evidence given only in the report is invisible to the gate. | open |
| C50 | quota | A reset given as "try again at 3:00 PM" was parsed as the next day when the retry landed just after it, which blocked the coder for hours on a quota that had already reset. | Implemented in C50 development revision, including midnight/year-boundary regression fixes; independent C50 original review recorded in `reviews/REVIEW-C50-40178f9.md`; native release review pending. C51 exact provider data remains separate. |
| C51 | quota | Read real limits. Codex: the `rate_limits` field in `~/.codex/sessions/**/*.jsonl` (primary 5 h and secondary weekly, `used_percent`, `resets_at` epoch). Claude: `claude -p "/usage" --output-format json` (session and week % used, reset time; no cost). Show both in `status`, retry 60 s after the exact reset, and don't start a long develop step below a threshold. | open; interim `tools/interim/quota_guard.py` |
| C52 | tasks | Add `task redevelop <T> --reason --as`. After a task mandate (`tasks/*.md`) changes, the command sends the task back to develop. Today suspend/reactivate resumes the queued step, so the stale candidate gets validated (one wasted cycle). | open |
| C53 | validation | Failed-first fast-fail: when the previous validation of a task had failing tests, the next one runs those tests first. If any fails again, abort the rest of the suite and return to develop with that log. If all pass, run the full suite from the start (this pass does not replace the full run). It counts as a normal attempt under C30. Needs persistent test IDs and a selectable suite. | Implemented for explicitly named `test_suite` steps, with bounded parallelism and per-case isolated work copies; conversion/adapters for opaque legacy commands remain open. See `RC8-TEST-SUITES.md`. |

## Interim tools (reference implementations)

`tools/interim/` holds the instance-side workarounds used on rc7, copied as they ran. Their paths and
operator name are instance-specific. They are not part of the engine and should be removed once C38
and C51 are implemented.

- `quota_guard.py` polls `services` every 60 s. On a quota wait, it reads the exact reset (Codex session
  `rate_limits`, Claude `/usage`) and runs `service retry` 60 s after it; otherwise it retries every 15 min.
- `tests_live.py` follows the per-step validation logs into a single `logs/tests-live.log`.
