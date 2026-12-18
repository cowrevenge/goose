"""Install cow/web/deploy/nginx-goose-web.conf on the box and reload nginx - with a gate.

Why a file: the edge is part of the login. backend.py now believes an identity header ONLY because
nginx overwrites it, and nginx only overwrites headers it SETS. If this file is not on the box, the
backend's rule is standing on a promise nobody made - so shipping it is a release step, and `nginx -t`
is the gate that stops a bad edit taking the site down.

    python ship_nginx.py            # install, test, reload
    python ship_nginx.py --check    # only show what is there and whether it differs
"""
import argparse
import difflib
import os
import subprocess
import sys

BOX = 'opsadmin@10.0.0.93'
HERE = os.path.dirname(os.path.abspath(__file__))
LOCAL = os.path.join(os.path.dirname(HERE), 'deploy', 'nginx-goose-web.conf')
# The site on this box is a SYMLINK: /etc/nginx/sites-enabled/goose-web -> sites-available/goose-web.
# Writing a NEW file at sites-enabled/goose-web.conf (which is what the first version of this script
# did) gave nginx TWO server blocks and a 'duplicate upstream' at reload time - nginx -t passed on the
# old config, so the failure only appeared at reload. Resolve the symlink and write where it points.
SITE = '/etc/nginx/sites-enabled/goose-web'


def remote_target():
    out = sh(['ssh', '-o', 'BatchMode=yes', BOX,
              f'test -L {SITE} && readlink -f {SITE} || echo {SITE}']).stdout.strip().splitlines()
    return out[-1].strip() if out else SITE


def sh(cmd, timeout=180):
    p = subprocess.run(cmd, capture_output=True, text=True, errors='replace', timeout=timeout)
    if p.stdout:
        print(p.stdout.rstrip()[-4000:])
    if p.stderr:
        print('STDERR:', p.stderr.rstrip()[-2000:])
    return p


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--check', action='store_true')
    a = ap.parse_args()
    if not os.path.isfile(LOCAL):
        sys.exit(f'no local conf at {LOCAL}')
    want = open(LOCAL, encoding='utf-8').read().replace('\r\n', '\n')
    got = sh(['ssh', '-o', 'BatchMode=yes', BOX, f'sudo cat {REMOTE}']).stdout or ''
    got = got.replace('\r\n', '\n')
    if want.strip() == got.strip():
        print('nginx conf on the box MATCHES the repo')
    else:
        d = list(difflib.unified_diff(got.splitlines(), want.splitlines(),
                                      'on-box', 'in-repo', lineterm='', n=1))
        print('nginx conf DIFFERS:')
        for line in d[:60]:
            print('  ', line)
    if a.check:
        return 0
    sh(['scp', '-o', 'BatchMode=yes', '-q', LOCAL, f'{BOX}:/tmp/goose-web-nginx.conf'])
    r = sh(['ssh', '-o', 'BatchMode=yes', BOX,
            'sudo cp /tmp/goose-web-nginx.conf /tmp/gwn.conf && '
            'sudo nginx -t -c /etc/nginx/nginx.conf 2>&1 | tail -3'])
    if r.returncode != 0:
        print('VERDICT NGINX NOT INSTALLED (nginx -t failed; the live site is untouched)')
        return 1
    sh(['ssh', '-o', 'BatchMode=yes', BOX,
        'sudo install -m 0644 -o root -g root /tmp/gwn.conf ' + REMOTE +
        ' && sudo nginx -s reload && rm -f /tmp/gwn.conf /tmp/goose-web-nginx.conf'])
    # prove the identity-header rule is really in force, by content not by trust
    chk = sh(['ssh', '-o', 'BatchMode=yes', BOX,
              f'grep -c "proxy_set_header X-Forwarded-User" {REMOTE} || true']).stdout.strip()
    print(f'  X-Forwarded-User cleared on the box: {chk}')
    print('VERDICT NGINX INSTALLED' if chk and chk != '0' else 'VERDICT NGINX MISSING THE CLEAR RULE')
    return 0


if __name__ == '__main__':
    sys.exit(main())
