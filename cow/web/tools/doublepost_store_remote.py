"""Remote half of the double-post investigation: ask goose's OWN session store, not the UI.

Run on the box by doublepost_store.py. For every homes/<user>/data/sessions/sessions.db it finds
messages that contain the needle and reports, per message, how MANY times the needle appears inside
that one record. That number is the whole question:

  occurrences == 1 in ONE row           -> the store is clean; the doubling is the client rendering
                                           (an append in ui/desktop/src/acp/adapter/messages.ts)
  occurrences >= 2 in ONE row           -> the worker wrote the text into one message twice
  TWO rows with the same text           -> two messages were inserted (the echo and the stream each
                                           made one)

Per the standing rule, a live SQLite file is copied WITH its -wal and -shm and opened normally -
opening immutable=1 lies about uncommitted rows, and the doubled message may not be checkpointed yet.

Prints JSON lines so the driver can format them.
"""
import glob
import json
import os
import shutil
import sqlite3
import sys
import tempfile

HOMES = '/srv/goose-web/homes'
needle = sys.argv[1] if len(sys.argv) > 1 else 'double posting again'


def open_copy(db):
    d = tempfile.mkdtemp(prefix='dpq_')
    for suffix in ('', '-wal', '-shm'):
        if os.path.exists(db + suffix):
            shutil.copy2(db + suffix, os.path.join(d, os.path.basename(db) + suffix))
    return sqlite3.connect(os.path.join(d, os.path.basename(db)))


for db in sorted(glob.glob(os.path.join(HOMES, '*', 'data', 'sessions', 'sessions.db'))):
    who = db.split(os.sep)[4] if len(db.split(os.sep)) > 4 else '?'
    try:
        con = open_copy(db)
        con.row_factory = sqlite3.Row
    except Exception as e:
        print(json.dumps({'err': str(e)[:120], 'db': db}))
        continue
    try:
        cols = {r[1] for r in con.execute('PRAGMA table_info(messages)')}
        if 'content_json' not in cols:
            print(json.dumps({'skip': db, 'cols': sorted(cols)}))
            continue
        rows = list(con.execute(
            'select id, message_id, session_id, role, created_timestamp, content_json from messages '
            'where content_json like ? order by created_timestamp', ('%' + needle + '%',)))
    except Exception as e:
        print(json.dumps({'err': 'query ' + str(e)[:120], 'db': db}))
        con.close()
        continue
    for r in rows:
        raw = r['content_json'] or ''
        try:
            parsed = json.loads(raw)
        except Exception:
            parsed = None
        # goose stores a list of content blocks; the text may be in 'text' (user) or 'content'.
        texts = []
        if isinstance(parsed, list):
            for b in parsed:
                if isinstance(b, dict):
                    texts.append(str(b.get('text') or b.get('content') or ''))
        elif isinstance(parsed, dict):
            texts.append(str(parsed.get('text') or parsed.get('content') or ''))
        else:
            texts.append(str(raw))
        joined = '\n'.join(texts)
        print(json.dumps({'user': who, 'db': os.path.basename(os.path.dirname(os.path.dirname(os.path.dirname(db)))),
                          'session': r['session_id'], 'role': r['role'],
                          'message_id': r['message_id'], 'db_id': r['id'],
                          'created': r['created_timestamp'],
                          'occurrences_in_this_row': joined.count(needle),
                          'blocks': len(texts),
                          'text_head': joined[:180]}))
    con.close()
