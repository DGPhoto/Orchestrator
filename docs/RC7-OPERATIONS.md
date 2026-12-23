# RC7 local parent — installation and operation

Development candidate. Do not install before exact-SHA independent review,
full native tests and human approval. The supervisor is installed once
in a separate checkout; engine archives are separate from that checkout
and the existing instance.

## Configuration

Copy examples/generic/supervisor.json to a local file outside task clones.
Set absolute instance path (existing auto-v3), runtime storage (a sibling
directory), repository URL and exact Python/Git executable paths. Keep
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
6. Only after disposable Windows validation, make avvia-v3.ps1 launch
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
