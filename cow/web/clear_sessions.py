"""Clear every chat/session on the goose-web box, reversibly. (run as root on the box)

    sudo python3 cow/web/clear_sessions.py            # dry run: what would go
    sudo python3 cow/web/clear_sessions.py --run      # do it

What 'a session' is here, measured this week, and why deleting one file is not enough:
  1. goose's own store: homes/<user>/data/sessions/sessions.db (+ -wal/-shm). Profile homes
     (homes/<user>__<profile>) symlink data/sessions back to the base home, so ONE store per user.
  2. our in-memory record (SESSIONS_DB) and the job queue - only a service restart clears those.
  3. the folder the harness allocated per chat: homes/<user>/chats/<token> (uploads + agent files),
     plus the sid->folder index and each folder's .goose-web-chat.json marker.
  4. the browser's live ACP connections, which die with the worker.

Archive, do not rm: everything lands under /var/backups/goose-web/clear-<stamp>/ so a wrong call is
recoverable, and the report prints counts and the archive path.
"""
import argparse
import os
import shutil
import subprocess
import sys
import time

HOMES = '/srv/goose-web/homes'
BACKUP_ROOT = '/var/backups/goose-web'
SERVICES = ['goose-web', 'goose-web-gateway']


def sh(cmd):
    p = subprocess.run(cmd, shell=True, capture_output=True, text=True)
    return (p.stdout or '').strip() + ((p.stderr or '').strip() and '\n' + p.stderr.strip())


def users(homes):
    if not os.path.isdir(homes):
        return []
    return sorted(d for d in os.listdir(homes)
                  if os.path.isdir(os.path.join(homes, d)) and not d.startswith('.'))


def session_files(homes, user):
    """The store files for a user (base home; profile homes symlink to it, so do not chase them)."""
    base = os.path.join(homes, user, 'data', 'sessions')
    out = []
    for suffix in ('', '-wal', '-shm'):
        f = os.path.join(base, 'sessions.db' + suffix)
        if os.path.exists(f):
            out.append(f)
    return out


def counts(homes, user):
    chats = os.path.join(homes, user, 'chats')
    n_folders = len([d for d in os.listdir(chats) if os.path.isdir(os.path.join(chats, d))]) \
        if os.path.isdir(chats) else 0
    files = 0
    total = 0
    for base, _dirs, fns in os.walk(chats) if os.path.isdir(chats) else []:
        for f in fns:
            files += 1
            try:
                total += os.path.getsize(os.path.join(base, f))
            except OSError:
                pass
    rows = ''
    db = os.path.join(homes, user, 'data', 'sessions', 'sessions.db')
    if os.path.exists(db):
        # read the copy WITH its -wal (immutable=1 makes SQLite ignore goose's recent writes)
        tmp = f'/tmp/cow-clear-{os.getpid()}-{user}.db'
        try:
            for suffix in ('', '-wal', '-shm'):
                if os.path.exists(db + suffix):
                    shutil.copy(db + suffix, tmp + suffix)
            import sqlite3
            con = sqlite3.connect(tmp)
            try:
                rows = str(con.execute('select count(*) from sessions').fetchone()[0])
            finally:
                con.close()
        except Exception as e:
            rows = f'?({type(e).__name__})'
        finally:
            for suffix in ('', '-wal', '-shm'):
                try:
                    if os.path.exists(tmp + suffix):
                        os.remove(tmp + suffix)
                except OSError:
                    pass
    return rows, n_folders, files, total


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--homes', default=HOMES)
    ap.add_argument('--run', action='store_true', help='actually delete (default is a dry run)')
    a = ap.parse_args()

    us = users(a.homes)
    if not us:
        print(f'no user homes under {a.homes}')
        return 1
    stamp = time.strftime('%Y%m%d-%H%M%S')
    archive = os.path.join(BACKUP_ROOT, f'clear-{stamp}')
    print(f'homes={a.homes} users={us}')
    print(f'archive would be {archive}\n')
    print(f'{"user":<14} {"sessions.db rows":>16} {"chat folders":>12} {"files":>6} {"bytes":>10}')
    plan = []
    for u in us:
        if '__' in u:
            continue          # profile homes; their sessions dir is a symlink to the base home
        rows, folders, files, total = counts(a.homes, u)
        print(f'{u:<14} {str(rows):>16} {folders:>12} {files:>6} {total:>10}')
        plan.append(u)
    if not a.run:
        print('\nDRY RUN - nothing touched. Re-run with --run to clear.')
        return 0

    print(f'\nstopping {SERVICES}')
    for s in SERVICES:
        print(' ', s, sh(f'sudo systemctl stop {s}'))
    os.makedirs(archive, exist_ok=True)
    for u in plan:
        ud = os.path.join(archive, u)
        os.makedirs(ud, exist_ok=True)
        for f in session_files(a.homes, u):
            shutil.move(f, os.path.join(ud, os.path.basename(f)))
            print('moved', f)
        chats = os.path.join(a.homes, u, 'chats')
        if os.path.isdir(chats):
            shutil.move(chats, os.path.join(ud, 'chats'))
            print('moved', chats)
    print('\nstarting services (this also clears our in-memory SESSIONS_DB and the job queue)')
    for s in SERVICES:
        print(' ', s, sh(f'sudo systemctl start {s}'))
    time.sleep(6)
    print('health', sh('curl -s -o /dev/null -w "%{http_code}" http://127.0.0.1:3280/healthz'))
    after = users(a.homes)
    for u in after:
        if '__' in u:
            continue
        rows, folders, files, total = counts(a.homes, u)
        print(f'after {u}: rows={rows} chat_folders={folders} files={files}')
    print(f'\nVERDICT SESSIONS CLEARED (archive {archive})')
    return 0


if __name__ == '__main__':
    sys.exit(main())
