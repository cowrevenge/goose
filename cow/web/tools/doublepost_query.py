"""Is the doubled message in the RECORD or only on screen? Works for any goose home on any surface.

One product, three surfaces (Windows Desktop, Linux, the WebUI) - so this asks the same question of
whichever store is in front of me:

    python doublepost_query.py --homes C:\\Users\\Owner\\AppData\\Roaming\\Block\\goose --needle "..."
    python doublepost_query.py --homes /srv/goose-web/homes --needle "..."

The store layout is goose's own: <homes>/data/sessions/sessions.db (per-user homes on the box add a
user level above that). A live SQLite file is copied WITH its -wal and -shm and opened normally -
immutable=1 lies about uncommitted rows, and the message he is complaining about may not be
checkpointed yet.

Reads, never writes. Prints, per matching message: the session, the role, how many times the needle
appears INSIDE that one record, and how many user rows in that session carry it. Those two numbers are
the verdict:

  one row, needle once, one user row  -> the store is clean; the doubling is the CLIENT (an echo being
                                         appended into the local echo by ui/desktop/src/acp/adapter)
  one row, needle twice               -> the worker wrote the text into a single record twice
  two rows, each once                 -> two messages were inserted (echo + stream each made one)
"""
import argparse
import glob
import json
import os
import shutil
import sqlite3
import sys
import tempfile

for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding='utf-8', errors='replace')
    except Exception:
        pass


def find_dbs(homes):
    """goose's layout under a home, plus the per-user homes the box uses."""
    pats = [os.path.join(homes, 'data', 'sessions', 'sessions.db'),
            os.path.join(homes, '*', 'data', 'sessions', 'sessions.db')]
    out = []
    for p in pats:
        out.extend(sorted(glob.glob(p)))
    return out


def open_copy(db):
    d = tempfile.mkdtemp(prefix='dpq_')
    for suffix in ('', '-wal', '-shm'):
        src = db + suffix
        if os.path.exists(src):
            shutil.copy2(src, os.path.join(d, os.path.basename(db) + suffix))
    return sqlite3.connect(os.path.join(d, os.path.basename(db)))


def texts_of(content_json):
    try:
        parsed = json.loads(content_json)
    except Exception:
        return [str(content_json or '')], 0
    out = []
    if isinstance(parsed, list):
        for b in parsed:
            if isinstance(b, dict):
                out.append(str(b.get('text') or b.get('content') or ''))
            else:
                out.append(str(b))
    elif isinstance(parsed, dict):
        out.append(str(parsed.get('text') or parsed.get('content') or ''))
    else:
        out.append(str(parsed))
    return out, len(out)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--homes', required=True)
    ap.add_argument('--needle', required=True)
    ap.add_argument('--exclude', default='<turn-context>,<system-reminder>,Planning notes',
                    help='comma list of substrings that mark an INJECTED user message, not something a '
                         'human typed. Default excludes the harness context. Without this the count is a '
                         'lie: my own TODO text quotes the sentence I am searching for, and those '
                         'turn-context injections matched it, which briefly read as "two records".')
    ap.add_argument('--exact', action='store_true',
                    help='only count rows whose whole text equals the needle')
    a = ap.parse_args()
    excludes = [e.strip() for e in (a.exclude or '').split(',') if e.strip()]
    dbs = find_dbs(a.homes)
    if not dbs:
        print(f'no sessions.db under {a.homes}')
        return 2
    print(f'needles={a.needle!r}  stores={len(dbs)}  excludes={excludes}')
    hits = []
    dropped = {}
    for db in dbs:
        try:
            con = open_copy(db)
            con.row_factory = sqlite3.Row
        except Exception as e:
            print(f'  open failed {db}: {str(e)[:120]}')
            continue
        try:
            rows = list(con.execute(
                'select id, message_id, session_id, role, created_timestamp, content_json, metadata_json '
                'from messages where content_json like ? order by created_timestamp',
                ('%' + a.needle.replace('%', '\\%').replace('_', '\\%') + '%',)))
        except Exception as e:
            # older stores may not carry metadata_json; retry without it rather than fail the question
            try:
                rows = list(con.execute(
                    'select id, message_id, session_id, role, created_timestamp, content_json, '
                    "null as metadata_json from messages where content_json like ? "
                    'order by created_timestamp', ('%' + a.needle + '%',)))
            except Exception as e2:
                print(f'  query failed {db}: {str(e2)[:120]}')
                con.close()
                continue
        for r in rows:
            ts, nblocks = texts_of(r['content_json'] or '')
            joined = '\n'.join(ts)
            if a.needle not in joined:
                continue          # the LIKE can match the JSON of a different block
            if a.exact and joined.strip() != a.needle.strip():
                continue
            hidden = None
            if r['metadata_json']:
                try:
                    hidden = json.loads(r['metadata_json']).get('userVisible')
                except Exception:
                    hidden = None
            why = [x for x in excludes if x in joined]
            if why:
                dropped[tuple(why)] = dropped.get(tuple(why), 0) + 1
                continue
            hits.append({'db': os.path.relpath(db, a.homes), 'session': r['session_id'],
                         'role': r['role'], 'message_id': r['message_id'], 'db_id': r['id'],
                         'created': r['created_timestamp'], 'occurrences_in_row': joined.count(a.needle),
                         'blocks': nblocks, 'user_visible_meta': hidden,
                         'text_head': joined[:200]})
        con.close()
    print(f'matching messages: {len(hits)}   (rows dropped as injected: {sum(dropped.values())})')
    for k, v in dropped.items():
        print(f'   dropped {v} x containing {list(k)}')
    for h in hits:
        print(f"  store={h['db']} session={h['session']} role={h['role']} "
              f"occ_in_row={h['occurrences_in_row']} blocks={h['blocks']} "
              f"userVisible={h['user_visible_meta']}")
        print(f"      text={h['text_head']!r}")
    print('=' * 46)
    if not hits:
        print('NOTHING IN THIS STORE CONTAINS IT. That is an answer, not a failure: check you pointed '
              '--homes at the surface he was actually using (Desktop home vs the box per-user homes), '
              'and that --exclude has not eaten the row you wanted (it prints what it dropped).')
        return 0
    per_session = {}
    for h in hits:
        per_session.setdefault(h['session'], []).append(h)
    if any(h['occurrences_in_row'] >= 2 for h in hits):
        print('VERDICT IT IS IN THE RECORD - a single stored message holds the text twice, so the '
              'worker wrote the echo into the same row. Not a client render.')
    elif any(len([x for x in v if x['role'] == 'user']) >= 2 for v in per_session.values()):
        print('VERDICT TWO RECORDS in one session - the local echo and the stream echo each inserted a '
              'user message.')
    else:
        print('VERDICT STORE CLEAN - one user row, the text once. The doubling is the CLIENT: the '
              'adapter is appending the streamed user chunk into the local echo '
              '(ui/desktop/src/acp/adapter/messages.ts, findMessageForChunk + lastContent.text += ...).')
    return 0


if __name__ == '__main__':
    sys.exit(main())
