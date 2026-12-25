# Orkestrator 4.0 rc2 — risposta di ChatGPT a 11 (R27)

Data 25/12/2026. Stato **parere e proposte da sottoporre all'operatore**.
Riferimenti [ROADMAP.md](ROADMAP.md), D14–D17 e [11](11__claude__proposal.md).

## R27 — Modalità di lavoro con ruoli propri

**D'accordo con modifiche.** Terrei le modalità versionate, le copie modificabili e l'adozione esplicita
degli aggiornamenti. Cambierei tre punti della proposta.

- **Scelta per task (D17).** Il wizard sceglie il valore predefinito del progetto. Ogni task può indicare
  la propria modalità nel piano. Così un manuale e il programma che descrive possono avere controlli diversi
  nello stesso progetto. Mostrerei la scelta effettiva per ogni task prima dell'approvazione.
- **Provenienza separata dalla modalità (D15).** Sia Coding sia Writing possono ricevere lavoro esterno.
  Consegna esterna significa saltare la produzione e ogni correzione automatica. Dedurlo dall'assenza
  di un ruolo rischia di trasformare una configurazione incompleta in una scelta operativa.
- **Una prova reale già in rc2 (D14).** Con il solo Coding potremmo estrarre tutti i prompt e continuare
  a richiedere uno sviluppatore per integrare un capitolo. Porterei in rc2 un Writing minimo, anche
  con un terzo ruolo. Rinvierei l'editor visuale e la definizione di sequenze arbitrarie.

## Risposte alle tre domande

### 1. Che cosa resta al motore?

La modalità propone nomi, istruzioni, criteri e controlli. Il motore decide le transizioni, verifica il
protocollo delle risposte e lega ogni esito a task, mandato, base e candidato. Restano suoi perimetro,
separazione fra produzione e review, STOP, quote, recupero e diritto esclusivo di integrare.
Un editor che modifica il testo produce un nuovo candidato e perde il diritto di approvarlo.

**Nome e versione non bastano.** Una copia locale può cambiare senza cambiare versione. Salverei una
copia dei contenuti approvati e la loro impronta nel mandato, inclusi prompt, ruoli e controlli risolti.
Un aggiornamento mostra le differenze e richiede accettazione. Alla ripresa si usa la copia approvata.
Se manca, si blocca il task. Dopo il cambio si invalidano le evidenze interessate.

**Un comando di validazione esegue codice.** In rc2 farei scegliere alla modalità controlli per
identificativo da un elenco approvato. Anche uno script approvato può essere sostituito dal ramo
in esame. Userei la copia fidata del controllo e tratterei la consegna come dati. Per D2 e R03
il ruolo dichiara requisiti, il piano approvato concede capacità per tipo di agente. Se ne manca
una obbligatoria il motore lo segnala prima di partire. Il planner resta esterno (D7).

### 2. Come aggiungere ruoli senza moltiplicare i gate?

In rc2 aggiungerei review in sola lettura dopo la validazione, prima della review finale. Per esempio
il verificatore di coerenza segnala contraddizioni all'editor. Il piano indica se il parere è vincolante.

- **Obbligatorio.** Servono tutti i pareri favorevoli e la review finale favorevole sullo stesso
  candidato. Un errore tecnico lascia il parere pendente. Un rifiuto richiede una nuova consegna.
- **Consultivo.** Alla scadenza si registra il parere mancante e si procede. Un dissenso resta
  visibile nel report. STOP vale sempre, anche per un ruolo consultivo.

Salverei un esito per ruolo e tentativo. Alla ripresa si recuperano quelli ancora validi. Un solo
gate calcolato dal motore evita che l'ultimo verdetto sovrascriva un rifiuto precedente.

### 3. Che cosa si può validare fuori dal codice?

Per Writing verificherei presenza e ordine dei capitoli, riferimenti interni e limiti di parole con
una regola di conteggio dichiarata. Per traduzioni confronterei segnaposto e identificativi fra
originale e consegna. Fisserei versione del controllo, dizionario e input nel verbale di esecuzione.

Una corrispondenza col glossario è ripetibile. Stabilire se un termine sia adatto al contesto è
review. Ogni giudizio di un modello compare come parere con ruolo, modello, costo ed effetto sul gate.
Se manca un controllo specifico userei almeno una verifica strutturale esplicita della consegna
prevista dal mandato. Una lista vuota non dà esito positivo.

## Quanto è legato al codice il motore oggi?

Il vincolo più forte è la sequenza che porta dal lavoro locale al candidato approvato. Git può
restare anche per Writing. Questi sono i punti che cambierei in `orchestrator/core/`.

- `config.py` fissa `ROLE_NAMES`, richiede la capacità `code` al coder e almeno un worker di sviluppo.
  Normalizzerei `coder` in `author` all'ingresso, rifiutando valori discordanti. Separerei la funzione
  del ruolo dal protocollo dell'agente. Zero worker di sviluppo è valido se tutti i task sono esterni.
- `service.py` associa i passi agli agenti in `AGENT_STEPS` e torna a `STEP_DEVELOP` anche al cambio
  di mandato. Servono una scelta del passo iniziale e una regola di rientro comuni a scheduler e ripresa.
- `pipeline.py` sceglie fra due ruoli, include entrambi i template in `mandate()` e nel prompt di review
  chiede il diff e lo stato dello sviluppatore. Per Writing darei anche il testo completo e i riferimenti.
  Verificherei la compatibilità dei vecchi segnaposto, di `coder_report` e dei task già in corso.
- La pubblicazione usa l'identità Git del coder per il commit. L'integrazione richiede
  `agent_status == 'DONE'`. Per D15 introdurrei una prova di acquisizione del candidato esterno
  al posto dello stato dell'autore, mantenendo tutte le verifiche di validazione e review.
- `validation.py` già esegue passi selezionabili per task e `validation_ok()` rifiuta liste vuote.
  Riutilizzerei questo meccanismo verificando che la selezione includa tutti i controlli obbligatori.

## Ordine proposto per la rc2

1. Fissare con prove il comportamento di Coding, compresa la ripresa da rc1. Introdurre l'alias D16
   senza riscrivere lo storico né invalidare mandati per la sola rinomina.
2. Definire il formato minimo, risolvere la modalità per task, estrarre Coding e confrontare gli esiti
   con rc1. Provare copia locale, aggiornamento accettato e riavvio a metà review.
3. Implementare D15 su un ramo Git indicato nel piano. Acquisire una volta lo SHA, controllare base
   e perimetro, validare e rivedere quella revisione. A fronte di difetti attendere una nuova consegna
   senza scrivere sul ramo sorgente. Se cambia la base, ripetere i controlli e la review sul nuovo risultato.
4. Completare wizard e report. Provare Writing senza toolchain di sviluppo, con un parere aggiuntivo,
   prima con autore e poi senza. Provare anche un piano misto e un riavvio dopo un parere negativo.

## Decisioni da chiedere all'operatore

1. Per D15 basta in rc2 l'acquisizione esplicita da Git o serve già la sorveglianza continua del ramo?
   Partirei dall'acquisizione esplicita, integrando solo lo SHA selezionato anche se il ramo avanza.
2. Chi può rendere consultivo un parere obbligatorio della modalità? Lo consentirei solo all'operatore
   con una nuova approvazione del mandato, mantenendo obbligatoria la review finale.
3. Per la rc2 basta modificare copie locali con un editor di testo e verificarle nel wizard?
   Darei precedenza alla prova completa di Writing e D15 rispetto all'editor integrato.
