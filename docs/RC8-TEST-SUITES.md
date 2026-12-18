# RC8 — named test suites, failed-first and parallel isolation (C53)

## Required behaviour

When a full configured test suite fails, record the exact failed case names in
persistent task state (`failed_test_retry`, bound to the task mandate and
integration base). On the next ordinary validation attempt, run those cases
first, before the normal validation sequence (existing conditional `pre_steps`
still prepare the candidate first). If any of the selected cases fail, return
only their failure evidence to development; do not run the remaining suite or
publish a candidate. Repeat with the residual failing cases. When all the
selected cases pass, run the **entire configured validation sequence from the
start**, including every named test case, even the ones just checked and the
ones that passed in older attempts. The full sequence and independent review
remain mandatory before integration. A successful subset can never satisfy
`validation_ok`.

This works across restart. A changed mandate/base or unknown selectors discard
the retry hint and require a full run. Each failed focused/full attempt counts
once under C30; a strict reduction of identifiable failures is evidence of
progress against the persistent high-water mark, not a proof that unrun tests
are green. A timeout, cancellation, launch/preparation failure or incomplete
suite does not provide a complete progress metric. No absolute attempt cap is
added. Three consecutive attempts without progress remain the default.

## Configuration

A suite is declared explicitly in `project.json`, alongside ordinary command
or HTTP-smoke steps. For example (replace the test paths with the actual
project's tests):

```json
{
  "validation": {
    "timeout_seconds": 900,
    "steps": [
      {
        "name": "unit-tests",
        "type": "test_suite",
        "parallelism": 4,
        "tests": [
          {"name": "parser", "command": ["python", "-m", "pytest", "tests/test_parser.py"], "parallel_safe": true},
          {"name": "catalog", "command": ["python", "-m", "pytest", "tests/test_catalog.py"], "parallel_safe": true},
          {"name": "integration", "command": ["python", "-m", "pytest", "tests/test_integration.py"], "parallel_safe": false, "timeout_seconds": 1800}
        ]
      }
    ]
  }
}
```

- Names identify independently runnable cases (a case may itself be a test
  file or shard). The name is unique within the suite, case insensitive.
- `parallelism` is the maximum concurrent cases **per suite** (1–32, default
  1). Existing instance validation-worker limits are separate; total potential
  concurrency is the number of active validation jobs times their suite
  limits. Start with a conservative value and tune for available CPU, RAM/disk.
- `parallel_safe: true` declares that a case is safe to overlap with other
  parallel-safe cases in that suite. Omitted/false cases are exclusive within
  their suite: previous concurrent cases finish before the exclusive case
  starts, and subsequent cases wait for it. No execution order dependencies
  between isolated cases are supported; each named case must be self-contained.
- Each attempt snapshots current candidate files (including uncommitted and
  ignored inputs), excluding `.git`, into a fresh suite directory. Each case
  receives its own physical `work` copy and `tmp` directory, separate stdout
  and stderr logs, and per-case temporary/cache paths. Relative internal links
  that remain inside the copied tree are allowed; absolute/dangling/external
  links, special files and ambiguous Windows reparse points fail closed.
  No writable hard-linked files are shared. Successful process termination is
  required before removing that case's work/temp directories. Keep summary
  and per-case logs; exceptional/orphaned directories may be retained for
  investigation. A process registry/containment failure is never a green test.
- Setup needed before the focused phase must be in applicable pre-steps or in
  each case's own command. Cases do not share test-generated artifacts. Commands
  which rely on Git metadata, a previous test's output, or a specific checkout
  absolute path cannot be moved into this mode unchanged.
- This is filesystem-directory isolation for trusted configured commands, **not
  a security sandbox, VM or container**. Absolute paths, home directories,
  ports, external DBs and services can still be shared. Configure independent
  resources for parallel cases. Cases with shared external resources across
  different suites/tasks need project-level serialization or unique resources.
  Large trees (e.g. node_modules) can make physical copies expensive: select
  suitable shards and cap concurrency. No hard links are used as optimization.
- An existing opaque `pnpm verify`, `pytest`, or Bash aggregate command remains
  backward compatible and is still run in full. An operator must expose the
  separate test selectors as named commands (or use a future native runner
  adapter). The orchestrator cannot infer arbitrary test IDs, dependency or
  isolation safety from an aggregate exit code or `failed:` line. Do not claim
  that unconverted legacy projects automatically get selective retries.

## Review and operating evidence

Validate the complete sequence with real project configurations, including
Windows native paths, nested process containment and stop/restart. The
regressions use real local Python processes, real Git and simulated agents.
They cover two simultaneously running child processes with different writable
working and temporary directories, exclusive barriers, durable registry
ownership, retained failure IDs, restart, the focused-failure/green-full
sequence, and detection of a regression in a formerly green case. Independent
review, full suite and the rc8 existing native/replay gates remain mandatory.
No deployment or project configuration migration is authorized by this change.
