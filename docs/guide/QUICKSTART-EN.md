# Orkestrator quick start for beginners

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

Orkestrator itself speaks English. This guide also exists in Italian: `GUIDA-RAPIDA-IT.md`.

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
## 2. Install Orkestrator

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

1. Download the Orkestrator zip file from its GitHub release page and extract it:
   - **Windows:** right-click the zip file, choose **Extract All**, then **Extract**. Do not start `install.cmd`
     from inside the zip: it cannot work there, and it tells you to extract the files first.
   - **macOS:** double-click the zip file.
   - **Linux:** right-click the zip file and choose "Extract".
2. Open the extracted folder and start the installer:
   - **Windows:** double-click `install.cmd`. Windows may warn you, because the file was downloaded from the Internet:
     - **"Windows protected your PC":** click **More info**, then **Run anyway**.
     - **"Open File - Security Warning":** click **Run**.
   - **macOS:** double-click `install.command`. The first time, macOS may say that it cannot open
     it, because it was downloaded from the Internet. Then:
     1. In Finder, right-click (or Control-click) `install.command` and choose **Open**.
     2. In the message that appears, choose **Open** again.
     3. On macOS 15 or newer there may be no **Open** button: click **Done**, then open
        **System Settings → Privacy & Security**, scroll down to the message about `install.command`
        and click **Open Anyway**. Then double-click `install.command` again.

     macOS may also ask whether **Terminal** can access files in your **Downloads** folder, and later in your
     **Desktop** folder (for the icon). Click **Allow** (**OK** on older versions): without Downloads the installer
     cannot read its own files. If you refused, see "macOS says" below.
   - **Linux:** open a terminal in the extracted folder and type `python3 install.py`.
3. Answer the questions. Press Enter to accept the suggested folder (`Orkestrator` in
   your personal programs folder on Windows, `~/Orkestrator` on macOS and Linux).

What you see (Linux; Windows and macOS are similar):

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

Answer **y** to the command list (PATH) question: then you can type `ork` in any new terminal
window. `ork` and `orkestrator` are the same command, short and full name.

`WARN` lines do not stop anything. The one about git is normal on a computer where git was never set up: the work
goes on without it, and section 10 ("git does not know your name") explains it.

**On macOS only**, the installer can also show the next step. It usually does not appear. It is there only if the
installed files still carry the mark "downloaded from the internet". Answer **y**: the mark is removed only from
the Orkestrator files, and then `ork` and the Orkestrator icon open with a double-click.

```text
== Opening Orkestrator with a double-click (macOS)
macOS marked the Orkestrator files as "downloaded from the internet". Because of this mark, a double-click on them can be blocked.
Remove this mark from the Orkestrator files in ~/Orkestrator? [y/n] y
Done. Orkestrator opens with a double-click.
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
  is read only when a window opens. On Windows close **every** open terminal window first: a new tab of an open
  window may not find it yet.
- **macOS says `Operation not permitted`, or the icon is missing:** open **System Settings → Privacy & Security →
  Files and Folders**, turn on **Downloads Folder** and **Desktop Folder** for Terminal, then double-click
  `install.command` again. Orkestrator works without the icon too.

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
WARN   git does not know your name and email address. Until you set them, the saved versions of your projects are signed "Orkestrator".
       Fix: To use your own name, type these two commands (any name; the second value does not have to be a real address): git config --global user.name "My Name"   and   git config --global user.email "my-computer"
WARN   No project is selected.
       Fix: Create a project with: ork new-project

This computer is ready, but something is still to do: follow the "Fix" lines above.
```

`WARN No project is selected` is normal now: you create the project in section 4. The other `WARN` is about the name
that signs your versions: see section 10.

When you already have a project, `ork doctor` also checks it. At the end it may offer to clean old logs
(`Clean the old logs of git commands`): press Enter to leave them as they are.

If it goes wrong: every problem has a `Fix:` line under it. Do what it says, then type
`ork doctor` again. For example, on a computer without AI assistants:

