# Guida rapida a Orchestrator per principianti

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

Orchestrator parla inglese: i messaggi sullo schermo sono in inglese e qui sono riportati così come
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
## 2. Installare Orchestrator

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

1. Scarica il file zip di Orchestrator dalla sua pagina delle release su GitHub ed estrailo
   (clic destro, "Estrai tutto" su Windows; doppio clic su macOS).
2. Avvia l'installazione:
   - **Windows:** doppio clic su `install.cmd`.
   - **macOS:** doppio clic su `install.command`. La prima volta macOS può dire che non può
     aprirlo, perché è stato scaricato da Internet. In questo caso:
     1. Nel Finder fai clic destro (o Ctrl-clic) su `install.command` e scegli **Apri**.
     2. Nel messaggio che compare scegli di nuovo **Apri**.
     3. Su macOS 15 o successivi il pulsante **Apri** può mancare: fai clic su **Fine**, poi apri
        **Impostazioni di Sistema → Privacy e sicurezza**, scorri fino al messaggio su
        `install.command` e fai clic su **Apri comunque**. Poi fai di nuovo doppio clic su
        `install.command`.
   - **Linux:** apri un terminale nella cartella estratta e scrivi `python3 install.py`.
3. Rispondi alle domande. Premi Invio per accettare la cartella proposta (`C:\Orchestrator` su
   Windows, `~/Orchestrator` su macOS e Linux).

Cosa vedi (Linux; Windows e macOS sono simili):

```text
Orchestrator 3.0.0-rc8 installation
Install Orchestrator in this folder (press Enter to accept): [~/Orchestrator]
== Engine files
Copied Orchestrator to ~/Orchestrator.

== Icons
Add an Orchestrator icon to your desktop and menu? [Y/n] y
Added an Orchestrator icon: ~/.local/share/applications/orchestrator.desktop

== Typing "ork" or "orchestrator" in any terminal window
Add ~/Orchestrator to your command list (PATH), so you can type "ork" in any new terminal window? [y/n] y
Done. Open a new terminal window to use "ork".

== git (used inside Orchestrator to keep every version of your work)
git is installed.

== AI assistants (they write and review the code)
AI assistants found: claude, codex
If you have not signed in yet, open a new terminal window, type claude and follow the steps.

== Checking this computer (ork doctor)
OK     Python 3.12.3
OK     git is installed
OK     AI assistants found: claude, codex
OK     Settings folder can be written (~/.config/orchestrator)
WARN   No project is selected.
       Fix: Create a project with: ork new-project

This computer is ready, but something is still to do: follow the "Fix" lines above.

Orchestrator is installed in ~/Orchestrator.
Create your first project now? [y/n] n
When you are ready, create your first project with: ork new-project
```

Rispondi **y** (sì) alla domanda sull'elenco dei comandi (PATH): così puoi scrivere `ork` in
qualsiasi nuova finestra del terminale. `ork` e `orchestrator` sono lo stesso comando, nome breve
e nome per intero.

**Solo su macOS** l'installazione può mostrare anche questo passo, perché i file scaricati hanno un
contrassegno "scaricato da Internet". Rispondi **y**: il contrassegno viene tolto solo dai file di
Orchestrator, e da quel momento `ork` e l'icona di Orchestrator si aprono con un doppio clic.

```text
== Opening Orchestrator with a double-click (macOS)
macOS marked the Orchestrator files as "downloaded from the internet". Because of this mark, a double-click on them can be blocked.
Remove this mark from the Orchestrator files in ~/Orchestrator? [y/n] y
Done. Orchestrator opens with a double-click.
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
  dei comandi viene letto solo all'apertura della finestra.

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
WARN   No project is selected.
       Fix: Create a project with: ork new-project

This computer is ready, but something is still to do: follow the "Fix" lines above.
```

`WARN No project is selected` (nessun progetto selezionato) adesso è normale: crei il progetto
nella sezione 4.

Se qualcosa va storto: sotto ogni problema c'è una riga `Fix:` (soluzione). Fai ciò che dice,
poi scrivi di nuovo `ork doctor`. Per esempio, su un computer senza assistenti AI:

