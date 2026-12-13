#!/usr/bin/env python3
"""Append every engine validation log (all tasks, all steps) to one stable file: logs/tests-live.log.

Follow it with:  tail -F ~/orchestrator-instances/bric-34R2rc35/logs/tests-live.log
Read-only on the engine's files; restart-safe (offsets kept in logs/.tests-live.state).
"""
import json, os, time, glob

INST = os.path.dirname(os.path.abspath(__file__))
SRC = os.path.join(INST, 'logs', 'validation')
OUT = os.path.join(INST, 'logs', 'tests-live.log')
STATE = os.path.join(INST, 'logs', '.tests-live.state')

def load():
    try:
        with open(STATE) as f:
            return json.load(f)
    except (OSError, ValueError):
        # First start: skip history except the log being written right now.
        files = sorted(glob.glob(os.path.join(SRC, '*', '*.log')), key=os.path.getmtime)
        return {p: os.path.getsize(p) for p in files[:-1]}

def main():
    off = load()
    while True:
        changed = False
        for p in sorted(glob.glob(os.path.join(SRC, '*', '*.log')), key=os.path.getmtime):
            try:
                size = os.path.getsize(p)
            except OSError:
                continue
            start = off.get(p, 0)
            if size <= start:
                continue
            with open(p, 'rb') as f:
                f.seek(start)
                data = f.read(size - start)
            task = os.path.basename(os.path.dirname(p))
            step = os.path.basename(p).rsplit('-validate-', 1)[-1].replace('.log', '')
            with open(OUT, 'ab') as o:
                if start == 0:
                    o.write(f'\n===== {time.strftime("%Y-%m-%d %H:%M:%S %Z")} ({time.strftime("%H:%M:%S", time.gmtime())} UTC) {task} {step} =====\n'.encode())
                o.write(data if data.endswith(b'\n') else data)
            off[p] = size
            changed = True
        if changed:
            tmp = STATE + '.tmp'
            with open(tmp, 'w') as f:
                json.dump(off, f)
            os.replace(tmp, STATE)
        time.sleep(2)

if __name__ == '__main__':
    main()
