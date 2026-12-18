"""Run the browser control with stderr merged into the log.

Why: prove_desktop.py exited with code 1 right after the Enter dispatch, twice, and the log showed no
traceback because start_cmd.py only redirects stdout. `an arm that cannot fire is an arm that did not
run` - and an exception I cannot read is an exception I cannot fix, so this merges both streams.
"""
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
LOG = os.path.join(HERE, 'logs', 'prove_stderr.log')
CREATE_NO_WINDOW = 0x08000000


def main():
    os.makedirs(os.path.dirname(LOG), exist_ok=True)
    cmd = [sys.executable, '-u', r'C:\goose-src\cow\web\prove_desktop.py',
           '--url', 'http://10.0.0.93/']
    with open(LOG, 'w', encoding='utf-8', errors='replace') as fh:
        p = subprocess.run(cmd, stdout=fh, stderr=subprocess.STDOUT,
                           timeout=1700, creationflags=CREATE_NO_WINDOW)
        fh.write(f'\n--- exit={p.returncode} ---\n')
    print(open(LOG, encoding='utf-8', errors='replace').read()[-6000:])
    return p.returncode


if __name__ == '__main__':
    sys.exit(main())
