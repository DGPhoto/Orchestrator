# Orchestrator

## Start here

New to Orchestrator, or never used a command line? Follow the step-by-step guide for beginners,
from installing Python to your first finished task:

- English: [docs/guide/QUICKSTART-EN.md](docs/guide/QUICKSTART-EN.md)
- Italiano: [docs/guide/GUIDA-RAPIDA-IT.md](docs/guide/GUIDA-RAPIDA-IT.md)

Never put personal data, passwords or customer data in a project or in a task: they are sent to the AI services.

The rest of this page is technical documentation.

Generic, persistent and configurable AI-assisted software development orchestrator.

Coordinates coding, validation, independent review, fixes and controlled Git integration. Python 3.10+ and Git; the engine uses only the Python standard library. Agent CLIs are configured separately.

**Version: 3.0.0-rc8 — release candidate, not approved for deployment.**

```sh
python -m orchestrator --version
python -m orchestrator --help
python -m unittest discover -s tests -v
```

See `examples/generic/` and `schemas/` for the project and plan configuration, and `docs/ADAPTERS.md` for the adapter contract. Project-specific configuration, operational state, credentials and legacy project source are not included in this repository.

Development candidates require independent review before promotion.

The validation and agent commands run under the coordinator's OS identity; this version does not provide a security sandbox. Only run trusted workloads in an appropriate environment.

RC7 managed-engine development: see `docs/design/rc7-supervisor-mandate.md` and `docs/RC7-OPERATIONS.md`. The stable local parent is `python -B -m supervisor_runtime --config FILE`. Independent review and native tests are required before use.

RC8 validation stagnation policy and supervisor fixes: see `docs/RC8-VALIDATION.md`. Development candidate; no engine tag is authorized.
