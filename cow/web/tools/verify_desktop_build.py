"""Check the packaged Desktop build carries THIS chat's surfaces, and report the commit it was built from.

Reads only. Never touches C:\\Goose - that is Shane's to swap.
"""
import io
import os
import re
import sys

for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding='utf-8', errors='replace')
    except Exception:
        pass

RES = r'C:\goose-src\ui\desktop\out\Goose-win32-x64\resources'
NEEDLES = [
    (b'build-version-info', 'the Settings build stamp line (version + commit + built time)'),
    (b'no answer yet', 'the stalled-wait sentence'),
    (b'edit is still here', 'edit-in-place gives up without destroying the turn'),
    (b'cowweb:chat-changed', 'the per-chat re-read signal'),
]


def main():
    path = os.path.join(RES, 'app.asar')
    if not os.path.isfile(path):
        print(f'VERDICT NO ASAR at {path}')
        return 2
    b = io.open(path, 'rb').read()
    print(f'app.asar bytes: {len(b)}')
    bad = []
    for needle, why in NEEDLES:
        hit = needle in b
        print(f'  [{"OK" if hit else "MISSING"}] {needle.decode()!r:26s} {why}')
        if not hit:
            bad.append(needle.decode())
    m = re.search(rb'"commit":"([0-9a-f]{6,40})"', b)
    t = re.search(rb'"builtAt":"([^"]+)"', b)
    print(f"  stamp commit={m.group(1).decode() if m else '?'} builtAt={t.group(1).decode() if t else '?'}")
    bins = os.path.join(RES, 'bin', 'goose.exe')
    print(f'  backend present: {os.path.isfile(bins)} '
          f'{os.path.getsize(bins) if os.path.isfile(bins) else 0} bytes')
    print()
    print('VERDICT PACKAGED DESKTOP OK' if not bad else f'VERDICT PACKAGED DESKTOP MISSING {bad}')
    return 0 if not bad else 1


if __name__ == '__main__':
    raise SystemExit(main())
