"""Ship + run cow/web/prove_files_api.py on the GUI box as root, with a log we can poll.

Same shape as run_compaction.py, which is the pattern that works here: scp, strip CR, sudo python3, output
to a log this process owns (NOT the one start_cmd.py holds open).
"""
import os
import subprocess
import sys

BOX = 'opsadmin@10.0.0.93'
SRC = r'C:\goose-src\cow\web\prove_files_api.py'
LOG = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'logs', 'files_api_run.log')
CREATE_NO_WINDOW = 0x08000000


def main():
    os.makedirs(os.path.dirname(LOG), exist_ok=True)
    with open(LOG, 'w', encoding='utf-8', errors='replace') as fh:
        subprocess.run(['scp', '-o', 'BatchMode=yes', '-q', SRC,
                        f'{BOX}:goose-webui/cow/web/prove_files_api.py'],
                       stdout=fh, stderr=subprocess.STDOUT, timeout=120, check=False)
        fh.flush()
        p = subprocess.run(
            ['ssh', '-o', 'BatchMode=yes', BOX,
             "sed -i 's/\\r$//' ~/goose-webui/cow/web/prove_files_api.py; "
             'sudo python3 ~/goose-webui/cow/web/prove_files_api.py'],
            stdout=fh, stderr=subprocess.STDOUT, timeout=900, creationflags=CREATE_NO_WINDOW)
        fh.write(f'\n--- exit={p.returncode} ---\n')
    print('log:', LOG)
    print(open(LOG, encoding='utf-8', errors='replace').read()[-5000:])
    return 0


if __name__ == '__main__':
    sys.exit(main())
