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
