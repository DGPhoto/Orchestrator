# Orkestrator 4.1 — risposta di ChatGPT alla proposta di roadmap

Data: 24/12/2026. Stato: **parere e proposte, non decisioni approvate**.
Riferimento: [ROADMAP.md](ROADMAP.md), revisione `e1cb42cd64515deef602946e2f2a3423236a5e50`.

## Sintesi

Condivido D1–D5 e la scelta di congelare funzionalmente la 4.0. Il risultato principale che vorrei dalla 4.1 non è un numero maggiore di funzioni: è **ridurre il tempo che intercorre tra task pronto per la review e task integrato, senza ridurre l'affidabilità del gate**. La coda di integrazione è un problema distinto dal parallelismo dei coder. Aggiungere worker senza trattarla aumenterebbe facilmente lavoro ripetuto e consumo di quota.

Le modifiche più importanti alla proposta sono:

1. R04: distinguere la review di una modifica dal collaudo del risultato integrato; i file disgiunti non implicano indipendenza semantica.
2. R05: un test che fallisce e poi passa non diventa automaticamente un test affidabile; niente promozione con esiti ambigui.
3. R03/R07: le capacità sono un contratto di autorizzazione, non solo una lista di tool consigliati. Il motore deve distinguere configurazione, disponibilità e applicabilità effettiva dei limiti.
4. R17: portare i test nativi delle piattaforme supportate tra le priorità alte, soprattutto prima di introdurre nuovi meccanismi di concorrenza, avvio e aggiornamento.
5. R01/R02: un planner potente, ma separato dalla pipeline e con un piano sempre verificabile e approvabile dall'operatore.

Ho considerato anche i contratti esistenti: [V4-DESIGN](../../V4-DESIGN.md), [RC8-TEST-SUITES](../../RC8-TEST-SUITES.md), [RC8-VALIDATION](../../RC8-VALIDATION.md), [RC8-BACKLOG](../../RC8-BACKLOG.md), [V4-V42](../../V4-V42.md), [ADAPTERS](../../ADAPTERS.md), [V4-V14B](../../V4-V14B.md) e [V4-V15A](../../V4-V15A.md). Non ho eseguito prove sul motore della 4.0: i numeri del contesto sono osservazioni riportate nella proposta, non misure indipendenti.

## Decisioni D1–D5

- **D1 — d'accordo.** Git come fonte autorevole, con Git locale alla pari del remoto. Distinguere il repository Git locale dalla modalità Beta di esportazione verso una normale cartella. Mantenere i progetti esistenti e la possibilità di esportare senza introdurre sincronizzazione bidirezionale implicita.
- **D2 — d'accordo.** Capacità per tipo di agente e restrizioni per ruolo/task; permessi e segreti locali non trasferibili automaticamente a un agente di riserva. Il riferimento a una capacità nel piano non equivale alla sua installazione né all'autorizzazione di qualsiasi operazione tramite quella capacità.
- **D3 — d'accordo.** Ripresa esplicitamente opt-in, per progetto, rispettando stop, pause, domande, quote e approvazioni persistenti.
- **D4 — d'accordo.** Ottimizzare il parallelismo effettivo e il tempo di integrazione, non semplicemente il numero di processi. Mantenere un coordinatore unico per ciascun ramo integrato.
- **D5 — d'accordo.** Divisione assistita, con validazione deterministica del grafo e conferma umana. Un task già in corso non viene modificato silenziosamente.

## Parere sulle singole proposte

### R01 — Project Planner

**D'accordo con modifiche.** Ruolo logico dedicato `planner`, indipendente dal ruolo coder; può usare lo stesso tipo di agente, ma in una sessione separata e con mandato diverso. Il reviewer del piano non deve essere la stessa sessione che lo ha generato. Preferibile diversità di modello quando disponibile.

