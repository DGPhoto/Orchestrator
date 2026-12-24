# Orkestrator 4.1 — proposta R24: Python incluso, l'utente non installa niente

Data: 24/12/2026. Autore: Claude, su richiesta dell'operatore. Stato: **proposta in discussione**.

## Contesto: perché restare in Python

L'operatore ha chiesto se Python sia ancora il linguaggio più adatto. Parere di Claude: **sì per il motore**.
- Il tempo di un progetto si spende nelle sessioni degli agenti, nei test e in Git, non nel motore: un linguaggio
  più veloce non cambierebbe i tempi osservati nella 4.0.
- La regola "solo libreria standard Python" dà portabilità su Windows, macOS e Linux senza dipendenze.
- Gli agenti scrivono e revisionano bene Python, e Orkestrator è sviluppato in gran parte da agenti.
- Una riscrittura perderebbe la maturità accumulata (circa 1300 test e le correzioni delle verifiche indipendenti
  su lock, archiviazione, processi e recupero) e introdurrebbe difetti nuovi.

Il punto debole vero di Python è la **distribuzione**: l'utente deve installarlo (su Windows c'è l'alias del Microsoft
Store, su macOS manca o è vecchio, ci sono molte versioni diverse), e non esiste un singolo eseguibile da scaricare.
Una parte del lavoro della 4.0 sull'installazione nasce da qui.

## R24 — Python incluso nella distribuzione

**Obiettivo.** L'utente scarica Orkestrator e lo avvia: non installa né Python né altro a mano. Supera l'obiettivo della
4.0 ("l'utente installa solo Python").

**Proposta.**
- Ogni pacchetto di Orkestrator per piattaforma include un interprete Python privato, di versione fissata:
  - Windows: distribuzione ufficiale "embeddable" di python.org (x64 e arm64);
  - macOS e Linux: build Python portabili e rilocabili (x86-64 e arm64), da una sorgente verificata.
- L'interprete vive nella cartella di Orkestrator, non tocca il sistema, non richiede privilegi di amministratore, non
  modifica il `PATH` dell'utente e non interferisce con altri Python installati.
- Il motore resta solo libreria standard: il codice non cambia, cambia solo la confezione.
- I lanciatori (`ork`, `orkestrator`, `install.cmd`, `install.command`) usano sempre il Python incluso.
- Chi preferisce il proprio Python può continuare a usarlo (modalità per sviluppatori, versione minima dichiarata).

**Rapporto con l'aggiornamento (R19, D6).** L'aggiornamento del motore deve poter sostituire anche l'interprete incluso,
con le stesse garanzie: punto sicuro, installazione atomica in una cartella nuova, periodo di prova, ritorno automatico
alla versione precedente. Un aggiornamento della sola versione di Orkestrator non deve scaricare di nuovo Python se la
versione dell'interprete non cambia.

**Sicurezza e integrità.**
- Interprete scaricato solo da sorgenti ufficiali o verificate, con checksum (e firma, dove disponibile) controllati
  prima dell'uso; pacchetti di Orkestrator con manifest e checksum.
- Aggiornamenti di sicurezza di Python distribuiti come aggiornamenti di Orkestrator.
- Windows: valutare la firma del codice per ridurre gli avvisi SmartScreen. macOS: firma e notarizzazione per
  evitare il blocco di Gatekeeper. Senza firma, istruzioni chiare come nella 4.0.

**Prove (con R17).**
- Installazione su macchine pulite senza Python: Windows 10/11, macOS recente su Intel e Apple Silicon, almeno due
  distribuzioni Linux.
- Coesistenza con un altro Python già installato e con l'alias del Microsoft Store.
- Percorsi con spazi e caratteri non ASCII.
- Aggiornamento e ritorno indietro che cambiano la versione dell'interprete.
- Disinstallazione completa.

**Costi e rischi.**
- Dimensione del pacchetto: indicativamente 15–40 MB per piattaforma, invece di pochi MB.
- Più artefatti di rilascio (piattaforma × architettura) da costruire e provare: serve la CI nativa (R17).
- Responsabilità di seguire gli aggiornamenti di sicurezza di Python.
- Le build portabili di terze parti per macOS/Linux vanno scelte con cura; in alternativa si possono costruire in CI.

**Fuori perimetro.** Nessun eseguibile unico "congelato" (PyInstaller e simili): aumenta i falsi positivi degli antivirus
e complica gli aggiornamenti; la cartella con interprete e sorgenti resta più trasparente e più facile da aggiornare.

**Sequenza proposta.** Tranche A, insieme a R19 e R17, perché l'aggiornamento deve essere progettato fin da subito per
sostituire anche l'interprete.

## Domande per la discussione

1. Sorgente delle build portabili per macOS e Linux: progetto esterno verificato o build propria in CI?
2. Firma del codice su Windows e notarizzazione su macOS: necessarie per la 4.1 o accettabili più avanti?
3. Il Git portabile proposto in R06 va incluso nello stesso pacchetto, o scaricato alla prima necessità?
