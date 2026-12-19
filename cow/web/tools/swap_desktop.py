"""Swap the Goose Desktop install the way he wants it done: back up first, never delete, one command.

Shane, 20 Dec, after my last attempt: 'your way is bad.. this IS not how we did this before.. you would build
it. then we would have backup goose, and I could revert... and i just ran a simply command to swap'. Two bugs
were mine, both fixed here as rules rather than apologies:

  1. I handed him `robocopy /MIR`, which DELETES anything the destination has that the source lacks - and our
     packaged build was missing resources\\bin\\goose.exe, the backend the app runs on. A 'simple swap' wiped
     his backend. So: no /MIR and no /PURGE anywhere in this tool, and it REFUSES to swap unless the build it
     is about to copy actually carries resources\\bin\\goose.exe (it will restore one from the current install
     or the newest backup and say so, rather than shipping a shell of an app).
  2. I gave him cmd syntax (`start "" "C:\\Goose\\Goose.exe"`) on a PowerShell box. Launch goes through
     explorer.exe, which is also how he avoids the app inheriting an elevated token from an admin window.

Backups are timestamped (C:\\Goose.bak-YYYYmmdd-HHMMSS) and the last one is remembered in a pointer file, so
`--revert` is one word and he can always go back to the goose he was running.
"""
import argparse
import datetime as dt
import os
import shutil
import subprocess
import sys
import time

SRC_BUILD = r'C:\goose-src\ui\desktop\out\Goose-win32-x64'
DEFAULT_TARGET = r'C:\Goose'
BACKUP_PARENT = 'C:\\'
POINTER_NAME = '.cowweb-prev'   # last backup path, written by this tool INSIDE the target it swapped
BACKEND = os.path.join('resources', 'bin', 'goose.exe')


def out(*a):
    print(*a, flush=True)


def running(name='Goose'):
    try:
        p = subprocess.run(['tasklist', '/FI', f'IMAGENAME eq {name}.exe', '/NH'],
                           capture_output=True, text=True, timeout=30)
        return f'{name}.exe' in (p.stdout or '')
    except Exception:
        return False


def robocopy(src, dst):
    """/E adds and overwrites, never deletes. Exit 0-7 is success; >=8 is a real failure."""
    cmd = ['robocopy', src, dst, '/E', '/NFL', '/NDL', '/NJH', '/NJS', '/R:1', '/W:1']
    p = subprocess.run(cmd, capture_output=True, text=True, timeout=1800)
    return p.returncode, (p.stdout or '')[-400:]


def backups():
    if not os.path.isdir(BACKUP_PARENT):
        return []
    names = [d for d in os.listdir(BACKUP_PARENT)
             if d.startswith('Goose.bak-') and os.path.isdir(os.path.join(BACKUP_PARENT, d))]
    return sorted(names, reverse=True)


def ensure_backend(build_dir, target):
    """The build must carry the backend, or the swap leaves an app that cannot run goose."""
    dst = os.path.join(build_dir, BACKEND)
    if os.path.isfile(dst):
        return f'present ({os.path.getsize(dst)} bytes)'
    for cand in (os.path.join(target, BACKEND),
                 os.path.join(r'C:\goose-src\ui\desktop\src\bin', 'goose.exe')):
        if os.path.isfile(cand):
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            shutil.copyfile(cand, dst)
            return f'RESTORED from {cand} ({os.path.getsize(dst)} bytes)'
    for b in backups():
        cand = os.path.join(BACKUP_PARENT, b, BACKEND)
        if os.path.isfile(cand):
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            shutil.copyfile(cand, dst)
            return f'RESTORED from backup {b} ({os.path.getsize(dst)} bytes)'
    return None


def stamp(path):
    """What the app will tell him it is: the packaged asar must contain the build-stamp line."""
    asar = os.path.join(path, 'resources', 'app.asar')
    if not os.path.isfile(asar):
        return {'asar': 'MISSING'}
    with open(asar, 'rb') as fh:
        blob = fh.read()
    return {'asar_bytes': len(blob),
            'asar_mtime': time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(os.path.getmtime(asar))),
            'has_build_stamp': b'build-version-info' in blob,
            'has_copy_button': b'markdown-copy-code' in blob}


def launch(target, no_launch=False):
    exe = os.path.join(target, 'Goose.exe')
    if no_launch:
        return f'(not launched: --no-launch) would start {exe}'
    # explorer.exe, not `start "" ...`: that is cmd syntax and PowerShell rejects it, and explorer also stops
    # the app inheriting an elevated token when he is sitting in an admin window.
    subprocess.Popen(['explorer.exe', exe])
    return f'launched via explorer.exe: {exe}'