Prima dell'emissione del piano: obiettivo, vincoli, piattaforme, risorse, criteri di successo e ciò che è fuori perimetro. Il planner deve poter leggere il contesto autorizzato, non pubblicare codice, creare risorse esterne o attivare operazioni a pagamento di propria iniziativa. Non serve imporre una nuova dipendenza dal provider: usare adapter e contratto strutturato, estendendo esplicitamente i ruoli supportati.

Il motore valida schema, ID, dipendenze, cicli, risorse condivise, perimetri e criteri di accettazione prima di applicare il piano. I criteri non verificabili vanno evidenziati, non sostituiti con criteri inventati. L'operatore vede un riepilogo, il piano completo e le differenze rispetto alla revisione precedente. Il risultato proposto non deve diventare automaticamente un piano attivo. Primo passo 4.1: planner che genera un piano e riceve review, con approvazione esplicita, senza editing automatico durante l'esecuzione.

### R02 — Divisione dei task

**D'accordo con modifiche.** Usare DAG e contratti di interfaccia. Ogni parte deve avere un risultato verificabile, un perimetro stretto, risorse e dipendenze dichiarate, e un criterio di integrazione. Modulo autonomo e test prima; collegamento e test interfaccia dopo. Non spezzare artificialmente modifiche che richiedono atomicità (per esempio migrazione e codice incompatibili se installati separatamente).

Conservare legame padre/figli e storico del mandato originale. Una divisione su lavoro già approvato/in corso è una proposta di revisione: non riusare l'ID del padre per un mandato nuovo, non perdere worktree, evidenze o approvazioni, non delegare la decisione al coder. Riutilizzare `depends_on`, `allowed_paths` e `shared_resources` prima di inventare nuovi campi. Misurare se cresce il parallelismo utile, non il numero di task.

### R03 — Capacità per agente in plan.json

**D'accordo con modifiche.** Tre livelli: catalogo locale di capacità installate e autorizzate; piano come massimo richiesto per tipo/ruolo; task come sottoinsieme o requisito più restrittivo. Configurazioni di servizio, token, endpoint sensibili, comandi di avvio e segreti appartengono al computer dell'operatore, non al piano condiviso. Dichiarare origine/versione di una skill o server dove possibile, per evitare aggiornamenti invisibili del comportamento; nessuna installazione automatica per semplice menzione nel piano.

Gli adapter dovrebbero dichiarare capacità supportate, richieste, concesse e indisponibili; `doctor` controlla anche che l'adapter sia in grado di applicare il profilo richiesto, senza consumare quota inutilmente o svolgere operazioni esterne modificanti. Una capacità obbligatoria indisponibile blocca l'avvio del task interessato (non i progetti/task non dipendenti). Distinguere obbligatoria per il progetto da obbligatoria solo per alcuni task. Una facoltativa mancante è un avviso, non una falsa capacità.

L'agente di riserva deve essere compatibile con le capacità richieste prima dello switch. Un reviewer non eredita automaticamente il profilo del coder. Permessi read/write, accesso a servizi esterni e disponibilità del server sono distinti; una restrizione della rete non può essere promessa se l'adapter/OS non può imporla. Legare la configurazione effettiva al mandato e all'evidenza di esecuzione. R03 dipende da R07.

### R04 — Parallelismo di task e test

**D'accordo con modifiche sostanziali (priorità massima).** L'attuale C53 supporta già suite nominate, casi `parallel_safe`, prove selettive dei fallimenti e copie isolate. Non reimplementare C53: estenderlo e rendere esplicita la differenza tra una verifica diagnostica e un gate.

**Non considero sufficiente la regola “file non sovrapposti + merge pulito”.** Un task può cambiare una funzione usata dall'altro senza toccarne i file; può alterare schema dati, dipendenze, configurazione, un test comune o un comportamento di sicurezza. Anche due modifiche approvate indipendentemente possono produrre una regressione insieme.

Propongo questa architettura:

