# Guida rapida a Orkestrator per principianti

Questa guida è per te se non hai mai usato la riga di comando. Ti accompagna dall'installazione
di Python al primo task completato, un passo numerato alla volta. Ogni passo dice **cosa scrivi**,
**cosa vedi** e **cosa fare se qualcosa va storto**.

Come leggere questa guida:

- I riquadri grigi che contengono solo un comando sono **ciò che scrivi**; poi premi Invio.
- I riquadri grigi con del testo sono **ciò che vedi**. Sono copiati da una prova reale su un
  computer con assistenti AI simulati, quindi orari, date, numeri e versione possono essere diversi
  sul tuo schermo.
- `~` indica la tua cartella personale (per esempio la cartella con il tuo nome utente). Sul tuo
  schermo vedi il percorso completo.
- Nel menu e nella creazione guidata del progetto, ciò che scrivi dopo una domanda è mostrato
  subito dopo la domanda, sulla stessa riga. Premere Invio senza scrivere nulla mantiene il
  suggerimento tra `[parentesi quadre]` o la scelta indicata con `(default)`.

Orkestrator parla inglese: i messaggi sullo schermo sono in inglese e qui sono riportati così come
appaiono, con la spiegazione in italiano. La stessa guida esiste in inglese: `QUICKSTART-EN.md`.

<!-- section: terminal -->
## 1. Aprire una finestra del terminale

Una finestra del terminale è una finestra in cui si scrivono comandi. Ti serve solo per pochi comandi.

1. **Windows:** premi il tasto Windows, scrivi `cmd` (oppure `Terminale`) e premi Invio.
2. **macOS:** apri il Finder, poi Applicazioni, Utility, Terminale.
3. **Linux:** apri il menu delle applicazioni e cerca "Terminale".

Vedi una finestra con un cursore lampeggiante. Scrivi un comando, poi premi Invio.

Se qualcosa va storto: se un comando "non è riconosciuto" o "non è stato trovato", controlla
come l'hai scritto e che ci sia uno spazio tra le parole. La finestra si chiude con la X, come
tutte le altre.

<!-- section: install -->
## 2. Installare Orkestrator

Installi solo Python. Il resto lo fa l'installazione, che chiede prima di installare altro.

### Passo 1: installare Python

1. Vai su <https://www.python.org/downloads/> e scarica Python 3.10 o più recente.
2. **Windows:** avvia il file scaricato. Nella prima schermata spunta
   **"Add python.exe to PATH"**, poi scegli "Install Now".
3. **macOS:** apri il file `.pkg` scaricato e segui i passaggi.
4. **Linux:** di solito Python è già installato. Se manca, installa `python3` dal programma di
   gestione del software del tuo sistema.

Se qualcosa va storto: se salti questo passo, l'installazione del passo 2 lo dice chiaramente e
apre per te la pagina di download. Su Windows propone anche `winget install Python.Python.3.12`.

### Passo 2: avviare l'installazione

1. Scarica il file zip di Orkestrator dalla sua pagina delle release su GitHub ed estrailo:
   - **Windows:** clic destro sul file zip, scegli **Estrai tutto** (Extract All), poi **Estrai**. Non avviare
     `install.cmd` da dentro lo zip: lì non può funzionare, e ti dice di estrarre prima i file.
   - **macOS:** doppio clic sul file zip.
   - **Linux:** clic destro sul file zip e scegli "Estrai".
2. Apri la cartella estratta e avvia l'installazione:
   - **Windows:** doppio clic su `install.cmd`. Windows può avvisarti, perché il file è stato scaricato da Internet:
     - **"PC protetto da Windows"** (Windows protected your PC): fai clic su **Ulteriori informazioni** (More info),
       poi su **Esegui comunque** (Run anyway).
     - **"Apri file - Avviso di sicurezza"** (Open File - Security Warning): fai clic su **Esegui** (Run).
   - **macOS:** doppio clic su `install.command`. La prima volta macOS può dire che non può
     aprirlo, perché è stato scaricato da Internet. In questo caso:
     1. Nel Finder fai clic destro (o Ctrl-clic) su `install.command` e scegli **Apri**.
     2. Nel messaggio che compare scegli di nuovo **Apri**.
     3. Su macOS 15 o successivi il pulsante **Apri** può mancare: fai clic su **Fine**, poi apri
        **Impostazioni di Sistema → Privacy e sicurezza**, scorri fino al messaggio su
        `install.command` e fai clic su **Apri comunque**. Poi fai di nuovo doppio clic su
        `install.command`.

     macOS può anche chiedere se **Terminale** può accedere ai file nella cartella **Download** e, più avanti,
     nella cartella **Scrivania** (per l'icona). Fai clic su **Consenti** (**OK** nelle versioni meno recenti):
     senza Download l'installazione non può leggere i suoi stessi file. Se hai rifiutato, vedi "macOS dice" più sotto.
   - **Linux:** apri un terminale nella cartella estratta e scrivi `python3 install.py`.
3. Rispondi alle domande. Premi Invio per accettare la cartella proposta (`Orkestrator`
   nella tua cartella personale dei programmi su Windows, `~/Orkestrator` su macOS e Linux).

Cosa vedi (Linux; Windows e macOS sono simili):

```text
Install Orkestrator in this folder (press Enter to accept): [~/Orkestrator]

== Engine files
Copied Orkestrator to ~/Orkestrator.

== Icons
Add an Orkestrator icon to your desktop and menu? [Y/n] y
Added an Orkestrator icon: ~/.local/share/applications/orkestrator.desktop

== Typing "ork" or "orkestrator" in any terminal window
Add ~/Orkestrator to your command list (PATH), so you can type "ork" in any new terminal window? [y/n] y
Done. Open a new terminal window to use "ork".

== git (used inside Orkestrator to keep every version of your work)
git is installed.

== AI assistants (they write and review the code)
AI assistants found: claude, codex
If you have not signed in yet, open a new terminal window, type claude and follow the steps.

== Checking this computer (ork doctor)
OK     Python 3.12.3
OK     git is installed
OK     AI assistants found: claude, codex
OK     Settings folder can be written (~/.config/orchestrator)
WARN   git does not know your name and email address. Until you set them, the saved versions of your projects are signed "Orkestrator".
       Fix: To use your own name, type these two commands (any name; the second value does not have to be a real address): git config --global user.name "My Name"   and   git config --global user.email "my-computer"
WARN   No project is selected.
       Fix: Create a project with: ork new-project

This computer is ready, but something is still to do: follow the "Fix" lines above.

Orkestrator is installed in ~/Orkestrator.
Create your first project now? [y/n] n
When you are ready, create your first project with: ork new-project
```

Rispondi **y** (sì) alla domanda sull'elenco dei comandi (PATH): così puoi scrivere `ork` in
qualsiasi nuova finestra del terminale. `ork` e `orkestrator` sono lo stesso comando, nome breve
e nome per intero.

Le righe `WARN` (avviso) non fermano nulla. Quella su git è normale su un computer dove git non è mai stato
configurato: il lavoro va avanti lo stesso, e la sezione 10 ("git non conosce il tuo nome") la spiega.

**Solo su macOS** l'installazione può mostrare anche il passo seguente. Di solito non compare: c'è solo se i file
installati hanno ancora il contrassegno "scaricato da Internet". Rispondi **y**: il contrassegno viene tolto solo
dai file di Orkestrator, e da quel momento `ork` e l'icona di Orkestrator si aprono con un doppio clic.

```text
== Opening Orkestrator with a double-click (macOS)
macOS marked the Orkestrator files as "downloaded from the internet". Because of this mark, a double-click on them can be blocked.
Remove this mark from the Orkestrator files in ~/Orkestrator? [y/n] y
Done. Orkestrator opens with a double-click.
```

Se rispondi **n**, o se il contrassegno non si può togliere, l'installazione mostra i passi per aprire
comunque un file (gli stessi descritti sopra per `install.command`; in italiano le voci sono **Apri**,
**Impostazioni di Sistema**, **Privacy e sicurezza** e **Apri comunque**):

```text
If macOS still says that a file "cannot be opened": right-click it (or Control-click), choose Open, then Open again. On macOS 15 or newer: open System Settings, Privacy & Security, and click "Open Anyway".
```

Se qualcosa va storto:

- **Manca git:** l'installazione propone di installarlo (Windows con `winget`, macOS con gli
  strumenti per sviluppatori) e chiede prima. Su Linux mostra il comando adatto al tuo sistema.
