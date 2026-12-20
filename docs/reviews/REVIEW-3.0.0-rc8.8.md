## Independent review — Orchestrator 3.0.0-rc8.8 (R87 + R88 delta)

**Reviewed SHA:** `f9bae2c1825870cf660c6bc7cc5e6fb773b60c99` (`develop/rc8` head), against the reviewed baseline
`20bc5c48b6ace3bc94a6f3054c8f02f6bddedd44` (rc8.7, see `REVIEW-3.0.0-rc8.7.md`).
**Scope:** R87 (`7f7adc6`) and R88 (`f9bae2c`). 14 files, +470/−27. Claimed fixes: RC87-C01..C04, RC86-C08,
RC86-C12 (R87) and RC86-C09 compatibility (R88).
**Reviewer:** Claude, independent. I did not write the reviewed code. My measurements were taken on Linux/WSL2 with
Python 3.12.3 and jsonschema 4.10.3. The earlier probe directories had been lost, so I rewrote the probes
(Appendix A). They reproduce the rc8.7 p5b and p3b scenarios.

**Verdict: ACCEPTED WITH CONDITIONS.** All seven claims are fixed. For each one, my own probe shows the old
behaviour on `20bc5c4` and the corrected behaviour on `f9bae2c`. Eight of the new or changed regression tests fail
on the old engine. The test changes stay within the operator's authorisation, plus one equivalent change to a
helper fixture that the new validation requires. I found no weakened test. The full Linux suite is green and
hermetic, with 0 provider-CLI invocations. Runtime semantics for the rc7 "disabled" values match rc7 exactly.
I found three new low-severity items: one test-gate hygiene item and two documentation items. None of them
blocks.

**Tag/install decision: TAG ALLOWED** for `engine/3.0.0-rc8` at exactly `f9bae2c1825870cf660c6bc7cc5e6fb773b60c99`,
**after conditions 1–3 below are met.** The operator creates the tag. The reviewer does not.
**Creating the `engine/*` tag is effectively the install:** the rc7 parent supervisor polls hourly and activates
the release automatically within about an hour. The install conditions therefore apply at the moment the tag is
created:

1. **No production run is active** when the tag is created and until the supervisor has activated it. Never
   install or update an engine while a production run is active. If that cannot be guaranteed for the next hour,
   do not create the tag yet.
2. **Native Windows gate green (operator-measured, pending).** The full suite at `7f7adc6` (running now) must be
   green. The R88 delta was not run natively, so also run
   `py -3 -B -m unittest discover -s tests -p "test_r8[678]_*.py" -v` and `test_bash_progress_rc8.py` at `f9bae2c`.
   With Git Bash first in `PATH`, `BashPipelineTests` should now **run** instead of skipping (the RC87-C01 native check).
3. **RC86-C09/RC88-C02 pre-install check:** a *copy* of the production `project.json` loads with the `f9bae2c` tree:
   `python3 -c "from orchestrator.core.config import load_config; load_config(r'<copy-of-instance-dir>'); print('OK')"`.
   R88 restores the rc7 disabled values, but other values that rc7 tolerated are now refused (RC88-C02).
4. On Windows, if validation uses `bash`, Git Bash comes before the WSL launcher in the **service account's**
   `PATH`, and `status` shows no "lanciatore WSL" warning.

### Gate results

