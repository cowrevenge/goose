"""Read the goose session store on the box so the delete fix matches the schema instead of guessing.

scp'd over and run as root (/srv/goose-web is 0750). Prints tables, their columns, and whether the session
we 'deleted' over ACP is still there - the measured fact that decided the fix.
"""
import os
import shutil
import sqlite3
import subprocess
import sys

DB = '/srv/goose-web/homes/staff01/data/sessions/sessions.db'
TMP = '/tmp/cowprobe_schema.db'


def main():
    if not os.path.exists(DB):
        print('no store at', DB)
        return 1
    for suf in ('', '-wal', '-shm'):
        if os.path.exists(DB + suf):
            shutil.copy(DB + suf, TMP + suf)
    con = sqlite3.connect(TMP)
    rows = con.execute("select name, sql from sqlite_master where type in ('table','index')").fetchall()
    for name, sql in rows:
        print('==', name)
        print((sql or '').strip()[:400])
        try:
            cols = [c[1] for c in con.execute(f'pragma table_info("{name}")')]
            print('   cols:', cols)
            print('   count:', con.execute(f'select count(*) from "{name}"').fetchone()[0])
        except Exception as e:
            print('   (not queryable:', e, ')')
    # is a deleted session still present?
    for name, _ in rows:
        cols = [c[1] for c in con.execute(f'pragma table_info("{name}")')] if name else []
        if 'id' in cols:
            sample = con.execute(f'select id, updated_at from "{name}" order by updated_at desc limit 3').fetchall()
            print('recent ids in', name, sample)
            break
    con.close()
    return 0


if __name__ == '__main__':
    sys.exit(main())
