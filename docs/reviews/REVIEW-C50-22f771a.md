## Independent review — C50 part of rc8.3 (closes the review requested by RC84-C04)

**Reviewed SHA:** `22f771a5a5e4be7d9248592c1de9f737a1448556` (rc8.3), C50 part only:
`orchestrator/adapters/quota_reset.py`, `tests/test_quota_reset_c50.py`, and the C50 CHANGELOG line.
Also checked: the C50 regressions added in `440efeb` (rc8.5, `tests/test_rc85_review_fixes.py`, class
`QuotaIndependentReview`), and the unchanged original `40178f9` as the control.
**Reviewer:** Claude, in a session that did not write `40178f9` or `22f771a`. Read-only on the engine code.
**Out of scope:** the C30/Bash part of `22f771a`, RC84-C01/C02 (rc8.5 performance and cleanup), C51.

**Verdict: C50 rc8.3 is ACCEPTED.** It has no functional defect within its stated scope. One residual
DEFECT (RC83-C01) is in behaviour that C50 did not change. It is not a regression from rc7 or rc8.2.
It should be fixed in rc8 but does not block C50 itself. One OPEN item (RC83-C02) concerns the
Windows deployment, not the code.
**Install decision: BLOCK for the engine as a whole.** This review clears only C50. RC84-C01
(native Windows H3) is still open and the native Windows full suite has not run. Never install or
update an engine while a production run is active.

### Evidence

| Check | Result |
| --- | --- |
| Chain of custody: `git diff --stat 40178f9 22f771a -- orchestrator/adapters orchestrator/core/services.py` | only `quota_reset.py`, +6/−4, matching the commit message |
| `quota_reset.py`, `services.py`, `base.py` byte-identical `22f771a..440efeb` (`git diff --quiet`) | yes; rc8.5 changes only tests for C50 |
| `test_quota_reset_c50 test_quota_reset_rc7 test_quota_reset_rc6 test_quota`, exact tree `22f771a`, Linux, Python 3.12.3 | **27 tests OK** (70 s) |
| Same on exact tree `440efeb` | **27 tests OK** |
| `test_rc85_review_fixes.QuotaIndependentReview` on `440efeb` (conflicting evidence, real IANA DST gap/overlap) | both OK, **not skipped** (zone data present) |
| Red-before-fix: `22f771a`'s `test_quota_reset_c50.py` run against `40178f9`'s parser | **2 FAIL** (`across_midnight`: 23:59 same day instead of now+60; `across_new_year`: `None`), 6 OK |
| Reviewer oracle sweep (own probe, below), real `zoneinfo` | `40178f9`: **159 mismatches**; `22f771a`: **0**; `440efeb`: **0** (636,480 cases each) |
| Oracle sweep, zone-less text, system zone `TZ=Europe/Copenhagen` | `40178f9`: **40 mismatches**; `22f771a`: **0** (159,120 cases) |

#### Oracle sweep (reviewer probe)

This is an independent implementation, not derived from the parser. For a wall time W, it finds the
real instants on each local day by checking both folds against `fromtimestamp`. Zero instants means a
DST gap and two means an overlap. The expected result is:

- now + 60 s if an unambiguous instant falls in [now − 30 min, now];
- otherwise the first unambiguous future instant within 8 days;
- otherwise `None`.

A parser `None` counts as acceptable only when an irregular (gap/overlap) day lies in the decision
range. Any non-`None` value that differs from the oracle is a mismatch.

Parameters:

- **Zones:** Europe/Copenhagen, America/New_York, Australia/Lord_Howe (30-minute DST shift), UTC, and
  the system local zone with no zone in the text.
- **Periods:** 60 h windows around the 2026–2027 EU and US DST changes, the Lord Howe changes, New
  Year 2027, 13 Dec 2026 15:00, and 29 Feb 2028.
- **Sampling:** a 23 min 7 s step, over 51 wall times (every half hour, plus 11:59pm, 2:15am and
  1:45am), in both undated (`resets 3pm (Zone)`) and dated (`resets Dec 31, 11:59pm (Zone)`) form.

The probe can fail. On the original `40178f9` it reports the known midnight defect. Example:
`2026-03-28T00:09:52+01:00 'resets 11:59pm'` returned 23:59 the same day instead of now + 60 s.

`None` results near DST rose from 1,178 to 1,203 (zone-less: 556 to 568). This comes from widening
the ambiguity guard to the grace window, and it is intended: backoff instead of a guessed offset.

#### Code reading (no issues found)

- **Candidate order.** For undated times the order is yesterday → today → tomorrow. For dated times
  without a year it is y−1 → y → y+1. Because of this order, a recently elapsed instant is found
  before a future one, and a future instant is returned only if no earlier candidate is in the grace
  window. The 8-day bound means that y+1 can match only around New Year. Invalid dates (29 Feb) are
  skipped.
- **Ambiguity guard.** It now uses `max(a, b) >= now − grace`. An overlap whose later fold has just
  elapsed is therefore refused rather than treated as either a retry or a reset tomorrow. Because of
  the candidate order, a valid earlier candidate still returns before an ambiguous later day is
  examined. The sweep confirms this.
