## Independent review — Orchestrator 3.0.0-rc8.7 (R86 delta)

**Reviewed SHA:** `20bc5c48b6ace3bc94a6f3054c8f02f6bddedd44` (`develop/rc8` head), against the reviewed baseline
`767291d51f750c626f59e7e2f4af2ebfa3d3aed0` (rc8.6, see `REVIEW-3.0.0-rc8.6.md`).
**Scope:** R86 (`7014e4d`, `20bc5c4`; 12 files, +477/−19): fixes claimed for RC86-C01..C04, plus a Bash check for native Windows.
**Reviewer:** Claude, independent. I did not write the reviewed code. My own measurements were taken on Linux/WSL2 with Python 3.12.3.
The operator ran the native Windows results below. They are labelled **operator-measured**. I did not reproduce them.

**Verdict: ACCEPTED WITH CONDITIONS.** All four claimed fixes are measured as fixed. The original rc8.6 probes give
the defect on `767291d` and the correct behaviour on `20bc5c4`. The new regression tests fail on the old engine
(9 of 12; the other 3 test the test harness only). The full Linux suite is green and hermetic (0 provider-CLI
invocations). The native Windows suite is green (operator-measured). I found one new test-gate defect.
RC87-C01: on Windows the Bash pipeline test can stay skipped even after the operator applies the R86 remedy. It
does not affect engine behaviour.

**Tag/install decision: TAG ALLOWED** for `engine/3.0.0-rc8` at exactly `20bc5c4`. The operator creates the tag;
the reviewer does not. **INSTALL only when all of the following hold:**
1. **No production run is active.** Never install or update an engine while a production run is active. A live
   rc7 instance was running on the review host during this review. I did not touch it.
2. RC86-C09 pre-install check: the production `project.json` (a copy) loads with the `20bc5c4` tree.
3. On Windows, if validation uses `bash`, Git Bash comes before the WSL launcher in the service's `PATH`, and
   `status` shows no "lanciatore WSL" warning.

### Gate results

| Gate | Result |
| --- | --- |
| Chain of custody `767291d..20bc5c4` | 2 commits (`7014e4d`, `20bc5c4`), 12 files. The delta matches `docs/RC8-R86.md` and the CHANGELOG. Engine files: `cli.py`, `pipeline.py`, `reports.py`, `service.py`, `validation.py`. |
| Test weakening `git diff 767291d 20bc5c4 -- tests` | No test deleted, no assertion removed, no timeout raised. `test_56` keeps its assertion and gains the >5 h case. The Bash pipeline skip condition changed from "bash missing" to "probe fails" (stricter; see RC87-C01). `helpers.py` adds a temporary HOME, an audit guard and a `read_limits` fixture (RC87-C04). New file `test_r86_review.py` (12 tests). |
| New tests against old engine (`767291d` with the new `helpers.py` and `test_r86_review.py` copied in) | **9 of 12 fail or error** (`test_deferred_review`, `test_recover_pending_without_inbox`, the four `test_pending_*` journal tests, `test_pending_reload`, `test_wsl_log_and_status`, `test_resolution`). Passing: `test_guard`, `test_bash_probe`, `test_reset_and_backoff`, which are test-only. |
| RC86-C01 probe (clock moved to 4 local times × 3 time zones) | old: FAIL at 06:00, 14:00 and 23:30, OK at 02:00. new: **OK at all 12 combinations**. |
| RC86-C02 probe (logging fake `claude`/`codex` first on `PATH`, temporary HOME, audit hook in every Python process via `sitecustomize`) | Full suite at new: **0 fake-CLI invocations, 0 opens/scans under the real home**. Quota modules at old, same hour: **3** `claude -p /usage` invocations. |
| RC86-C02 guard mutation (isolation fixtures removed from a copy of the new tree) | Guard **fires**: 2 tests FAIL with `AssertionError: CLI provider reale: …/claude`, 0 invocations reach the fake. |
| RC86-C03 probe `p3_redevelop_race.py` | old: integrated, request refused "in integrazione". new: **back to develop**, 2 code + 2 review prompts, request processed OK. |
| RC86-C04 probe `p5_reload_drain_visibility.py` | old: 0 events, no mention. new: **1 `config_reload_pending` event**, message in state/reports. |
| RC86-C04 detail probe `p5b` | Warning once at ≥300 s, list of jobs updated when a job ends, revert to the running config clears the pending state, drain applies the edit and clears status. Residual in RC87-C02. |
| Full suite Linux, hermetic, exact tree `20bc5c4` | **Ran 261 tests in 862.7 s, OK (skipped=2, Windows-only).** Wall clock 863 s. Start 18:46 UTC (a time when `test_56` fails on `767291d`). |
| Native Windows full suite `20bc5c4` (**operator-measured**) | Ran 261 tests in 1794 s, **OK (skipped=5)**: Bash pipeline (probe failed, WSL launcher), symlink privilege, 3 Linux-only. `test_56` OK, all `test_r86_review` OK, H3 OK. |
| Native Windows full suite `767291d` (**operator-measured**) | 249 run, FAILED (failures=2, skipped=4), 1885 s: `test_56` (RC86-C01). The Bash pipeline test failed identically on the rc8.5 control (`440efeb`). `bash` was the WSL launcher and `$(...)` expanded to empty, so it is environmental and not an rc8 regression. |

