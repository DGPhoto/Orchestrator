# Orkestrator 4.2 — protocollo semplificato della modalità Git (decisione D12) e note di Claude

Data: 25/12/2026. La decisione dell'operatore è in D12 (ROADMAP.md); qui le note di realizzazione di Claude.

## Protocollo deciso dall'operatore (D12)

1. **Scan:** finché non ha un task, la macchina remota legge spesso il repository di servizio cercando offerte.
2. **Presa in carico:** la macchina marca il task come **accepted**. Se la presa in carico non arriva in tempi
   rapidi, il motore pubblica **revoked** e passa oltre (offre il task a un'altra macchina).
3. **Heartbeat:** dopo l'accettazione, la macchina aggiorna l'heartbeat all'intervallo stabilito; basta un "touch"
   del file.
4. **Revoca:** se la macchina salta **3 heartbeat**, il motore pubblica **revoked** e riassegna il task.

Sostituisce la sequenza offerta/presa in carico/via di 09: più semplice, con la revoca come unico meccanismo di
recupero.

## Note di realizzazione (Claude)

- **Il "touch" in Git deve cambiare il contenuto.** Git non registra la data di modifica dei file: un touch senza
  modifiche non produce un commit e il motore non vede niente. L'heartbeat scrive quindi nel file un contatore
  crescente (e l'istante, solo informativo); l'età la misura il motore con il proprio orologio.
- **Doppio lavoro dopo una revoca.** Una macchina revocata può essere ancora al lavoro (rete persa, non morta).
  Regola: prima di ogni heartbeat e prima di pubblicare un risultato la macchina rilegge il proprio task; se è
  revoked, si ferma e non pubblica. Il motore accetta un risultato solo dalla macchina e dal tentativo correnti
  (nuovo identificativo di tentativo a ogni riassegnazione). Per i test un lavoro doppio costa solo tempo; per lo
  sviluppo può consumare quota, quindi lo sviluppo via Git resta dopo le prove di maturità (07, 09).
- **Due macchine che accettano lo stesso task.** Il motore offre ogni task a **una sola** macchina per volta (nel
  ramo `dispatch/<macchina>`): non c'è gara. Se non accetta in tempo, revoked e offerta alla successiva.
- **Frequenza di scan:** ogni 30–60 secondi da inattiva è un buon compromesso con i limiti del servizio Git; da
  occupata la macchina rilegge solo al momento dell'heartbeat.
- **Valori iniziali da provare:** presa in carico entro 2–3 minuti; heartbeat ogni 5 minuti; revoca dopo 3 mancati
  (15 minuti). Restano valide le altre parti di 09: repository privato separato, solo dati strutturati, 32 commit.

## Aggiunta: stato online/offline e contenuto dell'heartbeat (decisione D13)

**Decisione dell'operatore.** Ogni macchina ha un marker **online/offline**. Se non risponde per un po', il suo task
diventa revoked e la macchina offline; quando torna a rispondere, torna online. Il file di heartbeat contiene solo
la data e ora attuali della macchina, con il fuso orario (per esempio `2026-12-25T01:20:00+01:00`).

**Note di realizzazione (Claude).**
- **Chi scrive lo stato.** Lo scrive il motore, nel ramo `dispatch/<macchina>` (un solo scrittore per ramo); la
  macchina scrive solo il proprio heartbeat e i propri task.
- **Passaggi.** online → offline dopo 3 heartbeat mancati, con revoca del task in corso nello stesso aggiornamento.
  offline → online al primo heartbeat nuovo; prima di ricevere un'offerta la macchina rilegge i propri task, trova
  quelli revoked, interrompe eventuali processi rimasti e li chiude.
- **L'heartbeat con data e ora funziona** perché il contenuto cambia a ogni scrittura, quindi c'è sempre un commit.
  Il fuso orario è utile per leggerlo e per i log. L'età dell'heartbeat la misura comunque il motore con il proprio
  orologio, dal momento in cui vede il commit nuovo, perché l'orologio della macchina remota può essere sbagliato.
- **Orologio sbagliato.** Il motore confronta l'ora dell'heartbeat con la propria e, se la differenza supera qualche
  minuto, mostra un avviso ("orologio della macchina sfasato di N minuti"), senza cambiare lo stato online/offline.
- **Dashboard (R08).** Per ogni macchina: online/offline, ultimo heartbeat (ora della macchina e età misurata dal
  motore), task in corso, eventuale sfasamento dell'orologio.

## Correzione dell'operatore a D13 (25/12/2026)

Lo sfasamento dell'orologio non interessa: conta solo il momento del commit di heartbeat. Si toglie quindi l'avviso
"orologio sfasato" e la voce corrispondente della dashboard. Nota di realizzazione: la data scritta nel commit viene
anch'essa dall'orologio della macchina remota, quindi il motore usa come "ora del commit" il momento in cui vede
comparire il commit nuovo sul servizio Git (o l'ora di ricezione registrata dal servizio, dove disponibile).
