# Orkestrator 4.0.0-rc1 — design e backlog

Obiettivo della v4: rendere l'Orkestrator usabile da una persona **non esperta di informatica**
(es. chi sviluppa da sé i propri programmi) su **Windows, macOS e Linux**, senza conoscere git,
la riga di comando o la struttura interna del motore.

Il motore 3.0.0-rc8 resta il nucleo: pipeline, gate, review, integrazione non cambiano semantica.
La v4 aggiunge uno **strato utente** sopra il motore e un **modo di archiviazione** per chi non usa GitHub.

## Principi vincolanti (validi per tutti i task V4-*)

1. **Solo libreria standard di Python** (3.10+). Nessuna dipendenza esterna, neanche per colori o menu.
2. **L'utente installa solo Python.** Tutto il resto (copia del motore, git, scorciatoie, cartelle,
   configurazione) lo fa l'installazione, che spiega ogni passo e chiede conferma prima di installare
   software di terze parti.
3. **Git resta necessario internamente** (worktree, rami, integrazione) ma l'utente non lo vede mai:
   nessun messaggio, comando o guida gli chiede di usare git.
4. **Testo per l'utente in inglese**, frasi brevi, senza gergo interno (niente "gate", "SHA", "worktree",
   "quarantine" nei messaggi utente; se serve, una spiegazione tra parentesi). I file interni di stato
   restano invariati (UTC, formato attuale).
5. **Compatibilità:** un'istanza 3.x esistente continua a funzionare con i comandi 3.x (`--instance`,
   `--as`, `supervise`, ecc.). I nuovi comandi si aggiungono, non sostituiscono.
6. **Nessun nome personale** nel prodotto: l'identità predefinita dell'operatore è `human`.
7. **Test ermetici:** nessun test lancia i veri `claude`, `codex`, `winget`, `osascript`, terminali,
   installatori o scarica da Internet; tutto è iniettato o finto. Nessun test scrive fuori da cartelle
   temporanee (niente home reale, niente Desktop reale).
8. Ogni comando distruttivo o che installa software chiede conferma (con `--yes` per gli script/test).

## Architettura dello strato utente

```
orchestrator/ui/            nuovo pacchetto
  term.py                   colori e livelli (OK verde, ERROR rosso, WARN giallo, QUESTION blu, INFO normale)
  activity.py               log attività leggibile (ora locale, inglese)
  home.py                   impostazioni utente: istanza predefinita, cartella di installazione
  commands.py               comandi semplici (start, stop, status, log, questions, answer, doctor...)
  menu.py                   menu testuale numerato
  wizard.py                 creazione guidata di un progetto
  platform_open.py          apertura di una nuova finestra di terminale per il log
orchestrator/core/storage.py  modi di archiviazione (github / gdrive / local) e copia nella cartella progetto
install.py                  installazione (solo Python), alla radice del repository
launchers/                  ork / orkestrator (sh), ork.cmd / orkestrator.cmd, Orkestrator.command, ecc.
```

### Identità `human` (V01)
- `--as` diventa facoltativo in tutti i comandi; se omesso vale l'identità predefinita, che è `human`
  (o quella scritta in `governance.default_human`, se presente).
- Un `project.json` senza `governance.humans` riceve `{"human": {"roles": ["operator"]}}`.
- Esempi, documentazione e test non contengono nomi personali.

### Log attività (V02)
- Nuovo file `logs/activity.log` nell'istanza, scritto a ogni evento del motore, una riga per evento:
  `2026-12-21 15:04:05 +01:00  OK        Task T03 "Login page" finished and merged.`
- Ora **locale del computer con offset**, inclusa l'ora legale; i file di stato restano in UTC.
- Livelli: `OK`, `INFO`, `WARN`, `ERROR`, `QUESTION`. Messaggi in inglese da un catalogo
  `tipo di evento → frase`; un evento sconosciuto produce comunque una riga leggibile (livello dedotto).
- Ogni `QUESTION` dice cosa fare: `Answer with: ork answer Q-007` o "open the menu, option 4".
- Il catalogo copre almeno: avvio/arresto, task iniziato/finito/bloccato, validazione superata/fallita,
  review approvata/da correggere, integrazione, domanda aperta, limite dell'abbonamento AI raggiunto
  e ripresa prevista (con ora locale), errori di rete, errori di configurazione.
