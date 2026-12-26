# RC8 — progress-aware validation retries

## Requirement

A series of failed validations is not necessarily a stalled task. The retry
budget measures **consecutive failures without new verified progress**, not the
absolute number of validations. A task may continue as long as it improves.
The ordinary budget, provider, integrity, authorization and independent review
gates remain unchanged. No promotion is allowed on a failed validation.

## Evidence and limits

- Each attempt runs the complete configured validation sequence, in order,
  stopping at the first failure. No successful step is cached/skipped on retry.
- The first failure establishes the reference and counts as one. Passing more
  configured outer steps than the previous best resets stagnation to zero.
- For a restricted serial `pnpm SCRIPT` / `pnpm run SCRIPT` chain, the validator
  captures a profile of the reachable `package.json` scripts before running and
  checks it again afterwards. Exact lifecycle lines (`$ command` or
  `> command`) on **either stdout or stderr** identify entry into later child
  scripts. Require a complete serial prefix beginning at the root and
  nondecreasing marker order within each stream. Mirrored markers count only
  once. Separate capture files do not establish cross-stream chronology; this
  inference relies on the configured serial graph. Gaps or contradictory
  within-stream order receive no inner-stage credit. The profile includes
  the script bodies; changing it does not earn inner-stage progress credit.
  Unknown/ambiguous shell constructs, duplicate bodies or recursive scripts do
  not receive inner-stage credit. This is diagnostic evidence from trusted
  validation commands, not a security sandbox or an acceptance decision.
- Within a recognized stage, complete TypeScript, Biome and Vitest diagnostics
  can prove a strict multiset reduction. TypeScript line/column changes do not
  create new identities; Biome uses file/rule identities and its error count;
  Vitest uses failing test identities and a consistent summary, with no
  reduction of total/passed tests or increase in skips. Parse both streams
  separately, stripping ANSI and normalizing CRLF. Identical mirrored
  diagnostic records are counted once across streams (multiset union, preserving
  repetitions within a stream and distinct source locations). Conflicting
  summaries yield no metric. For repeated invocations of the same tool,
  unassignable diagnostic text is not credited. These aggregate checks
  do not prove that the underlying test suite has identical coverage.
  Unsupported/incomplete output or arbitrary changes of error text do not earn
  credit. A timeout does not supply a complete diagnostic metric.
- For a trusted Bash validation command (`bash`, including a recognized pnpm
  stage invoking Bash), a completed failure with a single exact summary line
  `== N OK, M FAIL` (optional closing `==`) supplies an aggregate metric. A
  summary may appear on stdout or stderr, with identical cross-channel mirrors
  deduplicated. Multiple or contradictory summaries are rejected; a decrease
  in FAIL only counts as progress if neither OK nor the total check count
  decreases. This is diagnostic count evidence, not proof of test identity or
  coverage. Wrapped/unknown commands are not inferred. Timeouts/cancellations
  cannot provide this metric. No green result or review is inferred from it.
- The reference is a monotone high-water mark, not merely the last attempt.
  A regression or return to an earlier best consumes a retry, so alternating
  failures cannot reset the counter indefinitely. The record is per task and
  persists across restart. A new approved mandate or changed integration base
  opens a fresh episode. Complete validation clears that episode; subsequent
  review-driven fixes still undergo all gates.
- `validation.max_consecutive_failures` (existing configuration key, default
  `3`) now limits stagnation. No absolute validation-attempt cap is added.
  At the limit the task alone becomes `BLOCKED_TECHNICAL` with question kind
  `validation_stagnation`; partial files and evidence remain. Other eligible
  work continues. An operator answer resets the consecutive counter as before.
  Separate pre-step failures (e.g. conditional lockfile generation), review
  rounds, agent/protocol errors, quotas, budget and safety limits retain their
  existing rules.
- `counters.validation_failures` retains its existing field name for backward
  compatibility but means stagnation on rc8. `validation_failure_total` counts
  failed ordinary validations recorded since this feature was introduced.
  `validation_progress` records the context, best and latest observations and
  the reason. Diagnostic identities are hashes, not extra raw diagnostic text;
  they are excluded from the coder's log-tail prompt.

On an rc7 instance with no rc8 evidence record, the first rc8 failed validation
establishes a new baseline. The rc7 counter is retained in the episode as
`legacy_or_previous_count` rather than interpreted as proven stagnation. Existing
blocked tasks are not automatically unblocked. No installed plan, worktree,
review approval or state schema migration is required. Rollback to rc7 restores
its old interpretation of the counter; an attended review of active tasks is
recommended if that is necessary. No task is marked DONE by this feature.