```text
ERROR  No AI assistant was found on this computer.
       Fix: Install Claude Code (https://docs.claude.com/en/docs/claude-code) or Codex CLI (https://github.com/openai/codex), then sign in once.
```

### Step 4: sign in to your AI assistant

Orkestrator never signs in for you. Do it once for each assistant you use:

- **Codex (ChatGPT):** type `codex login` and follow the steps in the browser.
- **Claude Code:** type `claude`, then type `/login` and follow the steps.

<!-- section: menu -->
## 3. The numbered menu

You can do almost everything from a menu with numbers. Type:

```sh
ork menu
```

Typing just `ork` does the same, and so does a double-click on the Orkestrator icon.

What you see before you have a project:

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

Type a number and press Enter. Each choice first says in one line what it does. **Start (1) begins at once.** Stopping,
sending an answer, giving an approval, saving a task and changing how much you are asked need your confirmation
(`Type y for yes, n for no`). `0` closes the menu; Orkestrator keeps working in the background if it was started.

When a project exists, the first line shows it and choice 4 shows how many questions and approvals are waiting for you,
for example `4) Questions and approvals (1)`. Until the first start you see the short name of the project
(`my-first-project`), afterwards its full name (`My first project`).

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
   Orkestrator keeps every approved version of your program there.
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
  Your project folder is inside Drive and Orkestrator keeps a backup of the history there.
- **A folder on this computer:** any folder you choose. No online copy of the project
  is kept. The AI assistants still send project files and task text to their online services: see
  section 11.

Where you find your program:

- with **Google Drive** or **a folder on this computer**, your project folder always holds the latest approved
  version as normal files;
- with **GitHub** there is **no project folder on this computer**: the latest approved version is on the GitHub page of
  the repository. To get a copy, open that page in your browser, click **Code**, then **Download ZIP**.

**With GitHub**, the wizard helps you create the online space (called a *repository*). If the GitHub tool
`gh` is installed and signed in, it offers to create a private repository for you. Otherwise it says
how to get `gh` (you can also go on without it), opens the GitHub page in your browser and tells you
what to fill in:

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

With `gh` installed and signed in, the wizard asks instead who can see the new repository and
whether to create it. Nothing is created yet: the repository is created only at the end, when you
confirm the whole project.

```text
Who can see the new repository?
  1) Only you (private) (default)
  2) Everybody (public)
Choose a number from 1 to 2, or press Enter for the default:
Create the private repository "my-second-project" on your GitHub account? (It is created at the end, when you confirm the whole project.) Type y for yes, n for no [y/N]: y
The repository is empty. Orkestrator puts a first version in it so it can start working.
If you already have files for this project, type their folder; press Enter to start with a short description file (README): ~/MyApp
```

Keep **Only you (private)** unless you really want everybody to see your project. If you answer `n`
to "Create the private repository", the wizard opens the GitHub page instead, as shown above.

If `gh` is installed but not signed in, the wizard first asks `Sign in to GitHub now?`. Answer **y**:
your browser opens and shows you what to do. Answer **n** to use the GitHub page as shown above.

On Windows and macOS the line `1. Install it:` shows the command that installs `gh` on your computer
(for example `winget install --id GitHub.cli -e` on Windows).

A new repository is empty, so Orkestrator puts a first version of your project in it. At the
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

Read the list. Answer **y** only if every file may be seen by whoever can open the repository; never
put passwords or personal data in it (section 11).

If you chose **Everybody (public)**, the wizard asks once more `Do you really want a public project?`, and the
warning under the list says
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
or stop and set up GitHub first. Nothing is created when you stop. To move a project from a folder to GitHub later,
run `ork new-project` again, choose GitHub, and give the project folder when you are asked for the files you already
have. The new project starts with those files; the list of tasks starts empty.

**With a folder on this computer** (the example below continues with this choice):

