# Orchestrator quick start for beginners

This guide is for you if you have never used a command line. It takes you from installing Python
to your first finished task, one numbered step at a time. Every step says **what you type**,
**what you see**, and **what to do if it goes wrong**.

How to read this guide:

- Grey boxes that start with nothing but a command are **what you type**, then press Enter.
- Grey boxes with text are **what you see**. They were copied from a real test run on a
  computer with simulated AI assistants, so your times, dates, numbers and version may differ.
- `~` stands for your home folder (for example the folder with your user name). On your screen
  you see the full path.
- In the menu and in the project wizard, what you type after a question is shown right after the
  question on the same line. Pressing Enter without typing keeps the suggestion in `[brackets]`
  or the choice marked `(default)`.

Orchestrator itself speaks English. This guide also exists in Italian: `GUIDA-RAPIDA-IT.md`.

<!-- section: terminal -->
## 1. Open a terminal window

A terminal window is a window where you type commands. You need it only for a few commands.

1. **Windows:** press the Windows key, type `cmd` (or `Terminal`) and press Enter.
2. **macOS:** open Finder, then Applications, Utilities, Terminal.
3. **Linux:** open the application menu and look for "Terminal".

You see a window with a blinking cursor. Type a command, then press Enter.

If it goes wrong: if a command is "not recognized" or "not found", check the spelling and that
there is a space between the words. Close the window with the X, like any other window.

<!-- section: install -->
## 2. Install Orchestrator

You install only Python. The installation does the rest and asks before installing anything else.

### Step 1: install Python

1. Go to <https://www.python.org/downloads/> and download Python 3.10 or newer.
2. **Windows:** run the downloaded file. On the first screen tick **"Add python.exe to PATH"**,
   then choose "Install Now".
3. **macOS:** open the downloaded `.pkg` file and follow the steps.
4. **Linux:** Python is usually already installed. If not, install `python3` with the software
   centre of your system.

If it goes wrong: if you skip this step, the installer of step 2 says it in plain words and opens
the download page for you. On Windows it also offers `winget install Python.Python.3.12`.

### Step 2: run the installer

1. Download the Orchestrator zip file from its GitHub release page and extract it
   (right-click, "Extract all" on Windows; double-click on macOS).
2. Start the installer:
   - **Windows:** double-click `install.cmd`.
   - **macOS:** double-click `install.command`. The first time, macOS may say that it cannot open
     it, because it was downloaded from the Internet. Then:
     1. In Finder, right-click (or Control-click) `install.command` and choose **Open**.
     2. In the message that appears, choose **Open** again.
     3. On macOS 15 or newer there may be no **Open** button: click **Done**, then open
        **System Settings → Privacy & Security**, scroll down to the message about `install.command`
        and click **Open Anyway**. Then double-click `install.command` again.
   - **Linux:** open a terminal in the extracted folder and type `python3 install.py`.
3. Answer the questions. Press Enter to accept the suggested folder (`C:\Orchestrator` on
   Windows, `~/Orchestrator` on macOS and Linux).

What you see (Linux; Windows and macOS are similar):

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

Answer **y** to the command list (PATH) question: then you can type `ork` in any new terminal
window. `ork` and `orchestrator` are the same command, short and full name.

**On macOS only**, the installer may also show this step, because the downloaded files carry a
"downloaded from the internet" mark. Answer **y**: the mark is removed only from the Orchestrator
files, and then `ork` and the Orchestrator icon open with a double-click.

```text
== Opening Orchestrator with a double-click (macOS)
macOS marked the Orchestrator files as "downloaded from the internet". Because of this mark, a double-click on them can be blocked.
Remove this mark from the Orchestrator files in ~/Orchestrator? [y/n] y
Done. Orchestrator opens with a double-click.
```

If you answer **n**, or the mark cannot be removed, the installer shows the steps to open a file anyway
(the same steps as for `install.command` above):

```text
If macOS still says that a file "cannot be opened": right-click it (or Control-click), choose Open, then Open again. On macOS 15 or newer: open System Settings, Privacy & Security, and click "Open Anyway".
```

If it goes wrong:

- **git is missing:** the installer offers to install it (Windows `winget`, macOS developer tools)
  and asks first. On Linux it shows the command for your system.
