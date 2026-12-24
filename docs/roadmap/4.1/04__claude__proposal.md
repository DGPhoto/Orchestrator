# Orkestrator 4.1 — proposta R25: controllo di memoria, CPU e spazio su disco

Data: 24/12/2026. Autore: Claude, su richiesta dell'operatore ("controllo memoria e spazio sono importanti").
Stato: **proposta in discussione**. Nota: il numero 03 è stato usato da due file; questo prende il 04.

## Dove sono oggi

- **Disco:** nella 4.0, V43 riduce i log git e mette il motore in pausa con disco quasi pieno. Nella 4.1, R18 aggiunge
  pulizia e un tetto di spazio. ChatGPT (R04, punto finale) chiede un budget globale per CPU, RAM e disco, distinto dal
  numero di worker, e (risposta 03) spazio riservato per la versione nuova e quella precedente durante l'aggiornamento.
- **Memoria (RAM):** **non c'è una proposta specifica.** Il motore oggi avvia tanti coder e tante validazioni quanti ne
  dice la configurazione, senza guardare la memoria libera.

Osservazioni dallo sviluppo della 4.0, su una macchina con 12 core e circa 8 GB di RAM: 6 sessioni coder e 2–3 suite
complete in parallelo; suite più lente sotto carico (da circa 35 a oltre 55 minuti), timeout delle suite, e il disco
riempito dai log del motore in 3 giorni. Sono osservazioni, non misure controllate.

## R25 — Controllo delle risorse della macchina

Unisce in un solo componente le parti su risorse di R04 (budget globale), R18 (spazio) e R21 (riserva), anticipate
nella tranche A perché aggiornamento (R19), Python incluso (R24) e integrazione a gruppi (R04) le richiedono.

**Misura.** Il motore legge periodicamente, con la sola libreria standard e per ogni piattaforma:
- memoria libera e disponibile, e swap usato;
- carico della CPU;
- spazio libero sui dischi che contano: cartella dati di Orkestrator, cartella dell'istanza, cartella del progetto,
  cartella temporanea.
Se una misura non si può leggere su una piattaforma, il valore è "sconosciuto", mai inventato, e il motore lo dice.

**Decisione prima di ogni avvio.** Prima di avviare una sessione coder, una review o una suite, il motore verifica che
le risorse previste ci siano. Se non ci sono, il passo **aspetta** (stato visibile "waiting for memory" / "waiting
for disk space"); non fallisce e non consuma tentativi né quota. I passi già in corso non vengono interrotti.

**Budget.** Limiti configurabili con predefiniti ragionevoli, calcolati sulla macchina all'installazione:
- memoria minima libera per avviare un passo e stima per tipo di passo (coder, review, suite), poi calibrata sulle
  misure reali;
- numero massimo di suite in parallelo in base a core e memoria, non solo alla configurazione;
- spazio minimo libero (per esempio 2 GB, più lo spazio per l'aggiornamento di R19/R24);
- budget condiviso tra **tutti i progetti** sulla stessa macchina (V14B), non per progetto.

**Riconoscere i problemi di risorse.**
- Un processo chiuso dal sistema per memoria esaurita (OOM su Linux, chiusura forzata su Windows/macOS) è un errore
  **di infrastruttura**, non un fallimento del task: il passo viene ripetuto quando c'è memoria, e lo si segnala.
- Un timeout di una suite con macchina sovraccarica viene distinto da un fallimento funzionale (si collega a R05).
- `ENOSPC` (disco pieno) durante una scrittura: pausa ordinata, mai file di stato a metà (già garantito dalla scrittura
  atomica, da provare con un test).

**Visibilità.**
- `ork status` e la dashboard (R08) mostrano memoria, CPU e disco, e quale passo aspetta risorse.
- `ork doctor` mostra lo spazio usato da log, clone, backup e versioni precedenti, e propone la pulizia (R18).
- Avvisi chiari in inglese, per esempio: "Memory is low (0.6 GB free). Orkestrator will start the next step when more
  memory is free." / "Disk almost full (1.2 GB free). Free some space; Orkestrator continues by itself."
- Notifica (R10) quando l'attesa per risorse dura più di un tempo configurabile.

**Prove (con R17).** Memoria e disco simulati (misure iniettate) per la logica; prove native di lettura delle misure
su Windows, macOS e Linux; processo chiuso per memoria simulato; `ENOSPC` simulato; più progetti sulla stessa macchina.

**Fuori perimetro (4.2, con R21).** Adattare dinamicamente il numero di worker durante il lavoro; qui i limiti decidono
solo se un nuovo passo può partire.

## Domande per la discussione

1. Stima della memoria per tipo di passo: predefinita e poi calibrata, o solo misurata dopo i primi passi?
2. Lettura della memoria su macOS senza dipendenze: `vm_stat`/`sysctl` sono sufficienti e stabili?
3. Il budget condiviso tra progetti va gestito da V14B (coordinamento) o da un piccolo registro comune nuovo?
