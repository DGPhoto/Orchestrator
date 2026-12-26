# Orkestrator 4.0 rc1 — release notes

Version `4.0.0-rc1`, a release candidate: try it on projects of which you have a copy.

Orkestrator is the new name of the product. Everything you read says Orkestrator; your projects, their files and your
settings stay where they are.

## What is new for you

- **Simple commands.** `ork` opens a numbered menu; `ork start`, `ork stop`, `ork status`, `ork log`, `ork questions`,
  `ork answer`, `ork doctor` and `ork help` do one thing each. `orkestrator` is the long name of `ork`.
  `ork COMMAND --help` explains one command. The earlier long name `orchestrator` is not installed any more.
- **Installation** on Windows, macOS and Linux with one file and few questions. It checks Python and git, adds the
  command and the icons, and can be removed again without touching your projects.
- **A guided first project**: an empty folder, an existing folder, a local git project or a GitHub repository. A
  folder in OneDrive, Dropbox, Google Drive, iCloud Drive or on a network drive can be used: the work happens on this
  computer and the finished files are copied there.
- **A readable activity window** and `logs/activity.log`, next to the technical log.
- **Questions and approvals** in plain English, with what to do and what happens next.
- **You decide how much you are asked** (autonomy), for each project.
- **Changes to the project settings** are read while Orkestrator is running, when they are safe.
- **Updates** with `ork update`, also automatic if you choose so.
- **Protection of your files**: backups, no silent overwriting, temporary and lock files are left alone.

## Updating from version 3

Projects of version 3 work with version 4: nothing is converted, and the commands of version 3 still exist.

- Stop version 3 and make a backup copy of the folder of your project settings.
- Install version 4 in a **new** folder: the installer does not write over the version 3 program.
- Open the project with `ork start --instance "FOLDER"`. The first time, Orkestrator may ask who you are.
- Every step, and the way back to version 3, are in section 14 of the guide
  ([English](guide/QUICKSTART-EN.md), [Italiano](guide/GUIDA-RAPIDA-IT.md)). What stays the same and what changes is in
  the [changelog](../CHANGELOG.md).

## Updating from a trial version of 4.0

- Install over the present installation. It is found and updated where it is, also in a folder with the earlier name:
  nothing has to be moved, and `ork doctor` names that folder.
- The installer removes the launchers and icons called `orchestrator` that it made itself. Files that you changed are
  kept, and the installer names them.
- A new installation goes to `%LOCALAPPDATA%\Programs\Orkestrator` on Windows and to `~/Orkestrator` on macOS and
  Linux.
- Scripts that call `orchestrator` must call `ork` or `orkestrator`. `python -m orchestrator` works as before.
- The project now lives at `https://github.com/DGPhoto/Orkestrator.git`. An installation that uses the earlier address
  moves to this one by itself; an address chosen by you is kept. The repository was
  renamed from `github.com/dgphoto/orchestrator`: that address redirects to the new one.
- Questions and logs written by an earlier version keep their words; new ones are in English.

## Known limits

- An AI service receives the files of the project and the text of the tasks. Never put personal data, passwords or
  customer data there.
- Checks and AI assistants run with your own user account; there is no isolation from the rest of the computer.
- On Windows, some terminals end everything they started when they are closed. Orkestrator tells you when the window
  must stay open.

## Coming in 4.0 rc2

These are planned and **not** in this version. Typing one of these commands only says so.

- `ork start --resume`, to continue an earlier work session from a list, and the history of the sessions.
- `ork progress` and `ork report`, to see and share how the work is going.
- More than one project at a time.
- Changing the author and the reviewer of a running project, and warnings when a subscription is almost used up.
- Sharing the work between subscriptions, so that none is used up before the others.
- A second review by another AI assistant.
- Small improvements of the installation.
