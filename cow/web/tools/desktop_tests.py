"""Run Goose Desktop's own unit tests and write the report to a file, so a long suite never dies on the
shell's time cap and can be polled like every other control in this folder.

The web bundle renders Desktop's components, so this is the regression gate for any change under
ui/desktop/src - and the reason a web fix is allowed to touch a shared component at all.

Run:  python run_ctl.py tools/desktop_tests.py            (from cow/web)
Then: python run_ctl.py --poll
Direct: python tools/desktop_tests.py            (prints the tail and exits with vitest's code)
"""
import os
import re
import subprocess
import sys

# The report lines carry ANSI colour and box glyphs; printing them to a cp1252 console raised
# UnicodeEncodeError AFTER a passing run (measured: 'charmap codec can't encode characters in position
# 5-11' on a line that said nothing but 'Test Files 140 passed'). Replace, never raise.
for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding='utf-8', errors='replace')
    except Exception:
        pass
ANSI = re.compile(r'\x1b\[[0-9;]*m')

DESKTOP = os.environ.get('DESKTOP_DIR', r'C:\goose-src\ui\desktop')
OUT = os.environ.get('OUT', os.path.join(DESKTOP, 'vitest-full.log'))
FILTER = sys.argv[1:] or None            # e.g. src/components to run one area


def main():
    if not os.path.isdir(DESKTOP):
        print(f'VERDICT NO DESKTOP TREE at {DESKTOP}')
        return 2
    # 'npx.cmd' because this runs under Popen without a shell; bare 'npx' is a .cmd and dies WinError 2.
    # No --reporter: vitest 5 dropped 'basic', and asking for a reporter that does not resolve fails the
    # whole run before a single test file loads (measured: 'Failed to load custom Reporter from basic').
    cmd = ['npx.cmd', 'vitest', 'run']
    if FILTER:
        cmd += FILTER
    print(' '.join(cmd), '(cwd)', DESKTOP, flush=True)
    with open(OUT, 'w', encoding='utf-8', errors='replace') as fh:
        rc = subprocess.call(cmd, cwd=DESKTOP, stdout=fh, stderr=subprocess.STDOUT)
    text = open(OUT, encoding='utf-8', errors='replace').read()
    for line in text.splitlines():
        if any(k in line for k in ('Test Files', 'Tests ', 'FAIL')):
            print(ANSI.sub('', line).strip()[:200], flush=True)
    print(f'full report: {OUT}')
    print('VERDICT DESKTOP TESTS OK' if rc == 0 else f'VERDICT DESKTOP TESTS BROKEN rc={rc}')
    return rc


if __name__ == '__main__':
    raise SystemExit(main())
