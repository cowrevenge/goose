"""What does goose store as a chat's NAME, now that the harness chose its cwd?

The sidebar rows in the browser read '20261218-013924-880747 SWITCH-FAST-... ' - the folder token we
allocated is showing up where staff expect to see the title of their chat. Before blaming that on the
change, read the store: if sessions.name is the token, goose is naming a session after its working dir and
we must either give it a better folder name or set the title. If name is the prompt and only Desktop's
fallback shows the folder, the fix belongs in the row.

Run on the box as root:  sudo python3 cow/web/probe_titles.py --user staff01
"""
import argparse
import os
import shutil
import sqlite3
import sys

DEFAULT_HOMES = '/srv/goose-web/homes'


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--homes', default=DEFAULT_HOMES)
    ap.add_argument('--user', default='staff01')
    ap.add_argument('--limit', type=int, default=8)
    a = ap.parse_args()

    src = os.path.join(a.homes, a.user, 'data', 'sessions', 'sessions.db')
    if not os.path.exists(src):
        print('no store at', src)
        return 1
    tmp = f'/tmp/cow-titles-{os.getpid()}.db'
    for suffix in ('', '-wal', '-shm'):
        if os.path.exists(src + suffix):
            shutil.copy(src + suffix, tmp + suffix)
        elif os.path.exists(tmp + suffix):
            os.remove(tmp + suffix)
    try:
        con = sqlite3.connect(tmp)
        cols = [c[1] for c in con.execute('pragma table_info("sessions")')]
        print('columns:', cols)
        for r in con.execute('select id, name, description, working_dir, user_set_name, created_at '
                             'from sessions order by created_at desc limit ?', (a.limit,)):
            sid, name, desc, wd, usn, _created = r
            print(f'\n id={sid}\n   name        ={str(name)[:90]!r}\n'
                  f'   description ={str(desc)[:90]!r}\n   working_dir ={wd!r}\n'
                  f'   user_set    ={usn}')
            if name and wd and str(name) in str(wd):
                print('   >>> the NAME contains the folder we allocated')
        con.close()
    finally:
        for suffix in ('', '-wal', '-shm'):
            try:
                if os.path.exists(tmp + suffix):
                    os.remove(tmp + suffix)
            except OSError:
                pass
    return 0


if __name__ == '__main__':
    sys.exit(main())
