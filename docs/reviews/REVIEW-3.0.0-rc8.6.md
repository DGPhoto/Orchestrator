## Independent review — Orchestrator 3.0.0-rc8.6 (full rc8 delta)

**Reviewed SHA:** `767291d51f750c626f59e7e2f4af2ebfa3d3aed0` (`develop/rc8` head), against the reviewed baseline
`440efeb48b683b5ed494d3bd2706b3e22e3c2e31` (rc8.5).
**Scope:** C44, C39, C30B, C38, C51, C40, C52, C37, R99 (21 commits, 36 files, +1809/−232). The code was
written by another model. Before this review it had passed only the automatic gate review.
**Reviewer:** Claude, independent. I did not write any of the reviewed code. Linux/WSL2 only, Python 3.12.3.

**Verdict: CHANGES REQUIRED.** I found no blocker in the engine logic. The combined
C51/C52/C37/C30B/C39 state machine holds in every interaction I probed except one (RC86-C03). Two
measured defects are in the test gate itself. The full suite is **red** on this host at this time of day
(RC86-C01). The suite also runs the real `claude` CLI found on `PATH` (RC86-C02).

**Install decision: BLOCK.** Do not tag `engine/3.0.0-rc8` from this SHA. Before any installation:
RC86-C01, RC86-C02 and RC86-C03 must be fixed, the native Windows gates listed under RC86-C14 must pass,
and RC84-C01 (native H3) must be closed. **Never install or update an engine while a production run is
active.**

### Gate results

| Gate | Result |
| --- | --- |
| Chain of custody: `git log 440efeb..767291d` | 21 commits (11 feature commits + merges), matching the 9 declared items |
| Lost-logic check: each line added by each feature commit is searched for in the head tree (own script) | No logic lost. Lines that are missing come only from `c8fa150` (first C51 iteration) and are superseded by `1a7fcd8`. One refactored line in `validation.py` (C38) also no longer matches. |
| `python3 -m compileall -q orchestrator` | OK |
| Full suite, `python3 -m unittest discover -s tests`, exact tree `767291d` | **249 run, 1 FAIL, 2 skipped** (Windows-only). Wall time **612 s**. Run started 13:06 UTC. |
| Same, hermetic (fake `claude` first on `PATH`, temporary `HOME`) | **249 run, 1 FAIL (same test), 2 skipped.** Wall time **768 s**. The fake `claude` was invoked **3 times** (RC86-C02). |
| Control: failing test on `440efeb`, same host, same minute | `test_logging_generic.Adapters.test_56_adapter_differences`: **OK** on `440efeb`, **FAIL** on `767291d` |
| Test weakening, `git diff 440efeb..767291d -- tests` | No test deleted, no skip added, no timeout raised. One assertion changed (`test_logging_generic`, log timestamp regex `' '`→`T…Z`), consistent with C40. 8 new test files. |
| RC83-C01 probe (own, below) | **FIXED-767291d.** Longest wait for a stale rounded reset: **84 590 s → 12 540 s**. Residual in RC86-C06. |
| C39 vs base merge (own probe) | Reuse refused when the effective SHA differs from the reviewed SHA. Reuse is also refused after a hot reload of `validation`. |
| C30B escalation loop (own probe) | Bounded: 3 failures → 1 diagnosis → 3 failures → operator question. After the operator answers: 3 failures → operator question again, with no second diagnosis. No loop. |
| C52 × running job (own probe) | **DEFECT RC86-C03.** A deferred redevelop is dropped and the task is integrated. |
| C37 drain visibility (own probe) | **No event and no status** while every dispatch is suspended (RC86-C04) |
| Native Windows suite / H3 | **Not run** (RC86-C14, RC84-C01) |

### Findings

### RC86-C01 — `test_56_adapter_differences` fails depending on the time of day (suite red)

- **severity:** DEFECT
- **confidence:** CERTAIN
- **claim:** the existing test expects `reset_at` for the Claude text `resets 5:20am` parsed against the real
  `time.time()`. C51 now discards an undated time more than 5 h ahead (`scheduling=True`). The test therefore
  passes only when the local time is between about 00:20 and 05:20, plus the 30-minute grace window.