### Status of carried items

| ID | Status | Basis |
| --- | --- | --- |
| RC86-C01 | **FIXED-20bc5c4** | Measured: 12/12 clock/time-zone combinations green. The old test fails at 3 of 4 hours. The test now asserts both cases: <5 h gives `reset_at` and +10 h gives `None`. `test_reset_and_backoff` asserts exact values at 6 hours and the backoff. |
| RC86-C02 | **FIXED-20bc5c4** | Measured: 0 invocations and 0 real-home reads in the full suite. The guard was shown to fail under mutation. Note RC87-C04. |
| RC86-C03 | **FIXED-20bc5c4** | Measured with the original probe. Restart, publish, refresh and integration journals are covered by new tests, which fail on old. Notes in RC87-C03. |
| RC86-C04 | **FIXED-20bc5c4** | Measured: event once per digest, status/PROGRESS.md/heartbeat line, one warning after the delay. Residual RC87-C02. |
| RC86-C05 | OPEN (DOC) | Unchanged. `RC8-C37.md` still does not document gate invalidation. |
| RC86-C06 | OPEN (HYGIENE) | Unchanged. |
| RC86-C07 | OPEN | Not run on the target host. The operator results do not include the real `/usage` check. |
| RC86-C08 | OPEN (HYGIENE) | Unchanged. Slightly widened: the new `monitoring.config_reload_warn_seconds` is not validated either (invalid values silently become 300). |
| RC86-C09 | OPEN | Mandatory pre-install check (condition 2 above). |
| RC86-C10 | OPEN (HYGIENE) | Unchanged. |
| RC86-C11 | OPEN (HYGIENE) | Unchanged (`_write_step` lock loop untouched). |
| RC86-C12 | OPEN (DOC) | CHANGELOG still has no upgrade note for the log line format. |
| RC86-C13 | OPEN (HYGIENE) | Unchanged. |
| RC86-C14 | PARTIAL | Native suite green (operator-measured), which covers the unit tests of C51/C38/C37/C52/C30B on Windows. Still not reported: real `claude` usage command and timing (RC86-C07), reader-held `tests-live.log` rotation, and an editor's atomic save under C37. |
| RC84-C01 | **CLOSED (operator-measured)** | The native H3 regression was not reproduced. On the loaded host: rc7 5/10 pass with median 87.99 s, rc8@767291d 8/10 with median 78.23 s; paired rc8−rc7 ≈ −2.6 s. On the quieter host: rc7 6/6 with median 51.95 s, rc8@20bc5c4 6/6 with median 54.00 s; paired diff ≈ +2.4 s, and the sign varies. The remaining margin risk is RC87-C05. |
| RC84-C02 | **FIXED natively (operator-measured)** | `test_native_readonly_input_and_generated_files` OK on native Windows. Not reviewer-measured. |
| RC83-C01 | FIXED-767291d | Unchanged by R86 (not re-measured; `quota_reset` untouched by the diff). |
| RC83-C02 | OPEN, narrowed | Operator-measured: `test_dst_gap_overlap_do_not_guess` runs (not skipped) and passes on a host with `tzdata`. This still depends on `tzdata` being present on each deployment host. |

### New findings

### RC87-C01 — on Windows, `probe_bash()` launches bare `bash` and can pick the WSL launcher whatever the `PATH` order

- **severity:** DEFECT (test gate coverage on Windows; engine unaffected)
- **confidence:** LIKELY. Reasoned from the code and from the documented `CreateProcess` search order. Not run on Windows.
- **claim:** `tests/helpers.probe_bash()` calls `subprocess.run(['bash', ...])` without resolving the name. On Windows,
  Python passes the unqualified name to `CreateProcess`. `CreateProcess` searches the application directory,
  the current directory and **System32** before `PATH`. On any host with WSL installed, the probe therefore runs
  `System32\bash.exe` even after the operator prepends Git Bash as `docs/RC8-R86.md` instructs. The engine, by
  contrast, resolves through `shutil.which` (`procs.resolve_command`), which follows `PATH`. `bash_warning` does the
  same. After the remedy, the engine uses Git Bash and shows no warning, but the test stays skipped
  ("sonda fallita"). The PowerShell check in the doc (`bash -c 'n=$(echo 3); echo "[$n]"'`) uses PowerShell's `PATH`
  lookup. It prints `[3]` and suggests that the test will now run.