- **Final checks in `parse_reset`.** `valid_reset` and the 60 s agreement check still apply to the
  grace result, which is now + 60 s and therefore valid. Conflicting exact and rounded evidence
  (exact in the past, rounded in grace) yields `None`, i.e. backoff. This is covered by the rc8.5
  test.
- **Parser version.** The bump to 5 re-parses persisted v4 waits on restart, at the saved
  `reset_observed_at` and not at the restart time (`Services.repair_waits`). A restart after the
  grace window therefore does not turn a grace retry into a next-day wait.

### Findings

### RC83-C01 — a stale rounded reset beyond the grace window still becomes a next-day wait

- **severity:** DEFECT (not introduced by C50; it limits how far C50 fixes the original incident)
- **confidence:** CERTAIN for the engine behaviour (measured). Whether providers print a stale
  rounded time for more than 30 minutes is ASSUMED.
- **claim:** if a provider keeps answering with the same undated rounded reset after that time
  (`resets 3pm` at 15:31), the engine first retries about every 90 s for 30 minutes. It then
  schedules the next attempt for the same time tomorrow. For a 5-hour window that time cannot be
  right, and the agent is blocked for about 23.5 h.
- **evidence:** the reviewer probe drives `Services.temporary` with `parse_reset` on exact tree
  `440efeb`. In it, the provider returns the same text on every retry:
  ```
   1 observed 14:00:00 -> next 13 15:00:30
   2 observed 15:00:35 -> next 13 15:02:05
   ...
  20 observed 15:29:05 -> next 13 15:30:35
  21 observed 15:30:40 -> next 14 15:00:30
  ```
  rc7 and rc8.2 reach the next-day wait sooner: at the first observation after 15:00 and after
  15:30 respectively. rc8.3 is therefore no worse than either, but the end state is the one the
  backlog item set out to remove ("use short back-off instead"). After 6 h, `alarm_after_hours`
  notifies the operator. This is not a recovery.
- **verify:** call `Services(store_stub, clock, log_stub).temporary('svc', WAITING_QUOTA, msg,
  parse_reset(msg, now), [900, 1800])` in a loop with `msg = "… resets 3pm (Europe/Copenhagen)"`,
  starting at 14:00 and advancing to `next_attempt + 5 s` each time. The 21st `next_attempt` is the
  next day.
- **impact:** the multi-hour coder block of the original C50 incident can recur whenever provider
  text lags its real reset by more than 30 minutes. The ~20 grace retries are cheap: each one is a
  quota-rejected CLI start.
- **proposed fix:** in `Services.temporary`, if the service is already waiting and its previous wait
  came from a grace retry for the same reset text, treat a new parse that lands more than about 6 h
  ahead as unverified. Use the bounded backoff list instead. Alternatively, record in the result
  that the reset is rounded and stale. Add a regression that replays the 21-step sequence above.
  C51 (exact `resets_at`) removes the dependency on rounded text and is the real fix. This item can
  be closed by C51 if C51 lands in rc8.

### RC83-C02 — on Windows without `tzdata`, C50 is inert for messages that name a zone

- **severity:** OPEN (deployment, documented behaviour)
- **confidence:** LIKELY
- **claim:** provider messages carry an IANA zone (`(Europe/Copenhagen)`). Python on Windows has no
  system zone database. Without the optional `tzdata` package, `ZoneInfo` raises, `parse_reset`
  returns `None`, and the service uses backoff (900–7200 s). The C50 grace retry then never applies
  on that host.
- **evidence:** `docs/OPERATIONS.md:46` ("on Windows, optional Python tzdata; without it, backoff
  is used"). The DST test calls `skipTest('IANA time zone data not installed')`. Not measured on
  the operator's Windows host.
- **verify:** on the instance's own interpreter, run
  `python -c "import zoneinfo; print(zoneinfo.ZoneInfo('Europe/Copenhagen'))"`. If it fails, C50
  has no effect there. Also check that `QuotaIndependentReview.test_dst_gap_overlap_do_not_guess`
  is not reported as skipped in the native suite run.
- **impact:** the native release gate could pass with C50 silently inactive.
- **proposed fix:** make the native gate record whether that test ran or was skipped. Optionally,
  have the engine log one `WARN` at start-up when an agent's error patterns are expected to carry
  zones and `zoneinfo` cannot load one.

### Good

The rc8.3 change is small and targeted: 6 lines changed, plus 2 tests that fail on the original
code. It fixes both defects found in the original review (midnight and New Year) without widening
what the parser accepts. It also chose backoff over guessing in every case where the sweep found
ambiguity. rc8.5 adds real-zone DST and conflicting-evidence tests that use actual IANA data, not a
patched fixed offset.

### Not covered

- Native Windows run of any C50 test, and the `tzdata` presence on the instance (RC83-C02).
- Real provider messages after a reset. No quota was consumed and no operational instance was read
  or changed.
- Southern-hemisphere and 30-minute-shift zones were covered only by the sweep, not by unit tests.
- Non-English provider phrasing and 24-hour clock text without am/pm. The latter is accepted by
  `_TIME` and was not swept.
