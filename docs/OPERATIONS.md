# Operation

Use a separate instance directory containing `project.json`, `plan.json` and any instruction files. Adapt `examples/generic/` to a disposable repository first; the example URL and start SHA are placeholders. Configure agent CLIs and credentials outside the repository.

```sh
python -m orchestrator --instance /path/to/instance plan validate
python -m orchestrator --instance /path/to/instance start --approve-plan --as ops
python -m orchestrator --instance /path/to/instance status
python -m orchestrator --instance /path/to/instance stop --as ops
```

Replace `ops` with an operator authorized by the configuration. Use `supervise` to run a persistent service with automatic restart after recoverable crashes. Read the CLI help for the full command list. Do not use the example against a protected or production branch.

The service stores its plan revision, task state, logs and questions inside the instance. Never edit persistent state while the service is running.

The migration command is specifically a compatibility path for a legacy v2 instance, not a generic importer for arbitrary schedulers. Always run its preview first, and stop all legacy workers before applying migration.

## rc3 recovery

Subprocesses are registered before spawning. Startup refuses to proceed if a residual process cannot be reconciled. On Linux an ended process group can be cleared automatically; Windows and unknown/pending process records require manual reconciliation. Never remove a process record until all associated processes have ended, and retain a backup. This is a functional recovery mechanism, not a security sandbox.

A material change to the task mandate invalidates prior validation and approval evidence. A priority-only change does not. Migration scope differences require explicit confirmation via `--confirm-scope-change`, and imported work must still be compatible with the new perimeter. Unintegrated candidates are revalidated and reviewed.