- **evidence:** `helpers.py`: `subprocess.run(['bash', '-c', 'n=$(echo 3); read -r v < probe.txt; echo "[$n][$v]"'], cwd=cwd, ...)`.
  `procs.py:345`: `exe = shutil.which(args[0])`. Operator: the 20bc5c4 native run skipped the test with exactly that reason.
- **verify (native Windows, Git Bash prepended to `PATH` in that session):**
  `py -3 -c "import shutil,subprocess; print(shutil.which('bash')); print(subprocess.run(['bash','-c','uname -s'],capture_output=True,text=True).stdout)"`.
  If the first line is Git Bash and the second prints `Linux`, the finding is confirmed. Then run
  `cd tests; py -3 -c "from helpers import probe_bash; print(probe_bash())"` (expect `False` if confirmed).
- **impact:** on WSL-equipped Windows hosts, the only end-to-end test of the Bash validation path can never run
  natively. A green Windows suite then says nothing about that path.
- **proposed fix:** in `probe_bash()`, resolve with `shutil.which('bash')` (or `procs.resolve_command`) and pass the
  absolute path, so that the test and the engine choose the same executable. Optionally print the resolved path
  in the skip reason.

### RC87-C02 — reload warning timer restarts on every new digest

- **severity:** HYGIENE
- **confidence:** CERTAIN
- **claim:** `config_reload_warning` is computed from `since` of the *current* digest. Each new edit while jobs
  run resets `since` and `warned`. Dispatch has been suspended since the first edit, but the warning (and the
  "AVVISO:" prefix) is delayed or removed by later edits.
- **evidence (probe p5b, default 300 s):**
  ```
  A after 7 ticks/420s: events=[('config_reload_pending','INFO'), ('config_reload_warning','WARN')] hb=AVVISO: ricarica ... T1 (develop), T2 (review)
  B: events=[..., ('config_reload_pending','INFO')] hb=ricarica di project.json in attesa di: T1 (develop)   # AVVISO gone
  ```
- **verify:** `python3 p5b_reload_pending_detail.py <tree>` (Appendix A).
- **impact:** small. An operator who keeps adjusting the file while waiting gets no warning. The pending line is
  still visible.
- **proposed fix:** keep the first `since` while a reload is pending (reset only when the pending state clears).
  Validate `config_reload_warn_seconds` at load time (joins RC86-C08).

### RC87-C03 — deferred redevelop: application is silent, and a second deferred reason is discarded

- **severity:** HYGIENE
- **confidence:** CERTAIN for the events (measured). LIKELY for the second reason (code reading).
- **claim:** (a) when `reap()` applies `redevelop_pending`, it logs no event. The operator sees only the later inbox
  retry (`operator_command`, "rimesso in sviluppo"), which re-runs `_reset_development` on the already-reset task.
  The re-run is idempotent: the probe shows the reason appears once in `feedback`. (b) A second `task redevelop`
  while one is deferred returns `{'ok': True, 'deferred': True}`, but `setdefault` keeps the first reason, `by`
  and `at`. (c) In `dispatch()`, a refused `cmd_redevelop` for a pending task leads to `continue` with no log.
  Today the only reachable refusal is `processi da riconciliare`, which is transient.
- **evidence (probe p3b on 20bc5c4):**
  ```
  tick 0: step=develop pending=False last=True feedback_mentions=1 jobs=['develop'] inbox=0
  redevelop events: ['operator_command']
  ```
- **proposed fix:** log `redevelop_applied` in `reap()`. Return the existing pending reason (or refuse) on a
  second deferred request. Log once when a pending task is skipped in dispatch.

### RC87-C04 — test isolation: global `read_limits` fixture and the home rule of the audit guard

- **severity:** HYGIENE
- **confidence:** LIKELY (code reading). The venv/user-site part is ASSUMED, not reproduced.
- **claim:** (a) `helpers.py` replaces `base.read_limits` for the whole process. Any adapter config with `command`
  and no `quota` gets `{}`. Env-based tests can therefore no longer observe the production default (a real
  `/usage` call for `claude-code` agents without `quota`). Only the mocked tests in `test_c51_limits.py` cover that
  path. (b) The guard raises on any `open` under the real home outside the repo, the temp dir and
  `sys.base_prefix`. A lazy import from a virtualenv or a user site directory under the home (e.g. Windows
  `%APPDATA%\Python`) would fail the test that triggers it. The native run was green, so this did not happen on
  the operator's host.
- **proposed fix:** (a) patch per test class, or assert in one test that an agent without `quota` *would* call the
  default command (mocked). (b) Also exclude `sys.prefix` and `site.getusersitepackages()`.

