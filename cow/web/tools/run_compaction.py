"""Ship cow/web/prove_compaction.py to the GUI box and run it as root, with a log we can poll.

Why a driver: the proof turns five prompts on a real model and the shell tool caps a call near 300 s,
so this runs ssh under CREATE_NO_WINDOW (no window on the desktop) and writes its own log.
Root is required because /srv/goose-web is 0750 and the worker environment lives in /proc.
"""
import os
import subprocess
import sys

BOX = 'opsadmin@10.0.0.93'
SRC = r'C:\goose-src\cow\web\prove_compaction.py'
# NOT logs/compaction.log: start_cmd.py redirects this process's stdout to logs/<name>.log, and opening
# the same file with 'w' here truncated it (the run showed only 'started' and an exit code). Separate file.
LOG = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'logs', 'compaction_run.log')
CREATE_NO_WINDOW = 0x08000000


def main():
    os.makedirs(os.path.dirname(LOG), exist_ok=True)
    with open(LOG, 'w', encoding='utf-8', errors='replace') as fh:
        subprocess.run(['scp', '-o', 'BatchMode=yes', '-q', SRC,
                        f'{BOX}:goose-webui/cow/web/prove_compaction.py'],
                       stdout=fh, stderr=subprocess.STDOUT, timeout=120, check=False)
        # CRLF would break a python file on linux only inside strings, but strip it anyway: the same
        # normalisation ship_box.py does after every extract.
        fh.flush()
        p = subprocess.run(
            ['ssh', '-o', 'BatchMode=yes', BOX,
             "sed -i 's/\\r$//' ~/goose-webui/cow/web/prove_compaction.py; "
             'sudo python3 ~/goose-webui/cow/web/prove_compaction.py'],
            stdout=fh, stderr=subprocess.STDOUT, timeout=1800, creationflags=CREATE_NO_WINDOW)
        fh.write(f'\n--- exit={p.returncode} ---\n')
    print('log:', LOG)
    print(open(LOG, encoding='utf-8', errors='replace').read()[-4000:])
    return 0


if __name__ == '__main__':
    sys.exit(main())