| Gate | Result |
| --- | --- |
| Chain of custody `20bc5c4..f9bae2c` | 2 commits (`7f7adc6` R87, `f9bae2c` R88), 14 files. Engine files: `config.py`, `service.py`, `validation.py`. Also `schemas/project.schema.json`, tests, docs and CHANGELOG. The R88 engine delta over R87 is limited to `_nonnegative`, the relaxed `alarm_after_hours`, `backoff_seconds` and `config_reload_warn_seconds` rules, and one `delay and` guard in `service.py`. |
| Test weakening `git diff 20bc5c4 f9bae2c -- tests` | Removed lines, complete list: (1) guard root list extended with `sys.prefix` and the user site (RC87-C04b). (2) `probe_bash` subprocess call replaced by the resolved command. (3) `helpers.agent()` `usage_command: []` replaced by `[python, -c, print("{}")]`; equivalent, because both yield no windows, and needed because `[]` is now rejected. (4) Static skip reason replaced by `probe_bash.reason` (authorised). (5) `test_pending_reload`: `assertFalse(warned)` changed to `assertTrue(warned)`, plus a new `since` equality assertion (authorised, and stricter). R88: `[]` and `0` removed from the rejection lists in `test_r87_review.py` (authorised). Nothing else removed. No skip added, no timeout raised. |
| New tests against old engine (`20bc5c4` copy with new `helpers.py`, `test_r86/r87/r88`) | **8 tests fail or error:** `test_reload_deadline_survives_edits`, `test_deferred_reason_and_application`, `test_dispatch_logs_refusal_once`, `test_invalid_start_and_reload` (27 subtests), `test_warning_uses_engine`, `test_pending_reload`, `test_rc7_start_pending_reload_and_retry`, `test_schema_and_validator_boundaries`. Passing on old: `test_rc7_and_valid_boundaries` (compatibility, so expected) and the 3 helper-only isolation tests. |
| R88 tests against R87 (`7f7adc6`) | Both `test_r88_compat` tests **error** on R87, because it rejects `0`/`[]`. R87 tests pass on R87. |
| RC87-C02 probe `p5c` (A for 240 s, then B, +70 s, then C, revert, D, drain; warn 300) | old: `since` reset to 240 at B and to 310 at C, never warned. new: **`since` stays 0 through B and C**, one `config_reload_warning` at 310 s, "AVVISO" kept. Revert clears the pending state, a new edit D starts a fresh `since`, and the drain applies D. |
| `config_reload_warn_seconds` 0 / −5 | old: 0 warns immediately, −5 is silently ignored. R87: both refused at start. **new: 0 never warns** (pending line still shown), −5 refused at start. |
| RC87-C03 probe `p3c` | old: second request "seconda" returns `deferred: True`, and the inbox retry later re-resets the task with "seconda" (feedback no longer mentions "prima"). There is no applied event. **new:** a different reason is refused ("redevelop già in attesa: prima"). The same reason from the same operator is idempotent (`deferred`, reason echoed). The same reason from a different operator is refused. There is one `redevelop_applied` per application. `redevelop_skipped` is logged **once** over 3 refused dispatches, then `redevelop_applied` follows. |
| RC87-C01 probe `p12` (fake `GitBash/bin/bash` and `Windows/System32/bash` wrappers, order swapped; `sys.platform` patched for `bash_warning`) | new: `probe_bash` runs the **absolute path resolved from `PATH`** (wrapper log confirms) and names it in the reason. `bash_warning` warns only when the System32 entry is first. On Linux, old `probe_bash` also follows `PATH`. The Windows `CreateProcess` difference cannot be reproduced here (native pending). The `.cmd` shim case is in RC88-C01. |
| RC86-C09 load probe `p9` (generic example and 20 variants; trees rc7, `20bc5c4`, `f9bae2c`) | `f9bae2c` **accepts**: example as is, no quota keys, `quota {}`, `alarm_after_hours` 0/null/0.5, `backoff_seconds` []/[60], warn 0, the combination, `sessions_dir ""`. **Rejects** (rc7 accepted all): `quota null`, `backoff_seconds null`, `[0]`, `alarm` −1/"6"/true, warn −1/true, `usage_command []`, `sessions_dir null`. See RC88-C02. |
| Runtime semantics probe `p10` (`Services.temporary`/`waiting_alarm`, rc7 vs new) | **Identical**: `[]` and `null` give 900 s each attempt; `[60,120]` gives 60,120,120…; default gives 900/1800/3600/7200; alarm 0/null never fires, 6 and 0.5 fire after 7 h. |
| Schema vs validator `p11` (46 boundary cases, Draft 2020-12) | **0 mismatches on JSON-representable values.** Only mismatches: `NaN`/`Infinity` (a non-standard JSON extension that Python accepts): the schema accepts them, the validator rejects them (stricter, harmless). The generic example is schema-valid. |
| `compileall` | OK |
| Full suite Linux, hermetic, exact tree `f9bae2c` | **Ran 272 tests in 612.5 s, OK (skipped=2).** Wall clock 681 s. Start 20:30 UTC. Fake `claude`/`codex` first on `PATH` (verified with `command -v`), temporary `HOME`. **0 fake-CLI invocations**; the logger was shown to record a manual call afterwards. `BashPipelineTests` runs (not skipped) on Linux. |
| Native Windows suite `7f7adc6` | **Pending, operator-measured** (running at the time of writing). |