```text
ERROR  No AI assistant was found on this computer.
       Fix: Install Claude Code (https://docs.claude.com/en/docs/claude-code) or Codex CLI (https://github.com/openai/codex), then sign in once.
```

### Passo 4: accedere all'assistente AI

Orchestrator non accede mai al posto tuo. Fallo una volta per ogni assistente che usi:

- **Codex (ChatGPT):** scrivi `codex login` e segui i passaggi nel browser.
- **Claude Code:** scrivi `claude`, poi scrivi `/login` e segui i passaggi.

<!-- section: menu -->
## 3. Il menu numerato

Quasi tutto si può fare da un menu con i numeri. Scrivi:

```sh
ork menu
```

Scrivere solo `ork` fa la stessa cosa, come un doppio clic sull'icona di Orchestrator.

Cosa vedi prima di avere un progetto:

```text
Orchestrator menu (no project found: choose 8 to create one)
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

Scrivi un numero e premi Invio. Ogni voce dice prima, in una riga, cosa fa. Le voci che cambiano
qualcosa chiedono conferma (`Type y for yes, n for no`: y per sì, n per no). `0` chiude il menu;
Orchestrator continua a lavorare in background se era stato avviato.

Quando esiste un progetto, la prima riga ne mostra il nome e la voce 4 mostra quante domande e
approvazioni ti aspettano, per esempio `4) Questions and approvals (1)`.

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
   Orchestrator keeps every approved version of your program there.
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
  La cartella del progetto sta dentro Drive e Orchestrator vi tiene una copia di sicurezza della storia.
- **Una cartella su questo computer:** una cartella qualsiasi, scelta da te. Non viene conservata
  nessuna copia online del progetto. Gli assistenti AI inviano comunque i file del progetto e il testo
  dei task ai loro servizi online: vedi la sezione 11.

Qualunque sia la scelta, la cartella del progetto contiene sempre l'ultima versione approvata del
programma, come file normali.

**Con GitHub**, la procedura ti aiuta a creare lo spazio online (chiamato *repository*). Le domande
esatte possono essere leggermente diverse dalle schermate qui sotto: rispondi come dice lo schermo. Se
lo strumento di GitHub `gh` è installato e collegato al tuo account, propone di creare per te un
repository privato. Altrimenti spiega come ottenere `gh` (puoi anche proseguire senza), apre la pagina
di GitHub nel browser e spiega cosa compilare:

```text
Your project goes in a GitHub repository (an online project space). Only you can see a private repository.
Do you already have a repository for this project?
  1) Yes: I will paste its address
  2) No: create a new one now (default)
Choose a number from 1 to 2, or press Enter for the default:
Orchestrator needs to be signed in to GitHub on this computer. The easiest way is the free GitHub tool (gh), which was not found here:
  1. Install it: https://cli.github.com
  2. Open a new terminal window and sign in: gh auth login --web
  3. Run this again: ork new-project
You can also go on now, or keep the project on this computer and move to GitHub later.
Create the repository on the GitHub page. Fill it in like this:
  - Repository name: my-second-project
  - Choose "Private"
  - Do NOT add a README, a .gitignore or a license (Orchestrator adds the first version)
  - Press "Create repository", then copy the address shown on the next page