```text
Choose a number from 1 to 2, or press Enter for the default: 2
Your project folder always holds the latest approved version of your program, as normal files. It can be a folder you already have or a new one.
Project folder [~/My first project]:
~/My first project does not exist. Create it? Type y for yes, n for no [y/N]: y
```

If the folder already has files, they become the first version of the project.

### Step 3: the AI assistants

One assistant writes the code (the *author*), another one checks it (the *reviewer*). The
suggestion is ChatGPT (Codex) as author and Claude as reviewer:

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

With only one assistant installed, it works as two separate assistants: one writes, the other
checks.

If it goes wrong: with no assistant at all, the wizard stops before any other question and
creates nothing:

```text
No AI assistant was found on this computer. Orkestrator needs at least one to write and check the code.
  ChatGPT (Codex): install it from https://github.com/openai/codex, then sign in once (codex login).
  Claude (Claude Code): install it from https://docs.claude.com/en/docs/claude-code, then sign in once (claude, then type /login).
Then run this again: ork new-project (or menu choice 8). No project was created.
```

### Step 4: how many authors

```text
4. Authors at the same time
   More authors finish sooner, but use up your AI subscription faster. One reviewer checks all their work.
How many authors should work at the same time?
  1) 1 (default)
  2) 2 (uses the subscription faster)
  3) 3 (uses the subscription faster)
Choose a number from 1 to 3, or press Enter for the default:
```

Start with 1.

### Step 5: how much Orkestrator asks you (autonomy)

```text
5. How much Orkestrator asks you
   Choose how often it stops to ask your permission. You can change this later in Project settings.
How much should Orkestrator ask you before going ahead?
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

If your folder already has tests, the suggestion is to run them instead. The suggested check is
very basic: it only finds typing mistakes in Python files. The wizard tries the check once on a copy of your files. If
it does not pass, the wizard says why and lets you choose another one.

The question about the updates of Orkestrator is asked only once, with your first project (section 13).

The screen says that you can change the check later. In this version there is no command for that: section 10 ("I want to
change a choice") says what you can do.

At the end the wizard offers to describe the first task right away. In this guide the answer is
`n`, so that you can first read section 5; answering `y` asks the same questions as section 5.

To write texts instead of programs, type `mode` here and choose Writing: the assistants become a writer and a
copy editor.

If it goes wrong: answer `n` at "Create the project?" and nothing is created. Press Ctrl+C at any
time to stop. If a project with the same name already exists, the wizard asks before replacing it
(the old one is moved to a backup folder) and refuses while that project is running.

<!-- section: first-task -->
## 5. Your first task

The versions of your project are signed with your name. If you never told git your name, see "git does not know
your name" in section 10. You can also do it later: the work goes on in any case.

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
Task T01 was added to the plan. It will be approved when you start Orkestrator (ork start, or menu choice 1).
```

At the last question, Enter alone also saves the task; type `n` to throw it away.

Tips:

- Describe the result you want, not how to program it.
- Write "done when" points that you can check yourself.
- Never put personal data in a task: see section 11.

