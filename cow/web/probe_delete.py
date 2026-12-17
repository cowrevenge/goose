"""Does deleting a chat actually delete it on the box? Measure before coding the fix.

Shane, 2026-12-18: 'the delete chat button clears the user chat.. but the chats stay on server/history...
fix that.' Three places a session can survive, and only evidence tells us which one is real:
  1. our backend's own SESSIONS_DB (what /api/sessions and the job plumbing use),
  2. goose's session store - homes/<user>/data/sessions/sessions.db (+ -wal), which the profile homes
     reach through a symlink (gateway.link_shared_sessions),
  3. the worker's in-memory/live session, which is what ACP session/delete talks to at all.

This creates a session, prompts it once so it is genuinely persisted, then asks goose over the SAME ACP
transport the browser uses (through the gateway) whether session/list sees it, whether session/delete is
accepted, and whether the row is gone from the SQLite store afterwards. Read-only apart from the sessions
it makes; run it as root because /srv/goose-web is 0750.

    sudo python3 ~/goose-webui/cow/web/probe_delete.py --user staff01
"""
import argparse
import json
import os
import sqlite3
import subprocess
import sys
import time
import urllib.parse
import urllib.request

FAILS = []


def note(label, ok, detail=''):
    print(f'[{"PASS" if ok else "FAIL"}] {label}  {detail}')
    if not ok:
        FAILS.append(label)


def http(url, method='GET', body=None, user=None, timeout=60):
    h = {'Accept': 'application/json'}
    if user:
        h['X-Auth-Request-User'] = user
    data = json.dumps(body).encode() if body is not None else None
    if data:
        h['Content-Type'] = 'application/json'
    req = urllib.request.Request(url, method=method, headers=h, data=data)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, json.loads(r.read().decode('utf-8', 'replace') or '{}')
    except Exception as e:
        return 0, {'error': repr(e)[:200]}


def db_row_counts(homes, user):
    """(rows_in_the_shared_store, path). The shared store is the base home's data/sessions.

    Copy db + -wal + -shm under ONE base name and open the copy normally. Opening with immutable=1 - my
    first attempt - makes SQLite IGNORE the -wal, so a session that was just created (or just deleted) is
    invisible and the count lies. goose writes through the WAL.
    """
    out = {}
    src = os.path.join(homes, user, 'data', 'sessions', 'sessions.db')
    if not os.path.exists(src):
        return {src: None}
    tmp = '/tmp/cowprobe_sessions.db'
    try:
        for suffix in ('', '-wal', '-shm'):
            if os.path.exists(src + suffix):
                subprocess.run(['cp', src + suffix, tmp + suffix], check=False, timeout=30)
            elif os.path.exists(tmp + suffix):
                os.remove(tmp + suffix)
        con = sqlite3.connect(tmp)
        tables = [r[0] for r in con.execute("select name from sqlite_master where type='table'")]
        n = None
        if 'sessions' in tables:
            n = con.execute('select count(*) from sessions').fetchone()[0]
        con.close()
        out[src] = {'tables': tables, 'rows': n}
    except Exception as e:
        out[src] = {'error': repr(e)[:160]}
    return out


def session_row_present(homes, user, sid):
    """Is this session still a row in goose's own store? Read the same way as db_row_counts."""
    src = os.path.join(homes, user, 'data', 'sessions', 'sessions.db')
    if not os.path.exists(src):
        return None
    tmp = '/tmp/cowprobe_one_sessions.db'
    try:
        for suffix in ('', '-wal', '-shm'):
            if os.path.exists(src + suffix):
                subprocess.run(['cp', src + suffix, tmp + suffix], check=False, timeout=30)
            elif os.path.exists(tmp + suffix):
                os.remove(tmp + suffix)
        con = sqlite3.connect(tmp)
        got = con.execute('select 1 from sessions where id = ? limit 1', (sid,)).fetchone()
        con.close()
        return bool(got)
    except Exception:
        return None


