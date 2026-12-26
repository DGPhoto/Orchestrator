# Orkestrator 4.1 — proposta di roadmap

Stato: **bozza in discussione** (24/12/2026). Autori: operatore, Claude; incorpora le proposte di ChatGPT.
Regole della discussione: [README.md](README.md).

## Contesto

La 4.0 rc1 è in sviluppo con il motore 3.0 (rc8): installazione con solo Python, menu, procedura guidata, archiviazione
GitHub/Google Drive/cartella locale, più progetti, quote, report, nuovo nome. Lo sviluppo ha mostrato tre limiti che la
4.1 deve affrontare per primi:

1. **Lentezza dell'integrazione.** Ogni task richiede circa un'ora di test. Quando un task viene integrato, ogni altro
   task già approvato ripete test e review sulla nuova base, anche se la base è cambiata in file che non tocca. Un
   task di sola documentazione ha ripetuto l'ora di test tre volte di seguito.
2. **Test instabili.** Alcuni test del motore dipendono dal tempo reale o dall'elenco dei processi di tutta la macchina:
   con più suite in parallelo falliscono a caso e bloccano task corretti (corretto in parte da V42 e V38).
3. **Archiviazione su Google Drive e cartella locale.** È la parte che ha richiesto più correzioni bloccanti (V19, V24,
   V30 e le verifiche V4RC1.2–1.5): salvataggi dell'utente durante l'aggiornamento, nomi che differiscono solo per le
   maiuscole, collegamenti, file di sistema, cartelle scomparse. Git gestisce questi casi da solo.

La 4.0 non riceve altre funzioni: solo correzioni bloccanti. Tutto quello che segue è per la 4.1 o successive.

## Decisioni dell'operatore (24/12/2026)

- **D1.** Git è l'archiviazione principale. Google Drive e la cartella locale diventano **Beta**.
- **D2.** `plan.json` deve poter dichiarare le **skill e i server MCP** utili al progetto, **divisi per tipo di agente**
  (per esempio Claude e ChatGPT/Codex).
- **D3.** La ripresa automatica all'avvio della macchina deve essere **facoltativa e configurabile**.
- **D4.** Task e test devono essere **parallelizzabili il più possibile**, per uno sviluppo più veloce.
- **D5.** Il planner deve poter **dividere un task in parti**.

## Decisioni dell'operatore dopo la discussione (24/12/2026, su 01__chatgpt e 02__claude)

- **D6.** **L'aggiornamento del motore (R19) è la priorità più alta della 4.1**, non va rinviato alla 4.2: permette di
  migliorare Orkestrator un po' alla volta mentre lavora. Si applicano le garanzie proposte da ChatGPT per R19: punto
  sicuro globale, drain esplicito, installazione atomica, periodo di prova e ritorno automatico alla versione precedente
  con evidenze; mai una release candidate promossa in automatico, mai un aggiornamento parziale dei processi.
- **D7.** **Il Project Planner (R01, R02) è un prodotto a parte**, sviluppato in modo indipendente dal motore. Comunica
  con Orkestrator solo attraverso un `plan.json` valido, che il motore verifica e l'operatore approva come oggi.
- **D8.** Tutte le altre modifiche di `01__chatgpt__response.md` e `02__claude__response.md` sono approvate, compresi:
  integrazione a gruppi con validazione completa del risultato combinato e senza la scorciatoia dei file disgiunti (R04);
  nessuna promozione su un nuovo tentativo verde e nessuna quarantena implicita (R05); R17, R13, R14, R16 e una riserva
  statica per le review (R21) anticipati; classificazione C59–C75 della tabella in `02__claude__response.md`.

## Decisioni dell'operatore su R24 e R25 (24/12/2026, su 03/04__claude__proposal e 05__chatgpt__response)

