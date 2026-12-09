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