- **Nessun assistente AI trovato:** installane almeno uno, Claude Code
  (<https://docs.claude.com/en/docs/claude-code>) o Codex CLI (<https://github.com/openai/codex>),
  poi accedi una volta (passo 4).
- **Dopo, "ork" non viene trovato:** chiudi la finestra del terminale e aprine una nuova. L'elenco
  dei comandi viene letto solo all'apertura della finestra. Su Windows chiudi prima **tutte** le finestre del
  terminale: una nuova scheda di una finestra già aperta può non trovarlo ancora.
- **macOS dice `Operation not permitted`, oppure manca l'icona:** apri **Impostazioni di Sistema → Privacy e
  sicurezza → File e cartelle**, attiva **Cartella Download** e **Cartella Scrivania** per Terminale, poi fai di nuovo
  doppio clic su `install.command`. Orkestrator funziona anche senza icona.

### Passo 3: controllare il computer

Apri una **nuova** finestra del terminale e scrivi:

```sh
ork doctor
```

Cosa vedi:

```text
OK     Python 3.12.3
OK     git is installed
OK     AI assistants found: claude, codex
OK     Settings folder can be written (~/.config/orchestrator)
WARN   git does not know your name and email address. Until you set them, the saved versions of your projects are signed "Orkestrator".
       Fix: To use your own name, type these two commands (any name; the second value does not have to be a real address): git config --global user.name "My Name"   and   git config --global user.email "my-computer"
WARN   No project is selected.
       Fix: Create a project with: ork new-project

This computer is ready, but something is still to do: follow the "Fix" lines above.
```

`WARN No project is selected` (nessun progetto selezionato) adesso è normale: crei il progetto
nella sezione 4. L'altro `WARN` riguarda il nome che firma le tue versioni: vedi la sezione 10.

Quando hai già un progetto, `ork doctor` controlla anche quello. Alla fine può proporre di eliminare i vecchi
file di log (`Clean the old logs of git commands`): premi Invio per lasciarli come sono.

Se qualcosa va storto: sotto ogni problema c'è una riga `Fix:` (soluzione). Fai ciò che dice,
poi scrivi di nuovo `ork doctor`. Per esempio, su un computer senza assistenti AI:

```text
ERROR  No AI assistant was found on this computer.
       Fix: Install Claude Code (https://docs.claude.com/en/docs/claude-code) or Codex CLI (https://github.com/openai/codex), then sign in once.
```

### Passo 4: accedere all'assistente AI

Orkestrator non accede mai al posto tuo. Fallo una volta per ogni assistente che usi:

- **Codex (ChatGPT):** scrivi `codex login` e segui i passaggi nel browser.
- **Claude Code:** scrivi `claude`, poi scrivi `/login` e segui i passaggi.

<!-- section: menu -->
## 3. Il menu numerato

Quasi tutto si può fare da un menu con i numeri. Scrivi:

```sh
ork menu
```

Scrivere solo `ork` fa la stessa cosa, come un doppio clic sull'icona di Orkestrator.

Cosa vedi prima di avere un progetto:

```text
Orkestrator menu (no project found: choose 8 to create one)
  1) Start
  2) Stop
  3) Status
  4) Questions and approvals
  5) Show log
  6) New task
  7) Project settings
  8) New project
  9) Check my computer (doctor)
  0) Exit
Choose a number and press Enter:
```

Le voci: 1 avvia, 2 ferma, 3 stato, 4 domande e approvazioni, 5 attività (log), 6 nuovo task,
7 impostazioni del progetto, 8 nuovo progetto, 9 controllo del computer, 0 esci.

Scrivi un numero e premi Invio. Ogni voce dice prima, in una riga, cosa fa. **Start (1) parte subito.** Fermare,
inviare una risposta, dare un'approvazione, salvare un task e cambiare quanto ti viene chiesto richiedono la tua
conferma (`Type y for yes, n for no`: y per sì, n per no). `0` chiude il menu; Orkestrator continua a lavorare in
background se era stato avviato.

Quando esiste un progetto, la prima riga lo mostra e la voce 4 mostra quante domande e approvazioni ti aspettano,
per esempio `4) Questions and approvals (1)`. Fino al primo avvio vedi il nome breve del progetto
(`my-first-project`), dopo il suo nome completo (`My first project`).

Se qualcosa va storto: se scrivi qualcosa che non è nell'elenco, il menu lo dice in rosso e
mostra di nuovo l'elenco:

```text
Choose a number and press Enter: x
"x" is not a choice. Type one of the numbers from 0 to 9, then press Enter.
```

Premi Ctrl+C durante una voce per tornare al menu.

<!-- section: first-project -->
## 4. Il primo progetto

Un progetto è il programma che vuoi costruire. La procedura guidata fa 6 domande brevi; nulla
viene creato finché non confermi alla fine. Avviala con:

```sh
ork new-project
```

(oppure voce 8 del menu).

### Passo 1: il nome

```text
A new project in 6 short steps. Press Enter to keep the suggestion in [brackets]. Press Ctrl+C at any time to stop: nothing is created until you confirm at the end.

1. Project name
   A short name you will recognise, for example "My app".
Project name [My project]: My first project
```

### Passo 2: dove si conserva il progetto

```text
2. Where your project is kept
   Orkestrator keeps every approved version of your program there.
Where should the project be kept?
  1) GitHub (recommended): a private online copy of your project, with its whole history. (default)
  2) A folder on this computer: your project folder, history kept on this computer.
Choose a number from 1 to 2, or press Enter for the default:
```

I posti possibili sono tre:

- **GitHub (consigliato):** una copia online privata con tutta la storia. Serve un account GitHub
  gratuito. Se al computer succede qualcosa, il tuo lavoro è al sicuro online.
- **Google Drive:** proposto solo se sul computer è installato Google Drive per desktop
  (Windows e macOS). La voce è
  `Google Drive: your project folder inside Google Drive, history kept on this computer.`
  La cartella del progetto sta dentro Drive e Orkestrator vi tiene una copia di sicurezza della storia.
- **Una cartella su questo computer:** una cartella qualsiasi, scelta da te. Non viene conservata
  nessuna copia online del progetto. Gli assistenti AI inviano comunque i file del progetto e il testo
  dei task ai loro servizi online: vedi la sezione 11.

Dove trovi il tuo programma:

- con **Google Drive** o con **una cartella su questo computer**, la cartella del progetto contiene sempre l'ultima
  versione approvata, come file normali;
- con **GitHub non c'è una cartella del progetto su questo computer**: l'ultima versione approvata è nella pagina del
  repository su GitHub. Per averne una copia apri quella pagina nel browser, fai clic su **Code**, poi su
  **Download ZIP**.

**Con GitHub**, la procedura ti aiuta a creare lo spazio online (chiamato *repository*). Se
lo strumento di GitHub `gh` è installato e collegato al tuo account, propone di creare per te un
repository privato. Altrimenti spiega come ottenere `gh` (puoi anche proseguire senza), apre la pagina
di GitHub nel browser e spiega cosa compilare:

```text
Your project goes in a GitHub repository (an online project space). Only you can see a private repository.
Do you already have a repository for this project?
  1) Yes: I will paste its address
  2) No: create a new one now (default)
Choose a number from 1 to 2, or press Enter for the default:
Orkestrator needs to be signed in to GitHub on this computer. The easiest way is the free GitHub tool (gh), which was not found here:
  1. Install it: https://cli.github.com
  2. Open a new terminal window and sign in: gh auth login --web
  3. Run this again: ork new-project
You can also go on now, or keep the project on this computer and move to GitHub later.
Create the repository on the GitHub page. Fill it in like this:
  - Repository name: my-second-project
  - Choose "Private"
  - Do NOT add a README, a .gitignore or a license (Orkestrator adds the first version)
  - Press "Create repository", then copy the address shown on the next page
The page https://github.com/new was opened in your browser.
Paste the repository address here (for example https://github.com/your-name/your-project), or type 1 to go on without GitHub for now: https://github.com/your-name/my-second-project
Checking the repository...
The repository can be used. It is empty: Orkestrator will put a first version in it.
The repository is empty. Orkestrator puts a first version in it so it can start working.
If you already have files for this project, type their folder; press Enter to start with a short description file (README):
```

Sulla pagina: nome del repository come indicato, scegli "Private", **non** aggiungere README,
.gitignore o licenza, premi "Create repository" e copia l'indirizzo che compare.

Se `gh` è installato e collegato, la procedura chiede invece chi può vedere il nuovo repository e se
crearlo. Non viene ancora creato nulla: il repository viene creato solo alla fine, quando confermi
l'intero progetto.

```text
Who can see the new repository?
  1) Only you (private) (default)
  2) Everybody (public)
Choose a number from 1 to 2, or press Enter for the default:
Create the private repository "my-second-project" on your GitHub account? (It is created at the end, when you confirm the whole project.) Type y for yes, n for no [y/N]: y
The repository is empty. Orkestrator puts a first version in it so it can start working.
If you already have files for this project, type their folder; press Enter to start with a short description file (README): ~/MyApp
```

Tieni **Only you (private)** (solo tu) a meno che tu voglia davvero che tutti vedano il progetto. Se
rispondi `n` a "Create the private repository", la procedura apre invece la pagina di GitHub, come
sopra.

Se `gh` è installato ma non collegato, la procedura chiede prima `Sign in to GitHub now?` (accedere
ora a GitHub?). Rispondi **y**: si apre il browser e ti mostra cosa fare. Rispondi **n** per usare la
pagina di GitHub come sopra.

Su Windows e macOS la riga `1. Install it:` mostra il comando che installa `gh` sul tuo computer
(per esempio `winget install --id GitHub.cli -e` su Windows).

Un repository nuovo è vuoto, quindi Orkestrator vi mette una prima versione del progetto. Alla
domanda sui tuoi file:

- **premi Invio** per partire solo con un breve file di descrizione (README.md) con il nome del
  progetto;
- **oppure scrivi la cartella** che contiene già i tuoi file (per esempio `~/MyApp`, o
  `C:\Projects\MyApp` su Windows). I file temporanei e di lock vengono esclusi (sezione 9).

Se hai indicato una cartella, dopo il riepilogo finale (passo 6) arriva un'altra domanda, **prima che
qualcosa vada online**. Elenca esattamente quali tuoi file verranno messi nel repository:

```text
These files of yours will be put online:
  From the folder: ~/MyApp
  To: a new private repository "my-second-project" on your GitHub account
  Files: 2 (1 KB), exactly as they are now: the rules of git (.gitignore, end of lines) do not leave any out nor change them
    app.py
    notes.txt
  Everybody who can open that repository will be able to read them.
Put these 2 files online? Type y for yes, n for no [y/N]: y
  For another kind of work (Writing), type mode at the next question.
Create the project? Type y for yes, n for no [Y/n]: y
Creating the repository on GitHub...
The repository was created: https://github.com/your-name/my-second-project.git
Putting a first version in the repository...
First version saved (2 files).

The project "My second project" was created and is now your default project.
```

Leggi l'elenco. Rispondi **y** solo se ogni file può essere visto da chi può aprire il repository; non
metterci mai password o dati personali (sezione 11).

Se hai scelto **Everybody (public)** (tutti), la procedura chiede ancora una volta
`Do you really want a public project?` (vuoi davvero un progetto pubblico?), e l'avviso sotto l'elenco dice
`Everybody on the Internet will be able to read them.` (tutti su Internet potranno leggerli). Rispondi
**n** e non viene creato né messo online nulla: la procedura termina con `Nothing was created.` Togli
dalla cartella i file che non devono andare online, poi scrivi di nuovo `ork new-project`.

Se qualcosa va storto con GitHub, la procedura spiega e chiede di nuovo:

```text
Paste the repository address here (for example https://github.com/your-name/your-project), or type 1 to go on without GitHub for now: my-project
This is not a repository address. Copy it from the GitHub page, for example https://github.com/your-name/your-project
You can try 2 more times.
Paste the repository address here (for example https://github.com/your-name/your-project), or type 1 to go on without GitHub for now: https://github.com/your-name/does-not-exist
Checking the repository...
This repository was not found. Check the address. If the repository is private, make sure you are signed in to GitHub on this computer with an account that can see it.
You can try 1 more time.
```

Altri messaggi possibili: `Access was denied. Sign in to GitHub on this computer...` (accesso
negato: accedi a GitHub e riprova) e
`GitHub could not be reached. Check the internet connection and try again.` (controlla la
connessione a Internet).

Hai tre tentativi. Se nessun indirizzo funziona, o se alla domanda scrivi `1`, la procedura chiede
`How do you want to go on without GitHub?`: tenere per ora il progetto in una cartella su questo
computer, oppure fermarti e preparare prima GitHub. Se ti fermi non viene creato nulla. Per spostare più tardi su
GitHub un progetto che sta in una cartella, avvia di nuovo `ork new-project`, scegli GitHub e indica la cartella del
progetto quando ti vengono chiesti i file che hai già. Il nuovo progetto parte da quei file; l'elenco dei task parte
vuoto.

**Con una cartella su questo computer** (l'esempio continua con questa scelta):

```text
Choose a number from 1 to 2, or press Enter for the default: 2
Your project folder always holds the latest approved version of your program, as normal files. It can be a folder you already have or a new one.
Project folder [~/My first project]:
~/My first project does not exist. Create it? Type y for yes, n for no [y/N]: y
```

Se la cartella contiene già dei file, diventano la prima versione del progetto.

### Passo 3: gli assistenti AI

Un assistente scrive il codice (l'*author*, l'autore), un altro lo controlla (il *reviewer*). Il
suggerimento è ChatGPT (Codex) come author e Claude come reviewer:

```text
3. AI assistants
   One assistant writes the code (author), another one checks it (reviewer).
Found: ChatGPT (Codex)
Found: Claude (Claude Code) (make sure you signed in once: claude, then type /login)
Which assistant writes the code?
  1) ChatGPT (Codex) (default)
  2) Claude (Claude Code)
Choose a number from 1 to 2, or press Enter for the default:
Which assistant checks the code?
  1) ChatGPT (Codex)
  2) Claude (Claude Code) (default)
Choose a number from 1 to 2, or press Enter for the default:
```

Se è installato un solo assistente, lavora come due assistenti separati: uno scrive, l'altro
controlla.

Se qualcosa va storto: senza alcun assistente, la procedura si ferma prima di ogni altra domanda
e non crea nulla:

```text
No AI assistant was found on this computer. Orkestrator needs at least one to write and check the code.
  ChatGPT (Codex): install it from https://github.com/openai/codex, then sign in once (codex login).
  Claude (Claude Code): install it from https://docs.claude.com/en/docs/claude-code, then sign in once (claude, then type /login).
Then run this again: ork new-project (or menu choice 8). No project was created.
```

### Passo 4: quanti author

```text
4. Authors at the same time
   More authors finish sooner, but use up your AI subscription faster. One reviewer checks all their work.
How many authors should work at the same time?
  1) 1 (default)
  2) 2 (uses the subscription faster)
  3) 3 (uses the subscription faster)
Choose a number from 1 to 3, or press Enter for the default:
```

Più author finiscono prima ma consumano più in fretta l'abbonamento AI. Comincia con 1.

### Passo 5: quanto ti chiede Orkestrator (autonomia)

```text
5. How much Orkestrator asks you
   Choose how often it stops to ask your permission. You can change this later in Project settings.
How much should Orkestrator ask you before going ahead?
  1) autonomous: asks you only when it is stuck or must decide something it cannot work out.
  2) balanced: also asks your approval before each finished task goes into your project. (default)
  3) supervised: also asks your approval before it starts each task.
Choose a number from 1 to 3, or press Enter for the default:
```

- `autonomous`: chiede solo quando è bloccato o deve decidere qualcosa che non può dedurre.
- `balanced`: in più chiede la tua approvazione prima che ogni task finito entri nel progetto.
- `supervised`: in più chiede la tua approvazione prima di iniziare ogni task.

`balanced` è un buon inizio. Puoi cambiarlo dopo con la voce 7 del menu.

### Passo 6: il controllo automatico, riepilogo e conferma

```text
6. Automatic check
   Orkestrator runs it on every change before it is reviewed.
   No tests were found in this project. The suggested check only looks for typing mistakes in Python files: it does not tell you that the program works, and it always passes when there are no Python files. If you have a better command, type it now; you can also change it later.
Which check should run?
  1) Suggested: only a very basic check, that Python files have no syntax errors (default)
  2) My own command
Choose a number from 1 to 2, or press Enter for the default:
Trying the check once, on a copy of your files...
The check works.

Updates of Orkestrator
   A new version is installed only when no work is in progress, and removed if it does not work. You can change this later in Project settings.
Should Orkestrator install its new versions by itself, between two pieces of work?
  1) Yes, only finished versions (recommended) (default)
  2) Yes, also trial versions, which may have more problems
  3) No, I will do it myself with: ork update
Choose a number from 1 to 3, or press Enter for the default:

Your new project:
  Name: My first project
  Kind of work: Coding 1.1
  Project folder (this computer): ~/My first project (new)
  Writes the code: ChatGPT (Codex)   Checks the code: Claude (Claude Code)
  Authors at the same time: 1
  How much it asks you: balanced, also asks your approval before each finished task goes into your project.
  Automatic check: only a very basic check, that Python files have no syntax errors
  Orkestrator's files for this project: ~/Orkestrator/instances/my-first-project
  For another kind of work (Writing), type mode at the next question.
Create the project? Type y for yes, n for no [Y/n]:

The project "My first project" was created and is now your default project.
Automatic updates of Orkestrator: on, stable (finished versions only)

Your project has no tasks yet. Describe the first piece of work now? Type y for yes, n for no [Y/n]: n
Next steps:
  1. Describe the first piece of work: ork task add (or ork menu, then choice 6, New task).
  2. Start working: ork start (or menu choice 1).
```

Il controllo automatico viene eseguito a ogni modifica prima della revisione. Se la cartella
contiene già dei test, il suggerimento è eseguire quelli. Il controllo suggerito è molto semplice:
trova solo errori di battitura nei file Python. La procedura prova il controllo una volta su una copia dei tuoi file.
Se non passa, spiega il motivo e ti fa scegliere un altro controllo.

La domanda sugli aggiornamenti di Orkestrator viene fatta una volta sola, con il primo progetto (sezione 13).

Lo schermo dice che il controllo si può cambiare dopo. In questa versione non c'è un comando per farlo: la sezione 10
("Voglio cambiare una scelta") dice cosa puoi fare.

Alla fine la procedura propone di descrivere subito il primo task. In questa guida la risposta è
`n`, così puoi leggere prima la sezione 5; rispondendo `y` ti fa le stesse domande della sezione 5.

Per scrivere testi invece di programmi, scrivi `mode` a questa domanda e scegli Writing: gli assistenti diventano uno
scrittore e un revisore di bozze.

Se qualcosa va storto: rispondi `n` a "Create the project?" e non viene creato nulla. Premi
Ctrl+C in qualsiasi momento per interrompere. Se esiste già un progetto con lo stesso nome, la
procedura chiede prima di sostituirlo (il vecchio viene spostato in una cartella di backup) e
rifiuta se quel progetto è in esecuzione.

<!-- section: first-task -->
## 5. Il primo task

Le versioni del progetto sono firmate con il tuo nome. Se non hai mai detto a git come ti chiami, vedi "git non
conosce il tuo nome" nella sezione 10. Puoi farlo anche dopo: il lavoro va avanti in ogni caso.

Un task è un lavoro, descritto con parole semplici. Apri il menu e scegli 6 (scrivendo
`ork task add` ottieni le stesse domande senza il menu):

```sh
ork menu
```

Cosa vedi:

```text
Choose a number and press Enter: 6

New task: Describe a new piece of work, step by step, and add it to the plan.
Answer a few questions. Press Ctrl+C at any time to cancel; nothing is saved until you confirm.
Title (a few words, for example "Print the monthly report"): Say hello
What should be done? Describe it in plain words: Add a small program that prints a greeting.
How will you know it is done? Write one point per line; press Enter on an empty line to finish.
  Point 1: Running hello.py prints a greeting
  Point 2:
Which files or folders may be changed? Separate them with commas (for example: src/ or docs/guide.md). Press Enter for the whole project:
How urgent is it?
  1) P1 (most urgent)
  2) P2 (default)
  3) P3 (least urgent)
Choose a number from 1 to 3, or press Enter for the default:

New task T01: Say hello
  What: Add a small program that prints a greeting.
  Done when: Running hello.py prints a greeting
  May change: the whole project
  Urgency: P2
  Your approval is asked before it goes into your project (change this in menu choice 7).
Save this task? Type y for yes, n for no [Y/n]: y
Task T01 was added to the plan. It will be approved when you start Orkestrator (ork start, or menu choice 1).
```

Le domande sono: titolo, cosa fare, come capire che è finito (un punto per riga, Invio su una
riga vuota per terminare), quali file o cartelle si possono cambiare, urgenza.

All'ultima domanda anche il solo Invio salva il task; scrivi `n` per scartarlo.

Consigli:

- Descrivi il risultato che vuoi, non come programmarlo.
- Scrivi punti "finito quando" che puoi verificare tu.
- Non mettere mai dati personali in un task: vedi la sezione 11.

Se qualcosa va storto: titolo, descrizione o elenco di punti vuoti vengono rifiutati con un
messaggio rosso che dice cosa scrivere. Percorsi fuori dal progetto (come `C:\` o `..`) e file
nascosti (come `.env`) vengono rifiutati.

Se aggiungi un task mentre Orkestrator è in funzione, l'attività può mostrare
`WARN Please check the plan.` Significa solo che due task possono cambiare gli stessi file; con
un solo author vengono svolti uno dopo l'altro.

<!-- section: start-stop -->
## 6. Avvio e arresto

### Avviare

```sh
ork start
```

Cosa vedi la prima volta (su Linux senza interfaccia grafica):

```text
The project plan will be approved and installed at the first start.
Starting Orkestrator...
Orkestrator is running in the background (process 1632000).
Could not open a log window on this computer. To follow the activity, open a new terminal window and run: ork log --instance "~/Orkestrator/instances/my-first-project"
Stop it with: ork stop
```

Su Windows, macOS e Linux con interfaccia grafica si apre una seconda finestra con l'attività e il
messaggio è `The activity log opened in a new window.` Orkestrator lavora in background: puoi
chiudere la finestra del terminale. Con `ork start --no-log-window` non si apre nessuna finestra.

Su Windows, se vedi `Keep this window open, or start Orkestrator from a normal Command Prompt.` (tieni aperta questa
finestra), non chiudere quella finestra del terminale mentre Orkestrator lavora.

### Vedere cosa succede

```sh
ork status
```

```text
Orkestrator: running
Project: My first project (~/Orkestrator/instances/my-first-project)
Tasks: 0 done, 1 in progress, 0 blocked, 0 waiting
Questions: none
AI limits: none reached
Last error: none
```

Le righe dicono: motore attivo, progetto, task (fatti, in corso, bloccati, in attesa), domande
aperte, limiti degli abbonamenti AI, ultimo errore.

Quando qualcosa ti aspetta, la riga `Questions:` diventa ciò che devi fare (To do):

```text
To do: 1 approval is waiting for you, task T01: permission to put the finished work into the project. Give it with: ork menu, then choice 4
```

### Mettere in pausa e riprendere

`ork pause` ferma il lavoro nuovo (i passi già avviati finiscono prima); `ork resume` riprende:

```text
Work is paused. Running steps finish first. Continue with: ork resume
```

```text
Orkestrator: running, work is paused (continue with: ork resume)
```

### Fermare

```sh
ork stop
```

```text
Stopping. Work in progress finishes first; this can take a while.
Waiting......
Orkestrator stopped.
```

`ork stop --now` ferma subito; il lavoro non finito viene conservato per dopo:

```text
Stopping now. Unfinished work is kept for later.
Waiting.......
Orkestrator stopped.
```

Se qualcosa va storto:

- `Orkestrator is already running. No second copy was started.` Non devi fare nulla: è già in
  funzione. Scrivi `ork status` per vedere cosa fa.
- `Orkestrator is not running.` dopo `ork stop`: era già fermo.
- `No project is selected. Create one with: ork new-project ...`: crea prima un progetto (sezione 4).
- `Orkestrator could not start.`: le righe seguenti dicono il motivo, quando è noto, e dove sono i
  dettagli. Scrivi `ork doctor`.

<!-- section: log-window -->
## 7. La finestra dell'attività e i colori

La finestra dell'attività mostra una riga per evento, con l'ora locale del tuo computer:

```sh
ork log
```

```text
2026-12-26 12:45:54 +01:00  INFO      Orkestrator started.
2026-12-26 12:45:54 +01:00  OK        The project folder is empty: the project starts from zero.
2026-12-26 12:45:54 +01:00  INFO      The project folder is ready.
2026-12-26 12:45:54 +01:00  OK        The plan was installed.
2026-12-26 12:45:54 +01:00  INFO      Task T01 — Selected for work.
2026-12-26 12:45:54 +01:00  INFO      Task T01 — Starting work on changes.
2026-12-26 12:45:54 +01:00  INFO      Orkestrator is running.
2026-12-26 12:45:55 +01:00  INFO      Task T01 — The task is ready for work.
2026-12-26 12:45:55 +01:00  INFO      Task T01 — Work started.
2026-12-26 12:46:02 +01:00  INFO      Task T01 — Changes are ready for checks.
2026-12-26 12:46:05 +01:00  INFO      Task T01 — Preparing changes for review.
2026-12-26 12:46:05 +01:00  INFO      Task T01 — Checks started.
2026-12-26 12:46:05 +01:00  OK        Task T01 — All checks passed.
2026-12-26 12:46:06 +01:00  OK        Task T01 — Changes were submitted for review.
2026-12-26 12:46:10 +01:00  INFO      Task T01 — Preparing for review.
2026-12-26 12:46:11 +01:00  INFO      Task T01 — Review started.
2026-12-26 12:46:11 +01:00  OK        Task T01 — The reviewer approved the changes.
2026-12-26 12:46:15 +01:00  QUESTION  Task T01 "Say hello" — Work is on hold. Your answer is needed. See the questions with: ork questions, or the menu, option 4.
2026-12-26 12:46:15 +01:00  INFO      Waiting for an answer. See the questions with: ork questions, or the menu, option 4.
Following the activity. Press Ctrl+C to close.
```

La parola dopo l'ora è il livello, e ha un colore:

| Livello | Colore | Significato |
|---|---|---|
| `OK` | verde | qualcosa è finito bene |
| `INFO` | normale | informazione, non devi fare nulla |
| `WARN` | giallo | qualcosa da tenere d'occhio; Orkestrator se ne occupa |
| `ERROR` | rosso | qualcosa non è riuscito; leggi la riga, spesso segue una domanda |
| `QUESTION` | blu | servi **tu**: rispondi o approva (sezione 8) |

Premi Ctrl+C per chiudere l'attività; Orkestrator continua a lavorare. `ork log --lines 50`
mostra più righe all'inizio. I colori compaiono solo in una finestra del terminale; il file
dell'attività sul disco non ha colori.

<!-- section: questions -->
## 8. Rispondere alle domande e approvare

Quando Orkestrator ha bisogno di te, nell'attività compare una riga blu `QUESTION` e la voce 4
del menu mostra un numero, per esempio `4) Questions and approvals (1)`.

### Vedere cosa ti aspetta

```sh
ork questions
```

Una domanda dell'assistente AI:

```text
1 question(s) waiting for your answer:

Q-001  Task T02  (asked 2026-12-26 12:46:36 +01:00)
   The AI working on this task needs a decision from you.
   This task is on hold until you answer. Its work so far is saved, and other tasks continue.
   It asks: Should the greeting use the first name or the full name?
   Choices:
   1. First name
   2. Full name
   Suggested answer: First name
   Answer with: ork answer Q-001 1   (the number of your choice, or your own words in quotes)
   Details: Done.
```

### Rispondere

Scrivi il numero della tua scelta, oppure la risposta a parole tue tra virgolette:

```sh
ork answer Q-001 "First name"
```

```text
Your answer was saved.
```

Il lavoro riprende da solo:

```text
2026-12-26 12:46:41 +01:00  OK        Task T02 — Your answer was saved.
2026-12-26 12:46:41 +01:00  INFO      Task T02 — Work is back on the schedule.
```

Puoi rispondere anche dal menu, voce 4: scrivi il numero della domanda, poi il numero di
un'opzione o la tua risposta a parole, poi conferma con `y`.

### Approvare un task finito

Con l'autonomia `balanced`, ogni task finito aspetta la tua approvazione prima di entrare nel
progetto:

```text
No questions are waiting for your answer.

1 approval(s) waiting for you:

Approval for task T01 "Say hello"
   You are asked for permission to put the finished work into the project.
   Give it with: ork menu, then choice 4
```

Approva dal menu:

```text
Choose a number and press Enter: 4

Questions and approvals: Answer the questions and give the approvals that are waiting for you.

1) Approval for task T01 "Say hello"
   You are asked for permission to put the finished work into the project.

Type 1 to reply, or press Enter to go back: 1
Give permission to put the finished work into the project (task T01)? Type y for yes, n for no [n]: y
Your approval was saved.
Nothing is waiting for you: no questions and no approvals.
```

Poco dopo l'attività lo conferma, e il nuovo file è nella cartella del progetto (con GitHub la seconda riga non
compare: la nuova versione è nella pagina di GitHub):

```text
2026-12-26 12:46:22 +01:00  OK        Task T01 finished and merged.
2026-12-26 12:46:25 +01:00  OK        The project folder now has the latest approved version.
2026-12-26 12:46:25 +01:00  OK        All planned work is complete.
```

### Se hai cambiato dei file a mano

Se cambi tu dei file nella cartella del progetto, Orkestrator non sovrascrive nulla e chiede. Controlla la cartella
ogni 5 minuti, quindi la domanda può comparire dopo un po'. Nel menu, voce 4, vedi (questa è la prima parte della
domanda):

```text
1) Question Q-003 about the whole project (asked 2026-12-26 12:59:07 +01:00)
   Files in the project folder were changed by hand. Nothing was overwritten.
   Choose what to do:
   1 import: keep my changes as a new version (saved without a review)
   2 discard: restore the approved version, a copy of my changes is kept
   3 pause: leave everything as it is and pause all work
   Files: hello.py
   Folder: ~/My first project
