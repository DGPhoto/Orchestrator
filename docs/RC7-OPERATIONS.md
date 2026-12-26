# Local parent — installation and operation

## Version 4: nothing to configure (V11)

With version 4 use "ork start". The installation (install.py) writes
supervisor.json in its own folder, with the paths of the computer, and
"ork start" runs the engine with a parent that installs the new versions
between two steps of the work:

    ork update              look for a new version and install it now
    ork update --check      only look
    ork settings            show the automatic updates
    ork settings --auto-update on|off --update-channel stable|preview

examples/generic/supervisor.json shows that file. Only published
"engine/*" tags are installed: "stable" takes engine/X.Y.Z, "preview"
also engine/X.Y.Z-rcN. Results are in the activity log ("ork log").
Protect the tags as explained below: whoever can write them can run code
on every computer that updates itself. How it works: docs/V4-V11.md.

To move a project from the RC7 parent to "ork start": stop the engine,
close the parent with Ctrl+C, then "ork start". The RC7 journal of the
project is kept as manager/state-rc7.json.

The rest of this document is about the RC7 parent started by hand
(python -m supervisor_runtime), which still works as before.

## RC7 parent: before the installation

Development candidate. Do not install before exact-SHA independent review,
full native tests and human approval. The supervisor is installed once
in a separate checkout; engine archives are separate from that checkout
and the existing instance.

## RC7 parent: configuration

Write a supervisor.json outside task clones, one for each project, with:
"instance" (absolute path of the existing instance), "runtime" (storage, a
sibling directory), "repository" (URL), "python" and "git" (executable
paths), "release_poll_seconds", "health_seconds", "drain_seconds". Keep
the instance absolute path unchanged so the existing HMAC key is reused.
No credentials in the config. Run in the operator's existing login session;
confirm git fetch and the installed agent CLI authentication work there.
Install tzdata manually if ZoneInfo fails, not via the updater.

## Secrets (V33)

Never put a secret in "env.set" of project.json: it reaches every program
the engine starts, including the tests and scripts that check the work,
which are written by the agents. Names that look like secrets (*_KEY,
*_TOKEN, *_SECRET, *_PASSWORD, *_API_KEY, any case) are refused there,
and "ork doctor" explains why. Instead, set the secret in the environment
of the operator session that starts the engine and list it under
"env.agent_private" with the agents allowed to use it, for example
"env": {"agent_private": {"MY_TOKEN": ["assistant-1"]}}.
Validation, git and hooks never receive those variables. If a secret-like
name still reaches "env.set", it is removed from those processes and the
engine log shows a WARN with the name only, never the value.

Create a GitHub ruleset for refs/tags/engine/* allowing only the release owner to
create/update/delete tags. Verify it works before enabling unattended
activation. RC7 trusts these tags, without signatures.

## First attended launch

1. Confirm rc5 and every worker/supervisor are stopped. Disable any old
   scheduled recovery task; do not run the old supervise/watchdog in parallel.
2. Complete and verify full backup of auto-v3, including partial worktrees.
   Preserve old launch script and exact rc5 checkout. No v2 migration or plan reset.
3. Review exact rc7 candidate. The release owner alone publishes engine/3.0.0-rc7 pointing
   at the reviewed commit, never a floating branch or an unreviewed candidate.
4. From the fixed parent checkout, launch:
       python -B -m supervisor_runtime --config C:\path\supervisor.json --run
   --run explicitly authorizes initial RUN even when rc5 was deliberately
   stopped. No fresh plan approval. The parent fetches/stages the tag and
   the child performs probation on the original instance.
5. Check manager/state.json phase ACTIVE, correct tag/SHA, matching fresh
   heartbeat and real task progress. Existing CLI diagnostics must be run
   from the active engine directory recorded in manager/state.json.
6. Only after disposable Windows validation, make your start script launch
   the stable parent. Do not set up a Windows service or scheduled task.

## Operations

Parent status:
    python -B -m supervisor_runtime --config C:\path\supervisor.json --status

Authenticated STOP, from active engine directory:
    python -m orchestrator --instance C:\path\auto-v3 stop --as human

STOP persists and the parent remains active to discover releases. To run
again, close the parent with Ctrl+C and explicitly relaunch with --run.
Ctrl+C on the parent requests graceful drain and temporary MAINTENANCE;
a normal manual relaunch without --run resumes a console-stopped instance.
Use authenticated STOP when intending to leave the engine stopped.
Forced Windows console close, machine shutdown or kill cannot guarantee
a graceful drain; journal recovery on next manual start is required.

Release check at startup/every hour, separate 30-second health cycle.
Download/validation of trusted tag does not stop running engine. Each
candidate has its own directory. Do not modify the active directory.
Parent automatically drains and activates only when safe; no force kill
of uncertain processes, no rollback after ACTIVE. A failed candidate tag
is held from repeated automatic activation; publish a new reviewed tag.
Six short crashes cause maintenance hold; inspect then explicit --run.

The engine contract for future unattended releases is compatible state
schema 1 and managed lifecycle protocol. Incompatible migrations require
attended release. Polling, crash/rollback and status are parent-owned.
Engine version, next poll, journal, health and desired state:
    auto-v3\manager\state.json
Events:
    auto-v3\manager\events.jsonl
Integrate the existing read-only remote monitor with those files; no
new IA calls or notifications on ordinary polls.