If it goes wrong: an empty title, description or list of points is refused with a red message
that says what to write. Paths outside the project (like `C:\` or `..`) and hidden files (like
`.env`) are refused.

When you add a task while Orkestrator is running, the activity may show
`WARN Please check the plan.` This only means that two tasks may change the same files; with
one author they are done one after the other.

<!-- section: start-stop -->
## 6. Start and stop

### Start

```sh
ork start
```

What you see the first time (on Linux without a desktop window system):

```text
The project plan will be approved and installed at the first start.
Starting Orkestrator...
Orkestrator is running in the background (process 1632000).
Could not open a log window on this computer. To follow the activity, open a new terminal window and run: ork log --instance "~/Orkestrator/instances/my-first-project"
Stop it with: ork stop
```

On Windows, macOS and Linux desktops a second window opens with the activity, and the message
is `The activity log opened in a new window.` Orkestrator works in the background: you can close
the terminal window. With `ork start --no-log-window` no window is opened.

On Windows, if you see `Keep this window open, or start Orkestrator from a normal Command Prompt.`, do not close that
terminal window while Orkestrator works.

### See what is happening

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

When something waits for you, the line `Questions:` changes into what you have to do:

```text
To do: 1 approval is waiting for you, task T01: permission to put the finished work into the project. Give it with: ork menu, then choice 4
```

### Pause and continue

`ork pause` stops new work (steps already running finish first); `ork resume` continues:

```text
Work is paused. Running steps finish first. Continue with: ork resume
```

```text
Orkestrator: running, work is paused (continue with: ork resume)
```

### Stop

```sh
ork stop
```

```text
Stopping. Work in progress finishes first; this can take a while.
Waiting......
Orkestrator stopped.
```

`ork stop --now` stops immediately; unfinished work is kept for later:

```text
Stopping now. Unfinished work is kept for later.
Waiting.......
Orkestrator stopped.
```

If it goes wrong:

- `Orkestrator is already running. No second copy was started.` Nothing to do: it is already
  working. Type `ork status` to see what it does.
- `Orkestrator is not running.` after `ork stop`: it was already stopped.
- `No project is selected. Create one with: ork new-project ...`: create a project first (section 4).
- `Orkestrator could not start.`: the next lines show the reason, when it is known, and where the
  details are. Type `ork doctor`.

<!-- section: log-window -->
## 7. The activity window and its colours

The activity window shows one line per event, with the local time of your computer:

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

The word after the time is the level, and it has a colour:

| Level | Colour | Meaning |
|---|---|---|
| `OK` | green | something finished well |
| `INFO` | normal | for your information, nothing to do |
| `WARN` | yellow | something to keep an eye on; Orkestrator handles it |
| `ERROR` | red | something failed; read the line, often a question follows |
| `QUESTION` | blue | **you** are needed: answer or approve (section 8) |

Press Ctrl+C to close the log; Orkestrator keeps working. `ork log --lines 50` shows more lines
first. Colours appear only in a terminal window; the log file on disk has no colours.

<!-- section: questions -->
## 8. Answer questions and give approvals

When Orkestrator needs you, a blue `QUESTION` line appears in the activity, and menu choice 4
shows a number, for example `4) Questions and approvals (1)`.

### See what is waiting

```sh
ork questions
```

A question from the AI assistant:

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

### Answer

Type the number of your choice, or your own words in quotes:

```sh
ork answer Q-001 "First name"
```

```text
Your answer was saved.
```

The work continues by itself:

```text
2026-12-26 12:46:41 +01:00  OK        Task T02 — Your answer was saved.
2026-12-26 12:46:41 +01:00  INFO      Task T02 — Work is back on the schedule.
```

You can also answer from the menu, choice 4: type the number of the question, then the number of
an option or your answer in words, then confirm with `y`.

### Approve a finished task

With `balanced` autonomy, each finished task waits for your approval before it goes into your
project:

```text
No questions are waiting for your answer.

1 approval(s) waiting for you:

Approval for task T01 "Say hello"
   You are asked for permission to put the finished work into the project.
   Give it with: ork menu, then choice 4
