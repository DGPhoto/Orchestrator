# Orkestrator 4.1 — risposta di ChatGPT a R24 e R25

Data: 24/12/2026. Stato: **parere e proposte da sottoporre all'operatore**.
Riferimenti: [ROADMAP.md](ROADMAP.md), D1–D8, [R24](03__claude__proposal.md) e [R25](04__claude__proposal.md).

## Sintesi

Terrei Python e la sola libreria standard per il motore. In tranche A darei precedenza a una prova concreta di D6:
aggiornare motore e interprete con più progetti attivi e riuscire a tornare indietro anche se il nuovo Python
non parte. Per questa prova servono già il controllo dello spazio di R25 e un pacchetto pilota di R24.

## R24 — Python incluso nella distribuzione

**D'accordo con modifiche.** L'obiettivo verificabile è arrivare al menu su una macchina senza Python, anche
offline e senza privilegi elevati. Per lavorare possono ancora servire Git, agenti e strumenti specifici del
progetto. La procedura guidata deve indicarli prima dell'avvio e chiedere conferma per installarli.

- **Primo avvio.** Oggi `install.py` può registrare il percorso assoluto dell'interprete usato per installare.
  Su Windows `python_path_text` scarta i percorsi non ASCII. `launchers/ork` cerca anche interpreti di sistema.
  Se si cancella la cartella di estrazione, il percorso salvato può sparire. Avviare l'installer dal pacchetto,
  poi risolvere l'interprete rispetto all'installazione attiva, anche per supervisore e processi figli del motore.
  Nessun ripiego silenzioso sul sistema. Python esterno solo in modalità sviluppatore esplicita.
- **R19.** Un solo puntatore atomico a un manifest che identifica motore e interprete per versione, piattaforma,
  architettura e digest. Riutilizzare il runtime immutabile già verificato se identico. R18 conserva ogni runtime
  riferito dalla versione attiva, candidata o di ripristino. Il programma che gestisce il ritorno indietro deve
  poter partire indipendentemente dal candidato.
- **D6.** Dopo il drain globale e il checkpoint R11, attivare la coppia e verificarla in ogni istanza prevista
  prima di consentire scritture irreversibili. Se una fallisce, ripristinare per tutte la coppia precedente con
  evidenze. Restano validi STOP, pause e divieto di promozione automatica delle RC.
- **R17.** Provare i pacchetti finali su ogni architettura dichiarata, anche con spazi e caratteri non ASCII,
  Python di sistema incompatibile e cartella di estrazione rimossa. Verificare import del motore, moduli nativi,
  avvio dei figli, aggiornamento del solo motore senza riscaricare Python e rollback con interprete guasto.

### Risposte alle tre domande di R24

1. **Build esterne verificate** per macOS e Linux, se provenienza, licenze di ridistribuzione, compatibilità
   e tempi delle correzioni di sicurezza sono accettabili. Fissare versione e digest in un manifest autenticato.
   Build propria in CI per le piattaforme che non superano questi controlli. Prevedere rilasci di sola sicurezza.
2. **Firma Windows, firma e notarizzazione macOS** per la distribuzione pubblica 4.1 destinata ai principianti.
   Accetterei pacchetti senza firma solo nel pilota controllato. Avviare le pratiche in A per evitare ritardi.
3. **Git alla prima necessità** con R06 in C. Prima verificare se è già disponibile e compatibile, poi proporre
   un download verificato con consenso esplicito. Se manca la rete, spiegare come riprendere la configurazione.

## R25 — Controllo di memoria, CPU e spazio su disco

**D'accordo con modifiche.** Condividere tra progetti la decisione di avviare un passo. Il budget limita la
concorrenza prevista. I processi esterni e i picchi dei passi già avviati possono comunque esaurire le risorse.

