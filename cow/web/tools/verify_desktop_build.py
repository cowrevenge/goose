"""Check the packaged Desktop build carries THIS chat's surfaces, and report the commit it was built from.

Reads only. Never touches C:\\Goose - that is Shane's to swap.

The needles are the SURFACES he asked for, not implementation details: a build that predates a change must
fail this, because 'I restarted and nothing was different' is otherwise unanswerable. The backend exe gets
its own check through resedit (the same library the stamp uses) rather than a byte scan, because a version
resource that does not PARSE is not a version.
"""
import io
import os
import re
import subprocess
import sys

for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding='utf-8', errors='replace')
    except Exception:
        pass

DESKTOP = r'C:\goose-src\ui\desktop'
RES = os.path.join(DESKTOP, 'out', 'Goose-win32-x64', 'resources')
STAMP_SCRIPT = os.path.join(DESKTOP, 'scripts', 'stampBackendVersion.mjs')
NEEDLES = [
    (b'build-version-info', 'the Settings build stamp line (version + commit + built time)'),
    (b'no answer yet', 'the stalled-wait sentence'),
    (b'edit is still here', 'edit-in-place gives up without destroying the turn'),
    (b'cowweb:chat-changed', 'the per-chat re-read signal'),
    (b'command-steps', 'the json command cards (contract renderer)'),
    (b'command-step-copy', 'the per-step copy button a person actually clicks'),
    (b'tool-approval-always-allow', 'the permission card, addressable by testid'),
    (b'  |  branch ', 'Help > About Goose carries the build stamp too (main process)'),
]


def backend_version():
    """(ok, detail) - what the bundled backend claims about itself."""
    exe = os.path.join(RES, 'bin', 'goose.exe')
    if not os.path.isfile(exe):
        return False, f'no backend at {exe}'
    try:
        p = subprocess.run(['node', STAMP_SCRIPT, '--exe', exe, '--check'], cwd=DESKTOP,
                           capture_output=True, text=True, errors='replace', timeout=600)
    except Exception as e:
        return False, f'{type(e).__name__}: {e!r}'[:140]
    out = ((p.stdout or '') + (p.stderr or '')).strip()
    present = 'VERDICT CHECK: present' in out and 'FileVersion' in out
    return present, out.replace('\n', ' ')[:220]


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
        print(f'  [{"OK" if hit else "MISSING"}] {needle.decode()!r:34s} {why}')
        if not hit:
            bad.append(needle.decode())
    m = re.search(rb'"commit":"([0-9a-f]{6,40})"', b)
    t = re.search(rb'"builtAt":"([^"]+)"', b)
    print(f"  stamp commit={m.group(1).decode() if m else '?'} builtAt={t.group(1).decode() if t else '?'}")
    bins = os.path.join(RES, 'bin', 'goose.exe')
    print(f'  backend present: {os.path.isfile(bins)} '
          f'{os.path.getsize(bins) if os.path.isfile(bins) else 0} bytes')
    ok_v, detail = backend_version()
    print(f'  backend version: {"OK" if ok_v else "MISSING"} {detail}')
    if not ok_v:
        bad.append('goose.exe FileVersion')
    print()
    print('VERDICT PACKAGED DESKTOP OK' if not bad else f'VERDICT PACKAGED DESKTOP MISSING {bad}')
    return 0 if not bad else 1


if __name__ == '__main__':
    raise SystemExit(main())