```

Approve from the menu:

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

A moment later the activity confirms, and the new file is in your project folder (with GitHub the second line does
not appear: the new version is on the GitHub page):

```text
2026-12-26 12:46:22 +01:00  OK        Task T01 finished and merged.
2026-12-26 12:46:25 +01:00  OK        The project folder now has the latest approved version.
2026-12-26 12:46:25 +01:00  OK        All planned work is complete.
```

### When you changed files by hand

If you change files in the project folder yourself, Orkestrator overwrites nothing and asks. It looks at the folder
every 5 minutes, so the question can take a while to appear. In the menu, choice 4, you see (this is the first part of
the question):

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

Choose 1 if you made the changes on purpose:

```text
2026-12-26 12:59:14 +01:00  OK        Your changes in the project folder were saved as a new version.
```

If it goes wrong:

- `Question Q-099 was not found. See the open questions with: ork questions`: check the number.
- `Write the answer after the question number, for example: ork answer Q-001 "Yes, go ahead"`:
  you forgot the answer. Put it in quotes.
- If Orkestrator is stopped, your answer is kept and used when it starts:
  `Your answer was saved. It will be used when Orkestrator starts.` If it is refused then, `ork log` shows the reason.

<!-- section: excluded-files -->
## 9. Temporary and lock files are left alone

Programs create small temporary files next to your files, for example `~$notes.docx` (Word),
`.~lock.plan.ods#` (LibreOffice), `notes.txt.swp` (editors), `.DS_Store` (macOS), `Thumbs.db` and
`desktop.ini` (Windows), Google Drive transfer folders, `__pycache__`.

Orkestrator never imports, publishes, overwrites or deletes these files, and they never cause a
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
Orkestrator with its icon, or with `%LOCALAPPDATA%\Programs\Orkestrator\ork.cmd` (Windows) or `~/Orkestrator/ork`
(macOS, Linux).

**git is missing.** `ork doctor` shows:

```text
ERROR  git is missing (Orkestrator uses it internally to keep versions).
       Fix: Install it with: sudo apt-get install git
```

The fix is the right command for your system: on Windows `winget install --id Git.Git -e`. On macOS git comes
with Apple's developer tools: `xcode-select --install`. Or run
the installer again: it offers to install git.

**git does not know your name.** git writes a name next to every saved version. On a computer where git
was never set up, `ork doctor` says so. The work does not stop:

```text
WARN   git does not know your name and email address. Until you set them, the saved versions of your projects are signed "Orkestrator".
       Fix: To use your own name, type these two commands (any name; the second value does not have to be a real address): git config --global user.name "My Name"   and   git config --global user.email "my-computer"
```

To sign with your own name, open a new terminal window and type these two lines, once per computer. You can
write any name; the second value does not have to be a real email address. Both are saved with every version,
and with GitHub they also go online:

```sh
git config --global user.name "My Name"
git config --global user.email "my-computer"
```

They show no message when they work.

**The AI assistant is not installed, or not signed in.** `ork doctor` shows which program is
missing:

```text
ERROR  The AI assistant "codex" needs the program "codex", which was not found.
       Fix: Install Codex CLI (https://github.com/openai/codex), then sign in once. Claude Code alone is not enough for this project.
```

Install it and sign in once (section 2, step 4). If it disappears while Orkestrator is working,
the task stops with a question about a missing command; fix the assistant, then answer the
question (for example `I have installed it: try again.`).

**Subscription limit reached.** AI subscriptions have usage limits. Orkestrator waits and tries
again by itself; you do not need to do anything:

```text
2026-12-26 12:51:39 +01:00  WARN      Task T03 — The AI subscription limit was reached. Next attempt at 2026-12-26 13:07:05 +01:00.
2026-12-26 12:51:39 +01:00  INFO      Waiting for the AI subscription limit to reset.
```

`ork status` shows it too: `AI codex: subscription limit reached. Next attempt at ...`.

**A question is waiting.** Work on that task is on hold until you answer. `ork status` shows
`Questions: 1 waiting for your answer`; see section 8.

**The computer was switched off during the work.** Nothing is lost. `ork status` says:

```text
Orkestrator: stopped, but it did not stop normally (for example the computer was turned off, or the program was closed). Last sign of activity: 2026-12-26 12:51:39 +01:00. The saved work is kept. Continue with: ork start
```

Start again with `ork start`. The activity says:

```text
2026-12-26 12:51:42 +01:00  WARN      A previous session ended unexpectedly.
2026-12-26 12:51:42 +01:00  INFO      Orkestrator started.
```

and the interrupted work continues from where it was.

**No log window opens.** Type `ork log` in a terminal window (the message after `ork start` shows
the exact command).

