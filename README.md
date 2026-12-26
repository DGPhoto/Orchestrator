# Orkestrator

<p align="center">
  <img src="assets/orkestrator-logo.png" alt="Orkestrator — orc orchestra conductor" width="320">
</p>

## Start here

New to Orkestrator, or never used a command line? Follow the step-by-step guide for beginners,
from installing Python to your first finished task:

- English: [docs/guide/QUICKSTART-EN.md](docs/guide/QUICKSTART-EN.md)
- Italiano: [docs/guide/GUIDA-RAPIDA-IT.md](docs/guide/GUIDA-RAPIDA-IT.md)

Never put personal data, passwords or customer data in a project or in a task: they are sent to the AI services.

## Orkestrator 4.0

You describe a piece of work in plain words. One AI assistant writes the code, your automatic check runs, another
assistant reviews the result, and Orkestrator keeps every approved version in your project. It asks you when it needs a
decision.

**Status: release candidate.** Try it on projects of which you have a copy. What is new, and the known limits:
[docs/V4-RELEASE-NOTES.md](docs/V4-RELEASE-NOTES.md).

What you need:

- Windows 10 or 11, macOS, or Linux;
- Python 3.10 or newer;
- git (the installer offers to install it on Windows and macOS, and shows the command on Linux);
- at least one AI assistant, Claude Code or Codex CLI, with your own subscription.

Install it: download the zip file from the [release page](https://github.com/DGPhoto/Orkestrator/releases), extract it,
and start the installer in the extracted folder:

| System | Start |
|---|---|
| Windows | double-click `install.cmd` (choose "Extract All" on the zip file first) |
| macOS | double-click `install.command` |
| Linux | type `python3 install.py` in a terminal window |

The first time, your computer may warn you, because the file was downloaded from the Internet:

- **Windows, "Windows protected your PC":** click **More info**, then **Run anyway**. If you see "Open File - Security
  Warning" instead, click **Run**.
- **macOS says that it cannot open `install.command`:** right-click (or Control-click) it, choose **Open**, then **Open**
  again. On macOS 15 or newer, if there is no **Open** button, click **Done**, open **System Settings → Privacy &
  Security**, click **Open Anyway**, then double-click `install.command` again.
- **macOS asks whether Terminal can access your Downloads or Desktop folder:** click **Allow** (**OK** on older versions).
  Without Downloads the installer cannot read its own files.

Every step, with what you see and what to do if it goes wrong, is in section 2 of the guide
([English](docs/guide/QUICKSTART-EN.md), [Italiano](docs/guide/GUIDA-RAPIDA-IT.md)).

Then open a new terminal window:

```sh
ork
```

`ork` (or `orkestrator`, the full name) opens a menu with numbered choices. The same things as commands:

```sh
ork new-project
ork task add
ork start
ork status
ork help
```

To update or remove Orkestrator, see section 13 of the guide. If you used version 3, see section 14.

## Technical documentation

Generic, persistent and configurable AI-assisted software development orchestrator.

Coordinates coding, validation, independent review, fixes and controlled Git integration. The engine uses only the
Python standard library. Agent CLIs are installed and configured separately.

From a copy of the source code (on Windows type `py` instead of `python3`):

```sh
python3 -m orchestrator --version
python3 -m orchestrator --help
```

Run the tests with `python -m unittest discover -s tests -v` (`python3` or `py` where `python` does not exist); see
[docs/TESTING.md](docs/TESTING.md).

- Project and plan configuration: `examples/generic/` and `schemas/`.
- Adapter contract for the AI assistants: [docs/ADAPTERS.md](docs/ADAPTERS.md).
- Daily operation from the command line: [docs/OPERATIONS.md](docs/OPERATIONS.md).
- Managed engine (supervisor): [docs/RC7-OPERATIONS.md](docs/RC7-OPERATIONS.md).
- Validation without progress: [docs/RC8-VALIDATION.md](docs/RC8-VALIDATION.md).

Project-specific configuration, operational state and credentials are not included in this repository. Development
candidates require independent review before promotion.

The validation and agent commands run with your own user account: Orkestrator does not provide a security sandbox. Only
run trusted work, in an appropriate environment.