def do_swap(build_dir, target, force=False, no_launch=False):
    out(f'build : {build_dir}')
    out(f'target: {target}')
    if not os.path.isfile(os.path.join(build_dir, 'Goose.exe')):
        out('VERDICT SWAP SKIPPED (no Goose.exe in the build - build it first: python tools/desktop_build.py)')
        return 2
    if os.path.normcase(target) == os.path.normcase(DEFAULT_TARGET) and running('Goose'):
        if not force:
            out('Goose.exe is RUNNING. Close it fully (system tray icon -> Quit), then run again.')
            out('VERDICT SWAP SKIPPED (app still open)')
            return 2
        out('  .. forcing anyway because --force (a locked file can still fail the copy)')
    be = ensure_backend(build_dir, target)
    if be is None:
        out('the build has NO resources\\bin\\goose.exe and no source to restore it from.')
        out('VERDICT SWAP SKIPPED (would delete your backend)')
        return 2
    out(f'backend in the build: {be}')

    stamp_before = stamp(build_dir)
    out(f"what you will get: {stamp_before}")
    if not stamp_before.get('has_build_stamp'):
        out('  NOTE: this build predates the version stamp; you will not see a commit in Settings.')

    if os.path.isdir(target):
        name = 'Goose.bak-' + dt.datetime.now().strftime('%Y%m%d-%H%M%S')
        bdir = os.path.join(BACKUP_PARENT, name)
        out(f'backup: {target} -> {bdir}')
        rc, tail = robocopy(target, bdir)
        if rc >= 8 or not os.path.isfile(os.path.join(bdir, 'Goose.exe')):
            out(f'backup failed rc={rc}: {tail}')
            out('VERDICT SWAP SKIPPED (refusing to touch a live install we could not back up)')
            return 1
        try:
            # the pointer belongs to the thing we swapped, not to C:\Goose - a --target run must not
            # repoint someone else's revert
            with open(os.path.join(target, POINTER_NAME), 'w', encoding='utf-8') as fh:
                fh.write(bdir)
        except OSError:
            pass
        out(f'  backup ok (rc={rc}); revert later with:  python tools/swap_desktop.py --revert')

    out('copying (robocopy /E - nothing is deleted)')
    rc, tail = robocopy(build_dir, target)
    if rc >= 8:
        out(f'copy failed rc={rc}: {tail}')
        out('VERDICT SWAP BROKEN')
        return 1
    out(f'  copied (rc={rc})')
    after = stamp(target)
    out(f'installed now: {after}')
    be_after = os.path.join(target, BACKEND)
    out(f'backend still there: {os.path.isfile(be_after)} ({os.path.getsize(be_after) if os.path.isfile(be_after) else 0} bytes)')
    out(launch(target, no_launch))
    out('')
    out('revert any time:  python C:\\goose-src\\cow\\web\\tools\\swap_desktop.py --revert')
    out('VERDICT SWAP OK')
    return 0


def do_revert(target, which=None, no_launch=False, force=False):
    src = None
    if which:
        src = which if os.path.isabs(which) else os.path.join(BACKUP_PARENT, which)
    elif os.path.isfile(os.path.join(target, POINTER_NAME)):
        src = open(os.path.join(target, POINTER_NAME), encoding='utf-8').read().strip()
    if not src or not os.path.isdir(src):
        out(f'no backup to revert to (pointer said {src!r}). Available:')
        for b in backups()[:8]:
            out('   ' + b)
        out('VERDICT REVERT SKIPPED')
        return 2
    # only the LIVE install is blocked by a running Goose; a rehearsal or a --target run of someone else's
    # folder must not be held hostage by an app the operator happens to have open (it blocked my own test)
    if os.path.normcase(target) == os.path.normcase(DEFAULT_TARGET) and running('Goose') and not force:
        out('Goose.exe is running - quit it from the tray first, then run again.')
        out('VERDICT REVERT SKIPPED (app still open)')
        return 2
    out(f'reverting {target} <- {src}')
    rc, tail = robocopy(src, target)
    if rc >= 8:
        out(f'revert failed rc={rc}: {tail}')
        out('VERDICT REVERT BROKEN')
        return 1
    out(f'  restored (rc={rc}); installed now: {stamp(target)}')
    out(launch(target, no_launch))
    out('VERDICT REVERT OK')
    return 0


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--from', dest='build', default=SRC_BUILD)
    ap.add_argument('--target', default=DEFAULT_TARGET)
    ap.add_argument('--revert', nargs='?', const='', default=None,
                    help='restore the last backup, or the named one')
    ap.add_argument('--list', action='store_true')
    ap.add_argument('--check', action='store_true', help='report both sides, change nothing')
    ap.add_argument('--force', action='store_true')
    ap.add_argument('--no-launch', action='store_true',
                    help='do the copy but do not start Goose (for rehearsal and CI)')
    a = ap.parse_args()

    if a.list:
        for b in backups()[:12]:
            out('   ' + b)
        return 0
    if a.check:
        out(f'target: {stamp(a.target)}  exe={os.path.isfile(os.path.join(a.target, "Goose.exe"))} '
            f'backend={os.path.isfile(os.path.join(a.target, BACKEND))}')
        out(f'build : {stamp(a.build)}')
        out(f'latest backup: {(backups() or ["none"])[0]}')
        return 0
    if a.revert is not None:
        return do_revert(a.target, a.revert or None, no_launch=a.no_launch, force=a.force)
    return do_swap(a.build, a.target, force=a.force, no_launch=a.no_launch)


if __name__ == '__main__':
    raise SystemExit(main())