```

Le scelte: 1 tiene le tue modifiche come nuova versione; 2 ripristina la versione approvata e
conserva una copia delle tue modifiche; 3 lascia tutto com'è e mette in pausa. Scegli 1 se hai
fatto le modifiche di proposito:

```text
2026-12-26 12:59:14 +01:00  OK        Your changes in the project folder were saved as a new version.
```

Se qualcosa va storto:

- `Question Q-099 was not found. See the open questions with: ork questions`: controlla il numero.
- `Write the answer after the question number, for example: ork answer Q-001 "Yes, go ahead"`:
  hai dimenticato la risposta. Scrivila tra virgolette.
- Se Orkestrator è fermo, la risposta viene conservata e usata all'avvio:
  `Your answer was saved. It will be used when Orkestrator starts.` Se all'avvio viene rifiutata, `ork log` mostra il
  motivo.

<!-- section: excluded-files -->
## 9. File temporanei e di lock lasciati in pace

I programmi creano piccoli file temporanei accanto ai tuoi, per esempio `~$notes.docx` (Word),
`.~lock.plan.ods#` (LibreOffice), `notes.txt.swp` (editor), `.DS_Store` (macOS), `Thumbs.db` e
`desktop.ini` (Windows), cartelle di trasferimento di Google Drive, `__pycache__`.

