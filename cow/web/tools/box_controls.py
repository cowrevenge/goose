"""Run the cow/web controls ON the box against the shipped code, and prove the ADMIN-VIEW audit line.

Usage: python box_controls.py            # all of them
       python box_controls.py test_sso   # one
Each control prints its own VERDICT line; we echo the command, its exit code, and the verdict we saw,
so a control that died before printing is not mistaken for a pass.
"""
import subprocess
import sys

HOST = 'opsadmin@10.0.0.93'
WEB = '~/goose-webui/cow/web'
for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding='utf-8', errors='replace')
    except Exception:
        pass

# name -> (command, the string that means it passed)
JOBS = [
    ('test_sso', f'cd {WEB} && python3 test_sso.py', 'VERDICT SSO OK'),
    ('test_admin', f'cd {WEB} && python3 test_admin.py', 'VERDICT ADMIN OK'),
    ('test_files', f'cd {WEB} && python3 test_files.py', 'VERDICT FILES OK'),
    ('test_chat_folders', f'cd {WEB} && python3 test_chat_folders.py', 'VERDICT CHAT FOLDERS OK'),
    # The sign-in refusal control (18 Dec): the state-burn fix and the bounce-once plan, offline, so it
    # runs before any of it is trusted on the box.
    ('test_oidc_retry', f'cd {WEB} && python3 test_oidc_retry.py', 'VERDICT OIDC RETRY OK'),
    ('prove_backend', f'cd {WEB} && sudo PROFILES=/etc/goose-web/profiles.yaml GW_PORT=3280 '
                      f'python3 prove_backend.py', 'VERDICT BACKEND OK'),
]
AUDIT = ('sudo journalctl -u goose-web -u goose-web-gateway --since "-40 min" --no-pager '
         '| grep -c ADMIN-VIEW')


def run(cmd, timeout=240):
    p = subprocess.run(['ssh', '-o', 'BatchMode=yes', HOST, cmd], capture_output=True,
                       text=True, encoding='utf-8', errors='replace', timeout=timeout)
    return p.returncode, (p.stdout or '') + (p.stderr or '')


def main():
    want = sys.argv[1] if len(sys.argv) > 1 else None
    bad = 0
    for name, cmd, needle in JOBS:
        if want and name != want:
            continue
        try:
            rc, out = run(cmd)
        except Exception as exc:                      # a control that never answered is a FAIL, not a skip
            print(f'{name:18s} CRASHED {exc}')
            bad += 1
            continue
        seen = needle in out
        print(f'{name:18s} exit={rc} saw_verdict={seen}')
        if not seen:
            bad += 1
            print('\n'.join(out.splitlines()[-25:]))
    try:
        rc, out = run(AUDIT)
        n = int((out.strip().splitlines() or ['?'])[-1])
    except Exception as exc:
        n = -1
        print('journal query failed', exc)
    # the drawer was just used by prove_admin as goose-test, so the line must exist; 0 would mean the
    # 'this view is logged' banner we ship is a promise nothing keeps.
    print(f'ADMIN-VIEW lines in the last 40 min: {n}')
    if n <= 0:
        bad += 1
    rc, out = run(AUDIT.replace('-c ', ''))
    for line in out.splitlines()[-6:]:
        print('   ', line[:160])
    print('=' * 40)
    print('VERDICT BOX CONTROLS OK' if bad == 0 else f'VERDICT BOX CONTROLS BROKEN ({bad})')


if __name__ == '__main__':
    main()