- **No AI assistant was found:** install at least one, Claude Code
  (<https://docs.claude.com/en/docs/claude-code>) or Codex CLI (<https://github.com/openai/codex>),
  then sign in once (step 4).
- **"ork" is not found afterwards:** close the terminal window and open a new one. The command list
  is read only when a window opens.

### Step 3: check your computer

Open a **new** terminal window and type:

```sh
ork doctor
```

What you see:

```text
OK     Python 3.12.3
OK     git is installed
OK     AI assistants found: claude, codex
OK     Settings folder can be written (~/.config/orchestrator)
WARN   No project is selected.
       Fix: Create a project with: ork new-project

This computer is ready, but something is still to do: follow the "Fix" lines above.
```

`WARN No project is selected` is normal now: you create the project in section 4.

If it goes wrong: every problem has a `Fix:` line under it. Do what it says, then type
`ork doctor` again. For example, on a computer without AI assistants:

```text
ERROR  No AI assistant was found on this computer.
       Fix: Install Claude Code (https://docs.claude.com/en/docs/claude-code) or Codex CLI (https://github.com/openai/codex), then sign in once.
```

### Step 4: sign in to your AI assistant

Orchestrator never signs in for you. Do it once for each assistant you use:

- **Codex (ChatGPT):** type `codex login` and follow the steps in the browser.
- **Claude Code:** type `claude`, then type `/login` and follow the steps.

<!-- section: menu -->
## 3. The numbered menu

You can do almost everything from a menu with numbers. Type:

```sh
ork menu
```

Typing just `ork` does the same, and so does a double-click on the Orchestrator icon.

What you see before you have a project:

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

Type a number and press Enter. Each choice first says in one line what it does. Choices that
change something ask for confirmation (`Type y for yes, n for no`). `0` closes the menu;
Orchestrator keeps working in the background if it was started.

When a project exists, the first line shows its name and choice 4 shows how many questions
and approvals are waiting for you, for example `4) Questions and approvals (1)`.

If it goes wrong: if you type something that is not in the list, the menu says so in red and
shows the list again:

```text
Choose a number and press Enter: x
"x" is not a choice. Type one of the numbers from 0 to 9, then press Enter.
```

Press Ctrl+C during a choice to go back to the menu.

<!-- section: first-project -->
## 4. Your first project

A project is the program you want to build. The wizard asks 6 short questions; nothing is created
until you confirm at the end. Start it with:

```sh
ork new-project
```

(or menu choice 8).

### Step 1: the name

```text
A new project in 6 short steps. Press Enter to keep the suggestion in [brackets]. Press Ctrl+C at any time to stop: nothing is created until you confirm at the end.

1. Project name
   A short name you will recognise, for example "My app".
Project name [My project]: My first project
```

### Step 2: where the project is kept

```text
2. Where your project is kept
   Orchestrator keeps every approved version of your program there.
Where should the project be kept?
  1) GitHub (recommended): a private online copy of your project, with its whole history. (default)
  2) A folder on this computer: your project folder, history kept on this computer.
Choose a number from 1 to 2, or press Enter for the default:
```

There are three possible places:

- **GitHub (recommended):** a private online copy with the whole history. You need a free GitHub
  account. If something happens to your computer, your work is safe online.
- **Google Drive:** offered only when Google Drive for desktop is installed on this computer
  (Windows and macOS). The choice reads
  `Google Drive: your project folder inside Google Drive, history kept on this computer.`
  Your project folder is inside Drive and Orchestrator keeps a backup of the history there.
- **A folder on this computer:** any folder you choose. No online copy of the project
  is kept. The AI assistants still send project files and task text to their online services: see
  section 11.

Whatever you choose, your project folder always holds the latest approved version of your
program as normal files.

**With GitHub**, the wizard helps you create the online space (called a *repository*). The exact
questions may differ slightly from the screens below; answer as the screen says. If the GitHub tool
`gh` is installed and signed in, it offers to create a private repository for you. Otherwise it says
how to get `gh` (you can also go on without it), opens the GitHub page in your browser and tells you
what to fill in:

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

With `gh` installed and signed in, the wizard asks instead who can see the new repository and
whether to create it. Nothing is created yet: the repository is created only at the end, when you
confirm the whole project.

```text
Who can see the new repository?
  1) Only you (private) (default)
  2) Everybody (public)
Choose a number from 1 to 2, or press Enter for the default:
Create the private repository "my-second-project" on your GitHub account? (It is created at the end, when you confirm the whole project.) Type y for yes, n for no [y/N]: y
The repository is empty. Orchestrator puts a first version in it so it can start working.
If you already have files for this project, type their folder; press Enter to start with a short description file (README): ~/MyApp
```

Keep **Only you (private)** unless you really want everybody to see your project. If you answer `n`
to "Create the private repository", the wizard opens the GitHub page instead, as shown above.

If `gh` is installed but not signed in, the wizard first asks `Sign in to GitHub now?`. Answer **y**:
your browser opens and shows you what to do. Answer **n** to use the GitHub page as shown above.

On Windows and macOS the line `1. Install it:` shows the command that installs `gh` on your computer
(for example `winget install --id GitHub.cli -e` on Windows).

A new repository is empty, so Orchestrator puts a first version of your project in it. At the
question about your files:

- **press Enter** to start with only a short description file (README.md) with the project name;
- **or type the folder** that already holds your files (for example `~/MyApp`, or
  `C:\Projects\MyApp` on Windows). Temporary and lock files are left out (section 9).

If you typed a folder, the summary at the end (step 6) is followed by one more question, **before
anything goes online**. It lists exactly which of your files will be put in the repository:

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

Read the list. Answer **y** only if every file may be seen by whoever can open the repository; never
put passwords or personal data in it (section 11). With a public repository the warning says
`Everybody on the Internet will be able to read them.` Answer **n** and nothing is created or put
online: the wizard ends with `Nothing was created.` Move the files that must not go online out of
the folder, then run `ork new-project` again.

If it goes wrong with GitHub, the wizard explains and asks again:

```text
Paste the repository address here (for example https://github.com/your-name/your-project), or type 1 to go on without GitHub for now: my-project
This is not a repository address. Copy it from the GitHub page, for example https://github.com/your-name/your-project
You can try 2 more times.
Paste the repository address here (for example https://github.com/your-name/your-project), or type 1 to go on without GitHub for now: https://github.com/your-name/does-not-exist
Checking the repository...
This repository was not found. Check the address. If the repository is private, make sure you are signed in to GitHub on this computer with an account that can see it.
You can try 1 more time.
```

Other messages you may see: `Access was denied. Sign in to GitHub on this computer...` (sign in,
then try again) and `GitHub could not be reached. Check the internet connection and try again.`

You have three tries. If no address works, or you type `1` at the question, the wizard asks
`How do you want to go on without GitHub?`: keep the project in a folder on this computer for now
(you can move it to GitHub later), or stop and set up GitHub first. Nothing is created when you stop.

**With a folder on this computer** (the example below continues with this choice):

```text
Choose a number from 1 to 2, or press Enter for the default: 2
Your project folder always holds the latest approved version of your program, as normal files. It can be a folder you already have or a new one.
Project folder [~/My first project]:
~/My first project does not exist. Create it? Type y for yes, n for no [y/N]: y
```

If the folder already has files, they become the first version of the project.

### Step 3: the AI assistants

One assistant writes the code (the *coder*), another one checks it (the *reviewer*). The
suggestion is ChatGPT (Codex) as coder and Claude as reviewer:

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

With only one assistant installed, it works as two separate assistants: one writes, the other
checks.

If it goes wrong: with no assistant at all, the wizard stops before any other question and
creates nothing:

```text
No AI assistant was found on this computer. Orchestrator needs at least one to write and check the code.
  ChatGPT (Codex): install it from https://github.com/openai/codex, then sign in once (codex login).
  Claude (Claude Code): install it from https://docs.claude.com/en/docs/claude-code, then sign in once (claude, then type /login).
Then run this again: ork new-project (or menu choice 8). No project was created.
```

### Step 4: how many coders

```text
4. Coders at the same time
   More coders finish sooner, but use up your AI subscription faster. One reviewer checks all their work.
How many coders should work at the same time?
  1) 1 (default)
  2) 2 (uses the subscription faster)
  3) 3 (uses the subscription faster)
Choose a number from 1 to 3, or press Enter for the default:
```

Start with 1.

### Step 5: how much Orchestrator asks you (autonomy)

```text
5. How much Orchestrator asks you
   Choose how often it stops to ask your permission. You can change this later in Project settings.
How much should Orchestrator ask you before going ahead?
  1) autonomous: asks you only when it is stuck or must decide something it cannot work out.
  2) balanced: also asks your approval before each finished task goes into your project. (default)
  3) supervised: also asks your approval before it starts each task.
Choose a number from 1 to 3, or press Enter for the default:
```

`balanced` is a good start: you approve each finished piece of work before it enters your
project. You can change it later with menu choice 7.

### Step 6: the automatic check, summary and confirmation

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

If your folder already has tests, the suggestion is to run them instead. The suggested check is
very basic: it only finds typing mistakes in Python files.

At the end the wizard offers to describe the first task right away. In this guide the answer is
`n`, so that you can first read section 5; answering `y` asks the same questions as section 5.

If it goes wrong: answer `n` at "Create the project?" and nothing is created. Press Ctrl+C at any
time to stop. If a project with the same name already exists, the wizard asks before replacing it
(the old one is moved to a backup folder) and refuses while that project is running.

<!-- section: first-task -->
## 5. Your first task

If git was never used on this computer (for example, the installation has just installed it), first
do the short check "git does not know your name" in section 10. Otherwise the first task stops halfway.

A task is one piece of work, described in plain words. Open the menu and choose 6 (typing
`ork task add` asks the same questions without the menu):

```sh
ork menu
```

What you see:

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

At the last question, Enter alone also saves the task; type `n` to throw it away.

Tips:

- Describe the result you want, not how to program it.
- Write "done when" points that you can check yourself.
- Never put personal data in a task: see section 11.

If it goes wrong: an empty title, description or list of points is refused with a red message
that says what to write. Paths outside the project (like `C:\` or `..`) and hidden files (like
`.env`) are refused.

When you add a task while Orchestrator is running, the activity may show
`WARN Please check the plan.` This only means that two tasks may change the same files; with
one coder they are done one after the other.

<!-- section: start-stop -->
## 6. Start and stop

### Start

```sh
ork start
```

What you see the first time (on Linux without a desktop window system):

```text
The project plan will be approved and installed at the first start.
Starting Orchestrator...
Orchestrator is running in the background (process 3751616).
Could not open a log window on this computer. To follow the activity, open a new terminal window and run: ork log --instance "~/Orchestrator/instances/my-first-project"
Stop it with: ork stop
```

On Windows, macOS and Linux desktops a second window opens with the activity, and the message
is `The activity log opened in a new window.` Orchestrator works in the background: you can close
the terminal window. With `ork start --no-log-window` no window is opened.

### See what is happening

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

### Pause and continue

`ork pause` stops new work (steps already running finish first); `ork resume` continues:

```text
Work is paused. Running steps finish first. Continue with: ork resume
```

```text
Orchestrator: running, work is paused (continue with: ork resume)
```

### Stop

```sh
ork stop
```

```text
Stopping. Work in progress finishes first; this can take a while.
Waiting......
Orchestrator stopped.
```

`ork stop --now` stops immediately; unfinished work is kept for later:

```text
Stopping now. Unfinished work is kept for later.
Waiting.....
Orchestrator stopped.
```

If it goes wrong:

- `Orchestrator is already running. No second copy was started.` Nothing to do: it is already
  working. Type `ork status` to see what it does.
- `Orchestrator is not running.` after `ork stop`: it was already stopped.
- `No project is selected. Create one with: ork new-project ...`: create a project first (section 4).
- `Orchestrator could not start.`: the next lines show the reason, when it is known, and where the
  details are. Type `ork doctor`.

<!-- section: log-window -->
## 7. The activity window and its colours

The activity window shows one line per event, with the local time of your computer:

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

The word after the time is the level, and it has a colour:

| Level | Colour | Meaning |
|---|---|---|
| `OK` | green | something finished well |
| `INFO` | normal | for your information, nothing to do |
| `WARN` | yellow | something to keep an eye on; Orchestrator handles it |
| `ERROR` | red | something failed; read the line, often a question follows |
| `QUESTION` | blue | **you** are needed: answer or approve (section 8) |

Press Ctrl+C to close the log; Orchestrator keeps working. `ork log --lines 50` shows more lines
first. Colours appear only in a terminal window; the log file on disk has no colours.

<!-- section: questions -->
## 8. Answer questions and give approvals

When Orchestrator needs you, a blue `QUESTION` line appears in the activity, and menu choice 4
shows a number, for example `4) Questions and approvals (1)`.

### See what is waiting

```sh
ork questions
```

A question from the AI assistant:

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

### Answer

```sh
ork answer Q-001 "First name"
```

```text
Your answer was saved.
```

The work continues by itself:

```text
2026-12-23 00:17:16 +01:00  OK        Task T02 — Your answer was saved.
2026-12-23 00:17:17 +01:00  INFO      Task T02 — Work is back on the schedule.
```

You can also answer from the menu, choice 4: type the number of the question, then the number of
an option or your answer in words, then confirm with `y`.

### Approve a finished task

With `balanced` autonomy, each finished task waits for your approval before it goes into your
project:

```text
No questions are waiting for your answer.

1 approval(s) waiting for you:

INTEGRATE  Task T01 "Say hello"
   You are asked for permission to put the finished work into the project.
   Give it with: ork menu, then choice 4
```

Approve from the menu:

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

A moment later the activity confirms, and the new file is in your project folder:

```text
2026-12-23 00:16:16 +01:00  OK        Task T01 finished and merged.
2026-12-23 00:16:20 +01:00  OK        The project folder now has the latest approved version.
2026-12-23 00:16:20 +01:00  OK        All planned work is complete.
```

### When you changed files by hand

If you change files in the project folder yourself, Orchestrator overwrites nothing and asks:

```text
1) Question Q-002 about the whole project (asked 2026-12-23 00:18:58 +01:00)
   Files in the project folder were changed by hand. Nothing was overwritten.
   Choose what to do:
   1 import: keep my changes as a new version (saved without a review)
   2 discard: restore the approved version, a copy of my changes is kept
   3 pause: leave everything as it is and pause all work
   Files: hello.py
