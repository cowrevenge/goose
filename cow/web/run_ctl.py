"""Run a long cow/web control detached-from-the-desktop and poll it.

Standing rule on this box: nothing may open a window, and the shell call is capped at ~298 s, so a
12-minute control cannot run inline. Popen with creationflags=0x08000000 (no console), stdout+stderr to
a log file, pid recorded; then `python run_ctl.py --poll` reads the tail.
"""
import os
import subprocess
import sys
import time

WEB = r'C:\goose-src\cow\web'
PIDF = os.path.join(WEB, 'run_ctl.pid')
LOGF = os.path.join(WEB, 'run_ctl.log')

# the POLL can die on the very line it is reporting: a control that prints a page chip (?? U+1F4C4)
# blows up my cp1252 console in poll() -> print(l) and the run looks hung with no output. Replace, do
# not raise; the log file itself is already utf-8.
for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding='utf-8', errors='replace')
    except Exception:
        pass


def start(script, args=()):
    log = open(LOGF, 'w', encoding='utf-8', errors='replace')
    # PYTHONIOENCODING in the CHILD, not just my shell: a control that prints a 📄 chip from the page
    # dies on cp1252 (measured: UnicodeEncodeError in note(), taking the whole 12-minute run down).
    env = dict(os.environ, PYTHONIOENCODING='utf-8', PYTHONUNBUFFERED='1')
    p = subprocess.Popen([sys.executable, '-u', os.path.join(WEB, script), *args],
                         cwd=WEB, stdout=log, stderr=subprocess.STDOUT, env=env,
                         creationflags=0x08000000)
    open(PIDF, 'w').write(str(p.pid))
    print(f'started {script} pid={p.pid} log={LOGF}', flush=True)


def poll(tail=40):
    if not os.path.isfile(PIDF):
        print('no pid file - nothing started')
        return 1
    pid = int(open(PIDF).read().strip())
    alive = subprocess.run(['tasklist', '/FI', f'PID eq {pid}'], capture_output=True,
                           text=True).stdout.count(str(pid)) > 0
    print(f'pid {pid} alive={alive}')
    if os.path.isfile(LOGF):
        lines = open(LOGF, encoding='utf-8', errors='replace').read().splitlines()
        for l in lines[-tail:]:
            print(l)
    return 0


if __name__ == '__main__':
    if '--poll' in sys.argv:
        sys.exit(poll(int(sys.argv[sys.argv.index('--tail') + 1])
                      if '--tail' in sys.argv else 40))
    start(sys.argv[1], sys.argv[2:])