Orkestrator non importa, pubblica, sovrascrive né cancella mai questi file, e non generano mai la
domanda "cambiati a mano". Nella prova erano nella cartella del progetto mentre due task venivano
integrati; dopo erano ancora lì, invariati, e non è stata fatta alcuna domanda:

```text
.~lock.plan.ods#
greet.py
hello.py
notes.txt.swp
~$notes.docx
```

Anche i file segreti (`.env`, `.pem`, `.key`) non vengono mai copiati.

<!-- section: problems -->
## 10. Problemi comuni

**"ork" non è riconosciuto / non viene trovato.** Apri una nuova finestra del terminale. Se non
basta, rilancia l'installazione e rispondi `y` alla domanda sull'elenco dei comandi (PATH). Puoi
sempre avviare Orkestrator con la sua icona, oppure con `%LOCALAPPDATA%\Programs\Orkestrator\ork.cmd` (Windows) o
`~/Orkestrator/ork` (macOS, Linux).

**Manca git.** `ork doctor` mostra:

```text
ERROR  git is missing (Orkestrator uses it internally to keep versions).
       Fix: Install it with: sudo apt-get install git
```

La soluzione è il comando giusto per il tuo sistema: su Windows `winget install --id Git.Git -e`. Su macOS git
fa parte degli strumenti per sviluppatori di Apple: `xcode-select --install`.
Oppure rilancia l'installazione: propone di installare git.