### Status of carried items

| ID | Status | Basis |
| --- | --- | --- |
| RC87-C01 | **FIXED-f9bae2c (Linux-simulated); native confirmation pending** | `probe_bash` and `bash_warning` both use `procs.resolve_command`. The probe passes the absolute path and names it in the skip reason (`p12`). Whether `BashPipelineTests` now runs natively depends on the operator run. Residual: RC88-C01. |
| RC87-C02 | **FIXED-f9bae2c** | `p5c`: `since` is kept across edits, the warning fires once at the original deadline, and the revert/new-edit cycle is correct. |
| RC87-C03 | **FIXED-f9bae2c** | `p3c`: (a) `redevelop_applied` is emitted, (b) a conflicting second request is refused explicitly, (c) `redevelop_skipped` is logged once. Residual, unchanged and harmless: the original deferred inbox request still re-runs `_reset_development` after `reap()` applied it. It is idempotent (feedback mentions the reason once). |
| RC87-C04 | **FIXED-f9bae2c** | (a) `test_default_usage_without_quota` asserts the production default command with the real `read_limits`. (b) Guard excludes `sys.prefix` and the user site; covered by `test_python_paths_under_home`. Not reproduced with a real venv under a home directory. |
| RC87-C05 | ACCEPTED-RISK (proposed in rc8.7) | Unchanged. Rerun H3 on a quiet host with rc7 as a control. |
| RC86-C01 | FIXED-20bc5c4 | Unchanged; suite green at 20:30 UTC. |
| RC86-C02 | FIXED-20bc5c4 | Re-measured: 0 fake-CLI invocations at `f9bae2c`. |
| RC86-C03 | FIXED-20bc5c4 | Re-measured indirectly by `p3c` and the green suite. |
| RC86-C04 | FIXED-20bc5c4 | Residual RC87-C02 now fixed. |
| RC86-C05 | OPEN (DOC) | Unchanged. |
| RC86-C06 | OPEN (HYGIENE) | Unchanged. |
| RC86-C07 | OPEN | Real `/usage` output and cost still not measured on the target host. |
| RC86-C08 | **FIXED-f9bae2c** | `p9`/`p11`: all `quota.*` keys and `config_reload_warn_seconds` are validated at start. Reload rejection keeps the old config (`test_invalid_start_and_reload`, 27 subtests failing on old). |
| RC86-C09 | **PARTIAL** | The rc7 disabled values (alarm 0, backoff [], and warn 0, which is not an rc7 key, see RC88-C03) load and keep rc7 runtime semantics (`p9`, `p10`). The pre-install load check of the production file remains **mandatory** (condition 3, RC88-C02). |
| RC86-C10 | OPEN (HYGIENE) | Unchanged. |
| RC86-C11 | OPEN (HYGIENE) | Unchanged. |
| RC86-C12 | **FIXED-f9bae2c** | CHANGELOG "Upgrade notes" covers the log line format (ISO-8601 with `Z`/offset), the configuration checks, the disabled values and the Windows service `PATH`. |
| RC86-C13 | OPEN (HYGIENE) | Unchanged. |
| RC86-C14 | PARTIAL | Native suite for `7f7adc6` pending. C37 editor atomic save and C38 rotation under a reader are still not reported. |
| RC84-C01 | CLOSED (operator-measured, rc8.7) | Unchanged by this delta. |
| RC84-C02 | FIXED natively (operator-measured, rc8.7) | Unchanged by this delta. |
| RC83-C01 | FIXED-767291d | `services.py` is untouched by the delta (`p10` confirms backoff unchanged). |
| RC83-C02 | OPEN, narrowed | Unchanged. Still depends on `tzdata` on each host. |

### New findings

### RC88-C01 — `probe_bash()` turns a `.cmd`/`.bat` resolution into `<cwd>/cmd.exe`

