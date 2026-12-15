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

## rc4 recovery

Commands launched inside the coordinator are registered before spawning. A small trusted Python launcher waits for a one-byte permit; only after durable registration can it run the payload. On Linux the launcher execs the payload into a new session. On Windows the launcher and its descendants are assigned to a named Windows Job Object with `KILL_ON_JOB_CLOSE` before release. Windows 10/11 with working nested Job support is required; failure to assign a Job is a recoverable setup failure, not permission to run uncontained. The process registry is not an OS security sandbox. Linux descendants deliberately escaping their process group are outside this mechanism.

A verified previous process group/Job is drained on restart; pending rc4 records without a released command can be cleared automatically. Unresolved records from older releases or uncertain process identities remain visible. A known task and conflicting work are held, not all independent work. Residuals on shared repository clones conservatively hold work on that repository. Unknown coordinator residuals pause scheduling; process-caused safe mode clears when the residuals are gone. Unrelated safe modes do not clear as a side effect. Never delete or edit markers directly.

```sh
python -m orchestrator --instance DIR processes list
python -m orchestrator --instance DIR processes reconcile --as ops
python -m orchestrator --instance DIR processes reconcile --as ops --confirm-ended MARKER.json --reason "Verified old processes have ended"
```

The last command is an explicit operator attestation for legacy/unknown records, not an override for a known live rc4 group or Job. The original record and attestation are archived under `state/processes-reconciled/`. Pause first if independent jobs keep running; reconciliation requests refuse while steps are active. For a broken answer journal, the service stays up in safe mode rather than restarting indefinitely. Inspect the error and use `answer-journal retry --as ops --reason ...` or `answer-journal archive --as ops --reason ...` after checking the state; archive preserves the file for inspection.

A material change to the task mandate invalidates prior validation and review evidence. A priority-only change does not invalidate the review gate. Human approvals are separately bound to the exact installed plan revision, task, approval id and stage, so a new revision requires new approvals, even for an unchanged task. Old approval records remain for audit but do not grant rc4 approval. Where an id is ambiguous, use `approve ID --task TASK --stage start|integrate --as ops`.

Migration scope differences require explicit confirmation via `--confirm-scope-change`, and imported work must still be compatible with the new perimeter. Unintegrated candidates are revalidated and reviewed.


## rc6: errori di protocollo

`develop.protocol_error_limit` (intero positivo, default 3) conta le risposte non valide per il task, inclusa la risposta originale. La risposta originale, le successive e i log rimangono in directory agenti univoche; il recupero persistito è vincolato a mandato, HEAD e impronta dei file parziali. Lo scheduler esegue un recupero per giro, non un nuovo incarico di implementazione. Quota e credenziali restano gestite separatamente. Al limite si apre una domanda tecnica locale; la risposta autorizzata consente di riprovare il recupero. Le attività indipendenti proseguono. Non modificare direttamente lo stato. I file fuori perimetro seguono le protezioni di archiviazione già previste.

Un messaggio STOP dell'agente non arresta il coordinatore. Solo il comando di controllo STOP autenticato è un arresto volontario. Un interrupt esterno viene trattato come arresto anomalo recuperabile; nessun processo può impedire un kill esterno o lo spegnimento del sistema. Le modalità protette per problemi di integrità/audit restano attive.


## rc6: quota reset safety

Quota reset timestamps must be explicitly associated with a reset field or phrase; arbitrary ISO dates such as credential expiry are never selected. Dates beyond eight days, conflicts, expired or unknown-zone times fall back to bounded retries of useful work. Explicit IANA time zones require zoneinfo data (on Windows, optional Python tzdata); without it, backoff is used instead of guessing. On startup, under the coordinator lock, legacy unverified or implausible provider waits are re-parsed from their stored reason or replaced with a bounded fallback, logged as service_wait_repaired. Permanent credit/auth failures and disabled services are not changed. No manual state-file edits are required.
