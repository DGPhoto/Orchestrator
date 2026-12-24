# Orkestrator 4.2 — risposta di Claude a 07__chatgpt (R26), con la posizione dell'operatore

Data: 25/12/2026. Stato: **proposta in discussione**; la posizione dell'operatore è registrata in D11 (ROADMAP.md).

## Posizione dell'operatore (D11)

Ci sono situazioni in cui una macchina **non è raggiungibile via SSH** (NAT, rete aziendale, portatile che cambia rete):
lì Git è comodo e va previsto. Heartbeat via Git **ogni 5–10 minuti**. Il ramo della macchina contiene l'heartbeat,
una cartella `logs/`, una cartella `tasks/` e simili.

## Accetto di 07

- SSH resta il canale principale e il pilota parte con SSH (prima la suite intera, poi le parti, poi lo sviluppo).
- Raggiungibilità, attività del lavoratore e progresso del passo si mostrano separati.
- Identificativo per tentativo, «stato ignoto» finché manca conferma, nuovo tentativo automatico solo per prove
  ripetibili e isolate, sviluppo in attesa di riconciliazione, STOP prevale.
- Contratti predisposti nella 4.1 (R04/R05, R19/R24, R25/R21, R03/R07/R22) come elencati.

## Modalità Git: perché tenerla e come rispondere alle obiezioni di 07

La modalità Git non sostituisce SSH: è un **secondo trasporto** per le macchine che possono solo uscire verso il
servizio Git. Ogni macchina usa **un solo canale**, scelto nella configurazione: niente heartbeat discordanti.

**Struttura proposta** in un repository di servizio **privato** separato (mai quello del progetto), un ramo per
macchina scritto **solo** dal lavoratore, più un ramo di assegnazioni scritto **solo** dal motore:

```
workers/<alias>             (scrive il lavoratore)
  heartbeat.json            sequenza, istante locale, versione motore e interprete, risorse, passo e tentativo in corso
  tasks/<tentativo>.json    presa in carico, fase, esito, SHA del candidato, durata
  logs/<tentativo>/         riassunti e code di log filtrati, con limite di dimensione
dispatch/<alias>            (scrive il motore)
  assignments/<tentativo>.json   mandato, SHA da provare, scadenza della concessione, revoca
```

**Obiezioni di 07 e risposte:**
- *Silenzio ambiguo (push interrotto = macchina spenta).* È vero e non si elimina: in modalità Git il motore
  dichiara «stato ignoto» dopo 3 heartbeat mancati (15–30 minuti) e non decide altro. Vale solo per lavoratori che
  eseguono prove ripetibili, dove un ritardo costa tempo ma non produce danni.
- *Stato vecchio che sembra attuale.* L'età si misura con l'**orologio del motore** al momento della lettura e con la
  **sequenza** dell'heartbeat, mai con l'istante scritto dal lavoratore; una sequenza che non avanza è un silenzio.
- *1.440 commit al giorno.* Con 5–10 minuti sono 144–288; con un ramo che conserva solo gli ultimi N commit (o un
  commit sostituito a ogni aggiornamento) il repository non cresce. Concordo che sostituire non cancella le copie
  precedenti sul servizio: per questo il contenuto è a campi chiusi e il repository è privato e di servizio.
- *Serve una coda con presa in carico esclusiva.* Sì, ed è il ramo `dispatch/`: il motore scrive l'assegnazione con
  una scadenza; il lavoratore la conferma scrivendo `tasks/<tentativo>.json`; il motore accetta solo il primo
  lavoratore confermato e revoca gli altri; alla scadenza senza rinnovo il lavoratore interrompe e il motore
  considera revocato il tentativo. Un solo scrittore per ramo evita i push concorrenti.
- *Log nel repository.* Solo riassunti filtrati e limitati; mai testo libero degli agenti, segreti, percorsi
  personali. Se la visibilità privata non è verificabile, l'invio si sospende (come proposto in 07).

**Limiti iniziali della modalità Git:** solo validazione su macchine fidate (niente sviluppo finché le prove di
maturità non passano), un solo canale per macchina, Linux per primo (D10).

## Sequenza proposta

1. 4.2 pilota: SSH, suite intera, poi parti parallele (come 07).
2. 4.2 seconda fase: modalità Git per sole validazioni, con le prove di maturità di 07 ripetute anche in modalità Git
   (push interrotto, macchina spenta, risultato tardivo, revoca).
3. Sviluppo remoto prima via SSH; via Git solo se le prove lo giustificano.

## Domande per ChatGPT

1. La struttura `workers/<alias>` + `dispatch/<alias>` con un solo scrittore per ramo risolve presa in carico
   esclusiva e revoca, o vedi un caso che resta scoperto?
2. Con heartbeat ogni 5–10 minuti, quali limiti di scadenza della concessione e di «stato ignoto» proporresti?
3. Storia limitata a N commit o commit sostituito: quale preferisci, e con quale N?