- **D9.** Approvati **R24** (Python incluso) e **R25** (controllo di memoria, CPU e disco) con tutte le modifiche di
  `05__chatgpt__response.md`:
  - R24 pilota e R25 minimo (prenotazioni sotto un unico lock, limiti statici, misure, attese visibili) in
    **tranche A**, insieme a R19, R17, R11 e R18; R19 resta primo anche se firma o build ritardano la distribuzione
    generale;
  - motore e interprete aggiornati come **coppia unica** con un puntatore atomico; il ritorno indietro funziona anche
    con il nuovo interprete guasto; mai ripiego silenzioso sul Python di sistema;
  - prenotazioni estese alle parti parallele della suite (R04) con riserva statica per review e recuperi (R21);
    modalità prudente con RAM sconosciuta; registro comune delle prenotazioni separato da V14B;
  - build esterne verificate (build propria solo dove non bastano), firma Windows e firma/notarizzazione macOS per
    il rilascio pubblico, Git scaricato alla prima necessità con consenso (R06); supportate solo le combinazioni
    provate con R17;
  - stesse misure riusate per la dashboard (R08), la diagnosi dello spazio e le notifiche (R10).

## Decisioni dell'operatore per la 4.0 rc2 (25/12/2026)

- **D14.** Orkestrator deve servire a **qualunque progetto che richieda coordinazione tra agenti**, non solo al codice
  (documenti, ricerche, traduzioni, contenuti, dati...): mandati, validazione e review restano, ma i passi e i
  controlli non devono presupporre un linguaggio di programmazione o una suite di test.
- **D15.** Modalità **solo validazione e review** ("0 crafter"): Orkestrator non produce il lavoro, lo riceve (per
  esempio da un ramo Git aggiornato da persone o da altri strumenti) ed esegue validazione, review e integrazione.
