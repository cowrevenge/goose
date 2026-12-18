r"""Ship cow/web to WSL and bring the team stack up there - detached, no window on the desktop.

Why a driver script instead of `lrun.py --cmd ...`: the stack has to start a goose worker per user and
pip-install for the control, which is minutes, and the shell tool caps a call near 300 s. So this runs
wsl.exe under CREATE_NO_WINDOW, the child writes its own log, and I poll the file. (DETACHED_PROCESS
broke wsl.exe here before; CREATE_NO_WINDOW alone is the measured-safe form.)

Files are copied to /tmp then tr -d '\r' into ~/cowweb-src: WSL clears /tmp when it idles, and the
Windows-authored scripts are CRLF, which bash reads as garbage.
"""
import os
import subprocess
import sys

CREATE_NO_WINDOW = 0x08000000
HERE = os.path.dirname(os.path.abspath(__file__))
WEB = r'C:\goose-src\cow\web'
FILES = ['web_up.sh', 'gateway.py', 'fake_llm.py', 'prove_goose_web.py',
         'backend.py', 'profiles.yaml', 'prove_backend.py',
         'ui/index.html', 'ui/app.js']
LOG = os.path.join(HERE, 'logs', 'cowweb.log')


def wsl(bash_cmd, timeout=1500):
    argv = ['wsl.exe', '-d', 'Ubuntu', '--', 'bash', '-lc', bash_cmd]
    with open(LOG, 'a', encoding='utf-8', errors='replace') as fh:
        p = subprocess.Popen(argv, stdout=fh, stderr=subprocess.STDOUT,
                             creationflags=CREATE_NO_WINDOW)
        try:
            rc = p.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            p.kill()
            fh.write(f'\n[driver] TIMEOUT after {timeout}s\n')
            rc = 124
    return rc


def ship():
    """Copy the repo files straight from /mnt/c into the Linux source dir.

    Copying via /tmp first needed a directory-aware version for ui/, and WSL clears /tmp when it idles;
    reading from /mnt/c is one step fewer and shows the exact file we are running.
    """
    win_root = '/mnt/c' + WEB[2:].replace('\\', '/')
    lines = ['set -e', 'mkdir -p /home/shane/cowweb-src/ui /home/shane/cowweb/logs']
    for f in FILES:
        lines.append(f'tr -d "\\r" < {win_root}/{f} > /home/shane/cowweb-src/{f}')
    return ' && '.join(lines)


def main():
    os.makedirs(os.path.join(HERE, 'logs'), exist_ok=True)
    open(LOG, 'w', encoding='utf-8').close()
    for f in FILES:
        src = os.path.join(WEB, *f.split('/'))
        if not os.path.exists(src):
            print(f'WARNING: missing {src}')
        else:
            print(f'ship {f} ({os.path.getsize(src):,} B)')
    rc = wsl(ship(), timeout=120)
    if rc:
        print('ship failed rc=', rc)
        return rc
    # The patched ACP UI build (cow/web/dist) is an artifact, not source - copy it as a directory.
    print('sync dist -> /home/shane/cowweb-src/dist')
    rc = wsl('rm -rf /home/shane/cowweb-src/dist && '
             'cp -r /mnt/c/goose-src/cow/web/dist /home/shane/cowweb-src/dist && '
             'ls /home/shane/cowweb-src/dist | head -5', timeout=180)
    if rc:
        print('dist sync failed rc=', rc)
        return rc
    step = sys.argv[1] if len(sys.argv) > 1 else 'up'
    dev = sys.argv[2] if len(sys.argv) > 2 else ''
    pre = f'DEV_USER={dev} ' if dev else ''
    print(f'running web_up.sh {step}{" dev-user=" + dev if dev else ""} (log: {LOG})')
    rc = wsl(f'{pre}bash /home/shane/cowweb-src/web_up.sh {step}', timeout=1500)
    print('exit', rc)
    tail = open(LOG, encoding='utf-8', errors='replace').read().splitlines()[-60:]
    print('\n'.join(tail))
    return rc


if __name__ == '__main__':
    sys.exit(main())
