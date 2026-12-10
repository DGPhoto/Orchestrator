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
  checks it again afterwards. Exact ordered lifecycle lines (`$ command` or
  `> command`) identify entry into later child scripts. The profile includes
  the script bodies; changing it does not earn inner-stage progress credit.
  Unknown/ambiguous shell constructs, duplicate bodies or recursive scripts do
  not receive inner-stage credit. This is diagnostic evidence from trusted
  validation commands, not a security sandbox or an acceptance decision.
- Within a recognized stage, complete TypeScript, Biome and Vitest diagnostics
  can prove a strict multiset reduction. TypeScript line/column changes do not
  create new identities; Biome uses file/rule identities and its error count;
  Vitest uses failing test identities and a consistent summary, with no
  reduction of total/passed tests or increase in skips. These aggregate checks
  do not prove that the underlying test suite has identical coverage.
  Unsupported/incomplete output or arbitrary changes of error text do not earn
  credit. A timeout does not supply a complete diagnostic metric.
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
under native Windows load. Do not publish an `engine/*` tag before David's
release authorization. The development branch cannot trigger deployment.