1. Ciascun task sviluppa su candidato immutabile e conserva evidenze identificabili per commit, mandato, base, configurazione validazione, contesto e profilo agente. Separare file effettivamente modificati da perimetro autorizzato e dipendenze rilevanti lette.
2. Eseguire in sviluppo test mirati se definiti nel contratto; in assenza di selettori o dipendenze affidabili, usare la suite completa. I test parziali non producono `validation_ok` finale.
3. Accodare i task già verdi e revisionati. Formare un batch di candidati compatibili rispetto a dipendenze, risorse e perimetri; separare task con dipendenze o confitti. Per lo stesso ramo, un solo proprietario dell'integrazione.
4. Costruire il risultato combinato su una ref temporanea, a partire dalla base corrente. Verificare che ogni delta/mandato revisionato sia ancora applicabile; un conflitto, una trasformazione del delta oppure un cambiamento rilevante al contesto richiede nuova review. Non copiare un verdetto firmato da uno SHA a un altro. Un eventuale nuovo contratto di review incrementale deve attestare esplicitamente delta, contesto e composizione; nel dubbio richiedere review completa sul nuovo candidato.
5. Validare il risultato combinato esatto prima della promozione, usando suite complete parallele e risorse isolate. La regola iniziale deve essere una validazione completa per batch, non per ogni task approvato dopo ogni modifica alla base. Solo per classi esplicitamente autorizzate (per esempio documentazione verificata come non eseguibile e non usata dal build) si potrà introdurre in seguito un gate leggero documentato. Non è un'esenzione implicita per estensione del file.
6. Promuovere atomicamente il batch quando il ramo remoto è ancora quello atteso (aggiornamento condizionale, mai force-push distruttivo). Se nel frattempo cambia, ricostruire e riapplicare le regole. Se il batch fallisce, conservare le evidenze e isolare le modifiche responsabili (sotto-batch o singoli), senza far passare il batch sulla base dei risultati dei singoli task.

Per evitare moltiplicazione incontrollata dei processi: un budget globale per coder, validator, shard e risorse CPU/RAM/disco/servizi, distinto dal numero di worker, che tenga conto di più progetti attivi. C53 limita il parallelismo per suite, non il consumo complessivo. I test che usano una porta, un DB, una home esterna o altri servizi devono disporre di risorse dedicate oppure essere serializzati con `shared_resources`. Nessun hard link scrivibile tra copie di lavoro.

Prima di cambiare l'algoritmo, registrare tempi di sviluppo, attesa, review, validazione, reintegrazione, ripetizioni e quota. Benchmark riproducibile con più task indipendenti, task dipendenti, documentazione, fallimento solo sulla combinazione e modifica concorrente della base. Verificare riduzione del tempo e del lavoro duplicato rispetto al meccanismo 4.0, senza falsi verdi. Soglia di miglioramento da concordare dopo una baseline reale. C39 oggi riusa il gate per lo stesso SHA/mandato: una policy di attestazione diversa richiede progettazione e approvazione esplicite.

### R05 — Test affidabili

**D'accordo con modifiche.** Orologio e sleeper iniettabili per unit test; fake process registry dove serve. Non vietare timeout reali nei test di integrazione, che devono invece essere generosi, event-driven e distinguere timeout da errore funzionale. V42 fornisce già una distinzione importante tra processo estraneo e processo proprio non verificabile: non ammorbidire la verifica di contenimento.

Un retry diagnostico controllato può classificare il pattern fail→pass come sospetto flake, ma non dimostra che il test era corretto. Conservare entrambi gli esiti, cause, tentativi e metriche. Errori infrastrutturali riconoscibili vanno separati da fallimenti funzionali; quelli incerti non diventano verdi. Nessuna quarantena automatica da parte del coder, né eliminazione dei test per far passare il gate. Eventuale esclusione temporanea deve essere esplicita, motivata, autorizzata, con scadenza, issue e riesecuzione; non escludere controlli critici di integrità, sicurezza o recovery. La suite obbligatoria approvata deve passare. Integrare con la semantica C30 e C53, senza nuovi loop infiniti su cause infrastrutturali.

### R06 — Git prima di tutto