**I want to change a choice made when I created the project.**

- How much Orkestrator asks you: menu choice 7, then `1`.
- The automatic updates: menu choice 7, then `2`, or section 13.
- The assistants, the number of authors and the automatic check: this version has no command for them. The settings
  screen names a file (`project.json`) that a technical person can change for you. Without help, create the project
  again, as explained here. The new list of tasks starts empty.

To create again a project kept in **a folder on this computer** or in **Google Drive**: stop Orkestrator (`ork stop`),
run `ork new-project`, type the **same name**, answer `y` to `Replace it?`, and choose the **same project folder**. Your
program stays as it is; the old settings, tasks and history go to a backup folder.

To create again a project kept on **GitHub**:

1. Wait until the tasks you want to keep are finished and merged, then type `ork stop`. Unfinished work is not copied.
2. On the GitHub page of the repository click **Code**, then **Download ZIP**, and extract the file. You get a folder
   such as `my-second-project-main`.
3. Run `ork new-project` and type **another name**, for example `My second project 2`.
4. Choose GitHub and a **new, empty** repository. Do not use the old repository: the first task would stop (see the next
   problem).
5. When the wizard asks for the files you already have, type the extracted folder, for example
   `~/Downloads/my-second-project-main`, and answer `y` when it asks to put the files online.

The old project and its repository, with the whole history, stay as they are.

**"The online copy of the project already has a branch called orchestrator/t01..."** Orkestrator keeps the work of each
task online under a name of its own (a *branch*): `orchestrator/t01` for task T01. This question usually appears when a
project was created again on the same GitHub repository: the new T01 needs the name that the old T01 used. The easiest way
is a new repository, as explained above. To stay on the same repository:

1. On the GitHub page of the repository open the list of branches (**Branches**) and find the one named in the question.
2. If the old task was finished and merged, its work is already in your project: delete that branch. If it was **not**
   merged, deleting the branch deletes its work: ask a technical person first.
3. Answer the question with `1`, for example `ork answer Q-001 1`.

The same question comes back for every task number that the old project used.

**A new version of Orkestrator.** See section 13.

**"No project is selected."** Create one with `ork new-project`, or menu choice 8.

**"Your project has no tasks yet."** `ork start` has nothing to do yet and starts nothing. Add a task
with `ork task add`, or menu choice 6 (section 5), then type `ork start` again.

**Anything else.** Type `ork doctor` and follow the `Fix:` lines. The full list of commands:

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

**Never put personal data, passwords or customer data in the project folder or in the tasks.**

The files of your project and the text of your tasks, questions and answers are sent to the AI
services (for example OpenAI or Anthropic) so that they can write and check the code. With
GitHub they are also stored online.

- Use invented examples instead of real names, dates of birth, addresses, phone numbers, emails
  or ID numbers.
- Keep real data in another folder, outside the project folder.
- If real data ended up in the project folder, stop Orkestrator (`ork stop`) and remove it before
  starting again. Data that was already processed may remain in the saved history, in the online
  repository and with the AI service.

<!-- section: glossary -->
## 12. Glossary

- **Terminal window:** a window where you type commands.
- **Command:** a line you type and confirm with Enter, for example `ork status`.
- **Project:** the program you are building, with its settings in Orkestrator.
- **Project folder:** the folder with the latest approved version of your program, as normal files.
- **Task:** one piece of work, described in plain words.
- **Plan:** the list of tasks.
- **AI assistant:** a program (Codex or Claude Code) that writes or checks code for you.
- **Author / reviewer:** the assistant that writes the code / the one that checks it. Settings made with an
  earlier version say `coder` instead of `author`: they work as they are.
- **Automatic check:** a test run on every change before the review.
- **Approval:** your permission, asked according to the autonomy level.
- **Autonomy:** how often Orkestrator asks you (`autonomous`, `balanced`, `supervised`).
- **GitHub / repository:** an online service / your project's online space there.
- **git:** the tool Orkestrator uses inside to keep every version. You do not need to learn it; at most
  you tell it a name once (section 10).