def acp(origin, user, profile, calls, timeout=90):
    """Speak ACP to one worker the way the browser does: POST + replies on the GET /acp SSE stream."""
    import threading

    hdr = {'Content-Type': 'application/json', 'Accept': 'application/json',
           'X-Auth-Request-User': user, 'X-Goose-Profile': profile}
    conn = {'id': None}
    got = {}
    lock = threading.Lock()

    base = origin.rstrip('/') + '/acp'

    def reader():
        req = urllib.request.Request(base + '?' + urllib.parse.urlencode({'as': user, 'profile': profile}),
                                    headers={**hdr, 'Accept': 'text/event-stream',
                                             'Acp-Connection-Id': conn['id'] or ''})
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                for raw in r:
                    line = raw.decode('utf-8', 'replace').strip()
                    if not line.startswith('data:'):
                        continue
                    try:
                        msg = json.loads(line[5:].strip())
                    except Exception:
                        continue
                    if 'id' in msg and msg.get('id') is not None:
                        with lock:
                            got[msg['id']] = msg
                    if conn['id'] and 'method' in (msg.get('params') or {}):
                        # answer the agent's own requests (ping/permission) minimally so it does not stall
                        try:
                            post({'jsonrpc': '2.0', 'id': msg.get('id'),
                                  'method': msg['params']['method'], 'params': {}})
                        except Exception:
                            pass
        except Exception as e:
            with lock:
                got['stream_error'] = repr(e)[:160]

    def post(payload, reply=None):
        req = urllib.request.Request(base + '?' + urllib.parse.urlencode({'as': user, 'profile': profile}),
                                     headers=hdr, data=json.dumps(payload).encode(), method='POST')
        with urllib.request.urlopen(req, timeout=timeout) as r:
            cid = r.headers.get('acp-connection-id') or r.headers.get('Acp-Connection-Id')
            if cid:
                conn['id'] = cid
            body = r.read()
            if reply and body.strip():
                try:
                    return json.loads(body.decode('utf-8', 'replace'))
                except Exception:
                    return None
        return None

    t = threading.Thread(target=reader, daemon=True)
    t.start()
    time.sleep(0.4)
    post({'jsonrpc': '2.0', 'id': 1, 'method': 'initialize',
          'params': {'protocolVersion': 1, 'clientCapabilities': {}}}, reply=True)
    deadline = time.time() + timeout
    while time.time() < deadline and 1 not in got:
        time.sleep(0.4)
    out = {}
    for mid, (method, params) in enumerate(calls, start=2):
        post({'jsonrpc': '2.0', 'id': mid, 'method': method, 'params': params})
        end = time.time() + timeout
        while time.time() < end and mid not in got:
            time.sleep(0.4)
        # two calls may share a method name (session/list before and after); key by the id we sent
        out[f'{method}#{mid}'] = got.get(mid, {'timeout': True})
    return out, conn['id'], got


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--user', default='staff01')
    ap.add_argument('--profile', default='Fast')
    ap.add_argument('--backend', default='http://127.0.0.1:3280')
    ap.add_argument('--gateway', default='http://127.0.0.1:3281')
    ap.add_argument('--homes', default='/srv/goose-web/homes')
    a = ap.parse_args()

    code, created = http(a.backend + '/api/sessions', 'POST', {'profile': a.profile}, user=a.user,
                         timeout=240)
    sid = created.get('session_id')
    note('session-created', bool(sid), f'{code} {str(created)[:120]}')
    if not sid:
        print('VERDICT PROBE INCONCLUSIVE (no session)')
        return 1

    marker = f'DELETEPROBE-{int(time.time())}'
    code, job = http(f'{a.backend}/api/sessions/{urllib.parse.quote(sid)}/prompt', 'POST',
                     {'text': f'Reply with only {marker}'}, user=a.user, timeout=120)
    note('prompt-accepted', code == 200, f'{code} {str(job)[:120]}')
    time.sleep(6)

    before = db_row_counts(a.homes, a.user)
    print('  store before:', json.dumps(before)[:300])

    res, conn_id, _got = acp(a.gateway, a.user, a.profile,
                             [('session/list', {}),
                              ('session/delete', {'sessionId': sid}),
                              ('session/list', {})])
    first = res.get('session/list#2') or {}
    dele = res.get('session/delete#3') or {}
    last = res.get('session/list#4') or {}

    def ids_of(resp):
        rows = (resp or {}).get('result') or {}
        return [s.get('sessionId') for s in (rows.get('sessions') or [])]

    note('acp-list-saw-the-session', sid in ids_of(first), f'listed={len(ids_of(first))}')
    note('acp-delete-answered', 'error' not in dele and not dele.get('timeout'),
         json.dumps(dele)[:220])
    note('acp-list-dropped-it-after-delete', sid not in ids_of(last),
         f'still_listed={sid in ids_of(last)} (this is the bug Shane sees on reload)')

    present = session_row_present(a.homes, a.user, sid)
    note('goose-store-dropped-the-row', present is False,
         f'row still in sessions.db = {present} (None means the probe could not read it)')

    time.sleep(3)
    after = db_row_counts(a.homes, a.user)
    print('  store after: ', json.dumps(after)[:300])
    code, mine = http(a.backend + '/api/sessions', user=a.user)
    still = [s for s in (mine.get('sessions') or []) if s.get('id') == sid]
    note('backend-still-lists-it', bool(still),
         f'our SESSIONS_DB still has it = {bool(still)} (this is what a fix must clean)')

    print()
    print('VERDICT', 'DELETE PATH MEASURED' if not FAILS else f'DELETE GAPS: {FAILS}')
    print('(a FAIL here is the bug Shane reported, not a broken control)')
    return 0


if __name__ == '__main__':
    sys.exit(main())