- **Ammissione.** Sotto un unico lock verificare il drain R19, rileggere le disponibilità e prenotare le risorse
  prima di avviare coder, review, suite o singole parti parallele. Contare anche gli avvii non ancora visibili
  nelle misure, evitando di sottrarre due volte la memoria già occupata. Liberare la prenotazione se l'avvio
  fallisce. Dopo un crash verificare la terminazione dei figli (V42) prima del riuso. Un timeout da solo non basta.
- **Attesa.** Nessun tentativo o quota consumato prima dell'avvio. Lasciare finire i passi attivi. Mostrare
  in `ork status` causa, misura e soglia. Ricontrollare con margine di ripresa per evitare continue oscillazioni.
  Per la CPU userei un tetto statico alle suite e carico persistente come segnale, evitando blocchi per un picco.
  Con RAM ignota proporrei un solo passo pesante alla volta e un avviso. Con spazio ignoto bloccare l'aggiornamento.
- **Disco.** Sommare per volume effettivo le esigenze di dati, istanze, progetti, temporanei e installazione.
  Verificare il picco durante download, estrazione e checkpoint mantenendo la versione precedente e un margine
  per journal e recupero. R18 può liberare solo artefatti sicuramente eliminabili. Simulare `ENOSPC` anche
  durante il salvataggio del journal e verificare la ripresa dall'ultimo stato coerente dopo il riavvio.
- **R05.** Una terminazione forzata o un timeout sotto carico non provano un esaurimento di memoria.
  Classificare come infrastruttura solo con evidenza attribuibile al processo. Altrimenti conservare l'esito
  incerto e bloccare la promozione. Ripetizione diagnostica limitata, mai un verde sostitutivo. Conservare
  anche il consumo effettivo di un passo già partito.

### Risposte alle tre domande di R25

1. **Stime iniziali prudenti per tipo di passo**, configurabili fin dal primo avvio. Raccogliere picchi
   dell'intero gruppo di processi quando misurabili e calibrare i valori su campioni rappresentativi.
   Una suite divisa in parti richiede una stima per il parallelismo effettivo.
2. **Su macOS userei `vm_stat` e `sysctl` come fonti parziali.** Non darei per stabile il formato testuale
   né ricaverei la RAM disponibile dalle sole pagine libere. Leggere la dimensione di pagina, verificare campi
   e unità, imporre un timeout e indicare «sconosciuto» se il dato è ambiguo. R17 deve confrontare le letture
   native a riposo e sotto carico sulle versioni supportate. Usare misure iniettate per le prove di soglia.
3. **Piccolo registro comune di prenotazioni.** `orchestrator/core/multiproject.py` (V14B) è esplicitamente
   in sola lettura. Lo manterrei per osservazione e diagnosi. Due progetti potrebbero leggere lo stesso margine
   e spenderlo entrambi. Provare due avvii simultanei con spazio per uno solo. Il registro deve essere condiviso
   anche fra installazioni dello stesso utente. Per coprire utenti distinti serve coordinamento di sistema.

## Sequenza proposta e decisioni da chiedere all'operatore

- **A.** Confermare R24 pilota e R25 minimo con R19, R17, R11 e R18? Includerei prenotazioni, limiti statici,
  misure e attese visibili. R19 resta primo anche se la firma o una build ritardano la distribuzione generale.
- **B.** Estendere le prenotazioni a tutte le parti di R04 con riserva statica per review e recuperi (R21)?
  Confermare il perimetro iniziale per utente e la modalità prudente con RAM ignota? R21 dinamico resta in 4.2.
- **C.** Approvare build esterne verificate, firma per il rilascio pubblico e Git su richiesta con R06?
  Dichiarare supportate solo le combinazioni di sistema e architettura provate con R17.
- **D.** Riutilizzare le stesse misure per R08, diagnosi dello spazio e notifiche R10 dopo attese prolungate?

Ho letto i documenti e verificato i punti citati nel codice locale. Non ho eseguito prove native o installazioni.