- **PATH (command list):** the list of folders where the computer looks for commands such as `ork`.

<!-- section: update -->
## 13. Update or remove Orkestrator

### Automatic updates

If you said yes when you created your first project, Orkestrator installs its new versions by itself, between two
pieces of work. If a new version does not work, it goes back to the one before. The activity tells you:

```text
2026-12-26 13:03:34 +01:00  OK        Updated to 4.0.1.
```

See the present choice, or switch the automatic updates off or on:

```sh
ork settings
ork settings --auto-update off
ork settings --auto-update on
```

### Update now

```sh
ork update
```

What you see when there is a new version:

```text
Looking for a new version...
A new version 4.0.1 is available, it will be installed after the current task.
Installing version 4.0.1. Checking that it works.
```

A new version is confirmed only after a project has worked with it, so the message `Updated to` comes after the next
`ork start`. When there is nothing new you see `You have the latest version`. `ork update --check` only looks.

If it goes wrong: with `Nothing was changed: a piece of work is in progress.` there is nothing to do if the automatic
updates are on; otherwise try again later.

### Update with the installer

You can always update by hand, for example when `ork update` cannot reach the Internet or this guide tells you to
install again:

1. Stop Orkestrator: `ork stop`.
2. Download the new zip file and extract it, as in section 2.
3. Start `install.cmd` (Windows), `install.command` (macOS) or `python3 install.py` (Linux) in the new folder and
   accept the suggested folder: it is the one of your installation.

You see `Your projects and settings were kept.` Files that you added or changed inside the program folder are not lost:
they are moved to the folder `kept-files` there.

If it goes wrong: the installer refuses while Orkestrator works (`Orkestrator is running from ...`). Type `ork stop`, then
start the installer again.

### Remove Orkestrator

1. Stop Orkestrator: `ork stop`.
2. Open a terminal window in the extracted folder of the download (download the zip again if you deleted it):
   - **Windows:** open the folder in File Explorer, click the address bar, type `cmd` and press Enter.
   - **macOS:** open Terminal, type `cd` and a space, drag the folder into the window and press Enter.
   - **Linux:** right-click inside the folder and choose "Open in Terminal".
3. Type `py install.py --uninstall` on Windows, `python3 install.py --uninstall` on macOS and Linux.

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

Your projects are **not** deleted. Your program stays in its project folder (or on GitHub). The settings, tasks and
history of your projects stay in the folder `instances`: install Orkestrator again in the same place to use them again.

### Options of the installer

For special cases, add these words after `install.py`:

| Option | What it does |
|---|---|
| `--target FOLDER` | use this folder for Orkestrator, without asking |
| `--yes` | answer yes to every question |
| `--no-path` | do not change the command list (PATH) |
| `--no-shortcuts` | do not add icons |
| `--no-third-party` | never install other software (git, AI assistants), only explain how |
| `--uninstall` | remove Orkestrator; your projects are kept |

<!-- section: earlier-version -->
## 14. If you used version 3

Skip this section if Orkestrator is new for you. Projects of version 3 work with version 4: nothing is converted and the
commands of version 3 still exist. In this section `FOLDER` is the folder of your project settings (the one that holds
`project.json`) and `NAME` is the name you used after `--as` (it is in `project.json`, under `humans`). On Windows type
`py` instead of `python3`.

### Step 1: stop version 3

In a terminal window opened in the folder of the version 3 program:

```sh
python3 -m orchestrator --instance "FOLDER" stop --as NAME
python3 -m orchestrator --instance "FOLDER" status
```

Version 3 answers in Italian. Wait until `status` says `STOPPED` and `non attivo` (not active):

```text
Stato: STOPPED – arresto in corso: attesa dei passi in esecuzione
Processo: non attivo (pid 1642403), heartbeat 0 s fa
```