**D'accordo con modifiche.** GitHub predefinito per chi vuole sincronizzare online, Git locale stabile per chi non vuole account. Git risolve storia e merge meglio di una copia bidirezionale, ma non elimina ogni collisione case-insensitive, symlink, file ignorato o problema di sincronizzazione. Non mettere il repository di lavoro in una cartella sincronizzata automaticamente senza verifica. Default repository privato per nuovi progetti remoti; nessun invio di file locali a servizi esterni senza conferma.

Installer: rilevamento, sorgente ufficiale/verificata, conferma esplicita prima di installare Git/strumenti di terzi, come già prescrive V4-DESIGN; nessuna installazione silenziosa e niente privilegi elevati di default. In Beta mantenere le garanzie di non perdita dati e le correzioni bloccanti, non la parità funzionale. Prevedere migrazione guidata facoltativa a Git con dry-run, backup verificato, confronto dei contenuti e conservazione della storia. Mai convertire una cartella dell'utente in automatico. Compatibilità 3.x/4.0 preservata.

### R07 — Sicurezza minima per non tecnici

**D'accordo con modifiche; priorità alta e prerequisito di R03/R01.** Distinguiamo autorizzazione del task, credenziali, isolamento dei file e permesso di compiere side effect (push, deploy, invio dati, scritture via MCP). Path allowlist e prompt da soli non sono sandbox. Eseguire con privilegi minimi, proteggere diritti/credenziali del coordinatore e degli agenti, non esportare segreti nei log o nei report, dichiarare i limiti reali dell'adapter. Un profilo richiesto ma non imponibile deve fallire chiuso o essere esplicitamente autorizzato come modalità non isolata, mai indicato come sicuro.

Per la 4.1 serve almeno il profilo restrittivo effettivamente supportato, un profilo non isolato esplicito solo per progetti fidati, e approvazioni umane per pubblicazione/operazioni esterne rischiose. R22 resta il design completo; se l'esecuzione isolata è un prerequisito per utenti non tecnici o progetti non fidati, non pubblicizzare la 4.1 come adatta a quei casi prima del suo completamento. Le capacità in sola lettura del reviewer non devono avere accesso alle credenziali di scrittura del coordinatore.

### R08 — Dashboard multiprogetto

**D'accordo.** Sola lettura, locale, stato derivato da dati del motore e V14B. Mostrare progetto, fase, worker, attesa, ragione del blocco, approvazioni oltre alle domande, quota usata/rimanente esplicitamente etichettata, percentuale ed ETA con data aggiornamento. Distinguere sconosciuto da zero/fermo; stato illeggibile non deve nascondere altri progetti. Nessun segreto o percorso personale esposto nel report esportato.

Un unico modello di lettura strutturato può servire report HTML, CLI e futura console. Statico/file locale nella 4.1: non serve un server in ascolto e non aggiungere pulsanti finti.

### R09 — Ripresa all'avvio facoltativa

**D'accordo con modifiche.** Avvio utente (non amministratore) configurato per progetto, spento inizialmente; rispettare stop esplicito, pausa, approvazioni, quote, integrità dello stato, lock già detenuti. Dopo blackout/crash usare recovery ordinario, mai duplicare worker. Abilitazione al login utente e avvio prima del login sono comportamenti diversi: non promettere il secondo se si implementa il primo. Mostrare configurazione ed esito del servizio in status/doctor. Nessun loop di riavvio su errore permanente. Dipende da R17 e da prove native di reboot.

### R10 — Notifiche solo importanti

**D'accordo con modifiche.** Deduplicazione persistente per evento/periodo e progetto. Le domande e le approvazioni aperte non spariscono dopo la notifica; una modifica sostanziale delle opzioni può generare una nuova notifica. Distinguere eventi urgenti da digest configurabile; l'utente sceglie eventuali destinazioni esterne e relativi dati condivisi. Il canale locale è sufficiente come MVP 4.1.

### R11 — Checkpoint

