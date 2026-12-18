"""Push named cow/web files straight into /opt/goose-web and PROVE the bytes landed.

Why: ship_box.py re-extracts the whole tree from a git SHA, which is right for a release and slow for a
two-file iteration. This is the fast loop - and it keeps the lesson from the last 'deployed' lie: it
verifies the artifact BY CONTENT on the box (a grep of a string that only the new version has), not by
trusting scp's exit code.

    python push_opt.py backend.py oidc.py prove_sso.py --grep backend=oidc_on --grep oidc=invalid_scope
    python push_opt.py backend.py --restart
"""
import argparse
import os
import subprocess
import sys

BOX = 'opsadmin@10.0.0.93'
HERE = os.path.dirname(os.path.abspath(__file__))
SRC = os.path.dirname(HERE)                     # cow/web
OPT = '/opt/goose-web'


def sh(cmd, timeout=180):
    p = subprocess.run(cmd, capture_output=True, text=True, errors='replace', timeout=timeout)
    if p.stdout:
        print(p.stdout.rstrip()[-3000:])
    if p.returncode != 0 and p.stderr:
        print('STDERR:', p.stderr.rstrip()[-1200:])
    return p


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('files', nargs='+')
    ap.add_argument('--grep', action='append', default=[],
                    help='file=string : after installing, that string must exist in the file ON THE BOX')
    ap.add_argument('--restart', action='store_true')
    a = ap.parse_args()

    local, dests = [], []
    for f in a.files:
        name, d = f, OPT                                   # cow/web file -> /opt/goose-web/
        if not os.path.isfile(os.path.join(SRC, f)):
            if os.path.isfile(os.path.join(HERE, f)):      # a driver from cow/web/tools/
                name, d = os.path.basename(f), f'{OPT}/tools'
            else:
                sys.exit(f'no such local file {f} (looked in {SRC} and {HERE})')
        local.append(os.path.join(SRC, f) if d == OPT else os.path.join(HERE, name))
        dests.append((name, d))
    remote_dir = '/tmp'
    # One scp per file with the name we will install from. A single multi-file scp lands them under
    # their OWN names, so the install step then could not stat /tmp/cowweb-backend.py and every grep
    # below reported the OLD file - a 'deployed' claim that was really a no-op.
    for p, (name, d) in zip(local, dests):
        r = sh(['scp', '-o', 'BatchMode=yes', '-q', p, f'{BOX}:{remote_dir}/cowweb-{name}'])
        if r.returncode != 0:
            sys.exit(f'scp failed for {p}')
    installs = ' && '.join(
        f'sudo install -m 0644 -o root -g root {remote_dir}/cowweb-{name} {d}/{name} && '
        f'rm -f {remote_dir}/cowweb-{name}'
        for name, d in dests)
    sh(['ssh', '-o', 'BatchMode=yes', BOX, installs])

    ok = True
    checks = []
    for spec in a.grep:
        f, _, needle = spec.partition('=')
        if not needle:
            continue
        # --grep backend=... must find the file we installed as backend.py: match with or without the
        # extension, or the grep runs against a path that does not exist, '|| true' swallows the error,
        # and every check reports 0 (which is how a correct deploy looked broken).
        base = os.path.basename(f)
        where = next((f'{d}/{name}' for name, d in dests
                      if name == base or os.path.splitext(name)[0] == os.path.splitext(base)[0]),
                     f'{OPT}/{f}')
        out = sh(['ssh', '-o', 'BatchMode=yes', BOX,
                  f'grep -c {needle!r} {where} || true'])
        n = (out.stdout or '').strip().splitlines()
        got = n[-1] if n else 'NO-OUTPUT(file? rc=%s)' % out.returncode
        good = got.isdigit() and int(got) > 0
        checks.append((f, needle, good, got))
        ok = ok and good
    for f, needle, good, got in checks:
        print(f"  {'OK  ' if good else 'MISS'} {f} contains {needle!r} ({got})")

    for name, d in dests:
        if name.endswith('.py'):
            # compile() not py_compile: py_compile wants to write __pycache__ as root into a directory
            # only root owns, and the PermissionError looked like a syntax failure.
            r = sh(['ssh', '-o', 'BatchMode=yes', BOX,
                    f'python3 -c "p=\'{d}/{name}\'; compile(open(p).read(), p, \'exec\'); '
                    f'print(\'compiles\', p)"'])
            ok = ok and r.returncode == 0
    if a.restart:
        here = os.path.dirname(os.path.abspath(__file__))
        sh([sys.executable, os.path.join(here, 'restart_services.py')])
    print('VERDICT PUSH TO /OPT ' + ('OK' if ok else 'BROKEN'))
    return 0 if ok else 1


if __name__ == '__main__':
    sys.exit(main())
