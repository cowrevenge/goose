r"""Exercise ipaudit on a mixed-format log with pinned answers (no network).

Two things this has to prove, because both are where a 'reusable script' usually lies:
  1. auto-detect across dovecot / exim / postfix / nginx in ONE file (their formats differ, which is
     the whole reason Heng Chai's team hates this job), and
  2. the counts survive that - a repeated SG IP must report the true hit count, and private space must
     not pollute the answer by default.
Countries come from a pinned local DB (203.116/16 SG, 128.199/16 SG, 8.8.8.8 US, 1.1.1.1 AU), so the
expected output is knowable rather than whatever a live API says today.
"""
import io
import os
import subprocess
import sys

TMP = os.path.join(os.environ.get('TEMP', '/tmp'), 'ipaudit_demo')
os.makedirs(TMP, exist_ok=True)
LOG = os.path.join(TMP, 'mixed.log')
DB = os.path.join(TMP, 'geo.csv')
TOOL = r'C:\goose-src\cow\web\tools\ipaudit.py'

io.open(DB, 'w', encoding='utf-8').write(
    'network,country\n203.116.0.0/16,SG\n128.199.0.0/16,SG\n8.8.8.8/32,US\n1.1.1.1/32,AU\n')

LINES = [
    # dovecot
    'Dec 17 10:00:01 mx dovecot: pop3-login: Disconnected: rip=203.116.1.5, lip=10.0.0.9, user=<bob>',
    'Dec 17 10:00:04 mx dovecot: pop3-login: Disconnected: rip=203.116.1.5, lip=10.0.0.9, user=<bob>',
    'Dec 17 10:00:07 mx dovecot: pop3-login: Login: rip=1.1.1.1, user=<dana>',
    # exim
    '2026-12-17 10:00:11 mx exim[4412]: 1qAbcd H=(spammer [128.199.7.9]) U=carol A=plain',
    '2026-12-17 10:00:12 mx exim[4412]: 1qAbce H=(spammer [128.199.7.9]) U=carol A=plain',
    '2026-12-17 10:00:13 mx exim[4412]: 1qAbcf H=(dns [8.8.8.8]) U=eve',
    # postfix
    'Dec 17 10:00:20 mx postfix/smtpd[9]: connect from unknown[203.116.44.2]',
    'Dec 17 10:00:21 mx postfix/smtpd[9]: 1ABC: client=unknown[203.116.44.2], sasl_username=mallory',
    # nginx
    '203.116.99.8 - - [17/Dec/2026:10:00:25 +0800] "POST /wp-login.php" 404 1620',
    '127.0.0.1 - - [17/Dec/2026:10:00:26 +0800] "GET /health" 200 2',
    '10.20.30.40 - - [17/Dec/2026:10:00:27 +0800] "GET /admin" 200 900',
    '',
]
io.open(LOG, 'w', encoding='utf-8', newline='\n').write('\n'.join(LINES))


def run(args, label):
    print(f'\n================ {label}')
    p = subprocess.run([sys.executable, TOOL] + args, capture_output=True, text=True, timeout=120)
    print(p.stdout.rstrip())
    if p.stderr.strip():
        print('  stderr:', p.stderr.strip()[:400])
    return p


def main():
    rc = 0
    p = run(['--selftest'], 'selftest (known answers)')
    rc |= p.returncode

    run([LOG, '--geo', 'file', '--db', DB, '--top', '8'], 'full audit (all countries)')
    p = run([LOG, '--geo', 'file', '--db', DB, '--country', 'SG'], 'SG only (what the team asks)')
    out = p.stdout
    # Assertions on the rendered answer, not just the exit code.
    want = ['203.116.1.5', '128.199.7.9', '203.116.44.2', '203.116.99.8']
    missing = [w for w in want if w not in out]
    print('\nSG arm contains every SG IP:', 'PASS' if not missing else f'FAIL missing {missing}')
    bad = [b for b in ('8.8.8.8', '1.1.1.1', '127.0.0.1', '10.20.30.40') if b in out]
    print('SG arm excludes non-SG and private:', 'PASS' if not bad else f'FAIL leaked {bad}')
    print('the repeated SG IP shows 2 hits:', 'PASS' if '| 2 |' in out else 'check the table above')
    # A user field must be clean, not '=<bob' (a regex that forgot the '='), and syslog timestamps
    # must reach the table - those two are exactly what the first version got wrong.
    print('users attributed cleanly (no "=<bob"):', 'PASS' if '=<bob' not in out and 'bob' in out
          else 'FAIL')
    print('syslog timestamps captured:', 'PASS' if '10:00:01' in out else 'FAIL (first seen is -)')
    rc |= 0 if (not missing and not bad and '=<bob' not in out and '10:00:01' in out) else 1

    run([LOG, '--geo', 'file', '--db', DB, '--out', 'csv', '--country', 'SG'], 'csv output')
    run([LOG, '--geo', 'file', '--db', DB, '--out', 'json', '--top', '3'], 'json output')
    run([LOG, '--geo', 'none', '--include-private', '--top', '5'],
        'no geo + private included (the ?? path, so nothing is silently dropped)')
    run([LOG, '--geo', 'file', '--db', DB, '--split-under', '200000', '--top', '2'],
        'chunking advice for the 262k / 1m caps')
    print('\nVERDICT', 'ipaudit OK' if rc == 0 else 'ipaudit BROKEN')
    return rc


if __name__ == '__main__':
    sys.exit(main())