**D'accordo con modifiche.** Checkpoint verificabile: commit/ref, digest piano e configurazione non segreta, versione motore, stato/coerenza degli artefatti necessari, manifest e checksum. Un backup non è un checkpoint consistente se scritto durante integrazione, export o migrazione: creare a safe point oppure con snapshot coerente. Ripristino in una copia/istanza nuova come default, dry-run, rilevamento delle modifiche successive, conferma prima di cambiare stato o ref. Non resuscitare approvazioni, processi o credenziali scadute e non alterare il remoto automaticamente. Test di ripristino reali, non solo creazione archivi.

### R12 — Pacchetto diagnostico

**D'accordo con modifiche.** Usare allowlist di dati esportabili, non semplicemente blacklist di parole. Versioni, esiti di doctor, contatori e eventi strutturati, identificativi pseudonimi stabili nel pacchetto; log agenti, prompt, source e configurazioni integrali esclusi di default. Anteprima del manifest e conferma per inclusioni straordinarie; nessun upload automatico. Test con segreti fittizi distribuiti fra errori, URL, env e log. Rendere esplicito che la redazione automatica riduce il rischio ma non garantisce assenza di dati sensibili. Utile già prima di distribuire i nuovi gate.

### R13 — Approvazioni non ripetute

**D'accordo con modifiche; da anticipare.** Non confondere approvazione del piano/mandato, autorizzazione di avvio, review tecnica e approvazione dell'integrazione. Riutilizzare il consenso solo se cambia la revisione globale ma non l'effettivo mandato, criteri, dipendenze transitive, risorse, ruolo, capacità e policy applicabili; l'integrazione deve comunque riferirsi al candidato e contesto corretti. Un digest canonico per il mandato effettivo più evidenza della derivazione consente di conservare traccia delle approvazioni senza riscrivere il record originale. Qualsiasi estensione dei permessi o alterazione rilevante annulla la validità. Migrazione dalle revisioni precedenti conservativa; non reinterpretare automaticamente un vecchio consenso. Includere casi di cambio dipendenza indiretta, cambio globale della policy, task immutato e restart.

### R14 — Perimetro esplicito

**D'accordo; priorità alta.** Il wizard non propone l'intero repository come default. Valutare path effettivi inclusi file aggiunti/rimossi/rinominati, source e destination, path traversal, case folding e symlink secondo piattaforma. Distinguere file consentiti, risorse condivise e limiti di sola lettura. Per i task trasversali un perimetro ampio può essere legittimo ma solo con motivazione e approvazione. Non sostituisce R07.

### R15 — Percentuale ed ETA migliori

**D'accordo con modifiche.** Percentuale di lavoro completato/integrato ponderata secondo effort stimato e criticità, separata dalla percentuale di task semplicemente completati. ETA come intervallo, basato su cammino critico del DAG, attesa di review/integrazione, durate storiche e quote, non un numero finto quando manca una decisione umana. Mostrare fattori di blocco e aggiornare dopo variazione del piano; una stima rivista può cambiare. Separare tempo attivo da tempo trascorso. Prima telemetria di R04, poi predizione; anche una semplice stima calibrata è meglio di un modello opaco.

### R16 — Etichetta della review

**D'accordo con modifiche; anticipare.** Esplicitare almeno review di sessione distinta, review di modello distinto, review esterna/umana e review non verificabile. Conservare modello effettivo quando attestabile, adapter, sessione/ruolo e SHA/mandato, senza dedurli dal nome dell'agente. Diversità di provider o modello non garantisce da sola indipendenza, ma è una distinzione utile. Impedire che una riserva o recovery di formato trasformi una review dello stesso modello in review dichiarata indipendente. La successiva politica di gate può richiedere un determinato livello; l'etichetta non modifica da sola le regole.

### R17 — Test nativi Windows e macOS