**git non conosce il tuo nome.** git scrive un nome accanto a ogni versione salvata. Su un computer dove git
non è mai stato configurato, `ork doctor` lo segnala. Il lavoro non si ferma:

```text
WARN   git does not know your name and email address. Until you set them, the saved versions of your projects are signed "Orkestrator".
       Fix: To use your own name, type these two commands (any name; the second value does not have to be a real address): git config --global user.name "My Name"   and   git config --global user.email "my-computer"
```

Per firmare con il tuo nome, apri una nuova finestra del terminale e scrivi queste due righe, una sola volta per
computer. Il nome può essere qualsiasi. Il secondo valore può essere una parola qualsiasi: non serve un indirizzo
email vero. Entrambi vengono salvati con ogni versione e, con GitHub, vanno anche online:

```sh
git config --global user.name "My Name"
git config --global user.email "my-computer"
```

Se funzionano non mostrano alcun messaggio.

**L'assistente AI non è installato o non è autenticato.** `ork doctor` dice quale programma manca:

```text
ERROR  The AI assistant "codex" needs the program "codex", which was not found.
       Fix: Install Codex CLI (https://github.com/openai/codex), then sign in once. Claude Code alone is not enough for this project.
```

Installalo e accedi una volta (sezione 2, passo 4). Se sparisce mentre Orkestrator lavora, il
task si ferma con una domanda su un comando mancante; sistema l'assistente, poi rispondi alla
domanda (per esempio `I have installed it: try again.`, cioè l'ho installato: riprova).

**Limite dell'abbonamento raggiunto.** Gli abbonamenti AI hanno limiti di utilizzo. Orkestrator
aspetta e riprova da solo; non devi fare nulla:

```text
2026-12-26 12:51:39 +01:00  WARN      Task T03 — The AI subscription limit was reached. Next attempt at 2026-12-26 13:07:05 +01:00.
2026-12-26 12:51:39 +01:00  INFO      Waiting for the AI subscription limit to reset.
```

Lo mostra anche `ork status`: `AI codex: subscription limit reached. Next attempt at ...`.

**C'è una domanda aperta.** Il lavoro su quel task è fermo finché non rispondi. `ork status`
mostra `Questions: 1 waiting for your answer`; vedi la sezione 8.

**Il computer si è spento durante il lavoro.** Non si perde nulla. `ork status` dice:

```text
Orkestrator: stopped, but it did not stop normally (for example the computer was turned off, or the program was closed). Last sign of activity: 2026-12-26 12:51:39 +01:00. The saved work is kept. Continue with: ork start
```

Riavvia con `ork start`. L'attività dice:

```text
2026-12-26 12:51:42 +01:00  WARN      A previous session ended unexpectedly.
2026-12-26 12:51:42 +01:00  INFO      Orkestrator started.
```

e il lavoro interrotto riprende da dove era.

**Non si apre la finestra dell'attività.** Scrivi `ork log` in una finestra del terminale (il
messaggio dopo `ork start` mostra il comando esatto).