The page https://github.com/new was opened in your browser.
Paste the repository address here (for example https://github.com/your-name/your-project), or type 1 to go on without GitHub for now: https://github.com/your-name/my-second-project
Checking the repository...
The repository can be used. It is empty: Orchestrator will put a first version in it.
The repository is empty. Orchestrator puts a first version in it so it can start working.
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
The repository is empty. Orchestrator puts a first version in it so it can start working.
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

Un repository nuovo è vuoto, quindi Orchestrator vi mette una prima versione del progetto. Alla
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
  Files: 2 (1 KB)
    app.py
    notes.txt
  Everybody who can open that repository will be able to read them.
Put these 2 files online? Type y for yes, n for no [y/N]: y
Create the project? Type y for yes, n for no [Y/n]: y
Creating the repository on GitHub...
The repository was created: https://github.com/your-name/my-second-project.git
Putting a first version in the repository...
First version saved (2 files).

The project "My second project" was created and is now your default project.
```

Leggi l'elenco. Rispondi **y** solo se ogni file può essere visto da chi può aprire il repository; non
metterci mai password o dati personali (sezione 11). Con un repository pubblico l'avviso dice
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
computer (potrai spostarlo su GitHub più tardi), oppure fermarti e preparare prima GitHub. Se ti
fermi non viene creato nulla.

**Con una cartella su questo computer** (l'esempio continua con questa scelta):

```text
Choose a number from 1 to 2, or press Enter for the default: 2
Your project folder always holds the latest approved version of your program, as normal files. It can be a folder you already have or a new one.
Project folder [~/My first project]:
~/My first project does not exist. Create it? Type y for yes, n for no [y/N]: y
```

Se la cartella contiene già dei file, diventano la prima versione del progetto.

### Passo 3: gli assistenti AI

Un assistente scrive il codice (il *coder*), un altro lo controlla (il *reviewer*). Il
suggerimento è ChatGPT (Codex) come coder e Claude come reviewer:

```text
3. AI assistants
   One assistant writes the code (coder), another one checks it (reviewer).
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
No AI assistant was found on this computer. Orchestrator needs at least one to write and check the code.
  ChatGPT (Codex): install it from https://github.com/openai/codex, then sign in once (codex login).
  Claude (Claude Code): install it from https://docs.claude.com/en/docs/claude-code, then sign in once (claude, then type /login).
Then run this again: ork new-project (or menu choice 8). No project was created.
```

### Passo 4: quanti coder

```text
4. Coders at the same time
   More coders finish sooner, but use up your AI subscription faster. One reviewer checks all their work.
How many coders should work at the same time?
  1) 1 (default)
  2) 2 (uses the subscription faster)
  3) 3 (uses the subscription faster)
Choose a number from 1 to 3, or press Enter for the default:
```

Più coder finiscono prima ma consumano più in fretta l'abbonamento AI. Comincia con 1.

### Passo 5: quanto ti chiede Orchestrator (autonomia)

```text
5. How much Orchestrator asks you
   Choose how often it stops to ask your permission. You can change this later in Project settings.
How much should Orchestrator ask you before going ahead?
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
   Orchestrator runs it on every change before it is reviewed.
   No tests were found in this project. The suggested check only looks for typing mistakes in Python files: it does not tell you that the program works, and it always passes when there are no Python files. If you have a better command, type it now; you can also change it later.
Which check should run?
  1) Suggested: only a very basic check, that Python files have no syntax errors (default)
  2) My own command
Choose a number from 1 to 2, or press Enter for the default:

Your new project:
  Name: My first project
  Project folder (this computer): ~/My first project (new)
  Writes the code: ChatGPT (Codex)   Checks the code: Claude (Claude Code)
  Coders at the same time: 1
  How much it asks you: balanced, also asks your approval before each finished task goes into your project.
  Automatic check: only a very basic check, that Python files have no syntax errors
  Orchestrator's files for this project: ~/Orchestrator/instances/my-first-project
Create the project? Type y for yes, n for no [Y/n]:

The project "My first project" was created and is now your default project.

Your project has no tasks yet. Describe the first piece of work now? Type y for yes, n for no [Y/n]: n
Next steps:
  1. Describe the first piece of work: ork task add (or ork menu, then choice 6, New task).
  2. Start working: ork start (or menu choice 1).