- **evidence:**
  ```
  FAIL: test_56_adapter_differences (test_logging_generic.Adapters.test_56_adapter_differences)
    File ".../tests/test_logging_generic.py", line 185, in test_56_adapter_differences
      self.assertIsNotNone(r.reset_at)
  AssertionError: unexpectedly None
  Ran 249 tests in 611.759s   FAILED (failures=1, skipped=2)
  ```
  Control: the same test on `440efeb` in the same minute returns `OK`. Parser output at different local times
  (`Europe/Copenhagen`): `02:00 -> 05:20`, `04:00 -> 05:20`, `06:00 -> None`, `14:00 -> None`.
  The R99 record ("247 passed") was therefore produced at a time of day when this test passes.
- **verify:** `cd tests && python3 -m unittest test_logging_generic.Adapters.test_56_adapter_differences`
  at any local time after 06:00.
- **impact:** the release gate is red or green depending on the time it runs. A green R99 record does not
  show that the suite is green.
- **proposed fix:** give the adapter a fixed clock in the test (`make_adapter(..., clock=FakeClock(...))`).
  Assert both cases: an undated reset less than 5 h ahead gives a reset, and one more than 5 h ahead gives
  `None` with backoff. Do not delete the assertion.

### RC86-C02 — the unit suite runs the real `claude` CLI and reads the real `~/.codex/sessions`