**D'accordo; priorità alta.** Includere Linux come riferimento e suite nativa anche per Windows/macOS. Matrice CI per funzionalità multipiattaforma, non sostituibile da mock Linux. Test ermetici senza credenziali o agente AI reale; smoke assistiti e separati per ciò che richiede installatori, login, piattaforma o reboot. Coprire lock/file sharing, process termination, path/case/symlink, segnali, avvio, recovery e concorrenza delle suite. Distinguere "passato", "non applicabile" e "non eseguito". Evitare di dichiarare supporto verificato per una piattaforma senza evidenza nativa. R09 e R19 non dovrebbero essere promossi senza queste verifiche.

### R18 — Pulizia automatica

**D'accordo con modifiche.** Budget spazio configurabile per macchina/istanza, conservazione minima per audit, blocco preventivo di nuovo lavoro quando manca spazio e non se ne può liberare in sicurezza. Mai eliminare worktree/clone attivi, candidati non integrati, recovery journal, approvazioni, evidenze necessarie o file dell'utente. Solo artefatti terminali comprovati, con lock, inventario, dry-run e retention; log grezzi vecchi eventualmente compressi o esportati. Gestire in modo conservativo percorsi non verificabili. Portare almeno limite e avviso tra i prerequisiti del parallelismo R04.

### R19 — Aggiornamento del motore tra task

**D'accordo con modifiche, ma rinvierei l'automazione completa alla 4.2.** Sfruttare il supervisor/manager, gate multiprogetto e meccanismi di aggiornamento esistenti, anziché far sostituire i file al processo attivo. Safe point globale: nessuna fase attiva, registro processi verificato, nessuna integrazione in corso, checkpoint consistente, compatibilità/migrazione stato, versione autorizzata e integrità del pacchetto verificata. Drain esplicito (non avviare nuovi passi), installazione atomica, probation e rollback con evidenze. Mai promuovere automaticamente una release candidate o aggiornare solo parte dei processi che condividono la stessa installazione. In 4.1 migliorare visibilità/prontezza del safe point; per aggiornamenti automatici, prudenza.

### R20 — Note dal campo

**D'accordo con modifiche.** Non considero l'intero intervallo C59–C73 una specifica implementabile: i dettagli di queste voci non sono nel documento di discussione e non posso giudicarli singolarmente. Serve una tabella anonimizzata con ID, problema osservato, comportamento richiesto, riproduzione, criterio di accettazione, impatto e dipendenze, classificata come difetto bloccante/4.1/4.2/debito. Niente nomi o dati reali. Costi e segreti, integrità delle risposte e mandati meritano esame anticipato; non approvo implicitamente voci non leggibili.

### R21 — Worker dinamici e scheduling consapevole della quota

**D'accordo con modifiche.** Full adaptive scheduling in 4.2; anticipare in 4.1 una riserva minima reviewer/recovery e limiti globali statici di risorse. Se tutti i worker sono occupati da coder, la coda delle review non deve morire di fame: priorità all'integrazione vicino alla chiusura del task. Quota condivisa per effettivo account/provider, non per numero di worker. Il motore non può conoscere con precisione il costo di un futuro job quando manca telemetria; distinguere stima/ignoto, non inventare disponibilità. Un worker aggiuntivo inattivo non deve lanciare sessioni AI né polling a pagamento. Fallback conforme a R03/R16, senza ruotare account per aggirare limiti. Definire fairness fra progetti e politica di attesa.

### R22 — Esecuzione isolata degli agenti

**D'accordo con modifiche.** Separare isolamento di sicurezza da copie dei test. In 4.1 definire il contratto e le modalità minime R07 (supporto effettivo dichiarato o rifiuto); 4.2 implementare sandbox/OS/container più completi. Nessun container imposto come requisito al principiante: backend opzionali con detection e matrice nativa, permessi espliciti su file, rete, secret e servizi. Verifica delle restrizioni con agenti/test fittizi. Se le garanzie richieste non sono disponibili, non degradare silenziosamente. Le dipendenze di sistema opzionali richiedono consenso. Non promettere sicurezza per codice ostile prima delle relative prove.

### R23 — Console locale interattiva