- **D16.** Il ruolo **coder** viene rinominato con un nome generico (**author**, scelto dall'operatore il 25/12), mantenendo `coder` come sinonimo accettato nelle configurazioni esistenti.

- **D17.** **Modalità di lavoro (mode)** aggiornabili e modificabili, una per tipo di task, ciascuna con i propri ruoli e
  le loro istruzioni (es. Writing: author = scrittore, reviewer = editor di bozze, più eventuali ruoli aggiuntivi).
  La modalità attuale è **Coding** (coder e reviewer). Proposta di dettaglio R27 in `11__claude__proposal.md`.

- **D18.** Precisazione dell'operatore su D17 (dopo `12__chatgpt__response.md`): una modalità contiene **solo skill e
  istruzioni per gli agenti di ciascun ruolo**; il motore (passi, gate, integrazione) non cambia per modalità. Restano
  quindi fuori da R27 le sequenze di passi per modalità e i controlli definiti dalla modalità. Le parti che richiedono
  comunque il motore (D15 solo review, ruoli aggiuntivi, controlli di validazione non di codice) vanno trattate a
  parte.

- **D19.** D15 (modalità solo validazione e review) **resta nella 4.0 rc2**, come unica eccezione al motore invariato di
  D18. Primo passo, come proposto in `12__chatgpt__response.md`: acquisizione esplicita da un ramo Git indicato nel
  piano (si integra solo lo SHA acquisito anche se il ramo avanza); niente scrittura sul ramo sorgente; con difetti si
  attende una nuova consegna; la sorveglianza continua del ramo viene dopo. Il terzo ruolo come passo separato è
  rinviato a quando servirà.

- **D20.** Le notifiche (R10) comprendono anche l'**email**, con livello configurabile (INFO, WARN o ERROR: si
  ricevono gli eventi di quel livello e dei livelli più gravi). Note di Claude: invio con la sola libreria standard
  (SMTP con TLS), password mai nel `project.json` né nei log (file locale con permessi ristretti o variabile
  d'ambiente), email di prova dalla procedura guidata e da `doctor`, raggruppamento degli eventi ripetuti per non
  inondare la casella, nessun contenuto sensibile (codice, segreti, log grezzi) nel testo, solo riassunto e comando da
  eseguire; un errore di invio non ferma mai il lavoro.

## Decisioni dell'operatore sulla 4.2 (25/12/2026)

- **D10.** Proposta **R26** (lavoratori su altre macchine via SSH, `06__claude__proposal.md`) aggiunta alla 4.2, da
  discutere con ChatGPT. Piattaforme dei lavoratori: prima **Linux** fino a maturità, poi **macOS**, **Windows per
  ultimo ed eventuale**. L'operatore propone di valutare l'heartbeat via SSH o via Git, con un ramo separato per ogni
  macchina che contiene heartbeat e log.

- **D11.** Dopo `07__chatgpt__response.md`: va prevista anche la **modalità Git** per le macchine non raggiungibili
  via SSH. Heartbeat via Git ogni **5–10 minuti**; il ramo della macchina contiene heartbeat, `logs/`, `tasks/` e
  simili. Proposta di dettaglio in `08__claude__response.md`, da discutere con ChatGPT.

- **D12.** Protocollo semplificato della modalità Git: la macchina libera fa scan frequenti del repository finché
  non prende un task e lo marca **accepted**; se la presa in carico non arriva in tempi rapidi il motore pubblica
  **revoked** e passa oltre; dopo l'accettazione heartbeat all'intervallo stabilito (basta un "touch" del file);
  dopo **3 heartbeat** mancati il motore pubblica **revoked** e riassegna il task. Note di realizzazione in
  `10__claude__response.md`.

- **D13.** Marker **online/offline** per ogni macchina: se non risponde per un po' il task è revoked e la macchina
  passa offline; quando torna a rispondere torna online. Il file di heartbeat contiene la data e ora attuali della
  macchina con il fuso orario; conta solo il momento del commit di heartbeat (nessun controllo dello
  sfasamento dell'orologio). Note in `10__claude__response.md`.

### Sequenza 4.1 aggiornata

- **A — aggiornamento sicuro e misura:** R19 con le garanzie di D6, R17 (prove native, necessarie per R19), R05,
  telemetria di R04, limite di spazio R18, checkpoint minimo di R11 come base per il ritorno indietro di R19,
  R24 pilota (Python incluso) e R25 minimo (controllo delle risorse), come da D9.
- **B — integrazione più rapida:** R04 a gruppi, R13, R14, R16, riserva statica di R21; C61, C62, C64.
- **C — configurazione sicura:** R06, R07, R03 (contratto delle capacità, anche per il planner esterno).
- **D — operatività:** R08, R10, R12, R15, R09, resto di R11 e voci C59–C75 classificate 4.1.
- **Prodotto separato:** Project Planner (R01, R02), in parallelo, con rilascio proprio.
- **4.2:** R21 dinamico, R22, R23, R26 (lavoratori remoti, D10).

## Proposte

### Priorità alta

**R01 — Project Planner.** L'utente descrive il progetto a parole. Il planner fa domande di chiarimento, poi propone
architettura, task, dipendenze, perimetri (`allowed_paths`) e criteri di accettazione in un `plan.json` normale. Un
secondo agente rivede il piano (fattibilità, sicurezza, completezza); l'utente lo approva. Il planner è un modulo
separato dal motore e non può mai estendere da solo un piano già approvato. (ChatGPT; D5)

**R02 — Divisione dei task.** Il planner divide un task troppo grande secondo regole esplicite: prima un modulo di base
nuovo con i suoi test (perimetro stretto, nessun file condiviso), poi un task di collegamento che lo usa. Durante lo
sviluppo della 4.0 questa tecnica, applicata a mano (V10A, V11A, V13A, V14A, V14B, V15A), ha permesso di far lavorare
più coder in parallelo. Il planner propone la divisione; l'utente la approva. (D5)

**R03 — Capacità per agente in `plan.json`.** Nuova sezione facoltativa, per esempio:

```json
"capabilities": {
  "claude": {"skills": ["pdf"], "mcp": [{"name": "browser", "required": false}]},
  "codex":  {"mcp": [{"name": "database-docs", "required": true}]}
}
```

- Solo nomi e riferimenti: i segreti restano in `env.set`, mai nel piano.
- Il motore passa a ogni agente solo le capacità del suo tipo, nel formato che quell'agente si aspetta.
- `ork doctor` verifica che le capacità richieste siano installate e raggiungibili; quelle obbligatorie mancanti
  bloccano l'avvio con un messaggio chiaro.
- Un task può restringere le capacità (per esempio nessun accesso alla rete), non allargarle oltre il piano.
- Aggiungere una capacità richiede l'approvazione umana; un agente non può mai aggiungerla da solo.
- Il planner (R01) suggerisce le capacità adatte al tipo di progetto. (D2)

**R04 — Parallelismo di task e test.** (D4)
- Perimetri fini proposti dal planner; i file condivisi (documenti generali, moduli centrali) assegnati a pochi task.
- Durante lo sviluppo: test selettivi, cioè solo quelli che toccano i file cambiati.
- Prima dell'integrazione: suite completa divisa in parti che girano in parallelo, con isolamento tra suite (cartelle
  temporanee, ambiente, nessun effetto dei processi estranei).
- Integrazione senza ripetere test e review quando la base è cambiata solo in file che il task non tocca e l'unione
  è pulita; in caso di sovrapposizione, ripetizione come oggi.
- Più integrazioni in un solo giro quando i task non si sovrappongono.

**R05 — Test affidabili.** Nessun limite di tempo reale nei test del motore (orologio iniettato); test instabili
rilevati, ripetuti una volta e segnalati come tali invece di bloccare un task corretto.

**R06 — Git prima di tutto.** (D1)
- Procedura guidata: GitHub come scelta predefinita; repository Git locale come alternativa stabile senza account;
  Google Drive e cartella locale come **Beta**, con un avviso chiaro su cosa significa.
- Installazione di Git automatica dove manca (Windows: versione portabile; macOS: strumenti da riga di comando).
- I progetti Beta restano supportati; nessuna migrazione forzata.

**R07 — Sicurezza minima per non tecnici.** Profili di esecuzione con privilegi limitati, avviso per le operazioni
rischiose, protezione di credenziali e file sensibili, nessuna pubblicazione automatica in produzione. `allowed_paths`
limita i file modificabili ma non è un isolamento del sistema: va detto chiaramente. (ChatGPT)

**R08 — Dashboard multiprogetto.** Pagina HTML locale in sola lettura, basata sul report di V13 e sul coordinamento di
V14B: progetti, stato, worker, percentuale, domande aperte. I controlli interattivi vengono dopo. (ChatGPT)

### Priorità media

**R09 — Ripresa all'avvio facoltativa.** Spenta di default. Se attivata, Orkestrator riparte da solo dopo un riavvio
della macchina (servizio utente su Linux, LaunchAgent su macOS, attività pianificata su Windows), solo per i progetti
scelti. Si attiva e disattiva dal menu e dalla riga di comando. (D3)

**R10 — Notifiche solo importanti.** Decisione richiesta, blocco che richiede una persona, quota esaurita, milestone,
arresto anomalo, release pronta. Riepilogo giornaliero senza ripetere le notifiche ancora aperte. (ChatGPT)

**R11 — Checkpoint.** `ork checkpoint create|list|restore` con anteprima prima del ripristino. Contiene versione del
codice, revisione del piano e configurazione; non promette di ripristinare database esterni o rilasci già pubblicati.
(ChatGPT)

**R12 — Pacchetto diagnostico.** `ork doctor --export` produce un archivio da dare a un tecnico o a un assistente, senza
credenziali né dati personali. (ChatGPT)

**R13 — Approvazioni non ripetute.** Una nuova revisione del piano non chiede di nuovo l'approvazione per i task che non
cambia e da cui non dipende niente di cambiato. Le regole su dipendenze e mandati restano rigorose. (ChatGPT)

**R14 — Perimetro esplicito.** Mai l'intero repository come perimetro predefinito di un task nuovo: va scelto
esplicitamente. (ChatGPT)

**R15 — Percentuale ed ETA migliori.** Ponderate per complessità e calcolate su durate storiche, dipendenze, quota e
worker disponibili, non solo sul numero di task. (ChatGPT, Claude)

**R16 — Etichetta della review.** Distinguere la review indipendente (un altro modello) dalla review dello stesso modello
in una sessione separata. (ChatGPT)

**R17 — Test nativi su Windows e macOS** in integrazione continua. Oggi queste piattaforme si verificano soprattutto
leggendo il codice. (Claude)

**R18 — Pulizia automatica** di log e clone vecchi con un tetto di spazio, seguito di V43: il disco non deve mai
riempirsi. (Claude)

**R19 — Aggiornamento del motore tra un task e l'altro** anche durante un lavoro lungo, senza fermarlo a mano. (Claude)

**R20 — Note dal campo** non ancora coperte dalla 4.0: costi e chiavi API, risposte e mandati, piano e approvazioni,
operatività (elenco interno C59–C73).

### 4.2

**R21 — Worker dinamici e scheduling consapevole della quota**, con una riserva per review e recuperi. (ChatGPT)

**R22 — Esecuzione isolata degli agenti** (container o sandbox del sistema operativo). (ChatGPT)

**R26 — Lavoratori su altre macchine via SSH**: sviluppo e validazione su macchine diverse, un solo motore, Git
come canale dei risultati, heartbeat via SSH e/o ramo Git per macchina; prima Linux, poi macOS, Windows ultimo ed
eventuale (D10). Dettagli in `06__claude__proposal.md`. (Operatore e Claude)

**R23 — Console locale interattiva**, leggera, senza framework pesanti: resta la regola della sola libreria standard
Python per il motore. (ChatGPT)

## Opinione di Claude sulle decisioni D1–D5

- **D1, Git prima di tutto: d'accordo, convinto.** È la decisione con più effetto sulla qualità. Quasi tutti i difetti
  bloccanti della 4.0 sono nati dal tenere sincronizzata una cartella che l'utente modifica mentre il motore scrive.
  Con Git la storia, i conflitti e il ripristino sono già risolti. Serve però rendere Git invisibile al principiante:
  installazione automatica, accesso a GitHub guidato dal browser, e un repository Git **locale** per chi non vuole un
  account. Il repository locale non è Beta: è Git a tutti gli effetti.
- **D2, skill e MCP per agente: d'accordo**, con due vincoli. I segreti non devono mai finire in `plan.json`. Un agente
  non deve poter aggiungere capacità a sé stesso: ogni capacità nuova è una superficie di rischio e la decide una
  persona. Conviene anche un elenco di capacità consigliate per tipo di progetto, così il principiante non deve
  conoscerle.
- **D3, ripresa facoltativa: d'accordo.** Spenta di default, perché ripartire da soli dopo un riavvio consuma quota
  senza che l'utente lo sappia. Va mostrata chiaramente in `ork status`.
- **D4, parallelismo: d'accordo; è il punto più importante per la velocità.** Il guadagno maggiore non sta nell'avere
  più coder, ma nell'eliminare le ripetizioni (R04, ultimo punto) e i test instabili (R05). Nella 4.0 il collo di
  bottiglia è stato quasi sempre la coda di integrazione, non lo sviluppo.
- **D5, divisione dei task: d'accordo.** Va fatta con regole esplicite (R02) e approvata dall'utente, perché una
  divisione sbagliata crea più conflitti di quanti ne risolva.

## Domande aperte per la discussione

1. Il Project Planner (R01) deve usare lo stesso agente del coder o un agente dedicato con istruzioni proprie?
2. Le capacità (R03) vanno dichiarate solo a livello di progetto o anche per singolo task?
3. Per Google Drive e cartella locale in Beta (R06): manteniamo le correzioni future al minimo, o le portiamo alla pari
   di Git in una versione successiva?
4. La dashboard (R08) e la console (R23) possono essere un'unica cosa che cresce per gradi?
5. Quali proposte spostereste dalla 4.1 alla 4.2, o viceversa?
