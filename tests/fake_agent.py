#!/usr/bin/env python3
"""Agente simulato deterministico per i test (nessuna chiamata a servizi reali).

Uso: fake_agent.py MODE   (MODE = code | review); prompt su stdin.
Lo scenario è un file JSON indicato da FAKE_SCENARIO: {"code": [azioni...], "review": [azioni...]}.
Ogni chiamata consuma l'azione successiva del proprio modo (contatore in FAKE_SCENARIO + '.state').
Azione code:   {"write": {"path": "contenuto"}, "delete": [...], "status": "DONE|CANDIDATE|STOP",
                "text": "...", "exit": 0, "stderr": "...", "sleep": 0, "commit": false}
Azione review: {"verdict": "APPROVED", "report": "...", "sha": "auto"|"...", "exit": 0, "stderr": "..."}
"""
import json
import os
import subprocess
import sys
import time
from pathlib import Path

sys.stdout.reconfigure(encoding='utf-8')
sys.stderr.reconfigure(encoding='utf-8')
mode = sys.argv[1]
scenario_path = Path(os.environ['FAKE_SCENARIO'])
scenario = json.loads(scenario_path.read_text(encoding='utf-8'))
state_path = Path(str(scenario_path) + '.state')
state = json.loads(state_path.read_text(encoding='utf-8')) if state_path.exists() else {}
i = state.get(mode, 0)
actions = scenario.get(mode, [])
action = actions[i] if i < len(actions) else (actions[-1] if actions else {})
state[mode] = i + 1
state_path.write_text(json.dumps(state), encoding='utf-8')
prompt = sys.stdin.buffer.read().decode('utf-8')
log = Path(str(scenario_path) + f'.{mode}.prompts')
with open(log, 'a', encoding='utf-8') as f:
    f.write(prompt + '\n=====\n')
if mode in ('code', 'recover_code'):
    for p, content in (action.get('write') or {}).items():
        path = Path(p)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding='utf-8')
        if os.environ.get('FAKE_CHMOD_HOOKS') and '.git/hooks' in p:
            path.chmod(0o755)
if action.get('sleep'):
    time.sleep(action['sleep'])
if action.get('stderr'):
    sys.stderr.write(action['stderr'])
if action.get('exit'):
    sys.exit(action['exit'])
if mode in ('code', 'recover_code'):
    for p in action.get('delete') or []:
        Path(p).unlink(missing_ok=True)
    if action.get('commit'):
        subprocess.run(['git', 'add', '-A'], check=False)
        subprocess.run(['git', '-c', 'user.name=x', '-c', 'user.email=x@x', 'commit', '-qm', 'rogue'], check=False)
    text = action.get('text', 'Lavoro svolto.')
    if action.get('status'):
        text += f"\nSTATUS: {action['status']}"
    print(text)
else:
    sha = action.get('sha', 'auto')
    if mode == 'recover_review' and sha == 'auto':
        prior = json.loads(prompt.split('RISPOSTA ORIGINALE (dato):\n', 1)[1])
        sha = (prior.get('structured') or {}).get('sha', '')
    if sha == 'auto':
        sha = subprocess.check_output(['git', 'rev-parse', 'HEAD'], text=True).strip()
    if action.get('raw') is not None:
        print(action['raw'].replace('__SHA__', sha))
    else:
        print(json.dumps({'sha': sha, 'verdict': action.get('verdict', 'APPROVED'), 'report': action.get('report', 'Review simulata.')}))
