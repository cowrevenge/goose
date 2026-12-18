"""Run cow/web/clear_sessions.py on the box as root, with --run, and keep a log we can re-read.

Same shape as run_box_probe.py (scp, strip CR, sudo python3, own the log); split out because this one
CHANGES the box, so the exact output must survive the run.
"""
import os
import subprocess
import sys

BOX = 'opsadmin@10.0.0.93'
SCRIPT = 'clear_sessions.py'
CREATE_NO_WINDOW = 0x08000000


def main():
    src = os.path.join(r'C:\goose-src\cow\web', SCRIPT)
    log = os.path.join('logs', 'clear_sessions.log')
    os.makedirs('logs', exist_ok=True)
    with open(log, 'w', encoding='utf-8', errors='replace') as fh:
        subprocess.run(['scp', '-o', 'BatchMode=yes', '-q', src, f'{BOX}:goose-webui/cow/web/{SCRIPT}'],
                       stdout=fh, stderr=subprocess.STDOUT, timeout=120, check=False)
        fh.flush()
        p = subprocess.run(
            ['ssh', '-o', 'BatchMode=yes', BOX,
             f"sed -i 's/\\r$//' ~/goose-webui/cow/web/{SCRIPT}; "
             f'sudo python3 ~/goose-webui/cow/web/{SCRIPT} ' + (' '.join(sys.argv[1:]) or '')],
            stdout=fh, stderr=subprocess.STDOUT, timeout=600, creationflags=CREATE_NO_WINDOW)
        fh.write(f'\n--- exit={p.returncode} ---\n')
    print(open(log, encoding='utf-8', errors='replace').read()[-4000:])
    return 0


if __name__ == '__main__':
    sys.exit(main())