**Voglio cambiare una scelta fatta quando ho creato il progetto.**

- Quanto ti chiede Orkestrator: voce 7 del menu, poi `1`.
- Gli aggiornamenti automatici: voce 7 del menu, poi `2`, oppure la sezione 13.
- Gli assistenti, il numero di author e il controllo automatico: in questa versione non c'è un comando. La schermata
  delle impostazioni indica un file (`project.json`) che una persona esperta può modificare per te. Senza aiuto, crea di
  nuovo il progetto, come spiegato qui sotto. Il nuovo elenco dei task parte vuoto.

Per creare di nuovo un progetto tenuto in **una cartella su questo computer** o in **Google Drive**: ferma Orkestrator
(`ork stop`), avvia `ork new-project`, scrivi lo **stesso nome**, rispondi `y` a `Replace it?` (sostituirlo?) e scegli la
**stessa cartella del progetto**. Il tuo programma resta com'è; le vecchie impostazioni, i task e la storia vanno in una
cartella di backup.

Per creare di nuovo un progetto tenuto su **GitHub**:

1. Aspetta che i task da conservare siano finiti e uniti, poi scrivi `ork stop`. Il lavoro non finito non viene copiato.
2. Nella pagina GitHub del repository fai clic su **Code**, poi su **Download ZIP**, ed estrai il file. Ottieni una
   cartella come `my-second-project-main`.
3. Avvia `ork new-project` e scrivi **un altro nome**, per esempio `My second project 2`.
4. Scegli GitHub e un repository **nuovo e vuoto**. Non usare il vecchio repository: il primo task si fermerebbe (vedi il
   problema successivo).