- **severity:** HYGIENE (test gate on Windows only; fail-safe; engine unaffected)
- **confidence:** CERTAIN for the code path (simulated). Whether any real host resolves `bash` to a `.cmd`/`.bat`
  is ASSUMED to be rare.
- **claim:** on Windows, `resolve_command` rewrites a `.cmd`/`.bat` result to `['cmd.exe', '/d', '/c', …]`.
  `probe_bash()` then applies `os.path.abspath` to `command[0]`, which produces `<current dir>\cmd.exe`. The probe
  fails, the Bash pipeline test is skipped, and the reason names a non-existent `cmd.exe`. `bash_warning` also
  sees only `cmd.exe` and cannot tell whether the shim wraps the WSL launcher.
- **evidence (p12, `resolve_command` patched to the Windows shim result):**
  ```
  cmd-shim case -> False | argv0: <P>/cmd.exe | reason: Sonda fallita con <P>/cmd.exe (espansione $(...) e file relativo alla cwd)
  bash_warning cmd-shim -> None
  ```
- **verify:** `python3 p12_bash.py <tree>` (Appendix A).
- **impact:** no false pass is possible, because a broken probe can only skip. The skip reason misleads, and the
  Bash pipeline test stays uncovered on such a host.
- **proposed fix:** apply `abspath` only when `command[0]` is the `shutil.which` result. When the resolution is a
  shim, skip with an explicit reason ("bash risolto a uno shim .cmd/.bat: …") that names the shim path.

### RC88-C02 — values that rc7 tolerated, and pre-R87 "off" idioms, now refuse startup

- **severity:** DOC
- **confidence:** CERTAIN (measured with `p9` on rc7, `20bc5c4` and `f9bae2c`)
- **claim:** R88 restores `alarm_after_hours: 0`, `backoff_seconds: []` and `config_reload_warn_seconds: 0`. The
  following values still load on rc7 and `20bc5c4`, but now stop the engine from starting:
  - `quota: null`. rc7 code tolerated it through `or {}`; the rc7 schema already forbade it.
  - `backoff_seconds: null`. rc7 used 900 s; the rc7 schema already forbade it.
  - `backoff_seconds` with a `0` or negative entry. This was **valid in the rc7 schema**; rc7 retried after 1 s.
  - A negative `alarm_after_hours`. This was **valid in the rc7 schema**; rc7 alarmed at once.
  - Non-numeric or boolean values.
  - For rc8 pre-R87 configurations: `usage_command: []` and `sessions_dir: null`. The first was the test
    fixture's way to switch off the Claude usage call.

  `CHANGELOG` says "Invalid types and ranges now prevent startup". It does not list these cases.
  There is now no supported way to switch off the `claude -p /usage` call that the `claude-code` adapter makes on
  a quota error. `min_remaining_percent: 0` disables only the preventive check.
- **evidence:** `p9` output: `quota null … REJ agents.claude.quota: oggetto richiesto`, `backoff [0] … REJ`,
  `alarm -1 … REJ`, `usage_command [] … REJ`, `sessions_dir null … REJ`. All `OK` on `wt-rc7` and `wt-old`.
- **verify:** `python3 -I p9_compat.py <tree>` for each tree.
- **impact:** after the tag, the supervisor activates rc8 automatically. A production file with one of these values
  makes the new engine refuse to start. The rejection is deliberate and the message names the field, but the
  operator learns about it only at activation.
- **proposed fix:** list the refused rc7-tolerated values in the Upgrade notes. Keep the pre-install load check
  (condition 3). Optionally document or provide an explicit way to switch off the Claude usage call.

### RC88-C03 — R88 doc presents `config_reload_warn_seconds` as an rc7 setting; its `0` meaning changed

- **severity:** DOC
- **confidence:** CERTAIN
- **claim:** `docs/RC8-R88.md` is titled "Compatibilità della configurazione rc7" and lists
  `monitoring.config_reload_warn_seconds`. The key does not exist in rc7: there is no occurrence in the
  `engine/3.0.0-rc7` tree. It was introduced in R86. At `20bc5c4`, `0` meant "warn immediately" (measured with
  `p5c`); at `f9bae2c`, `0` disables the warning. No `engine/3.0.0-rc8` tag exists, so no deployed engine relies on
  the old meaning.