```

Choose 1 if you made the changes on purpose:

```text
2026-12-23 00:19:20 +01:00  OK        Your changes in the project folder were saved as a new version.
```

If it goes wrong:

- `Question Q-099 was not found. See the open questions with: ork questions`: check the number.
- `Write the answer after the question number, for example: ork answer Q-001 "Yes, go ahead"`:
  you forgot the answer. Put it in quotes.
- If Orchestrator is stopped, your answer is kept and used when it starts:
  `Your answer was saved. It will be used when Orchestrator starts.`

<!-- section: excluded-files -->
## 9. Temporary and lock files are left alone

Programs create small temporary files next to your files, for example `~$notes.docx` (Word),
`.~lock.plan.ods#` (LibreOffice), `notes.txt.swp` (editors), `.DS_Store` (macOS), `Thumbs.db` and
`desktop.ini` (Windows), Google Drive transfer folders, `__pycache__`.

Orchestrator never imports, publishes, overwrites or deletes these files, and they never cause a
"changed by hand" question. In the test run they were in the project folder while two tasks were
merged; afterwards they were still there, unchanged, and no question was asked:

```text
.~lock.plan.ods#
greet.py
hello.py
notes.txt.swp
~$notes.docx
```

Secret files (`.env`, `.pem`, `.key`) are also never copied.