- `term.py`: colori ANSI solo se l'uscita è un terminale e `NO_COLOR` non è impostata; su Windows 10+
  abilita la modalità VT con `ctypes`, e se non riesce stampa senza colori. Il file su disco non
  contiene codici colore.

### Comandi semplici e finestra di log (V03)
- Il comando per l'utente si chiama `ork` (nome breve) o `orkestrator` (nome per intero, V40): sono equivalenti
  in tutto (V16, vedi `docs/V4-V16.md`). Programmi di avvio `ork`/`orkestrator` (Linux/macOS) e
  `ork.cmd`/`orkestrator.cmd` (Windows) in `launchers/`; `ork`, `ork.cmd` e `orkestrator.cmd` sono copiati
  anche nella cartella del motore.
- L'istanza predefinita è salvata in un file di impostazioni utente (`home.py`: Windows
  `%APPDATA%\Orchestrator\settings.json`, macOS `~/Library/Application Support/Orchestrator/`,
  Linux `$XDG_CONFIG_HOME/orchestrator/`); `--instance` resta disponibile.
- Comandi: `ork start`, `ork stop`, `ork pause`, `ork resume`, `ork status`, `ork log`
  (segue `activity.log` a colori), `ork questions`, `ork answer Q-xxx "testo"`, `ork doctor`
  (controlla Python, git, agenti AI, connessione, cartelle; dice in chiaro cosa manca e come risolvere),
  `ork menu`, `ork new-project`, `ork version`, `ork help`.
- `ork start` avvia il motore in background (stesso meccanismo di `supervise`), registra il PID,
  e **apre automaticamente una nuova finestra con il log** (`--no-log-window` per disattivarlo):
  Windows nuova console; macOS Terminal via `osascript`; Linux primo disponibile tra
  `x-terminal-emulator`, `gnome-terminal`, `konsole`, `xfce4-terminal`, `xterm`; se nessuno, stampa
  il comando da usare. Se il motore è già attivo lo dice e non ne avvia un secondo.
- `ork stop` ferma in modo ordinato (comando `stop` esistente), attende, e conferma l'arresto.
- `ork status` mostra in poche righe colorate: motore attivo/fermo, task fatti/in corso/bloccati,
  domande aperte, limiti degli abbonamenti AI, ultimo errore.