```

Il controllo automatico viene eseguito a ogni modifica prima della revisione. Se la cartella
contiene già dei test, il suggerimento è eseguire quelli. Il controllo suggerito è molto semplice:
trova solo errori di battitura nei file Python.

Alla fine la procedura propone di descrivere subito il primo task. In questa guida la risposta è
`n`, così puoi leggere prima la sezione 5; rispondendo `y` ti fa le stesse domande della sezione 5.

Se qualcosa va storto: rispondi `n` a "Create the project?" e non viene creato nulla. Premi
Ctrl+C in qualsiasi momento per interrompere. Se esiste già un progetto con lo stesso nome, la
procedura chiede prima di sostituirlo (il vecchio viene spostato in una cartella di backup) e
rifiuta se quel progetto è in esecuzione.

<!-- section: first-task -->
## 5. Il primo task

Se git non è mai stato usato su questo computer (per esempio l'ha appena installato l'installazione),
fai prima il breve controllo "git non conosce il tuo nome" della sezione 10. Altrimenti il primo task
si ferma a metà.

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
Task T01 was added to the plan. It will be approved when you start Orchestrator (ork start, or menu choice 1).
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

Se aggiungi un task mentre Orchestrator è in funzione, l'attività può mostrare
`WARN Please check the plan.` Significa solo che due task possono cambiare gli stessi file; con
un solo coder vengono svolti uno dopo l'altro.

<!-- section: start-stop -->
## 6. Avvio e arresto

### Avviare

```sh
ork start
```

Cosa vedi la prima volta (su Linux senza interfaccia grafica):

```text
The project plan will be approved and installed at the first start.
Starting Orchestrator...
Orchestrator is running in the background (process 3751616).
Could not open a log window on this computer. To follow the activity, open a new terminal window and run: ork log --instance "~/Orchestrator/instances/my-first-project"
Stop it with: ork stop
```

Su Windows, macOS e Linux con interfaccia grafica si apre una seconda finestra con l'attività e il
messaggio è `The activity log opened in a new window.` Orchestrator lavora in background: puoi
chiudere la finestra del terminale. Con `ork start --no-log-window` non si apre nessuna finestra.

### Vedere cosa succede

```sh
ork status
```

```text
Orchestrator: running
Project: My first project (~/Orchestrator/instances/my-first-project)
Tasks: 0 done, 1 in progress, 0 blocked, 0 waiting
Questions: none
AI limits: none reached
Last error: none
```

Le righe dicono: motore attivo, progetto, task (fatti, in corso, bloccati, in attesa), domande
aperte, limiti degli abbonamenti AI, ultimo errore.

### Mettere in pausa e riprendere

`ork pause` ferma il lavoro nuovo (i passi già avviati finiscono prima); `ork resume` riprende:

```text
Work is paused. Running steps finish first. Continue with: ork resume
```

```text
Orchestrator: running, work is paused (continue with: ork resume)
```

### Fermare

```sh
ork stop
```

```text
Stopping. Work in progress finishes first; this can take a while.
Waiting......
Orchestrator stopped.
```

`ork stop --now` ferma subito; il lavoro non finito viene conservato per dopo:

```text
Stopping now. Unfinished work is kept for later.
Waiting.....
Orchestrator stopped.
```

Se qualcosa va storto:

- `Orchestrator is already running. No second copy was started.` Non devi fare nulla: è già in
  funzione. Scrivi `ork status` per vedere cosa fa.
- `Orchestrator is not running.` dopo `ork stop`: era già fermo.
- `No project is selected. Create one with: ork new-project ...`: crea prima un progetto (sezione 4).
- `Orchestrator could not start.`: le righe seguenti dicono il motivo, quando è noto, e dove sono i
  dettagli. Scrivi `ork doctor`.

<!-- section: log-window -->
## 7. La finestra dell'attività e i colori

La finestra dell'attività mostra una riga per evento, con l'ora locale del tuo computer:

```sh
ork log
```

```text
2026-12-23 00:15:43 +01:00  INFO      Orchestrator started.
2026-12-23 00:15:43 +01:00  OK        The project folder is empty: the project starts from zero.
2026-12-23 00:15:43 +01:00  INFO      The project folder is ready.
2026-12-23 00:15:43 +01:00  OK        The plan was installed.
2026-12-23 00:15:44 +01:00  INFO      Task T01 — Selected for work.
2026-12-23 00:15:44 +01:00  INFO      Task T01 — Starting work on changes.
2026-12-23 00:15:44 +01:00  INFO      Orchestrator is running.
2026-12-23 00:15:45 +01:00  INFO      Task T01 — The task is ready for work.
2026-12-23 00:15:45 +01:00  INFO      Task T01 — Work started.
2026-12-23 00:15:46 +01:00  INFO      Task T01 — Changes are ready for checks.
2026-12-23 00:15:49 +01:00  INFO      Task T01 — Preparing changes for review.
2026-12-23 00:15:50 +01:00  INFO      Task T01 — Checks started.
2026-12-23 00:15:50 +01:00  OK        Task T01 — All checks passed.
2026-12-23 00:15:50 +01:00  OK        Task T01 — Changes were submitted for review.
2026-12-23 00:15:54 +01:00  INFO      Task T01 — Preparing for review.
2026-12-23 00:15:57 +01:00  INFO      Task T01 — Review started.
2026-12-23 00:15:58 +01:00  OK        Task T01 — The reviewer approved the changes.
2026-12-23 00:16:00 +01:00  QUESTION  Task T01 "Say hello" — Work is on hold. Your answer is needed. See the questions with: ork questions, or the menu, option 4.
2026-12-23 00:16:00 +01:00  INFO      Waiting for an answer. See the questions with: ork questions, or the menu, option 4.
Following the activity. Press Ctrl+C to close.
```

La parola dopo l'ora è il livello, e ha un colore:

| Livello | Colore | Significato |
|---|---|---|
| `OK` | verde | qualcosa è finito bene |
| `INFO` | normale | informazione, non devi fare nulla |
| `WARN` | giallo | qualcosa da tenere d'occhio; Orchestrator se ne occupa |
| `ERROR` | rosso | qualcosa non è riuscito; leggi la riga, spesso segue una domanda |
| `QUESTION` | blu | servi **tu**: rispondi o approva (sezione 8) |

Premi Ctrl+C per chiudere l'attività; Orchestrator continua a lavorare. `ork log --lines 50`
mostra più righe all'inizio. I colori compaiono solo in una finestra del terminale; il file
dell'attività sul disco non ha colori.

<!-- section: questions -->
## 8. Rispondere alle domande e approvare

Quando Orchestrator ha bisogno di te, nell'attività compare una riga blu `QUESTION` e la voce 4
del menu mostra un numero, per esempio `4) Questions and approvals (1)`.

### Vedere cosa ti aspetta

```sh
ork questions
```

Una domanda dell'assistente AI:

```text
1 question(s) waiting for your answer:

