"""Plain English activity lines from redacted engine records."""
import re
from datetime import datetime, timezone

_ANSI = re.compile(r"(?:\x1b\[|\x9b)[0-?]*[ -/]*[@-~]")

STARTED = 'Orkestrator started.'  # also marks in activity.log where the last start begins (ork status)
STARTED_LINES = (STARTED, 'Orchestrator started.')  # the second one: activity logs written before 4.0 (V40)
NOTIFIED = 'Notification recorded.'  # says nothing to a person: ork log and its window leave it out (V48)
SEE_QUESTIONS = 'See the questions with: ork questions, or the menu, option 4.'

# None preserves the severity of events emitted at different levels.
CATALOG = {
    'agent_error': ('WARN', 'The AI could not finish this step. It will try again.'),
    'answer': ('OK', 'Your answer was saved.'),
    'answer_reconcile': ('WARN', 'The answer records were reconciled.'),
    'approval': ('OK', 'Approval was recorded.'),
    'blocked': ('QUESTION', 'Work is on hold. Your answer is needed.'),
    'branch_not_accepted': ('WARN', 'The branch could not be accepted. Nothing was changed.'),
    'budget_reached': ('WARN', 'The budget limit was reached.'),
    'budget_set': ('INFO', 'The budget limit was updated.'),
    'budget_window': ('INFO', 'A new budget period started.'),
    'config_reload_pending': ('INFO', 'Settings changed, they will apply after the current task.'),
    'config_reload_rejected': ('ERROR', 'Invalid settings. The previous settings remain in use.'),
    'config_reload_warning': ('WARN', 'Please check the new settings.'),
    'config_reloaded': ('OK', 'The new settings took effect.'),
    'conflict_resolved': ('OK', 'The two changes were combined. Checks and review come next.'),
    'conflict_resolving': ('WARN', 'Recent project work changed the same lines; the AI is merging the two changes.'),
    'conflict_unresolved': ('WARN', 'The two changes are not completely combined yet. The AI will try again.'),
    'develop_done': ('INFO', 'Changes are ready for checks.'),
    'develop_start': ('INFO', 'Work started.'),
    'develop_timeout': ('WARN', 'Time ran out. Saved work will resume later.'),
    'discarded': ('WARN', 'Changes outside the allowed files were discarded.'),
    'gate': ('WARN', 'The reviewer requested changes.'),
    'gate_publish_failed': ('WARN', 'The review result could not be shared.'),
    'integrated': ('OK', 'Finished and merged.'),
    'integration_accept': ('OK', 'The latest project version was accepted.'),
    'interrupted': ('INFO', 'Work was interrupted.'),
    'keyboard_interrupt': ('WARN', 'A keyboard interrupt requested a stop.'),
    'managed_drain': ('INFO', 'Waiting for current work to finish before stopping.'),
    'mode_note': (None, 'Please check the mode of this project.'),
    'migrated': ('OK', 'Existing data was transferred.'),
    'migration_done': ('OK', 'The transfer is complete.'),
    'network_retry': ('WARN', 'Network problem. Will try again.'),
    'no_change': ('WARN', 'No usable changes were made. Will try again.'),
    'notify': ('INFO', NOTIFIED),
    'notify_failed': ('WARN', 'A notification could not be sent.'),
    'operator_command': (None, 'Your request was carried out.'),
    'plan_complete': ('OK', 'All planned work is complete.'),
    'plan_drift': ('WARN', 'The plan differs from the installed version.'),
    'plan_installed': ('OK', 'The plan was installed.'),
    'plan_recover': ('WARN', 'Resuming an interrupted plan installation.'),
    'plan_verified': ('OK', 'The plan passed its checks.'),
    'plan_warning': ('WARN', 'Please check the plan.'),
    'process_hold': ('QUESTION', 'Work is on hold until an earlier process has ended. It resumes by itself.'),
    'process_registry_error': ('WARN', 'Running processes could not be tracked reliably.'),
    'protocol_error': ('WARN', 'The AI response could not be understood.'),
    'protocol_recovery': ('INFO', 'Checking the AI response again.'),
    'publish_recovered': ('OK', 'Previously submitted changes were recovered.'),
    'published': ('OK', 'Changes were submitted for review.'),
    'quarantine': ('ERROR', 'Work was isolated for safety. Please check the open questions.'),
    'question_open': ('QUESTION', 'Orkestrator needs your answer.'),
    'recovered': ('WARN', 'Interrupted work was recovered.'),
    'redevelop_applied': ('INFO', 'Another round of changes was scheduled.'),
    'redevelop_skipped': ('WARN', 'The requested changes are still pending.'),
    'redevelop_superseded': ('WARN', 'Changes were already merged. The request no longer applies.'),
    'refresh': ('INFO', 'Updating changes to include recent project work.'),
    'refresh_recovered': ('OK', 'An interrupted update was recovered.'),
    'regate': ('INFO', 'Another review is needed.'),
    'report_failed': ('WARN', 'The report could not be created.'),
    'report_ok': ('OK', 'The report is ready.'),
    'requeued': ('INFO', 'Work is back on the schedule.'),
    'resumed': ('INFO', 'Work resumed.'),
    'review_start': ('INFO', 'Review started.'),
    'safe_mode': ('ERROR', 'Work paused for safety. Please check the errors.'),
    'safe_mode_cleared': ('OK', 'The safety pause ended.'),
    'scheduler': ('INFO', 'Could not check the starting version.'),
    'selected': ('INFO', 'Selected for work.'),
    'service_available': ('OK', 'The AI service is available again.'),
    'service_requires_human': ('ERROR', 'The AI service needs attention. Check the open questions.'),
    'service_reset_rejected': ('WARN', 'The AI service gave an unreliable reset time.'),
    'service_wait': (None, 'The AI service is temporarily unavailable.'),
    'service_wait_repaired': (None, 'The next attempt was rescheduled.'),
    'stale_lock': ('WARN', 'A previous session ended unexpectedly.'),
    'start': ('INFO', STARTED),
    'start_failed': ('ERROR', 'Orkestrator could not start.'),
    'start_refused': ('ERROR', 'Orkestrator could not start. Check with: ork doctor, or the menu, option 9.'),
    'status': (None, 'Orkestrator changed status.'),
    'step_error': ('ERROR', 'This step failed.'),
    'step_start': ('INFO', 'A new step started.'),
    'stop_not_saved': ('WARN', 'The disk is full, so the stop could not be saved. Free some space, then continue with: ork start.'),
    'stop_requested': ('INFO', 'A stop was requested.'),
    'stopped': ('INFO', 'Orkestrator stopped.'),
    'storage_backup': ('INFO', 'A backup of the project history was saved in the project folder.'),
    'storage_backup_failed': ('WARN', 'The backup of the project history could not be saved. Will try again.'),
    'storage_busy': ('WARN', 'Some files in the project folder are in use. Will try again.'),
    'storage_changes': ('QUESTION', 'Files in the project folder were changed by hand. Nothing was overwritten. '
                                    'See the choices with: ork questions.'),
    'storage_conflict': ('WARN', 'Your changes could not be combined with the latest version.'),
    'storage_link': ('WARN', 'Your changes were not saved: a folder has the same name as a link in the project. '
                             'See what to do with: ork questions.'),
    'storage_discard': ('WARN', 'Your changes were set aside in .orchestrator-backup and the approved version was restored.'),
    'storage_error': ('ERROR', 'The project folder could not be updated. Will try again.'),
    'storage_import': ('OK', 'Your changes in the project folder were saved as a new version.'),
    'storage_kept': ('WARN', 'A file in the project folder changed while it was being updated. Nothing was lost: '
                             'a copy is in .orchestrator-backup/recovered.'),
    'storage_recheck': ('WARN', 'Files in the project folder changed again after your answer, so nothing was '
                                'done. See the new question with: ork questions.'),
    'storage_imported': ('OK', 'The files in the project folder were saved as the first version.'),
    'storage_no_drive': ('WARN', 'The project folder is not in Google Drive.'),
    'storage_pause': ('WARN', 'Work is paused. The project folder was left as it is.'),
    'storage_ready': ('INFO', 'The project folder is ready.'),
    'storage_unavailable': ('WARN', 'The project folder is not available (for example Google Drive is not running '
                                    'or a disk is disconnected). Nothing was changed. Will check again.'),
    'storage_recovered': ('OK', 'An interrupted update of the project folder was completed.'),
    'storage_updated': ('OK', 'The project folder now has the latest approved version.'),
    'task_restarted': ('INFO', 'The task starts again from the present version of the project. The old work was kept.'),
    'task_initialized': ('INFO', 'The task is ready for work.'),
    'unsigned_request': ('ERROR', 'A request could not be verified.'),
    'validation_diagnosed': ('INFO', 'The failed checks were investigated.'),
    'validation_diagnosis_requested': ('INFO', 'Investigating why the checks failed.'),
    'validation_failed': ('WARN', 'Checks failed.'),
    'validation_failed_first': ('INFO', 'Running previously failed checks first.'),
    'validation_ok': ('OK', 'All checks passed.'),
    'validation_stagnation': ('WARN', 'Repeated checks show no improvement.'),
    'validation_start': ('INFO', 'Checks started.'),
}