### Menu interattivo (V04)
- `ork` senza argomenti (o doppio clic sull'icona) apre il menu numerato:
  `1) Start  2) Stop  3) Status  4) Questions to answer (n)  5) Show log  6) New task
   7) Project settings  8) New project  9) Check my computer (doctor)  0) Exit`
- Solo `input()`/`print()`; nessun curses. Ogni scelta spiega in una riga cosa fa; nessuna scelta
  distruttiva senza conferma; errori mostrati in rosso con il suggerimento per risolverli.
- "New task" è una procedura guidata: titolo, descrizione in parole semplici, criteri di accettazione,
  file/cartelle che il task può modificare (con predefinito sensato), priorità; aggiorna il piano
  con il meccanismo esistente (`plan apply`) e mostra il risultato.
- Il menu è testabile con input e output iniettati.

### Archiviazione: GitHub, Google Drive, cartella locale (V05)
L'utente ha **una cartella di progetto** (es. `C:\Il_mio_progetto`) che contiene sempre l'ultima
versione approvata del programma, come **file normali, senza cartella `.git`**.
- `storage.mode = "github"` (consigliato): il remoto è un repository GitHub, come oggi.
- `storage.mode = "gdrive"`: se Google Drive per desktop è presente, la cartella di progetto si trova
  dentro Drive. La storia git resta **solo nel disco locale** (repository nudo nella cartella
  dell'istanza); dopo ogni integrazione il motore aggiorna i file della cartella di progetto e salva
  un backup completo della storia (`git bundle`) in `<cartella progetto>/.orchestrator-backup/`.
  Nessun repository git dentro Drive.
- `storage.mode = "local"`: come `gdrive`, con cartella di progetto locale qualsiasi.
- Rilevamento di Google Drive per desktop: Windows (lettere di unità con `My Drive`/`Il mio Drive`,
  percorsi in `%USERPROFILE%`), macOS (`~/Library/CloudStorage/GoogleDrive-*`), Linux (nessuno di
  serie: segnalarlo). Rilevamento iniettabile nei test.
- Prima importazione: se la cartella di progetto contiene già file, diventano il primo commit.
- **Modifiche a mano:** se l'utente cambia file nella cartella di progetto, il motore non sovrascrive
  nulla: apre una domanda (QUESTION) con le scelte "importa le mie modifiche come nuova versione" /
  "scarta le mie modifiche" / "lascia tutto e metti in pausa".
- Aggiornamento della cartella di progetto atomico per quanto possibile (prima copia in cartella
  temporanea accanto, poi sostituzione file per file; mai cancellare file dell'utente non tracciati
  senza domanda).
- Esclusioni dalla copia: `.git`, cartelle di stato dell'istanza, file segreti (`.env`, `.pem`, `.key`).

### Creazione guidata del progetto (V06)
`ork new-project` (anche dal menu, voce 8; con `--name … --yes` senza domande, per script e test)
chiede, in quest'ordine, con predefiniti e una riga di spiegazione per ogni scelta (decisione
dell'operatore, prevale sulla prima stesura; dettagli in `docs/V4-V06.md`):
1. **nome del progetto**;
2. **destinazione**: GitHub (consigliato, predefinito), Google Drive (proposto se rilevato), cartella
   locale. Cartella locale/Drive: cartella di progetto esistente o nuova (creata con conferma).
   GitHub con repository esistente: l'utente incolla l'URL, verificato con `git ls-remote`
   (iniettabile), con messaggi chiari su accesso negato, repository inesistente, rete assente.
   GitHub senza repository: se `gh` è installato e autenticato propone `gh repo create <nome> --private`
   (privato come predefinito, conferma esplicita); altrimenti apre `https://github.com/new` nel browser
   (iniettabile), spiega cosa compilare (nome, Private, nessun README) e attende l'URL, che verifica.
   Repository vuoto: alla conferma finale la procedura crea il primo commit (file di una cartella
   indicata dall'utente, con le esclusioni della V05, o un README minimo) e lo pubblica su `main`;
3. **agenti AI**: rileva `claude` e `codex` sul PATH e lo stato del login senza richieste a pagamento
   (solo `--version` e `codex login status`); chiede quale fa l'**author** (D16, V50: fino alla rc1 `coder`, ancora accettato) e quale il **reviewer**
   (predefinito: author ChatGPT/Codex, reviewer Claude). Con una sola CLI, o la stessa scelta per
   entrambi, due agenti distinti (es. `claude-author` e `claude-reviewer`): la regola
   "author ≠ reviewer" resta rispettata. Nessun agente: spiega come installarne uno ed esce senza
   errori, prima di qualsiasi altra domanda;
4. **numero di author in parallelo** (`workers.development`, 1–3, predefinito 1), con l'avviso che più
   agenti consumano più in fretta l'abbonamento; il reviewer resta uno;
5. **livello di autonomia**, nuovo campo `autonomy` di `project.json` (predefinito `balanced`;
   assenza del campo = comportamento 3.x):
   `autonomous` chiede solo quando è bloccato o deve decidere qualcosa che non può dedurre;
   `balanced` in più chiede l'approvazione prima che ogni task entri nel progetto (stage `integrate`);
   `supervised` in più chiede l'approvazione prima di iniziare ogni task (stage `start`).
   Si usa il meccanismo `approval_required`: i task senza `approval_required` esplicito (compresi quelli
   creati da "New task") ricevono le approvazioni del livello; un `approval_required` esplicito prevale.
   Il livello in vigore all'avvio di un task resta fissato nel suo stato, quindi un cambio (da
   "Project settings", voce 7, ricaricato a caldo) vale per i task non ancora avviati. L'approvazione
   `START` del livello vale "prima di iniziare": a task avviato non è più richiesta, anche dopo una
   nuova revisione del piano (le approvazioni registrate sono legate alla revisione). Ogni approvazione
   in attesa compare una volta in `activity.log` come QUESTION che rimanda a `ork questions` / menu voce 4;
   `ork questions` elenca anche le approvazioni in attesa;
6. **comando di validazione**: `pytest`/`unittest` se trova test, altrimenti controllo di sintassi
   (con `ast`, equivalente a `compileall` senza lasciare `__pycache__` nel progetto), o un comando proprio.
Nulla viene scritto prima della conferma finale, salvo il repository GitHub creato su richiesta esplicita.
Crea la cartella dell'istanza (in `<cartella motore>/instances/<nome>` o `--instance-dir`),
`project.json`, `plan.json` vuoto, i template di istruzioni author/reviewer in inglese, imposta
l'istanza come predefinita. Ogni file generato passa la validazione di configurazione esistente.
Rifiuta di sovrascrivere un'istanza esistente senza conferma e non tocca mai un'istanza in esecuzione.
Con conferma sposta **tutto** il contenuto dell'istanza (impostazioni, piano, template e stato del
motore: `state/`, `logs/`, `control/`, ...) in `backup-<ora>/`, lasciando al loro posto i `backup-*`
precedenti: il nuovo progetto parte vuoto e il motore non riprende il piano installato del vecchio.
Si sostituisce solo un'istanza Orkestrator (cartella con `project.json`): ogni altra cartella non
vuota è rifiutata anche con `--yes` e non viene toccata; una cartella che è o contiene la cartella
del motore o quella delle impostazioni è sempre rifiutata. Subito prima di scrivere la procedura
ricontrolla che l'istanza sia ancora un'istanza Orkestrator e ancora ferma.

### Modalità di lavoro (V51, D17/D18)
Una **modalità** è una cartella con `mode.json` e un file di istruzioni per ruolo: solo istruzioni, skill e vocabolario.
Passi, controlli, review, integrazione e regole di sicurezza restano al motore. Incluse: Coding (predefinita, stessi
prompt della rc1) e Writing. Il progetto sceglie nome e versione in `project.json` o `plan.json` e conserva la copia
accettata in `state/modes/`. Formato ed esempio in `docs/V4-V51.md`.

### Installazione (V07)
- L'utente scarica lo zip della release da GitHub, lo estrae, e fa doppio clic su
  `install.cmd` (Windows) / `install.command` (macOS) o lancia `python3 install.py` (Linux).
  Se Python manca, `install.cmd`/`install.command` lo dicono in chiaro e aprono la pagina di download
  ufficiale (`https://www.python.org/downloads/`); su Windows propongono `winget install Python.Python.3.12`.
- `install.py`: controlla la versione di Python; copia il motore in una cartella dedicata
  (predefinito Windows `%LOCALAPPDATA%\Programs\Orkestrator`, macOS/Linux `~/Orkestrator`, modificabile);
  se git manca, propone di installarlo (Windows `winget install --id Git.Git -e`, macOS
  `xcode-select --install`, Linux mostra il comando per il gestore di pacchetti rilevato) e attende;
  crea i programmi di avvio e un'icona sul Desktop/menu (Windows `.lnk` via PowerShell, macOS
  `.command`, Linux `.desktop`); aggiunge la cartella al PATH dell'utente solo se l'utente accetta;
  alla fine lancia `ork doctor` e propone `ork new-project`.