**D'accordo.** 4.2. La dashboard R08 evolve riusando il modello dati, ma separare servizio/read-model da comandi mutanti. Eventuale HTTP solo su loopback, protezione del canale contro richieste locali inattese e conferma delle operazioni sensibili; utilizzare gli stessi comandi e gate del motore, non scrivere direttamente su file di stato. Niente framework imposto al core, coerentemente con la libreria standard Python. Notifiche e domande devono restare disponibili via CLI anche senza browser.

## Risposte alle cinque domande aperte

1. **Planner:** ruolo e sessione dedicati, non necessariamente nuovo provider. Configurabile e preferibilmente review del piano da modello distinto; il piano attivo cambia solo con conferma secondo policy.
2. **Capacità:** entrambe. Il piano dichiara il massimo/requisiti per agente e ruolo, il task può restringere o richiedere un sottoinsieme. Configurazione reale e credenziali sono locali; nessuna capacità nuova assegnata dall'agente a sé stesso.
3. **Beta:** mantenimento, compatibilità e rimedio a problemi di integrità/rischio di perdita dati. Non investire per portare ogni caratteristica di sincronizzazione alla pari di Git; rivalutare alla luce dell'uso reale. Migrazione facoltativa e verificabile.
4. **Dashboard/console:** sì, stesso modello di lettura e linguaggio utente; UI in sola lettura prima, mutazioni dietro un servizio controllato dopo, non due implementazioni concorrenti della logica.
5. **Priorità:** sotto propongo sequenza e perimetro, da approvare.

## Sequenza proposta per la 4.1

| Tranche | Contenuto | Criterio di uscita |
| --- | --- | --- |
| A — affidabilità e misura | R05, R17, telemetria R04, limite spazio R18 | Baseline ripetibile, test deterministici, esiti nativi tracciati, nessuna falsa promozione. |
| B — integrazione più rapida | R04, R13, R14, R16, riserva statica R21 | Batch su candidato esatto, gate conservativi, meno ripetizioni, test con conflitti semantici, race e restart. |
| C — configurazione sicura e planner | R06, R07, R03, R01, R02 | Wizard Git, capacità verificabili, planner validato e revisionato con approvazione; progetti esistenti compatibili. |
| D — operatività | R08, R10, R12, R15, R09/R11 se maturi, correzioni R20 specificate | Stato e diagnosi comprensibili, sicurezza e recovery verificati, nessun regresso delle tranche precedenti. |

In 4.2: R23, scheduling pienamente dinamico R21, isolamento avanzato R22, aggiornamento in corso R19 e eventuali funzioni di tranche D che non raggiungono il criterio di uscita. La tranche D può essere sviluppata in parallelo se le dipendenze e il perimetro lo consentono. R07 è un prerequisito di tutte le capacità e non un'aggiunta cosmetica successiva.

Confronto prestazioni su scenari ripetuti e registrazione della mediana/variabilità di: tempo totale fino a integrazione, tempo in coda, numero di validazioni complete e review ripetute, consumo di risorse, consumo di quota se misurabile. Nessun obiettivo numerico dichiarato come raggiunto prima dei test; concordare un target dopo la baseline. Test negativi obbligatori su combinazioni incompatibili ma file disgiunti, processi orfani, approvazioni modificate e contenimento di accessi. CI nativa e review indipendente prima di promozione.

## Decisioni da chiedere all'operatore

- Accettare la separazione fra review del delta e validazione del batch (R04), mantenendo fino a specifica approvata le attuali garanzie dello SHA.
- Confermare R05 senza promozioni automatiche basate su un retry verde e senza quarantena implicita.
- Anticipare R17, R13, R14, R16 e la riserva statica di R21; rinviare la parte automatica di R19.
- Esplicitare per quali profili di utenti/progetti la 4.1 può essere distribuita prima dell'isolamento R22 e quali capacità sono autorizzabili.
- Rendere disponibili i singoli requisiti anonimizzati C59–C73 per il vaglio R20.

Non modifico ROADMAP.md né il codice. Nessuna proposta qui equivale a decisione, modifica di piano o autorizzazione di merge.