# What the engine did with a request of the person (field ``cmd`` of the record).
REQUESTS = {
    'pause': 'Work was paused, as you asked.', 'resume': 'Work continues, as you asked.',
    'stop': 'Your request to stop was received.', 'answer': 'Your answer was received.',
    'approve': 'Your approval was received.', 'plan-apply': 'Your change to the plan was received.',
    'scope-add': 'Your change to the plan was received.', 'priority-set': 'The new priority was received.',
}
# Why an AI step failed: the engine writes the kind of failure between brackets in its message.
AGENT_FAILURES = {
    'timeout': 'it took too long', 'auth': 'it is not signed in', 'credit': 'its credit or subscription has ended',
    'quota': 'its subscription limit was reached', 'rate_limit': 'it received too many requests',
    'transient': 'its service had a temporary problem', 'invalid_output': 'its reply could not be understood',
    'error': 'its program ended with an error', 'cancelled': 'it was interrupted',
}


# Reason in the engine's message; the Italian words are in the logs written before 4.0 (V40).
REFUSED = re.compile(r'(?s)(?:refused(?: \(not authorized\))?|rifiutato(?: \(non autorizzato\))?) \((.*)\)$')


def refused_text(message):
    """A refused request with its reason: a request read at the start has no window waiting for it (V48)."""
    from .commands import TECHNICAL_LOG, refusal  # here: commands imports this module
    reason = REFUSED.search(str(message or ''))
    return 'Your request was refused. ' + (f'Reason: {refusal(reason.group(1))}' if reason else TECHNICAL_LOG)