<!-- section: problems -->
## 10. Common problems

**"ork" is not recognized / not found.** Open a new terminal window. If it still fails, run the
installer again and answer `y` to the command list (PATH) question. You can always start
Orchestrator with its icon, or with `C:\Orchestrator\ork.cmd` (Windows) or `~/Orchestrator/ork`
(macOS, Linux).

**git is missing.** `ork doctor` shows:

```text
ERROR  git is missing (Orchestrator uses it internally to keep versions).
       Fix: Install it with your package manager, for example: sudo apt install git
```

On Windows the fix is `winget install --id Git.Git -e`, on macOS `xcode-select --install`. Or run
the installer again: it offers to install git.

**git does not know your name ("Author identity unknown").** git writes a name next to every saved
version. On a computer where git was never set up, the first task stops with a long question. In the
middle of it you read:

```text
   Author identity unknown
```

*Before your first task (best):* open a new terminal window and check whether a name is already there:

```sh
git config --global user.name
```

If a name appears, there is nothing to do. If nothing appears, type these two lines, once per
computer. You can write any name; the second value does not have to be a real email address. Both are
saved with every version, and with GitHub they also go online:

```sh
git config --global user.name "My Name"
git config --global user.email "my-computer"
```

They show no message when they work.

*If the task has already stopped:*

