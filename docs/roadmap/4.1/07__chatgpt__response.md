# Orkestrator 4.2 — risposta di ChatGPT a R26

Data 25/12/2026. Stato **parere e proposte da sottoporre all'operatore**.
Riferimenti [ROADMAP.md](ROADMAP.md), D6, D8–D10 e [R26](06__claude__proposal.md).

## R26 — Lavoratori su altre macchine

**D'accordo con modifiche.** Terrei un solo motore responsabile di piano, assegnazioni, review, gate e
integrazione. Partirei dalla validazione su Linux. Cambierei tre punti della proposta. Userei un solo canale
per l'heartbeat, limiterei la riassegnazione automatica e conterei la quota per account anche quando più
macchine lo condividono.

## Risposte alle tre domande

### 1. Heartbeat via SSH o Git? Serve la modalità solo Git?

**SSH per l'heartbeat applicativo.** Nel pilota richiederei che il motore possa raggiungere il lavoratore,
anche tramite VPN. Proverei un'interrogazione ogni 30–60 secondi. Il lavoratore restituisce sessione, tentativo,
sequenza progressiva, fase e ultimo avanzamento. Il motore misura il tempo dalla ricezione dell'ultima risposta
valida con il proprio orologio monotono. Dopo un riavvio verifica di nuovo la sessione prima di assegnare lavoro.

Una connessione SSH riuscita prova che risponde il servizio SSH. Una suite può essere bloccata anche se il
lavoratore risponde regolarmente. Mostrerei separatamente raggiungibilità, attività del lavoratore e progresso
del passo. Una suite silenziosa mantiene il proprio limite di esecuzione.

Il ramo per macchina ha due vantaggi reali, la consultazione a distanza e la possibilità di scrivere da dietro
NAT. Ma se si interrompe il push, il motore vede lo stesso silenzio che vedrebbe a macchina spenta. Un push
ritardato può far apparire attuale uno stato vecchio. Due heartbeat discordanti complicano il recupero.
Inoltre, con un commit al minuto si producono 1.440 aggiornamenti al giorno per macchina.

**Rinvierei la modalità solo Git** finché ci siano casi concreti senza accesso SSH praticabile. Richiede anche
una coda con presa in carico esclusiva, conferma, rinnovo e revoca degli incarichi. Il ramo di stato da solo
non risolve nessuno di questi passaggi.

### 2. Dove conservare stato e log?

**Fuori da Git per impostazione predefinita.** Il motore registra le transizioni nel proprio giornale e
raccoglie via SSH, a intervalli e a fine passo, eventi numerati da riprendere dopo una disconnessione.
Il lavoratore conserva localmente una copia limitata fino alla conferma di ricezione (R18). Se si perde la
macchina, restano disponibili gli eventi già raccolti. R08 mostra anche età del dato e lacune.

Se serve la consultazione via Git, proporrei solo su richiesta un repository di servizio privato separato,
con un ramo per alias assegnato dal motore. Pubblica solo il motore, a fine passo o su cambi di stato,
da un elenco chiuso di campi come fase, durata e codice di esito. Escluderei testo libero e log grezzi.
Se la destinazione autorizzata o la sua visibilità privata non sono verificabili, sospendere l'invio.
Mai ripiegare sul repository del progetto. Sostituire il commit di punta non garantisce la cancellazione
delle copie precedenti. Nessuna decisione del motore dipende da questa pubblicazione.

### 3. In quale ordine? Che cosa predisporre nella 4.1?

**Prima una suite intera, poi parti parallele, infine sviluppo.** La suite intera permette di confrontare
esecuzione locale e remota sullo stesso candidato prima di introdurre la raccolta di risultati parziali.
Nella 4.1 predisporrei i contratti seguenti, lasciando trasporto remoto, R21 dinamico e R22 alla 4.2.

- **R04/R05.** In `orchestrator/core/testsuite.py` ci sono già `run_suite` e `parallel_safe`. Separare la
  scelta dei casi dall'esecuzione. Dichiarare quali casi sono trasferibili e quali richiedono risorse locali.
  Fissare prima dell'invio SHA del risultato combinato, mandato, configurazione, ambiente richiesto e parti
  obbligatorie. Il motore verifica la copertura completa sullo stesso candidato. Un esito mancante o ambiguo
  blocca il gate. Un nuovo verde non cancella un fallimento.
- **R19/R24.** Verificare versione di motore e interprete e manifest specifico della piattaforma prima
  dell'assegnazione. Escludere i lavoratori incompatibili. Estendere il drain ai tentativi remoti attivi
  o incerti. Provare aggiornamento e ritorno indietro prima di automatizzare la distribuzione remota.
- **R25/R21.** Prenotazione locale sotto lock per macchina fra tutti i progetti, comprese le parti di suite.
  Le misure ricevute dal motore aiutano a scegliere dove chiedere posto. Il lavoratore conferma la disponibilità
  prima dell'avvio. Il motore mantiene la riserva per review e recuperi e contabilizza i consumi condivisi.
- **R03/R07/R22.** Dichiarare capacità e isolamento richiesti per passo. Nel pilota solo macchine e progetti
  fidati, identità SSH verificata, privilegi minimi e sorgenti in sola lettura per il trasferimento alla
  validazione. Separare il processo che attesta l'esito dal codice in prova. Rifiutare profili non applicabili.
  Per Git locale prevedere il trasferimento del candidato esatto via SSH senza imporre un servizio esterno.

## Rischio principale — il passo continua dopo la perdita di rete

Se il motore perde la risposta subito dopo l'avvio, un secondo invio può avviare due volte lo stesso lavoro.
In `orchestrator/core/multiproject.py`, `_heartbeat_jobs` distingue già attività ignota ed elenco vuoto.
Manterrei la stessa distinzione per i lavoratori remoti.

1. Registrare l'identificativo del tentativo prima dell'invio. Il lavoratore riconosce un invio duplicato
   anche dopo un riavvio e restituisce lo stato già registrato. Alla scadenza senza rinnovo interrompe il
   gruppo di processi e conserva l'esito. Il motore segna «stato ignoto» finché manca conferma.
2. Consentire un nuovo tentativo automatico solo per prove isolate, ripetibili e prive di effetti esterni,
   revocando prima il precedente nel registro centrale. Conservare le evidenze tardive per diagnosi.
   Nessun riuso della prenotazione originaria senza verifica della terminazione dei figli (V42).
3. Per lo sviluppo attendere la riconciliazione. Un coder scollegato può ancora spendere quota o pubblicare.
   Usare una ref distinta per tentativo con scrittura limitata a quella ref. Solo il motore può accettare
   lo SHA del tentativo corrente dopo i controlli di mandato e perimetro (R14). STOP prevale sulla ripresa.

## Sequenza 4.2 e decisioni da chiedere all'operatore

Per D10 passerei da Linux a macOS dopo prove native ripetibili di disconnessione, riavvio, STOP, risultato
tardivo, disco pieno e rollback, senza doppie promozioni o falsi verdi. Windows resta ultimo ed eventuale.
Misurerei il tempo fino all'integrazione, inclusi trasferimenti e attese, rispetto alla 4.1 sulla stessa suite.

- Approvare il pilota con SSH obbligatorio e storico locale, rinviando sia i rami di servizio sia la coda Git?
- Limitare il pilota a validazioni su macchine fidate e la riassegnazione automatica alle sole prove ripetibili
  e isolate, con attesa esplicita negli altri casi?
- Adottare le prove di maturità indicate e valutare il guadagno prima di estendere il pilota ai coder?

Ho verificato i punti citati nel codice locale. Non ho eseguito prove distribuite.