CHECK_LINES = 3      # last lines of a failed check shown in the log window
LINE_CHARS = 160
COMMAND_CHARS = 100


def useful_lines(text, count=CHECK_LINES):
    """The last lines of the output of a check that say something."""
    lines = [' '.join(x.split()) for x in str(text or '').splitlines()]
    lines = [x for x in lines if x not in ('[stderr]', '[timeout]') and any(c.isalnum() for c in x)]
    return [x if len(x) <= LINE_CHARS else x[:LINE_CHARS - 3] + '...' for x in lines[-count:]]


def check_reason(command, code, output=''):
    """Why a check failed, in plain English. ``command``: words separated by spaces. The test programs of Python
    end with code 5 when they find no tests."""
    if str(output or '').rstrip().endswith('[timeout]'):
        return 'it did not finish in time'
    if code == 5 and re.search(r'\b(unittest|pytest)\b', command):
        return 'no tests were found (exit code 5)'
    return f'exit code {code}'


def short_command(command):
    """A command in one line that is not too long."""
    first, _, more = command.strip().partition('\n')
    return (first if len(first) <= COMMAND_CHARS else first[:COMMAND_CHARS - 3] + '...') + (' ...' if more else '')


def failed_check(check):
    """The line about failed checks: which command, how it ended, its last useful lines (V48)."""
    command = str(check.get('command') or '')
    text = (f'Checks failed: {check_reason(command, check.get("exit"), check.get("tail"))}. '
            f'Command: "{short_command(command)}".')
    lines = useful_lines(check.get('tail'))
    return text + (' Last lines: ' + ' | '.join(lines) if lines else '')


CHOICES_CHARS = 400  # longest list of choices in one line of the log window


def question_text(data, phrase):
    """What a question says in one line: what happened and the numbered choices (V29)."""
    if data.get('summary'):
        phrase = str(data['summary'])
    choices = [f'{n}) {str(c).strip().rstrip(".")}' for n, c in enumerate(data.get('choices') or [], 1)]
    line = '; '.join(choices)
    if line and len(line) <= CHOICES_CHARS:
        phrase += f' Choices: {line}.'
    elif line:
        phrase += ' See the choices with: ork questions.'
    return phrase


def local_time(value, tz=None):
    if isinstance(value, str):
        value = datetime.fromisoformat(value.replace('Z', '+00:00'))
    else:
        value = datetime.fromtimestamp(value, timezone.utc)
    if value.tzinfo is None:  # Older records used UTC without a suffix.
        value = value.replace(tzinfo=timezone.utc)
    local = value.astimezone(tz)
    return local.strftime('%Y-%m-%d %H:%M:%S ') + local.isoformat()[-6:]


