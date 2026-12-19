# C30B — Diagnosi prima dell’intervento dell’operatore

Questa modifica aggiorna il comportamento alla soglia descritto in
[RC8-VALIDATION.md](RC8-VALIDATION.md). Restano valide le regole di progresso
e la soglia configurata in `validation.max_consecutive_failures` (default 3).
Non esiste un limite complessivo ai tentativi con progresso verificato.

Alla prima stagnazione la pipeline salva `diagnosis_pending` in
`validation_progress` e accoda il task al reviewer con lo step `review`.
Il reviewer riceve comando, percorso del log e parte finale dell’output del
miglior esito e degli ultimi tre tentativi falliti. Il prompt include fino a
24.000 caratteri di diff dalla base, con estratti dei nuovi file consentiti
se c’è spazio. Il reviewer può esaminare il clone in sola lettura.

La risposta usa il contratto di review e lo SHA di HEAD. Con
`CHANGES_REQUIRED` e report non vuoto il coder riceve la diagnosi nei
successivi giri dell’episodio. La pipeline salva insieme diagnosi, ritorno
a sviluppo e azzeramento di `validation_failures`. Conserva il miglior esito,
il totale dei fallimenti e i test da riprovare per primi. La diagnosi consuma
una review ma non pubblica un gate e non approva alcun candidato.

Con `STOP`, risposta strutturata inadatta alla diagnosi o nuova stagnazione
nello stesso episodio, la domanda tecnica `validation_stagnation` riguarda
solo il task interessato. Restano separati i controlli di integrità, gli
errori di protocollo e le pause del servizio. Il registro riporta gli eventi
`validation_diagnosis_requested`, `validation_diagnosed` e
`validation_stagnation`.

Un riavvio conserva la richiesta pendente o la diagnosi già applicata.
Validazione verde, cambio di mandato o di base chiudono l’episodio.
Gli stati rc7 mantengono la regola della prima osservazione di riferimento.
Per rc8.5 i campi aggiuntivi sono facoltativi. Se manca il log storico del
miglior risultato il prompt lo segnala e conserva la metrica precedente.
I task già bloccati restano tali.

Prove dedicate con `python -m unittest discover -s tests -p "test_c30b_*.py" -v`.