5. Quando la procedura chiede i file che hai già, scrivi la cartella estratta, per esempio
   `~/Downloads/my-second-project-main`, e rispondi `y` quando chiede di mettere i file online.

Il vecchio progetto e il suo repository, con tutta la storia, restano come sono.

**"The online copy of the project already has a branch called orchestrator/t01..."** (la copia online ha già un branch
con questo nome). Orkestrator tiene online il lavoro di ogni task sotto un nome proprio (un *branch*): `orchestrator/t01`
per il task T01. Di solito la domanda compare quando un progetto è stato creato di nuovo sullo stesso repository GitHub:
il nuovo T01 ha bisogno del nome già usato dal vecchio T01. La via più semplice è un repository nuovo, come spiegato
sopra. Per restare sullo stesso repository:

1. Nella pagina GitHub del repository apri l'elenco dei branch (**Branches**) e trova quello indicato nella domanda.
2. Se il vecchio task era finito e unito, il suo lavoro è già nel progetto: elimina quel branch. Se **non** era unito,
   eliminando il branch elimini il suo lavoro: chiedi prima a una persona esperta.
3. Rispondi alla domanda con `1`, per esempio `ork answer Q-001 1`.

La stessa domanda ritorna per ogni numero di task usato dal vecchio progetto.

**Una nuova versione di Orkestrator.** Vedi la sezione 13.

**"No project is selected."** Creane uno con `ork new-project` o con la voce 8 del menu.

**"Your project has no tasks yet."** (il progetto non ha ancora task) `ork start` non ha ancora nulla
da fare e non avvia nulla. Aggiungi un task con `ork task add` o con la voce 6 del menu (sezione 5),
poi scrivi di nuovo `ork start`.

**Altro.** Scrivi `ork doctor` e segui le righe `Fix:`. L'elenco completo dei comandi:

```sh
ork help
```

```text
Orkestrator commands:
  (ork is the short name of orkestrator: type either one, they work the same)
  ork start           Start working in the background and open the activity window
                      (--no-log-window: do not open the window)
  ork stop            Stop after the current work (--now: stop immediately, work is kept)
  ork pause           Pause new work            ork resume     Continue the work
  ork status          Show what is happening
  ork log             Follow the activity (--lines N: lines shown first; Ctrl+C closes)
  ork questions       Show the questions waiting for your answer
  ork answer Q-007 "your answer"
  ork task add        Describe a new task, step by step, and add it to the plan
  ork doctor          Check this computer and tell how to fix problems
  ork menu            Menu with numbered choices (also: ork with nothing after it)
  ork new-project     Create a new project, step by step
  ork version         Show the version
  ork help            Show this help
Every command uses your default project; add --instance FOLDER to use another project folder.
New versions of Orkestrator:
  ork update          Look for a new version and install it now (--check: only look)
  ork settings        Show or change the automatic updates
                      (--auto-update on|off --update-channel stable|preview)
More about one command: ork COMMAND --help, for example: ork start --help
```

<!-- section: privacy -->
## 11. Privacy

**Non mettere mai dati personali, password o dati di clienti nella cartella del progetto né nei task.**

I file del progetto e il testo di task, domande e risposte vengono inviati ai servizi AI (per
esempio OpenAI o Anthropic) perché possano scrivere e controllare il codice. Con GitHub vengono
anche conservati online.

- Usa esempi inventati al posto di nomi reali, date di nascita, indirizzi, numeri di telefono,
  email o numeri di documento.
- Tieni i dati reali in un'altra cartella, fuori dalla cartella del progetto.
- Se dei dati reali sono finiti nella cartella del progetto, ferma Orkestrator (`ork stop`) e
  toglili prima di riavviarlo. I dati già elaborati possono restare nella storia salvata, nel
  repository online e presso il servizio AI.

<!-- section: glossary -->
## 12. Glossario

- **Finestra del terminale:** una finestra in cui si scrivono comandi.
- **Comando:** una riga che scrivi e confermi con Invio, per esempio `ork status`.
- **Progetto:** il programma che stai costruendo, con le sue impostazioni in Orkestrator.
- **Cartella del progetto:** la cartella con l'ultima versione approvata del programma, come file normali.
- **Task:** un lavoro, descritto con parole semplici.
- **Piano:** l'elenco dei task.
- **Assistente AI:** un programma (Codex o Claude Code) che scrive o controlla il codice per te.
- **Author / reviewer:** l'assistente che scrive il codice / quello che lo controlla. Le impostazioni create con
  una versione precedente dicono `coder` invece di `author`: funzionano così come sono.
- **Controllo automatico:** una verifica eseguita a ogni modifica prima della revisione.
- **Approvazione:** il tuo permesso, chiesto secondo il livello di autonomia.
- **Autonomia:** quanto spesso Orkestrator ti chiede (`autonomous`, `balanced`, `supervised`).
- **GitHub / repository:** un servizio online / lo spazio online del tuo progetto su GitHub.
- **git:** lo strumento che Orkestrator usa al suo interno per conservare ogni versione. Non devi
  impararlo; al massimo gli indichi un nome una volta (sezione 10).
- **PATH (elenco dei comandi):** l'elenco delle cartelle in cui il computer cerca comandi come `ork`.

<!-- section: update -->
## 13. Aggiornare o rimuovere Orkestrator

### Aggiornamenti automatici

Se hai risposto di sì quando hai creato il primo progetto, Orkestrator installa da solo le sue nuove versioni, tra un
lavoro e l'altro. Se una nuova versione non funziona, torna a quella precedente. L'attività te lo dice:

```text
2026-12-26 13:03:34 +01:00  OK        Updated to 4.0.1.
```

Per vedere la scelta attuale, o disattivare e riattivare gli aggiornamenti automatici:

```sh
ork settings
ork settings --auto-update off
ork settings --auto-update on
```

### Aggiornare subito

```sh
ork update
```

Cosa vedi quando c'è una nuova versione:

```text
Looking for a new version...
A new version 4.0.1 is available, it will be installed after the current task.
Installing version 4.0.1. Checking that it works.
```

Una nuova versione è confermata solo dopo che un progetto ci ha lavorato, quindi il messaggio `Updated to` (aggiornato)
arriva dopo il prossimo `ork start`. Quando non c'è nulla di nuovo vedi `You have the latest version` (hai l'ultima
versione). `ork update --check` guarda soltanto.