def describe(record, tz=None, word='task'):
    """``word``: how the mode of the project calls a task (V51)."""
    event = record.get('event') or 'unknown'
    data = record.get('data') or {}
    level, phrase = CATALOG.get(event, (None, f'Activity recorded ({event.replace("_", " ")}).'))
    if not level:
        severity = record.get('level', 'INFO').upper()
        level = {'CRITICAL': 'ERROR', 'ERROR': 'ERROR', 'WARNING': 'WARN',
                 'WARN': 'WARN', 'OK': 'OK', 'QUESTION': 'QUESTION'}.get(severity, 'INFO')
    if event in ('blocked', 'question_open'):
        phrase = question_text(data, phrase)
    if event == 'gate':
        if data.get('verdict') == 'APPROVED':
            level, phrase = 'OK', 'The reviewer approved the changes.'
        elif data.get('verdict') == 'STOP':
            phrase = 'The reviewer asked to stop work.'
    elif event in ('service_wait', 'service_wait_repaired'):
        if str(record.get('agent') or '').startswith('network:'):
            phrase = 'The online copy of the project cannot be reached. Check the internet connection.'
        elif data.get('status') == 'WAITING_QUOTA':
            level, phrase = 'WARN', 'The AI subscription limit was reached.'
        elif data.get('status') == 'WAITING_RATE_LIMIT':
            phrase = 'The AI service received too many requests. This is a short pause.'
        elif data.get('status') == 'TEMPORARILY_UNAVAILABLE':
            phrase = 'The AI service cannot be reached now. This is not a subscription limit.'
        if data.get('next_attempt'):
            try:
                phrase += f' Next attempt at {local_time(data["next_attempt"], tz)}.'
            except (ValueError, TypeError, OverflowError, OSError):
                pass
    elif event == 'status' and data.get('status'):
        phrase = {
            'RUNNING': 'Orkestrator is running.',
            'IDLE': 'No work is running.',
            'WAITING_QUOTA': 'Waiting for the AI subscription limit to reset.',
            'WAITING_HUMAN': 'Waiting for an answer. ' + SEE_QUESTIONS,
            'WAITING_TASKS': 'Waiting for tasks.',
            'WAITING_BUDGET': 'Waiting for more budget.',
            'DEGRADED': 'Some services are unavailable.',
            'SAFE_MODE': 'Work is paused for safety.',
            'PAUSED': 'Work is paused.',
            'STOPPED': 'All work has ended. Orkestrator is closing.',
        }.get(data['status'], phrase)
        if data['status'] == 'PAUSED' and data.get('disk'):
            phrase += f' {data["disk"]}'
    elif event == 'agent_error':
        kind = re.search(r'(?:failed|non riuscito) \((\w+)\)', str(record.get('message') or ''))
        cause = AGENT_FAILURES.get(kind.group(1)) if kind else None
        if cause:
            phrase = f'The AI could not finish this step: {cause}. It will try again.'
    elif event == 'operator_command':
        phrase = REQUESTS.get(data.get('cmd'), phrase) if level == 'INFO' \
            else refused_text(record.get('message'))
    elif event == 'validation_failed' and isinstance(data.get('check'), dict):
        phrase = failed_check(data['check'])
    elif event == 'storage_imported':
        count = re.match(r'(\d+) files? of ', str(record.get('message') or ''))
        if count:
            n = int(count.group(1))
            phrase = (f'The files in the project folder ({n}) were saved as the first version.' if n
                      else 'The project folder is empty: the project starts from zero.')
    elif event in ('config_reload_rejected', 'mode_note'):
        phrase = str(data.get('summary') or phrase)
    elif event == 'step_start':
        phrase = {
            'develop': 'Starting work on changes.',
            'publish': 'Preparing changes for review.',
            'review': 'Preparing for review.',
            'integrate': 'Merging changes into the project.',
        }.get(data.get('step'), phrase)
    if level == 'QUESTION':
        question = data.get('question')
        if event == 'process_hold':
            # Not a question to answer: it closes by itself when the earlier process has ended.
            phrase += f' Details: ork questions ({question}), or the menu, option 4.' if question \
                else ' Details: ork questions, or the menu, option 4.'
        elif question:
            phrase += f' Answer with: ork answer {question}'
        else:
            phrase += ' ' + SEE_QUESTIONS
    if record.get('task'):
        subject = f'{word[:1].upper()}{word[1:]} {record["task"]}'
        if data.get('title'):
            subject += f' "{data["title"]}"'
        others = [str(x) for x in data.get('others') or []] if event == 'conflict_resolving' else []
        if others:
            names = ', '.join(others[:-1]) + ' and ' + others[-1] if len(others) > 1 else others[0]
            phrase = (f'{subject} changed the same lines as {word}{"s" if len(others) > 1 else ""} {names}; '
                      f'the AI is merging the {"two " if len(others) == 1 else ""}changes')
        else:
            phrase = subject + (' finished and merged.' if event == 'integrated' else ' — ' + phrase)
    phrase = _ANSI.sub('', phrase)
    return level, ' '.join(''.join(c if c.isprintable() else ' ' for c in phrase).split())


def format_activity(record, tz=None, word='task'):
    level, phrase = describe(record, tz, word)
    return f"{local_time(record['ts'], tz)}  {level:<10}{phrase}"