Q-001  Task T02  (asked 2026-12-23 00:16:46 +01:00)
   Should the greeting use the first name or the full name?
   Choices:
   - First name
   - Full name
   Suggested answer: First name
   Answer with: ork answer Q-001 "your answer"
```

### Rispondere

```sh
ork answer Q-001 "First name"
```

```text
Your answer was saved.
```

Il lavoro riprende da solo:

```text
2026-12-23 00:17:16 +01:00  OK        Task T02 — Your answer was saved.
2026-12-23 00:17:17 +01:00  INFO      Task T02 — Work is back on the schedule.
```

Puoi rispondere anche dal menu, voce 4: scrivi il numero della domanda, poi il numero di
un'opzione o la tua risposta a parole, poi conferma con `y`.

### Approvare un task finito

Con l'autonomia `balanced`, ogni task finito aspetta la tua approvazione prima di entrare nel
progetto:

```text
No questions are waiting for your answer.

1 approval(s) waiting for you:

INTEGRATE  Task T01 "Say hello"
   You are asked for permission to put the finished work into the project.
   Give it with: ork menu, then choice 4
```

Approva dal menu:

```text
Choose a number and press Enter: 4

Questions and approvals: Answer the questions and give the approvals that are waiting for you.

1) Approval INTEGRATE for task T01 "Say hello"
   You are asked for permission to put the finished work into the project.
   It must come from someone with the role "operator".

Type 1 to reply, or press Enter to go back: 1
Give permission to put the finished work into the project (task T01, approval INTEGRATE)? Type y for yes, n for no [n]: y
Your approval was saved.
Nothing is waiting for you: no questions and no approvals.
```

Poco dopo l'attività lo conferma, e il nuovo file è nella cartella del progetto:

```text
2026-12-23 00:16:16 +01:00  OK        Task T01 finished and merged.
2026-12-23 00:16:20 +01:00  OK        The project folder now has the latest approved version.
2026-12-23 00:16:20 +01:00  OK        All planned work is complete.
```

### Se hai cambiato dei file a mano

Se cambi tu dei file nella cartella del progetto, Orchestrator non sovrascrive nulla e chiede:

```text
1) Question Q-002 about the whole project (asked 2026-12-23 00:18:58 +01:00)
   Files in the project folder were changed by hand. Nothing was overwritten.
   Choose what to do:
   1 import: keep my changes as a new version (saved without a review)
   2 discard: restore the approved version, a copy of my changes is kept
   3 pause: leave everything as it is and pause all work
   Files: hello.py
