"""Restart the two goose-web services on the box and wait until both answer.

Why a file: the box is systemd, the two units must come up together (the backend dials the gateway), and
PowerShell-through-ssh one-liners with quotes have cost runs before. Also: install.sh stages files but does
NOT restart, which is exactly how a probe 'proved' the new endpoints were missing while they were on disk.
"""
import subprocess
import sys
import time

BOX = 'opsadmin@10.0.0.93'
UNITS = ['goose-web', 'goose-web-gateway']


def sh(args, timeout=180):
    p = subprocess.run(['ssh', '-o', 'BatchMode=yes', BOX] + args,
                       capture_output=True, text=True, errors='replace', timeout=timeout)
    return ((p.stdout or '') + (p.stderr or '')).strip()


def main():
    print(sh(['sudo', 'systemctl', 'restart', *UNITS]))
    for i in range(12):
        time.sleep(4)
        active = sh(['systemctl', 'is-active', *UNITS]).replace('\n', ' ')
        health = sh(['curl', '-s', '-o', '/dev/null', '-w', '%{http_code}',
                     'http://127.0.0.1:3280/healthz'])
        root = sh(['curl', '-s', '-o', '/dev/null', '-w', '%{http_code}',
                   'http://127.0.0.1:3280/'])
        print(f'.. {active} healthz={health} root={root}', flush=True)
        if 'active active' in active and health == '200' and root == '200':
            print('VERDICT SERVICES UP')
            return 0
    print('VERDICT SERVICES NOT UP')
    return 1


if __name__ == '__main__':
    sys.exit(main())
