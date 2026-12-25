# Orkestrator 4.0 rc2 — proposta R27: modalità di lavoro (mode) con ruoli propri

Data: 25/12/2026. Autore: Claude, su richiesta dell'operatore. Stato: **proposta in discussione** (decisioni D14–D17).

## Idea dell'operatore (D17)

Orkestrator lavora per **modalità** (mode), aggiornabili e modificabili, una per tipo di lavoro. Ogni modalità
contiene i **ruoli** con le loro istruzioni. Esempi:
- **Coding** (la modalità di oggi): author = coder, reviewer = revisore del codice.
- **Writing** (per esempio un romanzo): author = scrittore, reviewer = editor di bozze, ed eventualmente un terzo
  ruolo (per esempio verificatore di coerenza della trama).
Il ruolo generico che produce il lavoro si chiama **author** (D16 definito: `coder` resta un sinonimo accettato).

## Proposta di Claude

**Che cos'è una modalità.** Una cartella (o un file) versionata, con nome e versione, che contiene:
- **ruoli**: per ognuno nome mostrato (es. "writer"), funzione nella pipeline (`author`, `reviewer` o ruolo
  aggiuntivo), istruzioni (modello di prompt), formato della risposta atteso, LLM consigliati;
- **passi della pipeline**: per Coding `develop → validate → review → integrate`; per Writing per esempio
  `draft → check → edit → integrate`; ruoli aggiuntivi agganciati a un passo (es. una seconda review di coerenza);
- **controlli di validazione predefiniti**: per Coding compilazione e test; per Writing per esempio lunghezza dei
  capitoli, glossario dei nomi, controllo ortografico, parole vietate; sempre comandi o verifiche ripetibili, più
  eventuali review di un LLM come controllo distinto dalla review finale;
- **modelli di mandato e di report** e il **vocabolario** mostrato all'utente (task → "capitolo", diff → "modifiche").

**Dove vivono.** Modalità incluse nel prodotto (Coding, e una o due di esempio: Writing, Documentation), più
modalità dell'utente in una cartella propria. Un progetto sceglie la modalità nel wizard e la fissa nel
`plan.json` con nome **e versione**; un aggiornamento della modalità non cambia un progetto in corso finché
l'operatore non lo accetta (come per R19).

**Modificabili ma sicure.** L'utente può copiare e modificare una modalità; Orkestrator la valida (ruoli
obbligatori presenti, passi coerenti, segnaposto noti nei prompt) prima di usarla. Le regole di sicurezza del
motore (perimetro dei file, niente auto-approvazione, STOP, quota) **non** sono nella modalità e non si possono
togliere da lì.

**Modalità solo review (D15)** = una modalità senza ruolo author: il lavoro arriva da un ramo Git.

**Collegamenti con la roadmap.** Le skill/MCP per tipo di LLM (D2) si dichiarano per ruolo dentro la modalità; il
Project Planner (D7) propone la modalità adatta al progetto; R03 (contratto delle capacità) diventa il formato con
cui una modalità dichiara cosa le serve.

**Ordine proposto.** rc2: rinomina coder → author con sinonimo, modalità Coding estratta dal codice attuale come
prima modalità (stesso comportamento), formato e validazione delle modalità, scelta nel wizard. Dopo: Writing come
seconda modalità reale, editor delle modalità, ruoli aggiuntivi.

## Domande per ChatGPT

1. Il confine tra **modalità** (modificabile dall'utente) e **regole del motore** (non modificabili) è giusto? Che
   cosa deve restare assolutamente fuori dalla modalità?
2. Ruoli aggiuntivi (terzo ruolo e oltre): come agganciarli alla pipeline senza complicare gate e integrazione?
   Per esempio, ogni ruolo aggiuntivo come review supplementare obbligatoria o facoltativa?
3. Validazione per lavori non di codice: quali controlli ripetibili sono realistici, e come evitare che una
   "validazione" fatta da un LLM diventi una seconda review non dichiarata?