- Rilevamento degli agenti AI: se mancano, mostra i comandi ufficiali di installazione e il link
  alla documentazione, chiede conferma prima di eseguirli. Nessun login automatico: spiega come farlo.
- Reinstallazione/aggiornamento: rilancia `install.py` sopra una cartella esistente senza toccare
  `instances/` né le impostazioni; rifiuta l'aggiornamento se un motore è attivo (dire "stop first").
- Disinstallazione: `install.py --uninstall` rimuove motore, icone e voce PATH, **non** le cartelle
  di progetto né le istanze (dice dove sono).

### Guide (V08)
- `docs/guide/QUICKSTART-EN.md` e `docs/guide/GUIDA-RAPIDA-IT.md`: "per principianti", passo-passo
  con cosa si vede sullo schermo, dall'installazione di Python al primo task completato; sezione
  "Problemi comuni" (manca git, agente non autenticato, limite abbonamento, domanda aperta, PC spento
  durante il lavoro); sezione **privacy**: non mettere mai dati di clienti o dati personali nella
  cartella di progetto né nelle descrizioni dei task, perché vengono inviati ai servizi AI.
- README in testa con "Start here" per l'utente finale; la documentazione tecnica resta.

### Release 4.0.0-rc1 (V09)
- Versione `4.0.0-rc1`, CHANGELOG, note di aggiornamento da 3.x, test end-to-end ermetico:
  installazione in cartella temporanea → `new-project` in modo `local` con agenti finti → `start` →
  un task completato → cartella di progetto aggiornata → `stop`.
- Dettagli e verifiche manuali sui tre sistemi in `docs/V4-V09.md`; note per l'utente in `docs/V4-RELEASE-NOTES.md`.
- Nessun tag in questo task: lo crea l'operatore dopo la review.
