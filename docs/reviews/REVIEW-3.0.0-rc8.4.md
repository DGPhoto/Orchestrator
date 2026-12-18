## Independent review — Orchestrator 3.0.0-rc8.4

**Reviewed SHA:** `7b11f6532e411c562c64dbdba709b4e73b45da21` (`develop/rc8`), compared against the published engine `3198ff7` (`engine/3.0.0-rc7`) and the reviewed rc8.1 `782263a`.
**Commits in scope above `8aa70ba`:** `40178f9` (C50, authored by Claude), `22f771a` (rc8.3, ChatGPT), `7b11f65` (rc8.4, ChatGPT).
**Reviewer:** Claude. Read-only review of `22f771a` and `7b11f65`. **`40178f9` is my own code and is not independently reviewed here** (see P1).
**Verdict: CHANGES REQUIRED.** No functional blocker found in the code. A Windows performance regression (R1) is confirmed by measurement and must be fixed before an `engine/*` tag. **Install decision: BLOCK** — do not publish `engine/3.0.0-rc8` from this SHA; never update an engine while a production run is active.

### Evidence

| Check | Result |
| --- | --- |
| `compileall` orchestrator, supervisor_runtime, tests, tools — Linux (Python 3.13) | OK |
| Full suite, exact SHA, Linux | **193 run: OK, 1 skipped** (536 s) |
| Replay of 11 real `pnpm verify` failure logs (Windows, lifecycle markers on stderr) through `observe` + `record_failure` | Identical to rc8.1: stage progression biome → typecheck → test → db:evidence recognised, stagnation reset on each advance. No regression. |
| Real quota response of the 10 December incident (anonymised) | Reset still 17:50Z (unchanged) |
| `test_h3_threaded_end_to_end_with_parallel_workers`, **native Windows**, 10 repetitions each (`ripeti-h3`, operator's PC) | **rc8.1 `782263a`: 9/10 FAIL (92–95 s)**; **rc7 `3198ff7`: 1/10 FAIL (60–75 s)**. Linux: 12/12 PASS. |
| Native Windows full suite / e2e for rc8.4 | **Not run** (see Not covered) |

### Findings

### RC84-C01 — rc8 validation path is ~30 % slower than rc7 on native Windows

- **severity:** DEFECT
- **confidence:** CERTAIN (measurement); cause LIKELY
- **claim:** Since rc8 the 4-task / 2-worker threaded end-to-end test no longer completes within its 90 s budget on native Windows; rc7 completes it with margin on the same host and Python.
- **evidence:** rc8.1 runs ended at 92–95 s with tasks still `VALIDATING`, `REVIEWING` or `INTEGRATING` (progressing, not stuck), e.g. `{'T1': 'DONE', 'T2': 'DONE', 'T3': 'VALIDATING', 'T4': 'DONE'}`; one run passed at 70 s. rc7 control on the same host in the same session: 9/10 PASS at 60–75 s. The delta rc7→rc8 does not touch scheduling.
- **likely cause:** per validation step, `script_profile()` is evaluated twice (before and after the step) and `resolve_command`/executable resolution walks PATH × PATHEXT on Windows; `observe()` then scans complete outputs. Unverified on Windows — needs a profile.
- **verify:** on native Windows, from `tests/`: `python -m cProfile -s cumtime -m unittest test_review_fixes.Concurrency.test_h3_threaded_end_to_end_with_parallel_workers` on rc7 and rc8; compare cumulative time in `validation_progress`/`procs.resolve_command`. Then 10 repetitions each.
- **impact:** slower validation for every task on Windows instances; a red test in the release suite.
- **proposed fix:** compute the profile once per step (cache by command + cwd + `package.json` mtime), avoid repeated executable resolution, and bring the Windows duration back to rc7 levels. **Do not raise the test's time budget.**

### RC84-C02 — per-case cleanup is not robust to read-only files on Windows (opt-in `test_suite` only)

- **severity:** DEFECT (only when a `test_suite` step is configured and run on Windows)
- **confidence:** LIKELY
- **claim:** `testsuite._case` and `run_suite` remove work, tmp and snapshot directories with plain `shutil.rmtree`. On Windows, deleting a read-only file raises `PermissionError`; the case is then marked incomplete (`exit=-1`), i.e. a failed test caused by cleanup.
- **evidence:** the same failure mode hit the reviewer's own Windows e2e harness on rc8.1 (`PermissionError: [WinError 5] Access is denied: ...\app.git\objects\...`) when removing a tree containing Git objects. Not reproducible on the Linux review host (root ignores permission bits).
- **verify:** on native Windows, configure a `test_suite` case whose command runs `git init` and one commit inside its work copy; expect the case to be reported incomplete before the fix.
- **impact:** spurious red tests and stagnation for any case that creates read-only files (Git repositories, some package caches).
- **proposed fix:** `rmtree(..., onexc=...)` (Python ≥ 3.12; `onerror` for older) that clears the read-only attribute and retries once; add a Windows-guarded regression.

### RC84-C03 — Bash summary progress is count-based (informative)

- **severity:** OPEN
- **confidence:** CERTAIN
- **claim:** C30 credits progress when `FAIL` strictly decreases with `total` and `passed` not decreasing; test identity is not tracked, so replacing a failing check with a trivially passing one would earn credit.
- **evidence:** `validation_progress.smaller()` for `bash_summary`.
- **verify:** none — design observation.
- **impact:** bounded by the monotone high-water mark; never promotes; at most extra attempts.
- **proposed fix:** none required; documented as count-only evidence.

### RC84-C04 — C50 entered `develop/rc8` without the agreed independent review

- **severity:** PROCESS
- **confidence:** CERTAIN
- **claim:** `40178f9` was written by Claude at the operator's request with the agreement that a separate Claude session would review it; no such review is recorded, and `22f771a` builds on it.
- **evidence:** no review record for `40178f9`; this reviewer is its author.
- **verify:** none — process record.
- **impact:** the parser change that decides quota waits lacks an independent check.
- **proposed fix:** independent review of `40178f9` + the C50 part of `22f771a` by a session that did not author it. The rc8.3 extension (previous day/year candidates, DST guard widened to the grace window, parser v5, two regressions) was reviewed here: correct.

### Code review notes (no issues found)

- **rc8.4 failed-first:** a focused run never satisfies `validation_ok` (`focused` rejected, `test_suite` requires all configured cases complete and in configured order); a green focused run is always followed by the full sequence; the retry list is scoped to mandate + base; focused runs get no outer-step credit, only metric credit against the high-water mark. Legacy `command` steps are unchanged (no `failed_test_retry` is ever set for them).
- **rc8.4 snapshot/isolation:** `.git` excluded; absolute, dangling, external or `.git` links and Windows reparse points fail closed; no hard links; process-registry context copied into each worker; parallelism bounded by `parallelism` (1–32); exclusive cases act as barriers; results kept in configured order. Documentation states that it is not a sandbox, that setup belongs in pre-steps or the case command, and that large trees are expensive to copy.
- **rc8.3 C30:** one complete summary per channel; contradictory, partial or `0 FAIL` summaries yield no metric.

### Not covered

- Native Windows full suite and e2e for `7b11f65` (only the rc8.1 `test_h3` repetition was measured on Windows).
- `test_suite` on native Windows with real processes (C02 not reproduced).
- Linux e2e lifecycle harness for `7b11f65`: phases A–C passed; the run was interrupted before completion.
- Independent review of `40178f9` (C04).