Se qualcosa va storto: con `Nothing was changed: a piece of work is in progress.` (c'è un lavoro in corso) non devi fare
nulla se gli aggiornamenti automatici sono attivi; altrimenti riprova più tardi.

### Aggiornare con l'installazione

Puoi sempre aggiornare a mano, per esempio quando `ork update` non raggiunge Internet o questa guida ti dice di
rilanciare l'installazione:

1. Ferma Orkestrator: `ork stop`.
2. Scarica il nuovo file zip ed estrailo, come nella sezione 2.
3. Avvia `install.cmd` (Windows), `install.command` (macOS) o `python3 install.py` (Linux) nella nuova cartella e
   accetta la cartella proposta: è quella della tua installazione.

Vedi `Your projects and settings were kept.` (progetti e impostazioni sono stati conservati). I file che hai aggiunto o
cambiato dentro la cartella del programma non si perdono: vengono spostati lì, nella cartella `kept-files`.

Se qualcosa va storto: l'installazione si rifiuta mentre Orkestrator lavora (`Orkestrator is running from ...`). Scrivi
`ork stop`, poi avvia di nuovo l'installazione.

### Rimuovere Orkestrator

1. Ferma Orkestrator: `ork stop`.
2. Apri una finestra del terminale nella cartella estratta dal file scaricato (se l'hai eliminata, scarica di nuovo lo
   zip):
   - **Windows:** apri la cartella in Esplora file, fai clic sulla barra dell'indirizzo, scrivi `cmd` e premi Invio.
   - **macOS:** apri il Terminale, scrivi `cd` e uno spazio, trascina la cartella nella finestra e premi Invio.
   - **Linux:** clic destro dentro la cartella e scegli "Apri nel terminale".
3. Scrivi `py install.py --uninstall` su Windows, `python3 install.py --uninstall` su macOS e Linux.

```text
This removes Orkestrator from ~/Orkestrator, its icons and its entry in your command list (PATH).
Your projects are kept.
Remove Orkestrator now? [y/n] y
Removed the icon ~/.local/share/applications/orkestrator.desktop
Removed Orkestrator from the command list in ~/.bashrc
Removed Orkestrator from the command list in ~/.profile
Orkestrator was removed.
Your projects were kept in:
  ~/Orkestrator/instances/my-second-project
Project settings and history are still in ~/Orkestrator/instances. Delete that folder yourself if you no longer need it.
Your project folders with your programs were not touched.
```

I tuoi progetti **non** vengono eliminati. Il tuo programma resta nella cartella del progetto (o su GitHub). Le
impostazioni, i task e la storia dei progetti restano nella cartella `instances`: installa di nuovo Orkestrator nello
stesso posto per usarli ancora.

### Opzioni dell'installazione

Per casi particolari, aggiungi queste parole dopo `install.py`:

| Opzione | Cosa fa |
|---|---|
| `--target FOLDER` | usa questa cartella per Orkestrator, senza chiedere |
| `--yes` | risponde sì a tutte le domande |
| `--no-path` | non cambia l'elenco dei comandi (PATH) |
| `--no-shortcuts` | non aggiunge icone |
| `--no-third-party` | non installa mai altri programmi (git, assistenti AI), spiega solo come fare |
| `--uninstall` | rimuove Orkestrator; i progetti vengono conservati |

<!-- section: earlier-version -->
## 14. Se usavi la versione 3

Salta questa sezione se non hai mai usato Orkestrator. I progetti della versione 3 funzionano con la versione 4: non
viene convertito nulla e i comandi della versione 3 esistono ancora. In questa sezione `FOLDER` è la cartella delle
impostazioni del progetto (quella che contiene `project.json`) e `NAME` è il nome che usavi dopo `--as` (è in
`project.json`, sotto `humans`). Su Windows scrivi `py` al posto di `python3`.

### Passo 1: fermare la versione 3

In una finestra del terminale aperta nella cartella del programma versione 3:

```sh
python3 -m orchestrator --instance "FOLDER" stop --as NAME
python3 -m orchestrator --instance "FOLDER" status
```

La versione 3 risponde in italiano. Aspetta che `status` dica `STOPPED` e `non attivo`:

```text
Stato: STOPPED – arresto in corso: attesa dei passi in esecuzione
Processo: non attivo (pid 1642403), heartbeat 0 s fa
```

Non far mai lavorare la versione 3 e la versione 4 sullo stesso progetto nello stesso momento.

### Passo 2: fare una copia di sicurezza

Copia tutta la cartella `FOLDER` in un altro posto, per esempio su un altro disco. Conserva anche la cartella del
programma versione 3: ti serve se vuoi tornare indietro.

### Passo 3: installare la versione 4

Segui la sezione 2 e accetta la cartella proposta. A "Create your first project now?" (creare ora il primo progetto?)
rispondi `n`. Non installare sopra il programma versione 3: l'installazione si rifiuta e non cambia nulla.

```text
The folder ~/old-engine contains an older Orkestrator (version 3.0.0-rc8). It cannot be updated in place. Install in another folder, for example with: --target "~/Orkestrator". The old folder and its projects stay as they are. Nothing was changed.
```

### Passo 4: aprire il tuo progetto

```sh
ork doctor --instance "FOLDER"
ork start --instance "FOLDER"
```

La prima volta la versione 4 chiede chi sei, perché la versione 3 non lo salvava. Premi Invio se il nome è il tuo; se i
nomi sono più di uno, scegli il tuo dall'elenco:

```text
This project comes from an earlier version and does not say which of its people gives the commands on this computer.
Use "ops" from now on? Type y for yes, n for no [Y/n]:
Saved: commands on this project are given as "ops" (setting "default_human" in project.json).
Starting Orkestrator.
Orkestrator is running in the background (process 1644878).
```

Aggiungi `--instance "FOLDER"` a ogni comando `ork`, anche a `ork menu --instance "FOLDER"`. Per scriverlo una volta sola,
salva la cartella nell'impostazione `ORCH_INSTANCE` del computer, poi apri una nuova finestra del terminale:

- **Windows:** scrivi `setx ORCH_INSTANCE "FOLDER"`.
- **macOS, Linux:** aggiungi la riga `export ORCH_INSTANCE="FOLDER"` alla fine del file `.zprofile` (macOS) o `.profile`
  (Linux) nella tua cartella personale. Su Linux esci dalla sessione e accedi di nuovo.

Finché questa impostazione esiste, `ork` usa sempre quel progetto, anche dopo che ne hai creato uno nuovo. Toglila quando
non ti serve più.

Un progetto della versione 3 chiede solo le approvazioni scritte nel suo piano. Per scegliere quanto ti chiede
Orkestrator, usa la voce 7 del menu.

### Tornare alla versione 3

1. Ferma la versione 4: `ork stop --instance "FOLDER"`.
2. Nella cartella del programma versione 3, avvia il progetto come prima:

```sh
python3 -m orchestrator --instance "FOLDER" supervise --as NAME
```

I task finiti con la versione 4 ci sono ancora. Questa è la via da preferire.

### Se la versione 3 non riesce più a usare la cartella

Usa la copia di sicurezza. La copia conosce solo il lavoro fatto prima del passo 2, mentre il repository online contiene
anche ciò che ha finito la versione 4. Senza i comandi qui sotto la versione 3 si ferma con una domanda in italiano che
dice `in quarantena`: ha trovato online del lavoro che non conosce.

1. Con la versione 4 ferma, guarda i task e scrivi su un foglio quelli segnati `DONE`:

```sh
python3 -m orchestrator --instance "FOLDER" status
```

2. Rinomina la cartella, per esempio aggiungendo `-version4` al nome, e metti al suo posto la copia di sicurezza **con
   lo stesso nome**. Non eliminare la cartella rinominata.
3. Scrivi di nuovo il comando `status`. I task che hai segnato e che ora **non** sono `DONE` li ha finiti la versione 4.
   **Prima di avviare la versione 3**, scrivi il primo comando una volta per ognuno di loro, con il suo numero al posto
   di `TASK`. Salta quelli che non compaiono affatto nell'elenco. Poi scrivi una volta il secondo comando:

```sh
python3 -m orchestrator --instance "FOLDER" task suspend TASK --as NAME --reason "finished with version 4"
python3 -m orchestrator --instance "FOLDER" integration accept REPOSITORY BRANCH --as NAME
```

   `REPOSITORY` e `BRANCH` sono in `project.json`: il primo è il nome sotto `repositories`, il secondo il nome sotto
   `integration_branches`. Il primo comando evita che la versione 3 rifaccia il task, il secondo accetta la versione
   online. Ogni risposta dice `in coda`: il comando verrà usato al prossimo avvio.
4. Avvia la versione 3 con il comando `supervise` scritto sopra.

I task sospesi restano `SUSPENDED`: il loro lavoro è nel repository online. Due casi non hanno una soluzione semplice:

- un task che dipende da uno sospeso resta in attesa (`PENDING`);
- un task che la versione 4 ha iniziato e non finito può fermarsi con `Il branch di sviluppo ... esiste già sul remoto`
  (il suo branch è già online).

In questi casi continua con la versione 4 e la cartella rinominata (ridalle il vecchio nome), oppure chiedi a una persona
esperta.