```

Le scelte: 1 tiene le tue modifiche come nuova versione; 2 ripristina la versione approvata e
conserva una copia delle tue modifiche; 3 lascia tutto com'è e mette in pausa. Scegli 1 se hai
fatto le modifiche di proposito:

```text
2026-12-23 00:19:20 +01:00  OK        Your changes in the project folder were saved as a new version.
```

Se qualcosa va storto:

- `Question Q-099 was not found. See the open questions with: ork questions`: controlla il numero.
- `Write the answer after the question number, for example: ork answer Q-001 "Yes, go ahead"`:
  hai dimenticato la risposta. Scrivila tra virgolette.
- Se Orchestrator è fermo, la risposta viene conservata e usata all'avvio:
  `Your answer was saved. It will be used when Orchestrator starts.`

<!-- section: excluded-files -->
## 9. File temporanei e di lock lasciati in pace

I programmi creano piccoli file temporanei accanto ai tuoi, per esempio `~$notes.docx` (Word),
`.~lock.plan.ods#` (LibreOffice), `notes.txt.swp` (editor), `.DS_Store` (macOS), `Thumbs.db` e
`desktop.ini` (Windows), cartelle di trasferimento di Google Drive, `__pycache__`.

Orchestrator non importa, pubblica, sovrascrive né cancella mai questi file, e non generano mai la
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
sempre avviare Orchestrator con la sua icona, oppure con `C:\Orchestrator\ork.cmd` (Windows) o
`~/Orchestrator/ork` (macOS, Linux).

**Manca git.** `ork doctor` mostra:

```text
ERROR  git is missing (Orchestrator uses it internally to keep versions).
       Fix: Install it with your package manager, for example: sudo apt install git
```

Su Windows la soluzione è `winget install --id Git.Git -e`, su macOS `xcode-select --install`.
Oppure rilancia l'installazione: propone di installare git.

**git non conosce il tuo nome ("Author identity unknown").** git scrive un nome accanto a ogni
versione salvata. Su un computer dove git non è mai stato configurato, il primo task si ferma con una
domanda lunga. Nel mezzo si legge:

```text
   Author identity unknown
```

*Prima del primo task (meglio):* apri una nuova finestra del terminale e controlla se c'è già un nome:

```sh
git config --global user.name
```

Se appare un nome, non devi fare nulla. Se non appare nulla, scrivi queste due righe, una sola volta
per computer. Il nome può essere qualsiasi; il secondo valore non deve essere un indirizzo email
vero. Entrambi vengono salvati con ogni versione e, con GitHub, vanno anche online:

```sh
git config --global user.name "My Name"
git config --global user.email "my-computer"
```

Se funzionano non mostrano alcun messaggio.

*Se il task si è già fermato:*

1. Scrivi le due righe qui sopra.
2. Libera i file che il passo interrotto ha lasciato salvati a metà. Non viene cancellato nulla. Su
   macOS e Linux:

```sh
git -C ~/Orchestrator/instances/my-first-project/worktrees/T01/repo reset
```

   Su Windows:

```sh
git -C C:\Orchestrator\instances\my-first-project\worktrees\T01\repo reset
```

   Sostituisci `T01` con il task indicato nella domanda, e la parte prima di `worktrees` con la
   cartella che `ork status` mostra dopo il nome del progetto (metti tutto il percorso tra
   virgolette se contiene spazi).
3. Rispondi alla domanda, usando il suo numero:

```sh
ork answer Q-001 "Try again"
```

Il task riprende da solo e, dopo la revisione, chiede la tua approvazione come nella sezione 8.

Se hai risposto prima di fare il punto 2, appare una nuova domanda (il testo è in italiano: significa
che ci sono ancora file salvati a metà). Fai il punto 2, poi rispondi alla nuova domanda allo stesso
modo:

```text
   Ripresa non sicura dopo la risposta: Index non pulito
```

**L'assistente AI non è installato o non è autenticato.** `ork doctor` dice quale programma manca:

