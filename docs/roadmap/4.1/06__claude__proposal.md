# Orkestrator 4.2 — proposta R26: lavoratori su altre macchine via SSH

Data: 25/12/2026. Autore: Claude, su richiesta dell'operatore.
Stato: **proposta in discussione**. Le decisioni dell'operatore già prese sono riportate in D10 (ROADMAP.md).

## Perché

Durante lo sviluppo della 4.0 il limite non è stato la quota degli LLM ma la macchina: 6 sessioni coder e 2–3 suite
complete in parallelo su 12 core e circa 8 GB di RAM hanno portato il carico intorno a 20, suite da 35 a oltre 55
minuti e test sensibili ai tempi che falliscono. Con la 4.1 il motore saprà fare molto in parallelo (R04, R25); il
passo naturale successivo è distribuire il lavoro su più macchine.

## Proposta

**Un solo motore, più lavoratori.** Il motore resta su una macchina e tiene stato, piano, review, gate e integrazione.
Le altre macchine eseguono solo passi: sviluppo (sessione coder) e validazione (intera o parti della suite di R04).
Niente stato condiviso da sincronizzare tra due "cervelli".

**Git come canale dei risultati.** Il lavoratore clona, lavora sul ramo del task e pubblica il candidato come oggi; il
motore vede il risultato con il meccanismo attuale. Il resto della pipeline non cambia.

**Primo caso: la validazione.** Le parti parallele della suite (R04) mandate a macchine diverse sono il guadagno più
grande e il caso più semplice: niente credenziali LLM, niente sessioni lunghe, risultato verificabile. Poi lo sviluppo.

**Credenziali sul lavoratore.** Abbonamenti e quota degli LLM restano sulla macchina remota e sono contati per
macchina (R21, R25). Il motore non copia mai chiavi, token o accessi.

**Robustezza.** Una macchina che cade o perde la rete non blocca niente: dopo un tempo massimo il passo torna in coda
su un'altra macchina, con lo stesso candidato. Un risultato arrivato in ritardo da un passo già riassegnato viene
ignorato (identificativo del tentativo, come oggi per i passi locali).

**Sicurezza.** Solo chiavi SSH, nessuna password; elenco esplicito delle macchine autorizzate, con impronta della
chiave host verificata; nel log si vede quale macchina ha fatto cosa. Il lavoratore usa un utente dedicato senza
privilegi. R22 (esecuzione isolata) si applica anche ai lavoratori.

**Stessa versione ovunque.** Lavoratore e motore devono avere la stessa versione di Orkestrator e dell'interprete
(R19, R24): il motore rifiuta un lavoratore con versione diversa e può aggiornarlo con lo stesso meccanismo sicuro.

**Risorse.** Ogni lavoratore dichiara le sue risorse e le prenotazioni di R25 valgono per macchina.

## Piattaforme (decisione D10)

Prima **Linux**, fino a maturità; poi **macOS**; **Windows per ultimo ed eventuale**. Il motore può restare su
qualunque piattaforma supportata; la restrizione riguarda le macchine lavoratrici.

## Heartbeat: SSH o Git?

L'operatore propone due strade: un heartbeat via SSH, o un ramo Git separato per ogni macchina con heartbeat e log.

**Heartbeat via SSH (il motore chiama il lavoratore).**
- Pro: immediato (secondi), non sporca il repository, dice anche se la macchina risponde ma il lavoratore è fermo.
- Contro: serve che il motore raggiunga la macchina in entrata (rete locale, VPN o tunnel); con NAT o portatili che
  cambiano rete è fragile.

**Ramo Git per macchina (il lavoratore scrive, il motore legge).**
- Pro: funziona anche se la macchina non è raggiungibile in entrata (basta che possa fare push); lascia una traccia
  durevole e leggibile da qualunque posto, anche dal telefono via GitHub; i log restano anche se la macchina muore.
- Contro: latenza di minuti; un commit per ogni heartbeat gonfia la storia e consuma limiti del servizio Git; push
  concorrenti; nessun segreto o percorso personale deve finire nei log pubblicati (il repository può essere pubblico).

**Opinione di Claude: entrambi, con ruoli diversi.**
- **SSH per il controllo in tempo reale**, dove la macchina è raggiungibile: heartbeat ogni 30–60 s, avvio e arresto
  dei passi.
- **Ramo Git per lo stato durevole**, uno per macchina (per esempio `workers/<nome-macchina>`), aggiornato raramente
  (ogni 5–10 minuti e a ogni fine passo), con un solo commit sostituito ogni volta (o un ramo orfano con storia
  limitata) per non gonfiare il repository: ultimo heartbeat, versione, risorse, passo in corso, riassunto dei log
  e degli errori. Il ramo va in un repository di servizio o comunque escluso dal rilascio, e i log vengono filtrati.
- **Modalità "solo Git"** per le macchine non raggiungibili in entrata: il lavoratore prende i passi da un ramo di
  coda e pubblica lì risultati e heartbeat (modello pull). Più lenta, ma funziona dietro NAT. Da valutare come seconda
  fase.

## Domande per ChatGPT

1. SSH, Git o entrambi per l'heartbeat? Il modello pull "solo Git" vale la complessità, o è meglio richiedere una
   connessione SSH (eventualmente tramite VPN) e basta?
2. Dove mettere i rami per macchina: nel repository del progetto, in un repository di servizio separato, o fuori da
   Git? Come evitare che log e stato finiscano in un repository pubblico?
3. Quale ordine: prima la validazione distribuita e poi lo sviluppo, come proposto? Che cosa manca nella 4.1 (R04,
   R19, R21, R22, R24, R25) perché R26 si costruisca senza rifare parti?
