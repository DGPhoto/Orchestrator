# rc8.5 — response to independent rc8.4 review

Development revision only; engine version remains 3.0.0-rc8. No tag or deployment.
Reviewed baseline: `7b11f6532e411c562c64dbdba709b4e73b45da21`.
Reviewer report: `review/3.0.0-rc8.4`, `docs/reviews/REVIEW-3.0.0-rc8.4.md`.

## C01 — performance gate remains open

Claude's native Windows comparison used rc7 and rc8.1 (not rc8.4).
The observed slowdown is real on that host; the proposed PATH/profile cause
is not established. `script_profile` does not search PATH/PATHEXT; green H3
validates a direct Python command and previously called the profile once,
not twice. H3 runs large numbers of tracked Git subprocesses.

A Linux cProfile run of rc8.4 completed H3 in 18.155 s (unittest wall time).
It observed 13 `Pipeline.contains` calls, about 3.23 s cumulative, and 285
coordinator ticks. Cumulative profiling of concurrent functions is not
additive wall time. This supports a bounded optimization, not a conclusion
about the Windows regression.

Two interleaved H3 samples per exact tree, on the same Linux environment
while the full test suite was running, gave:

| Revision | Wall time (s) | Main-thread Git calls in H3 |
|---|---:|---:|
| rc8.4 sample 1 | 17.05 | 48 |
| rc8.5 sample 1 | 15.58 | 16 |
| rc8.4 sample 2 | 16.93 | 48 |
| rc8.5 sample 2 | 15.92 | 16 |

All four passed with unchanged assertions/timeout. Median improvement
16.99 -> 15.75 s (~7.3%); main-thread Git invocations (Git._run_result
and Git.rc wrapper calls) reduced by two thirds. This small, non-isolated
Linux comparison is directional only, not a statistically established speedup
or evidence that the Windows gate passes.

Changes:
- Delay a dependency Git probe if the relevant worker/agent/serial integration
  slot is already occupied. No cross-tick positive or negative cache;
  fresh dependency verification remains mandatory before dispatch. A blocked
  candidate may show “verification pending” until a lane becomes available.
- Skip an atomic replacement of **service.json only** when the serialized
  current snapshot is already present on disk. Missing/invalid/unreadable/
  changed contents use the normal durable write path. Heartbeats, task
  transitions, process registry, integration journals and audit log are not
  changed. This does not suppress any actual state transition.
- Defer profiles of direct commands to failed results; still capture pnpm
  profiles before execution and compare again after failure. No change to
  the classifier, failed-first semantics or validation timeouts.

Native test procedure: use fresh, separate development checkouts of rc7,
rc8.1, rc8.4 and rc8.5, same Python/Git and machine. From the rc8.5 checkout:

```powershell
python tools/benchmark_h3.py --tree C:/test/rc7 --tree C:/test/rc81 --tree C:/test/rc84 --tree C:/test/rc85 --runs 10 --output C:/test/h3-results.json
```

The helper interleaves revisions, starts a fresh process for each sample,
runs the unchanged H3 test with its original 90 s limit, reports every
failure and records main/worker timing/counts for Git, dependency probes,
ticks, reports, state saves, executable resolution and validation profiling. Metrics are inclusive and not additive.
Use a non-operational machine/directory, no live project config; tests use
fake agents and temporary local Git repositories. Review the failure details
and timing distributions. A clean native full suite and the independent
review are required before promotion; do not extend H3's timeout to pass.

## C02 — Windows read-only cleanup

Only on Windows, for verified regular files/directories in the isolated
suite copy, retry a failed deletion once if Windows explicitly reports
access denied and the entry has the READONLY attribute. Reject symlinks,
reparse points, hardlinked files, paths outside the cleanup root and any
other error. Do not chmod the original checkout, relax ACLs or hide sharing
violations. If retry fails, validation remains incomplete and cannot gate.
Linux still uses normal rmtree. Unit regressions simulate the callback;
the native-only regression writes a read-only input plus a read-only output
and verifies successful cleanup, original attributes intact. Native result
is still required.

## C03 / C04

C03: Bash summary is count-only evidence, documented in RC8-VALIDATION.md;
not proof of test identity. No change.
C04: Independent review of Claude's original C50 is in
`docs/reviews/REVIEW-C50-40178f9.md`; the original calendar-boundary defects
were corrected in rc8.3, which still requires independent review. The new
conflicting-evidence and DST regressions are included here.

C30 remains **three consecutive stagnant validations, no absolute cap with
verified progress**. C53 remains opt-in named tests, failed-first followed
by mandatory full validation on green, isolated copies and bounded parallel
execution. No changes to the operational instances.
