# Adapter degli agenti

Un adapter traduce un CLI in un esito normalizzato. Il motore non sa quale prodotto c'è dietro un ruolo.

## Contratto

```
run(mode, prompt, workdir, job_dir, timeout, cancel, on_start) -> AgentResult
  mode:   "code" (sviluppo nel clone del task) | "review" (sola lettura)
  esito:  ok | timeout | cancelled | quota | rate_limit | transient | auth | credit | invalid_output | error
  campi:  text, structured (review: {sha, verdict, report}), exit_code, reset_at, cost_usd,
          session_id, duration, log_path, stderr_path, detail, pid
```

Segnaposto ammessi negli argomenti del comando:

- `{prompt_file}`, `{output_file}`, `{schema_file}`, `{workdir}`;
- `{model_args}`: viene sostituito da `model_args` se `model` è valorizzato, altrimenti rimosso.

`commands.code` e `commands.review` permettono un comando diverso per ciascuna modalità.

Il prompt arriva su `stdin`; con `input` impostato a `file` o `arg` arriva come file o come argomento.

Gli esiti temporanei (`quota`, `rate_limit`, `transient`) mettono in attesa il servizio dell'agente. Gli esiti permanenti (`auth`, `credit`) richiedono un intervento umano. `error` e `invalid_output` si ritentano sul task fino a `develop.agent_error_limit` volte, poi il task si blocca.

## Adapter disponibili

| Adapter | Sessione | Costo | Orario di ripristino | Review | Verificato con il CLI reale |
| --- | --- | --- | --- | --- | --- |
| `command` | no | no | dal testo, con i pattern di `error_patterns` | JSON da stdout o da `{output_file}` | Generico: usato dai test |
| `claude-code` | `session_id` | `total_cost_usd` | dal testo (es. «resets 5:20am») | JSON dentro il risultato | Sviluppo: comando e classificazione identici alla v1/v2. Review: **non verificata** |
| `codex` | no | no | dal testo dell'errore, se presente | `--output-schema` e `--output-last-message` | Review: comando identico alla v2. Sviluppo: **non verificato** |

Funzionalità non disponibili, non simulate:

- ripresa di una sessione precedente (`resume`): nessun adapter la usa;
- costo per Codex;
- orario di ripristino strutturato.

Senza orario di ripristino si applica il backoff configurato. Non si inventano dati.

La classificazione degli errori usa prima i pattern configurati in `error_patterns`, nell'ordine credito, autenticazione, quota, rate limit, transitorio; poi le espressioni dell'adapter. Le espressioni di Claude sono quelle della v1: `LIMIT` per i limiti che si azzerano da soli, `HARD_QUOTA` per credito e login.

## Aggiungere un adapter

Creare una classe in `orchestrator/adapters/` che estende `Adapter`, sovrascrivendo `classify_failure` e `parse_output`, e registrarla in `REGISTRY`. Si aggiunge solo per un CLI effettivamente usato.
