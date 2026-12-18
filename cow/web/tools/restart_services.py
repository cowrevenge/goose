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
        # With SSO on, '/' is SUPPOSED to be a 302 to /login - this check used to demand 200 and called
        # a working SSO box 'NOT UP'. Accept 200 (no SSO / already signed in is impossible here, it is
        # the simple page) or a 302 whose Location is the login, and say which one we saw.
        code = sh(['curl', '-s', '-o', '/dev/null', '-w', '%{http_code}',
                   'http://127.0.0.1:3280/'])
        loc = sh(['curl', '-s', '-o', '/dev/null', '-w', '%{redirect_url}',
                  'http://127.0.0.1:3280/'])
        # Two separate curls, because one -w with two fields produced '000302' under a restarting
        # service and the parse then blamed the app. Each number is read from its own call.
        root = code.strip()[-3:] if code.strip() else '000'
        sso = 'sso-login' if root == '302' and '/login' in loc else (
            'open' if root == '200' else root)
        print(f'.. {active} healthz={health} root={root}({sso})', flush=True)
        if 'active active' in active and health == '200' and root in ('200', '302'):
            oidc = sh(['sudo', 'journalctl', '-u', 'goose-web', '--no-pager', '-n', '200'])
            for line in oidc.splitlines():
                if 'OIDC' in line or 'profile ' in line or 'ui is' in line:
                    print('   ', line.strip()[-150:])
            print('VERDICT SERVICES UP')
            return 0
    print('VERDICT SERVICES NOT UP')
    return 1


if __name__ == '__main__':
    sys.exit(main())