Never let version 3 and version 4 work on the same project at the same time.

### Step 2: make a backup copy

Copy the whole `FOLDER` to another place, for example another disk. Keep the folder of the version 3 program too: you
need it if you want to go back.

### Step 3: install version 4

Follow section 2 and accept the suggested folder. At "Create your first project now?" answer `n`. Do not install over
the version 3 program: the installer refuses and changes nothing.

```text
The folder ~/old-engine contains an older Orkestrator (version 3.0.0-rc8). It cannot be updated in place. Install in another folder, for example with: --target "~/Orkestrator". The old folder and its projects stay as they are. Nothing was changed.
```

### Step 4: open your project

```sh
ork doctor --instance "FOLDER"
ork start --instance "FOLDER"
```

The first time, version 4 asks who you are, because version 3 did not save it. Press Enter if the name is yours; with
more than one name, choose yours from the list:

```text
This project comes from an earlier version and does not say which of its people gives the commands on this computer.
Use "ops" from now on? Type y for yes, n for no [Y/n]:
Saved: commands on this project are given as "ops" (setting "default_human" in project.json).
Starting Orkestrator.
Orkestrator is running in the background (process 1644878).
```

Add `--instance "FOLDER"` to every `ork` command, also to `ork menu --instance "FOLDER"`. To type it only once, save the
folder in the setting `ORCH_INSTANCE` of your computer, then open a new terminal window:

- **Windows:** type `setx ORCH_INSTANCE "FOLDER"`.
- **macOS, Linux:** add the line `export ORCH_INSTANCE="FOLDER"` at the end of the file `.zprofile` (macOS) or
  `.profile` (Linux) in your home folder. On Linux sign out and in again.

While this setting exists, `ork` always uses that project, even after you create a new one. Remove it when you no longer
need it.

A project of version 3 asks only for the approvals written in its plan. To choose how much Orkestrator asks you, use menu
choice 7.

### Go back to version 3

1. Stop version 4: `ork stop --instance "FOLDER"`.
2. In the folder of the version 3 program, start your project as before:

```sh
python3 -m orchestrator --instance "FOLDER" supervise --as NAME
```

The tasks finished with version 4 are still there. This is the way to prefer.

### If version 3 cannot use the folder any more

Use the backup copy. It knows only the work done before step 2, while the online repository also has what version 4
finished. Without the commands below, version 3 stops with a question in Italian that says `in quarantena`: it found
online work that it does not know.

1. With version 4 stopped, look at the tasks and write down those marked `DONE`:

```sh
python3 -m orchestrator --instance "FOLDER" status
```

2. Rename the folder, for example by adding `-version4` to its name, and put your backup copy in its place **with the
   same name**. Do not delete the renamed folder.
3. Type the `status` command again. The tasks that you wrote down and that are **not** `DONE` now were finished by
   version 4. **Before you start version 3**, type the first command once for each of them, with its number in place of
   `TASK`. Skip those that are not in the list at all. Then type the second command once:

```sh
python3 -m orchestrator --instance "FOLDER" task suspend TASK --as NAME --reason "finished with version 4"
python3 -m orchestrator --instance "FOLDER" integration accept REPOSITORY BRANCH --as NAME
```

   `REPOSITORY` and `BRANCH` are in `project.json`: the first is the name under `repositories`, the second the name under
   `integration_branches`. The first command keeps version 3 from doing the task again, the second one accepts the online
   version. Each answer says `in coda` (in the queue): the command is used at the next start.
4. Start version 3 with the `supervise` command above.

The suspended tasks stay `SUSPENDED`: their work is in the online repository. Two cases have no simple way out:

- a task that depends on a suspended one keeps waiting (`PENDING`);
- a task that version 4 began and did not finish can stop with `Il branch di sviluppo ... esiste già sul remoto` (its
  branch is already online).

In these cases go on with version 4 and the renamed folder (give it its old name again), or ask a technical person.
