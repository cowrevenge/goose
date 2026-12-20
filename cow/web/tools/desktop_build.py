"""Compile a new Goose Desktop for Windows and print the exe he has to swap.

He, 19 Dec: 'finish with a compiled new desktop and the command for me to swap my exe.' The renderer, the
ACP adapter and the shared components are what this chat changes, and Desktop on Windows is one of the three
surfaces - so a change here is not delivered until an exe exists that carries it.

Why this is a separate tool from run_ctl: electron-forge takes many minutes and writes a lot. It gets its OWN
log file so a browser control running beside it is not reading the wrong tail, and it never claims success
without the artifact: the verdict is computed from the exe's existence AND its timestamp moving forward, not
from the process exit code alone (a green exit with a stale exe would be a lie).

Run:  python tools/desktop_build.py                 (package; prints the swap command)
      python tools/desktop_build.py --make          (electron-forge make instead of package)
Poll: python tools/desktop_build.py --status        (tail the log, no new build)
"""
import os
import subprocess
import sys
import time

# electron-forge writes non-ASCII (checkmarks, box drawing) into the log, and a Windows console is cp1252:
# printing that raised UnicodeEncodeError and made a running build look broken. Sanitise our own stdout and
# never let a print kill a verdict.
for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding='utf-8', errors='replace')
    except Exception:
        pass

DESKTOP = os.environ.get('DESKTOP_DIR', r'C:\goose-src\ui\desktop')
LOG = os.path.join(DESKTOP, 'desktop-build.log')
EXE = os.path.join(DESKTOP, 'out', 'Goose-win32-x64', 'Goose.exe')
GOOSE_EXE = os.path.join(DESKTOP, 'out', 'Goose-win32-x64', 'resources', 'bin', 'goose.exe')


def tail(n=18):
    if not os.path.isfile(LOG):
        return '(no log yet)'
    lines = open(LOG, encoding='utf-8', errors='replace').read().splitlines()
    return '\n'.join(lines[-n:])


def exe_state():
    if not os.path.isfile(EXE):
        return None
    st = os.stat(EXE)
    return {'bytes': st.st_size, 'mtime': time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(st.st_mtime)),
            'mtime_epoch': st.st_mtime}


def stamp_backend_exe(sha):
    """Give the backend inside the BUILD a real Windows version, then prove it by reading it back.

    He, 20 Dec: '[all] ... give the bundled goose.exe a real version (it reports none today)'. Measured: the
    packaged resources/bin/goose.exe has NO version resource, so Properties shows nothing and two builds of
    the same version are indistinguishable on disk. Stamped with resedit (the library electron-builder itself
    uses, already in ui/node_modules) rather than a cargo rebuild of a 175 MB binary to change one resource.
    The stamp also carries OUR commit, which is the part that answers 'did my change land?'.
    """
    if not os.path.isfile(GOOSE_EXE):
        return {'ok': False, 'why': f'no backend at {GOOSE_EXE}'}
    script = os.path.join(DESKTOP, 'scripts', 'stampBackendVersion.mjs')
    cmd = ['node', script, '--exe', GOOSE_EXE, '--version', app_version(),
           '--commit', sha or 'unknown', '--built', time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())]
    p = subprocess.run(cmd, cwd=DESKTOP, capture_output=True, text=True, errors='replace', timeout=900)
    out = ((p.stdout or '') + (p.stderr or '')).strip()
    for line in out.splitlines():
        print('   stamp:', line[:160], flush=True)
    check = subprocess.run(['node', script, '--exe', GOOSE_EXE, '--check'], cwd=DESKTOP,
                           capture_output=True, text=True, errors='replace', timeout=600)
    cout = ((check.stdout or '') + (check.stderr or '')).strip()
    print('   verify:', cout.replace('\n', ' ')[:300], flush=True)
    ok = 'VERDICT STAMP OK' in out and 'VERDICT CHECK: present' in cout and 'FileVersion' in cout
    return {'ok': ok, 'why': f'rc={p.returncode} {cout.splitlines()[0] if cout else out[:120]}'}


def app_version():
    """The version this desktop is on, read from package.json (never hard-coded, or the stamp lies)."""
    try:
        import json
        with open(os.path.join(DESKTOP, 'package.json'), encoding='utf-8') as fh:
            return json.load(fh).get('version', '0.0.0')
    except Exception:
        return '0.0.0'


def head_sha():
    try:
        p = subprocess.run(['git', 'rev-parse', '--short', 'HEAD'], cwd=r'C:\goose-src',
                           capture_output=True, text=True, errors='replace', timeout=30)
        return (p.stdout or '').strip()
    except Exception:
        return ''


def swap_command():
    """The commands he runs. No /MIR (it deleted his backend on 20 Dec) and no cmd-only `start ""` on a
    PowerShell box. The swap tool takes the backup, refuses to touch a running app, and never deletes -
    and it puts the backend IN the build before copying, which is the check my robocopy line lacked."""
    return [
        'python C:\\goose-src\\cow\\web\\tools\\swap_desktop.py            # backup, copy (never delete), launch',
        'python C:\\goose-src\\cow\\web\\tools\\swap_desktop.py --revert    # back to the goose you had',
        'python C:\\goose-src\\cow\\web\\tools\\swap_desktop.py --check     # look at both sides, change nothing',
    ]


def main():
    mode = 'make' if '--make' in sys.argv else 'package'
    if '--status' in sys.argv:
        print(f'log: {LOG}')
        print(tail())
        print('exe:', exe_state())
        return 0
    before = exe_state()
    print(f'building with pnpm run {mode} in {DESKTOP}', flush=True)
    print(f'previous exe: {before or "none"}', flush=True)
    cmd = ['pnpm.cmd', 'run', mode]
    t0 = time.time()
    with open(LOG, 'w', encoding='utf-8', errors='replace') as fh:
        rc = subprocess.call(cmd, cwd=DESKTOP, stdout=fh, stderr=subprocess.STDOUT,
                             creationflags=0x08000000 if os.name == 'nt' else 0)
    after = exe_state()
    secs = int(time.time() - t0)
    print(f'\nexit={rc} in {secs}s   log: {LOG}')
    print(tail())
    print(f'\nexe before: {before}')
    print(f'exe after : {after}')
    fresh = bool(after) and (before is None or after['mtime_epoch'] > before['mtime_epoch'])
    print('\n--- swap command (PowerShell) ---')
    for line in swap_command():
        print('  ' + line.replace('REM ', 'rem '))
    if rc == 0 and fresh:
        # the backend version stamp is part of the deliverable now (his list), so the build is not 'OK'
        # unless the exe we are about to hand him actually carries a version - a silent skip here is how the
        # requirement would quietly die.
        st = stamp_backend_exe(head_sha())
        print(f'\nbackend version stamp: {st}')
        if st.get('ok'):
            print('VERDICT DESKTOP BUILD OK')
            return 0
        print(f"VERDICT DESKTOP BUILD OK BUT BACKEND UNVERSIONED ({st.get('why')})")
        return 1
    if rc == 0 and not fresh:
        print('VERDICT DESKTOP BUILD STALE (pnpm exited 0 but the exe did not move)')
        return 1
    print(f'VERDICT DESKTOP BUILD BROKEN rc={rc}')
    return 1


if __name__ == '__main__':
    raise SystemExit(main())