### RC87-C05 — H3 native Windows timing margin

- **severity:** OPEN → proposed **ACCEPTED-RISK**
- **confidence:** CERTAIN that the operator measured it. Not reviewer-measured.
- **claim:** native H3 takes 50–95 s against a 90 s limit, depending on host load. rc7 behaves the same (loaded
  host: rc7 5/10 pass, rc8 8–9/10). A red H3 on a loaded Windows host is therefore not evidence of an rc8
  regression.
- **proposed handling:** do not raise the timeout. Run gate suites on a quiet host. Treat a single H3 timeout as
  "rerun on a quiet host" and not as a block, provided rc7 is checked as a control on the same host.

### What is good

- **RC86-C03 is fixed at the root.** The intent is persisted (`redevelop_pending` with reason, operator and UTC time).
  Worker checkpoints cannot overwrite it (`save_task` merges under the store lock). It is applied in `reap()` before
  the next step is saved, and again by `dispatch()` after a restart. Interrupted publish, refresh and integration
  journals are reconciled first, and a completed push is respected (`DONE` + `redevelop_superseded`), so history is
  never rewritten. The tests cover each journal case and fail on the old engine.
- **RC86-C04** gives an operator a clear answer ("ricarica di project.json in attesa di: T1 (develop)") in all
  three places, with no event spam. A rejected edit or a revert to the running config resumes dispatch at once.
  Persisted pending state is cleared on restart.
- **RC86-C02 isolation works in both directions**: the suite no longer touches the provider CLIs or the real home,
  and the guard turns an accidental invocation into a test failure. A side benefit is that the suite no longer
  depends on the operator's global Git config.
- **RC86-C01** was fixed in the test, not by weakening it. The >5 h case is now asserted explicitly.
- The Bash warning is passive: command and `PATH` are left unchanged, and Linux is unaffected (`bash_warning` returns
  `None` off `win32`, as measured).
- No scope creep beyond the four findings and the Bash check. The Git journal handling in `pipeline.py` is
  needed for crash consistency of RC86-C03.

### Not covered

- No reviewer-run native Windows test. All Windows results are operator-measured. The Windows branch of
  `bash_warning`/`probe_bash` was simulated by patching `sys.platform`/`shutil.which` and by reasoning (RC87-C01).
- RC86-C07 (real `/usage` output and cost), C38 rotation under a reader holding the file, C37 editor atomic save:
  still unmeasured.
- Live upgrade of a real instance state, and the RC86-C09 load check on the production `project.json`.
- Clock faking for RC86-C01 shifted `time.time` in-process. It did not use libfaketime (not installed); child
  processes were not shifted. The test itself now uses `FakeClock`, so this is sufficient for the test.
- The real-home audit covers Python processes only (via `sitecustomize`). Non-Python children (`git`, `sh`) were not
  traced (no `strace` on the host). Provider CLIs were covered by the fake binaries.

### Appendix A — reviewer probes (scratch, not committed)

Each takes the path of the tree under test and uses `tests/helpers.Env`. They ran with fake `claude`/`codex` first
on `PATH` (each appends its argv to a log and exits 1), and with `HOME` set to an empty temporary directory.

- `p3_redevelop_race.py`, `p5_reload_drain_visibility.py` — unchanged from rc8.6 Appendix A.
- `p3b_redevelop_detail.py` — p3, printing `redevelop_pending`, `last_redevelop`, the number of times the reason
  appears in `feedback`, and the inbox size per tick, plus redevelop events.
- `p5b_reload_pending_detail.py` — two running jobs; edit A for 7×60 s; one job ends; edit B; back to A; revert to
  the running config; B; drain. Prints events, the heartbeat message and the PROGRESS.md line after each step.
- `p6_test56_clock.py <tree> HH:MM <test ids>` — shifts `time.time` so that local time starts at HH:MM today,
  then runs the named tests. Driven under `TZ=Europe/Copenhagen|UTC|America/New_York` for 02:00, 06:00, 14:00, 23:30.
- `sitecustomize.py` (put on `PYTHONPATH`) — adds an audit hook that logs `subprocess.Popen` of `claude`/`codex`
  and every `open`/`os.scandir`/`os.listdir` under the real home to a log file. It logs and never raises. It was
  shown to work: the synthetic events of `test_guard` appear in its log, and they are its only entries.
- Guard mutation: copy of the new tree with `base.read_limits = _fixture_limits`, the default
  `sessions_dir`/`usage_command` in `helpers.agent()` and `test_56`'s `usage_command: []` removed. Then run the
  11 quota-related modules.

Measurement notes: the old-engine run of the new tests used a copy of `767291d` with the new `helpers.py` and
`test_r86_review.py`. The `bash_warning` import was guarded so that the module could load. No other change was made.