1. Type the two lines above.
2. Release the files that the stopped step left half-saved. Nothing is deleted. On macOS and Linux:

```sh
git -C ~/Orchestrator/instances/my-first-project/worktrees/T01/repo reset
```

   On Windows:

```sh
git -C C:\Orchestrator\instances\my-first-project\worktrees\T01\repo reset
```

   Replace `T01` with the task named in the question, and the part before `worktrees` with the
   folder that `ork status` shows after your project's name (put the whole path in quotes if it
   contains spaces).
3. Answer the question, with its own number:

```sh
ork answer Q-001 "Try again"
```

The task continues by itself, and after the review it asks for your approval as in section 8.

If you answered before doing point 2, a new question appears (its text is in Italian; it means that
there are still half-saved files). Do point 2, then answer the new question in the same way:

```text
   Ripresa non sicura dopo la risposta: Index non pulito
```

**The AI assistant is not installed, or not signed in.** `ork doctor` shows which program is
missing:

```text
ERROR  The AI assistant "codex" needs the program "codex", which was not found.
```

Install it and sign in once (section 2, step 4). If it disappears while Orchestrator is working,
the task stops with a question about a missing command; fix the assistant, then answer the
question (for example "Try again").

**Subscription limit reached.** AI subscriptions have usage limits. Orchestrator waits and tries
again by itself; you do not need to do anything:

```text
2026-12-23 00:20:58 +01:00  WARN      Task T03 — The AI subscription limit was reached. Next attempt at 2026-12-23 00:35:58 +01:00.
2026-12-23 00:20:58 +01:00  INFO      Waiting for the AI subscription limit to reset.
```

`ork status` shows it too: `AI codex: subscription limit reached. Next attempt at ...`.

**A question is waiting.** Work on that task is on hold until you answer. `ork status` shows
`Questions: 1 waiting for your answer`; see section 8.

**The computer was switched off during the work.** Nothing is lost. Start again with `ork start`.
The activity says:

```text
2026-12-23 00:21:22 +01:00  WARN      A previous session ended unexpectedly.
2026-12-23 00:21:22 +01:00  INFO      Orchestrator started.
```

and the interrupted work continues from where it was.

**No log window opens.** Type `ork log` in a terminal window (the message after `ork start` shows
the exact command).

**"No project is selected."** Create one with `ork new-project`, or menu choice 8.

**"Your project has no tasks yet."** `ork start` has nothing to do yet and starts nothing. Add a task
with `ork task add`, or menu choice 6 (section 5), then type `ork start` again.

**Anything else.** Type `ork doctor` and follow the `Fix:` lines. The full list of commands:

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

**Never put personal data, passwords or customer data in the project folder or in the tasks.**

The files of your project and the text of your tasks, questions and answers are sent to the AI
services (for example OpenAI or Anthropic) so that they can write and check the code. With
GitHub they are also stored online.

- Use invented examples instead of real names, dates of birth, addresses, phone numbers, emails
  or ID numbers.
- Keep real data in another folder, outside the project folder.
- If real data ended up in the project folder, stop Orchestrator (`ork stop`) and remove it before
  starting again. Data that was already processed may remain in the saved history, in the online
  repository and with the AI service.

<!-- section: glossary -->
## 12. Glossary

- **Terminal window:** a window where you type commands.
- **Command:** a line you type and confirm with Enter, for example `ork status`.
- **Project:** the program you are building, with its settings in Orchestrator.
- **Project folder:** the folder with the latest approved version of your program, as normal files.
- **Task:** one piece of work, described in plain words.
- **Plan:** the list of tasks.
- **AI assistant:** a program (Codex or Claude Code) that writes or checks code for you.
- **Coder / reviewer:** the assistant that writes the code / the one that checks it.
- **Automatic check:** a test run on every change before the review.
- **Approval:** your permission, asked according to the autonomy level.
- **Autonomy:** how often Orchestrator asks you (`autonomous`, `balanced`, `supervised`).
- **GitHub / repository:** an online service / your project's online space there.
- **git:** the tool Orchestrator uses inside to keep every version. You do not need to learn it; at most
  you tell it a name once (section 10).
- **PATH (command list):** the list of folders where the computer looks for commands such as `ork`.

<!-- section: coming -->
## 13. Coming in this release

These features are being finished for this release. This guide will explain them when they are
ready:

- `--resume` and the history of past work;
- more projects at the same time;
- automatic updates;
- `ork progress` and `ork report`;
- changing the AI assistants and the subscription limit thresholds.