## Supervisor changes

- The engine retries `PermissionError` reading `manager/state.json` up to ten
  reads, with 50 ms delays; it still fails closed on persistent errors and
  honors nonce, desired state and authenticated STOP. This addresses rc7 N2.
- The parent's release Git commands also set `GCM_INTERACTIVE=never` (N4).
  The existing rc7 parent is not self-updating. Engine tag activation alone
  does not replace the fixed parent checkout: deploy the updated parent only
  through an authorized attended drain/restart. Until then retain the local
  launcher environment mitigation.
- Do not emit a prolonged quota-wait notification while an actual retry for
  that agent is running. The wait state is still cleared only on success;
  if the retry ends without recovery the alarm remains eligible.
- N1 (parent crash between probation journal and recorded child spawn) remains
  open for a separately reviewed recovery design. Do not retry an uncertain
  launch in a way that risks two engines. N3/N5/N6/N7 retain the existing
  limitations and operating guidance.

## Review gates

Run `python -m unittest discover -s tests -v` on Linux and native Windows on
exact candidate SHA. Run the rc7 managed lifecycle end-to-end collaudo again,
including upgrade from actual rc7-format state, rollback and STOP. Exercise the
new progress classifier against real complete pnpm logs (including stderr,
ANSI and timeouts) from disposable workloads. Verify the parent read-race
under native Windows load. Do not publish an `engine/*` tag before the release owner's
release authorization. The development branch cannot trigger deployment.

## First rc8 review follow-up (rc8.1 development revision)

Independent review of `28fe288` found that pnpm lifecycle markers on the
operator's Windows PC are emitted on stderr. The initial implementation only
searched stdout and therefore recognized no progress in the eleven actual
failed attempts examined by the reviewer. This revision fixes both-stream
recognition and duplicate diagnostic accounting. The release version remains
`3.0.0-rc8` until a reviewed engine tag is authorized; `rc8.1` is a development
revision label, not a supported release tag syntax.

`tests/fixtures/pnpm_windows_streams_synthetic.json` reproduces the reported
stream layout and Biome → TypeScript → Vitest → database sequence. It is
**synthetic**, not an anonymized capture of the eleven real logs. Those logs
are on the operator's PC and were not available to the developer. Do not treat
synthetic fixtures as satisfying the independent Windows-log replay gate.

From the candidate checkout, use the read-only replay helper on actual
completed failed validations from one task, with the original unchanged
package.json graph, in chronological order. Each attempt takes four arguments:
stdout file, stderr file, expected stage, expected stagnation counter.

```powershell
python -m tools.replay_validation_progress --checkout C:\path\task-checkout `
  --attempt C:\logs\first.log C:\logs\first.stderr.log initial 1 `
  --attempt C:\logs\second.log C:\logs\second.stderr.log typecheck 0
```

Use `?` instead of an expected value for diagnostic-only replay. The tool
reports stage, phase, diagnostic count and stagnation without printing raw
logs or modifying task state. It assumes completed failed validations, not
canceled or timed-out attempts. The reviewer must repeat the eleven-log
comparison and preserve at least two sanitized real paired captures (local
review evidence, or public fixtures only after checking for confidential
content). The full native Windows suite and lifecycle collaudo remain release
gates. No engine tag is authorized by this change.

## 18 December development continuation

The release owner reconfirmed that a task making verified progress is not subject to an
absolute failure count; the earlier eight-attempt proposal in the backlog of that project
is superseded. Three consecutive attempts without new verified progress still
block the task alone, preserving its work. A separate reviewer-first diagnostic
escalation is still backlog; no reviewer can approve a failed validation.

C50: the rounded-reset grace now also covers a recently elapsed time on the
previous local calendar day/year. The parser version is 5, so older persisted
provider waits are re-examined. Existing scheduling adds its normal 30-second
margin to the parser's 60-second retry hint; C51 (authoritative exact reset and
quota telemetry) remains open.

The Bash regression uses a synthetic suite and actual Bash subprocesses with
local Git and simulated agents, including ten improving failed validations,
a restart, final green validation, independent review and integration. Real
suite output of a multi-task project and real Windows pnpm logs still need independent replay.

## Named test suites (C53)

See `RC8-TEST-SUITES.md` for failed-first and isolated parallel execution.
A focused failed attempt never earns outer-step credit from checks it did not
run. It can earn metric progress by proving the strict subset of previously
failing declared test IDs. Green focused results never fulfill the validation
gate: a separate complete rerun is required, including previously green cases.