- **severity:** DEFECT (test hermeticity; possible use of the operator's account)
- **confidence:** CERTAIN for the invocation. Whether a `/usage` call costs anything is ASSUMED to be no.
- **claim:** on a `QUOTA`/`RATE_LIMIT` result, `Adapter.run` calls `read_limits()`. With no `quota` configured,
  the defaults apply: `claude -p /usage --output-format json` for `claude-code`, and `~/.codex/sessions` for
  `codex`. Tests that simulate a quota error therefore spawn whatever `claude` is on `PATH`, under the
  operator's account, and read the operator's Codex session files.
- **evidence:** I put a logging fake first on `PATH` and ran the single test:
  ```
  2026-12-19T13:16:02Z claude -p /usage --output-format json
  ```
  A full run invoked it 3 times. The test also took 1.7 s on rc8 against 0.3 s on rc8.5. My first,
  non-hermetic full run (612 s) therefore invoked the operator's real `claude` CLI on this host. I disclose
  this because it happened during the review.
- **verify:** create a fake `claude` that appends its arguments to a file and exits 1, then run
  `PATH=<fakedir>:$PATH python3 -m unittest discover -s tests` and count the lines in that file.
- **impact:** results depend on the host (installed CLIs, the real quota state, real session files). The
  suite can contact the provider with the operator's credentials. On a host where `claude` hangs, each call
  adds up to 15 s.
- **proposed fix:** in `tests/helpers.py`, set `quota: {"sessions_dir": "", "usage_command": [<stub>]}` by
  default, or patch `provider_limits.read_limits` in every test that does not test it. Add a guard test
  that fails if `subprocess` is launched with `claude` as `argv[0]`.

### RC86-C03 — a deferred `task redevelop` is dropped when the running job advances the task to integration

- **severity:** DEFECT
- **confidence:** CERTAIN
- **claim:** while a job is running, `cmd_redevelop` returns `{'ok': True, 'deferred': True}` and keeps the
  request in the inbox. If that job is a review that approves, in the next tick `reap()` sets
  `step=integrate`. The retried request is then refused with "in integrazione" and `dispatch()` launches the
  integration in the same tick. The operator's request has no effect.
- **evidence:** reviewer probe `p3_redevelop_race.py` (harness `tests/helpers.Env`, real Git, fake agents):
  ```
  before: review
  jobs after tick: {'T1': 'review'}
  request result: {'deferred': True}
  tick 0: step=integrate status=INTEGRATING integrated=False jobs=['integrate']
  tick 1: step=None status=DONE integrated=True jobs=[]
  processed: {'ok': False, 'error': 'T1 in integrazione', ...}
  code prompts: 1 review prompts: 1
  ```
  `docs/RC8-C52.md` says: "Un passo già attivo termina prima che il servizio applichi la richiesta".
  The mitigation is partial: if the mandate *file* changed, `integrate()` sees a different mandate and sends
  the task back to develop. The work is lost only when the mandate hash is unchanged, which is the case the
  `--reason` is for.
- **verify:** run `p3_redevelop_race.py` (shown in full in Appendix A) against the tree.
- **impact:** work the operator asked to redo is integrated into the integration branch.
- **proposed fix:** persist the deferred intent on the task (`redevelop_pending: {reason, by, at}`) when
  deferring. In `reap()` or before `dispatch()`, apply it before any transition to `STEP_INTEGRATE`.
  Alternatively, refuse at once with a clear error when the running job could lead to integration. Add a
  regression for review → approve → deferred redevelop.

### RC86-C04 — a pending hot reload suspends all dispatch with no event, status or limit

- **severity:** DEFECT (operability)
- **confidence:** CERTAIN
- **claim:** `_reload_config()` returns `False` while jobs exist and a valid change is pending. That skips
  `dispatch()` for **every** task, including integrations and other lanes. Nothing is logged and nothing
  appears in status or reports until all jobs finish. If one job hangs or a development session runs for
  hours, the engine stays idle with no visible reason.
- **evidence:** reviewer probe `p5_reload_drain_visibility.py`, 5 ticks with one running job and a changed
  `workers.development`:
  ```
  dispatch calls during drain: 0
  config events during drain: []
  any "reload"/"project.json" mention in state/reports: False
  ```
- **verify:** run the probe. Alternatively, read `service.py` `_reload_config`: the branch
  `if changes and self.jobs: return False` has no log call.
- **impact:** to the operator, the stall looks like a scheduling bug.
- **proposed fix:** log `config_reload_pending` once per source digest, listing the jobs being waited for.
  Show "ricarica di project.json in attesa di: T1 (develop)" in `status`, `PROGRESS.md` and the heartbeat.
  Warn after a configurable time.

### RC86-C05 — a hot reload of `validation` invalidates every approved gate (undocumented cost)

- **severity:** DOC
- **confidence:** CERTAIN
- **claim:** `Pipeline.mandate()` hashes `cfg.data['validation']`, so any accepted `validation.*` change
  changes every task's mandate. An approved task waiting for integration goes back to **develop**: a new
  coder session, validation and review. A pending protocol recovery becomes a technical block
  (`recover_protocol` mandate check). The task also gets the "Mandato modificato" feedback.
  `docs/RC8-C37.md` says only "I passi già conclusi restano registrati".
- **evidence:** reviewer probe `p2_reload_mandate.py`:
  ```
  mandate changed by reload: True
  reuse_gate after reload  : False
  integrate after reload -> step develop mandate_changed True verdict None
  ```
  The mandate itself behaves correctly: re-validation is required. This is a safety property and the reason
  C37 combined with C39 is safe.
- **verify:** run the probe.
- **impact:** an operator who changes one timeout at runtime silently pays a full cycle on every task in
  flight.
- **proposed fix:** document the effect in `RC8-C37.md` and in the `config_reloaded` event ("N task tornano
  a validazione"). Optionally, exclude purely operational keys (e.g. `timeout_seconds`) from the mandate
  hash.

### RC86-C06 — RC83-C01 fixed; residual back-off shape

- **severity:** HYGIENE
- **confidence:** CERTAIN (measured)
- **claim:** RC83-C01 is fixed: a stale undated reset beyond the grace window no longer becomes a next-day
  wait. Two residual effects remain. (a) The first fallback after the about 20 short retries uses the
  **last** back-off step (7200 s), because `attempts` already counts those retries. (b) A valid undated reset
  more than 5 h ahead is discarded, and the agent is probed at 900/1800/3600 s instead. Each probe is a real
  work attempt.
- **evidence:** probe `p1_rc83c01.py` (it drives `Services.temporary` with `parse_reset` the way `base.py`
  does; the provider repeats `resets 3pm (Europe/Copenhagen)` on every retry):
  ```
  rc8.5 440efeb:  21 observed 21 15:30:40 parsed=22 15:00:00 -> next 22 15:00:30 (wait 84590 s)  MAX_WAIT_S 84590
  rc8.6 767291d:  21 observed 21 15:30:40 parsed=None -> next 21 17:30:40 (wait 7200 s)
                  31 observed 22 11:31:30 parsed=22 15:00:00 -> next 22 15:00:30 (wait 12540 s)  MAX_WAIT_S 12540
  start 09:00:    rc8.5 -> wait 21630 s to 15:00;  rc8.6 -> 900 s, 1800 s, 3600 s, then 15:00
  ```
  The probe can report the defect: it reports it on `440efeb`.
- **verify:** `python3 p1_rc83c01.py <tree> [start-hour]`.
- **impact:** small. The fallback is bounded at 2 h. Effect (b) costs up to three wasted attempts when a
  provider prints an undated weekly reset.
- **proposed fix:** reset `attempts` (or index the back-off from the first fallback) when the parser starts
  returning `None` after rounded retries. Accept an undated reset more than 5 h ahead only when the text
  names a weekly window.

### RC86-C07 — default Claude usage command not verified against the real CLI; synchronous in the coordinator

- **severity:** OPEN
- **confidence:** ASSUMED (not run against a real account, on purpose)
- **claim:** three things are unverified on the target machine. First, that `claude -p /usage --output-format
  json` returns usage data without a model turn or cost. Second, that the `_claude` regex matches the real
  `result` text (session / week, `NN% used`, `Resets …`). Third, the effect on run time: the call runs
  synchronously in the coordinator tick for each development launch with `min_remaining_percent` set, in
  each `status` call (once per `claude-code` agent), and on every quota failure. Each call has up to 15 s.
  Supporting evidence: the removed rc7 `tools/interim/quota_guard.py` used the same command in production.
- **verify:** on the target host, run
  `claude -p /usage --output-format json | python -c "import json,sys; d=json.load(sys.stdin); print(d.get('num_turns'), d.get('total_cost_usd'), d['result'][:400])"`.
  Expect 0 turns and no cost. Then feed that `result` to `provider_limits._claude` through a stub command
  and check both windows.
- **impact:** if any of these is wrong, C51 silently falls back to error parsing, or it adds cost and latency
  to `status`.
- **proposed fix:** add a fixture recorded from the real CLI (anonymised) to `test_c51_limits.py`. Time the
  `status` command on Windows.

### RC86-C08 — C51 `quota` keys are not validated

- **severity:** HYGIENE
- **confidence:** CERTAIN
- **claim:** `config.validate()` does not check `quota.min_remaining_percent`, `usage_command`,
  `usage_timeout_seconds` or `sessions_dir`. A typo such as `"10"`, `150` or `-5` silently disables the
  preventive check. `development_wait` returns `None` for these values.
- **evidence:** `grep -n quota orchestrator/core/config.py` shows only the `DEFAULTS` line 49.
- **verify:** set `"min_remaining_percent": "10"`. The service starts and never defers.
- **proposed fix:** validate types and ranges at load time. Doing so also makes the reload rejection
  consistent.

### RC86-C09 — stricter startup validation may refuse an existing `project.json` at upgrade

- **severity:** OPEN
- **confidence:** LIKELY (the rules are new; whether the production file passes them is unknown)
- **claim:** rc8.6 adds new rules: `max_unreviewed_candidates` must be an `int`, `pre_steps` must have a
  valid command, every step timeout must be a finite positive number, and `commands` must be a dict of
  valid commands. `steps`/`pre_steps` must be lists or loading raises. A production file that rc8.5 accepts
  could stop rc8.6 from starting after installation.
- **verify (before install, on a copy):**
  `python3 -c "from orchestrator.core.config import load_config; load_config(r'<copy-of-instance-dir>'); print('OK')"`
  using the rc8.6 tree.
- **proposed fix:** none in code. Make this check a mandatory pre-install gate.

### RC86-C10 — hot reload makes unsigned `project.json` edits effective without a restart

- **severity:** HYGIENE (security posture)
- **confidence:** LIKELY
- **claim:** operator commands require an HMAC-signed control request. `project.json` is unsigned, and C37
  now applies `agents.<id>.command`, `agents.<id>.commands` and every `validation` command at the next idle
  point. One example is replacing the reviewer command. `env`, `repositories` (including `forbidden`
  prefixes), roles, governance and the agent list are correctly refused, as measured by
  `test_forbidden_changes_reject_whole_edit` and by code reading of `reload_changes`. The threat model in
  `controlauth.py` already concedes that code running as the same OS user can do anything. So this adds no
  new capability, but an edit no longer needs a restart to take effect.
- **verify:** none — opinion, based on `reload_changes` and `controlauth.py`.
- **proposed fix:** log the SHA-256 of the applied file in `config_reloaded`. Optionally, gate command-field
  reloads behind a signed `config apply <sha256>` command.

### RC86-C11 — C38 aggregate log waits for its lock without a bound

- **severity:** HYGIENE
- **confidence:** LIKELY
- **claim:** `_write_step` loops `while not lock.try_acquire(): time.sleep(0.01)` with no deadline or
  cancellation. If another process holds `.tests-live.lock` and stops responding, the validation step hangs
  after its command finishes, and STOP cannot interrupt it.
- **proposed fix:** set a deadline (e.g. 30 s), then warn and skip the block. C38 already documents that a
  block may be missing.

### RC86-C12 — C40 changes the `orchestrator.log` line format

- **severity:** DOC
- **confidence:** CERTAIN
- **claim:** lines change from `YYYY-MM-DD HH:MM:SS` to `YYYY-MM-DDTHH:MM:SSZ`. Any operator script, log
  follower or dashboard that parses the old format will break after installation. The CHANGELOG does not
  give this as an upgrade note.
- **proposed fix:** add an "Upgrade notes" line to the CHANGELOG.

### RC86-C13 — C44 coder-report delimiter can be spoofed

- **severity:** HYGIENE
- **confidence:** LIKELY
- **claim:** the coder's report is put between fixed markers (`RAPPORTO DEL CODER` … `FINE RAPPORTO DEL CODER`).
  A report that contains the end marker can append text that looks as if it comes from the template.
  Mitigations exist: the prompt says to treat the report as unverified, `render` is single-pass (verified),
  and only the coder agent can write it.
- **proposed fix:** use a per-render random nonce in the markers, or remove the marker string from the report.

### RC86-C14 — native Windows gates for the rc8.6 code paths

- **severity:** OPEN
- **confidence:** CERTAIN that these were not run
- **claim:** the paths below have `os.name == 'nt'` branches or Windows-specific behaviour that cannot run on
  this host:
  C51 `_claude` (job object, `.cmd` shim through `cmd.exe`, `CREATE_NEW_PROCESS_GROUP`, kill on timeout);
  the Codex sessions location (`%USERPROFILE%\.codex\sessions` or `CODEX_HOME`);
  C38 `msvcrt.locking` between threads and processes, and rotation while a reader holds the file open;
  C37 reading `project.json` while an editor's atomic replace is in progress (transient `PermissionError`,
  logged as ERROR);
  the two Windows-only tests that are skipped here.
- **verify:** see "Native Windows commands" below.

### Carried forward

- **RC84-C01** (native H3 rc8 slower than rc7) — still OPEN. Nothing in 440efeb..767291d targets it.
- **RC83-C01** — **FIXED-767291d** (measured above). Residual in RC86-C06.
- **RC83-C02** (Windows deployment) — unchanged, OPEN.

### What is good

- **C39 is strict.** `reuse_gate` requires all of the following: HEAD = candidate = last reviewed SHA,
  `validation_ok is True`, `APPROVED`, and both validation and gate under the current mandate. Measured:
  reuse is refused for a merged effective SHA and after a validation reload. Because the mandate includes the
  validation configuration, C37 cannot let a stale green bypass new validation steps.
- **C37 design is sound.** Reload happens after `reap()` and before `dispatch()`, never while a job runs. So
  the existing "Mandato modificato durante la validazione" guard cannot be triggered by a reload. A rejected
  file is logged once per content. The last good configuration is kept. `validate_plan` is re-run against
  the candidate. Command arguments are not logged. Changes to `env`, `repositories` (including `forbidden`)
  and governance are refused.
- **C30B is bounded and fail-closed.** It allows one diagnosis per episode. Any of these goes to the
  operator: a STOP, an unusable answer, a wrong SHA, or a modified working tree. Symlinked new files cannot
  leak into the diagnosis prompt because `g.changed(..., prune=False)` raises on symlinks first. The
  diagnosis is discarded when the mandate or base changes.
- **C52 resets the right fields** and preserves the clone, the expected HEAD, decisions and open questions.
  It refuses DONE tasks, tasks in integration (queued, running or journalled) and tasks with Git or process
  reconciliation pending.
- **C51** prefers measured provider data over parsed text, keeps the later of equally reliable waits,
  persists no raw CLI output, and degrades to the previous behaviour on any error.
- **No test was weakened.** Eight new test files were added, and the single changed assertion follows C40.

### Not covered

- Native Windows: no test, probe or full suite was run (RC86-C14, RC84-C01).
- Real provider telemetry. On purpose, I did not run `claude -p /usage` or read real Codex sessions.
  Exception: the unintended invocations by the suite itself, disclosed in RC86-C02.
- Long-running behaviour of C38 rotation at 16 MiB under concurrent writers.
- C40 rendering of historical archives from rc7 instances. Only the unit tests were run.
- Upgrade of a real rc8.5 or rc7 instance state. No production data was read. The live instance was not
  touched.
- Unprivileged and permission-sensitive paths: not applicable to this delta, not exercised.

### Native Windows commands (run on the operator's PC, from the repository root, exact SHA `767291d`)

```powershell
py -3 -m compileall -q orchestrator
py -3 -m unittest discover -s tests            # full suite; record wall time, failures and skips
cd tests
py -3 -m unittest -v test_c51_limits test_c38_aggregate test_c37_reload test_c40_timestamps test_c52_redevelop test_c30b_diagnosis test_c39_gate test_c44_coder_report
for ($i=1; $i -le 10; $i++) { py -3 -m unittest test_review_fixes.Concurrency.test_h3_threaded_end_to_end_with_parallel_workers }   # RC84-C01
cd ..
# RC86-C07: real usage command, timing and cost
Measure-Command { claude -p /usage --output-format json | Out-File usage.json -Encoding utf8 }
py -3 -c "import json; d=json.load(open('usage.json',encoding='utf-8-sig')); print(d.get('num_turns'), d.get('total_cost_usd')); print(d['result'][:600])"
py -3 -c "import time; from orchestrator.adapters.provider_limits import read_limits; print(read_limits('claude-code', {}, {'remove_prefixes': []}, 'reviewer', time.time())); print(read_limits('codex', {}, {}, 'coder', time.time()))"
# RC86-C14 C38: start a reader that holds the file open while validations run, then check the aggregate log and its rotation
Get-Content -Wait <instance>\logs\tests-live.log
# RC86-C14 C37: on a test instance, save project.json from an editor while the service runs; expect at most one ERROR and then config_reloaded
```

### Appendix A — reviewer probes

They live in the reviewer's scratch directory and are not committed. Each takes the path of the tree under
test as its first argument and uses `tests/helpers.Env` (a temporary bare remote, fake agents and FakeClock).

- `p1_rc83c01.py <tree> [start_hour]` — loops `Services.temporary(..., parse_reset(msg, now, scheduling=True), [900,1800,3600,7200])`
  with the same `resets 3pm (Europe/Copenhagen)` text, advancing to `next_attempt + 5 s` each time.
  It prints every observation and the longest wait.
- `p2_reload_mandate.py <tree>` — tests `reuse_gate` for the same SHA (True), a merged SHA (False) and after
  a validation hot reload (False), then calls `integrate()` after the reload.
- `p3_redevelop_race.py <tree>` — review job running → `task-redevelop` → six ticks. Prints the step, status
  and integration of each tick and the processed result.
- `p4_c30b_loop.py <tree>` — validation always fails and the reviewer always returns CHANGES_REQUIRED.
  Counts events up to the block, answers the question, and counts events up to the next block.
- `p5_reload_drain_visibility.py <tree>` — one running job and a valid edit. Counts dispatch calls and
  config events and searches the reports.

Measurement note: my first full-suite run was not hermetic and invoked the host's `claude` CLI (RC86-C02).
The hermetic re-run gives the same result (1 FAIL), so the classification does not depend on it.