```text
ERROR  The AI assistant "codex" needs the program "codex", which was not found.
```

Installalo e accedi una volta (sezione 2, passo 4). Se sparisce mentre Orchestrator lavora, il
task si ferma con una domanda su un comando mancante; sistema l'assistente, poi rispondi alla
domanda (per esempio "Try again", cioè riprova).

**Limite dell'abbonamento raggiunto.** Gli abbonamenti AI hanno limiti di utilizzo. Orchestrator
aspetta e riprova da solo; non devi fare nulla:

```text
2026-12-23 00:20:58 +01:00  WARN      Task T03 — The AI subscription limit was reached. Next attempt at 2026-12-23 00:35:58 +01:00.
2026-12-23 00:20:58 +01:00  INFO      Waiting for the AI subscription limit to reset.
```

Lo mostra anche `ork status`: `AI codex: subscription limit reached. Next attempt at ...`.

**C'è una domanda aperta.** Il lavoro su quel task è fermo finché non rispondi. `ork status`
mostra `Questions: 1 waiting for your answer`; vedi la sezione 8.

**Il computer si è spento durante il lavoro.** Non si perde nulla. Riavvia con `ork start`.
L'attività dice:

```text
2026-12-23 00:21:22 +01:00  WARN      A previous session ended unexpectedly.
2026-12-23 00:21:22 +01:00  INFO      Orchestrator started.
```

e il lavoro interrotto riprende da dove era.

**Non si apre la finestra dell'attività.** Scrivi `ork log` in una finestra del terminale (il
messaggio dopo `ork start` mostra il comando esatto).

**"No project is selected."** Creane uno con `ork new-project` o con la voce 8 del menu.

**"Your project has no tasks yet."** (il progetto non ha ancora task) `ork start` non ha ancora nulla
da fare e non avvia nulla. Aggiungi un task con `ork task add` o con la voce 6 del menu (sezione 5),
poi scrivi di nuovo `ork start`.

**Altro.** Scrivi `ork doctor` e segui le righe `Fix:`. L'elenco completo dei comandi:

```sh
ork help
```

```text
Orchestrator commands:
  (ork is the short name of orchestrator: type either one, they work the same)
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
- Se dei dati reali sono finiti nella cartella del progetto, ferma Orchestrator (`ork stop`) e
  toglili prima di riavviarlo. I dati già elaborati possono restare nella storia salvata, nel
  repository online e presso il servizio AI.

<!-- section: glossary -->
## 12. Glossario

- **Finestra del terminale:** una finestra in cui si scrivono comandi.
- **Comando:** una riga che scrivi e confermi con Invio, per esempio `ork status`.
- **Progetto:** il programma che stai costruendo, con le sue impostazioni in Orchestrator.
- **Cartella del progetto:** la cartella con l'ultima versione approvata del programma, come file normali.
- **Task:** un lavoro, descritto con parole semplici.
- **Piano:** l'elenco dei task.
- **Assistente AI:** un programma (Codex o Claude Code) che scrive o controlla il codice per te.
- **Coder / reviewer:** l'assistente che scrive il codice / quello che lo controlla.
- **Controllo automatico:** una verifica eseguita a ogni modifica prima della revisione.
- **Approvazione:** il tuo permesso, chiesto secondo il livello di autonomia.
- **Autonomia:** quanto spesso Orchestrator ti chiede (`autonomous`, `balanced`, `supervised`).
- **GitHub / repository:** un servizio online / lo spazio online del tuo progetto su GitHub.
- **git:** lo strumento che Orchestrator usa al suo interno per conservare ogni versione. Non devi
  impararlo; al massimo gli indichi un nome una volta (sezione 10).
- **PATH (elenco dei comandi):** l'elenco delle cartelle in cui il computer cerca comandi come `ork`.

<!-- section: coming -->
## 13. In arrivo in questa release (Coming in this release)

Queste funzioni sono in via di completamento per questa release. La guida le spiegherà quando
saranno pronte:

- `--resume` e la cronologia del lavoro passato;
- più progetti contemporaneamente;
- aggiornamento automatico;
- `ork progress` e `ork report`;
- cambio degli assistenti AI e soglie dei limiti di abbonamento.
