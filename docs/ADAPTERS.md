# Adapter degli agenti

Un adapter traduce un CLI in un esito normalizzato. Il motore non sa quale prodotto c'è dietro un ruolo.

## Contratto

```
run(mode, prompt, workdir, job_dir, timeout, cancel, on_start) -> AgentResult
  mode:   "code" (sviluppo) | "review" (sola lettura) | "recover_code" | "recover_review"
  esito:  ok | timeout | cancelled | quota | rate_limit | transient | auth | credit | invalid_output | error
  campi:  text, structured (stato normalizzato o review: {sha, verdict, report}), exit_code, reset_at, cost_usd,
          session_id, duration, log_path, stderr_path, detail, pid
```

Segnaposto ammessi negli argomenti del comando:

- `{prompt_file}`, `{output_file}`, `{schema_file}`, `{schema_json}`, `{workdir}`;
- `{model_args}`: viene sostituito da `model_args` se `model` è valorizzato, altrimenti rimosso.

`commands.code` e `commands.review` permettono un comando diverso per ciascuna modalità.

Il prompt arriva su `stdin`; con `input` impostato a `file` o `arg` arriva come file o come argomento.

Gli esiti temporanei (`quota`, `rate_limit`, `transient`) mettono in attesa il servizio dell'agente. Gli esiti permanenti (`auth`, `credit`) richiedono un intervento umano. `error` usa `develop.agent_error_limit`. `invalid_output` usa invece `develop.protocol_error_limit` (default 3 risposte non valide, inclusa la prima). Il recupero corregge la risposta, non rilancia il mandato di coding. Vedi sotto.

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

## rc6: protocollo strutturato e recupero

Il coder restituisce un JSON con `status`, `report`, `question`, `category`, `options` e `recommendation`. Gli stati sono `DONE`, `CANDIDATE`, `STOP`; STOP è una richiesta di blocco del solo task. La review mantiene `sha`, `verdict`, `report`. Gli adapter verificano localmente tipi e campi; non cercano l'ultimo JSON o STATUS arbitrario. Le varianti Markdown innocue della dichiarazione testuale sono accettate soltanto in assenza di un contratto strutturato richiesto. Contraddizioni, campi mancanti e JSON invalido non autorizzano promozioni.

`agents.<id>.structured_output` (`auto`, `true`, `false`) controlla l'aggiunta automatica di schema ai comandi riconosciuti: Claude print JSON (`--json-schema`) e Codex exec (`--output-schema`, file del messaggio finale). `false` non rimuove flag espliciti già configurati. Con uno shim Windows `.cmd/.bat` Claude non inietta automaticamente un argomento JSON non collaudato. Per wrapper non riconosciuti, configurare esplicitamente il comando compatibile con `{schema_file}`/`{schema_json}`. Verificare le versioni installate: non è stato eseguito il CLI reale in rc6.

`commands.recover_code` e `commands.recover_review` sono opzionali. Per i CLI nativi riconosciuti il recupero usa una sessione nuova in una directory scratch separata dal clone, senza tool Claude/MCP o con sandbox read-only Codex. Per wrapper generici, il comando configurato riceve solo il prompt di recupero nella directory scratch; non è un isolamento OS. Non usa resume della sessione originale. Per una dichiarazione mancante il recupero deve citare evidenza narrativa originale; ciò non prova l'intenzione dell'agente, e il candidato resta soggetto a validazione e review. Una contraddizione o assenza di evidenza resta bloccabile. La review può riparare il formato solo mantenendo SHA, verdetto e report originali verificabili; non inventa un nuovo gate.