- **verify:** `git grep -c config_reload_warn_seconds engine/3.0.0-rc7` (no output); `p5c <tree> 0` on both trees.
- **impact:** small. A reader may think rc7 had this setting.
- **proposed fix:** in R88, label the warn key as "introduced in R86; 0 = disabled since R88".

### What is good

- **Each fix targets the reported root cause and is tested both ways.** The new tests fail on `20bc5c4` for every
  claimed behaviour (8 tests, 27 validation subtests). The R88 tests fail on R87, so the compatibility relaxation
  is pinned by tests.
- **Validation is strict where it matters and lenient where rc7 users depend on it.** Booleans, NaN and infinity
  are rejected. Zero is allowed only where it already meant "disabled". Rejected reloads keep the running config.
  The runtime code for back-off and alarms is byte-for-byte the rc7 logic (`p10`).
- **Schema and validator agree** on every JSON-representable boundary I tried (46 cases). The R88 test checks
  this with `jsonschema` when it is present and still runs without it.
- **The redevelop conflict handling is explicit and idempotent.** A repeated identical request is harmless. A
  conflicting one is refused with the pending reason. The old engine silently applied the *second* reason later
  (measured), so this is a real behavioural improvement.
- **Test changes are minimal and justified.** The one unauthorised test change (`helpers.agent()`
  `usage_command`) is an equivalent substitution that the stricter validator requires. No scope creep: the delta
  touches only the claimed items, plus the CHANGELOG/docs.
- The suite is hermetic, and the Linux wall time (681 s) is lower than in rc8.7 (863 s) with 11 more tests.

### Not covered

- **No reviewer-run native Windows test.** The RC87-C01 fix was simulated by `PATH` ordering and patching on
  Linux. `CreateProcess` search order and the Windows service `PATH` are not reproducible here. The native suite at
  `7f7adc6` is pending (operator-measured), and R88 has not been run natively at all.
- The production `project.json` was not read (by design). Condition 3 is the operator's check.
- A real venv or user-site under a home directory (RC87-C04b) was not built.
- RC86-C07 (real `/usage` call and cost), C38 rotation under a reader, and C37 editor atomic save: still unmeasured.
- No live upgrade of a real instance state, and no supervisor activation test of this tag.
- Clock behaviour is in-process (`FakeClock`). No libfaketime.

### Appendix A — reviewer probes (scratch, not committed)

Each probe takes the path of the tree under test. They ran with fake `claude`/`codex` first on `PATH` (each appends
its argv to a log and exits 1) and with `HOME` set to an empty temporary directory.

- `p5c_reload_since.py <tree> [warn]`: rewrite of rc8.7 p5b. Two running jobs. Edit A, then 4×60 s, edit B, +70 s,
  edit C, revert to the running config, +10 s, edit D, drain. Prints `since`, `warned`, message prefix and
  `config_reload*` events after each step.
- `p3c_redevelop.py <tree>`: rewrite of rc8.7 p3/p3b. Deferred request, then a different reason, the same
  reason/operator and the same reason/other operator. Then `reap`, `tick` and feedback counts. A second case
  refuses dispatch 3× (process hold), then allows it. Prints `redevelop*`/`operator_command` events.
- `p9_compat.py <tree>`: loads the generic example and 20 variants with `load_config`.
- `p10_runtime.py <tree>`: `Services.temporary` delays over 5 attempts and `waiting_alarm` after 7 h, for each
  back-off/alarm value. Uses an in-memory store.
- `p11_schema.py <tree>`: 46 boundary cases, Draft 2020-12 validator vs `load_config`.
- `p12_bash.py <tree>`: wrapper `bash` executables in fake `GitBash/bin` and `Windows/System32` directories, order
  swapped. Runs `probe_bash` and `bash_warning` (platform patched) and the `.cmd` shim simulation.
- Old-engine runs of new tests: copies of `20bc5c4` and `7f7adc6` with the new test files (and, for `20bc5c4`, the
  new `helpers.py`) copied in. No other change.
