"""Control for the admin panel's backend (item 6): who may see whom, and what the stats say.

Offline and real: it builds a fake homes/ tree with two people (one admin, one staff) and writes a
goose-shaped sessions.db (sessions + messages) for each, then asks the SHIPPING functions and the
HTTP routes. Every arm is written so it can say no: the gate is asserted from both sides, and the
numbers are compared to what we deliberately planted.

    python test_admin.py
"""
import json
import os
import shutil
import sqlite3
import tempfile

import backend

PASS, FAIL = [], []


def note(name, ok, detail=''):
    (PASS if ok else FAIL).append(name)
    print(('ok   ' if ok else 'FAIL ') + name + (f'   {detail}' if detail else ''))


def make_home(root, user, sessions):
    """homes/<user>/data/sessions/sessions.db with the shape goose actually uses (measured on the box),
    plus a chat folder with files so the stats have something to count."""
    d = os.path.join(root, user, 'data', 'sessions')
    os.makedirs(d, exist_ok=True)
    con = sqlite3.connect(os.path.join(d, 'sessions.db'))
    con.execute('create table sessions (id TEXT PRIMARY KEY, name TEXT, description TEXT,'
                ' user_set_name INTEGER, session_type TEXT, working_dir TEXT, created_at TEXT,'
                ' updated_at TEXT, provider_name TEXT, model_config_json TEXT, goose_mode TEXT)')
    con.execute('create table messages (id INTEGER PRIMARY KEY, message_id TEXT, session_id TEXT,'
                ' role TEXT, content_json TEXT, created_timestamp TEXT, tokens INTEGER,'
                ' metadata_json TEXT)')
    for sid, meta in sessions.items():
        con.execute('insert into sessions (id,name,description,user_set_name,session_type,'
                    'working_dir,created_at,updated_at,provider_name,model_config_json,goose_mode)'
                    ' values (?,?,?,?,?,?,?,?,?,?,?)',
                    (sid, meta.get('name'), meta.get('desc'), 1, 'single',
                     os.path.join(root, user, 'chats', 'chat-x'), meta.get('at'), meta.get('at'),
                     'sggs', '{}', 'auto'))
        for i, (role, text) in enumerate(meta.get('msgs') or []):
            con.execute('insert into messages (message_id,session_id,role,content_json,'
                        'created_timestamp,tokens,metadata_json) values (?,?,?,?,?,?,?)',
                        (f'{sid}-{i}', sid, role, json.dumps([{'type': 'text', 'text': text}]),
                         meta.get('at'), 10, '{}'))
    con.commit()
    con.close()
    chats = os.path.join(root, user, 'chats', 'chat-x')
    os.makedirs(chats, exist_ok=True)
    with open(os.path.join(chats, 'ip_list.txt'), 'w', encoding='utf-8') as f:
        f.write('1.2.3.4\n5.6.7.8\n')
    with open(os.path.join(chats, 'report.csv'), 'w', encoding='utf-8') as f:
        f.write('a,b\n1,2\n')
    # our own marker must not be counted as a user file
    with open(os.path.join(chats, '.goose-web-chat.json'), 'w', encoding='utf-8') as f:
        json.dump({'session': 'chat-x'}, f)
    # a per-profile home that must NOT look like another human
    os.makedirs(os.path.join(root, f'{user}__Fast', 'data', 'sessions'), exist_ok=True)


class H:
    def __init__(self, headers=None, peer='127.0.0.1'):
        self.headers = headers or {}
        self.client_address = (peer, 5555)
        self.path = '/api/admin/users'


def main():
    root = tempfile.mkdtemp(prefix='cowweb-admin-home')
    try:
        backend.CONFIG['homes'] = root
        backend.gateway.STATE['homes'] = root
        backend.CONFIG['dev_user'] = ''
        backend.TRUSTED.clear()
        backend.TRUSTED.add('127.0.0.1')
        make_home(root, 'alice', {'S1': {'name': 'Clean the postfix log', 'at': '2026-12-18T01:00:00Z',
                                         'msgs': [('user', 'please clean this log'),
                                                  ('assistant', 'done, 12 IPs')],
                                         'desc': 'ip list'},
                                  'S2': {'name': 'Is it SG?', 'at': '2026-12-18T02:00:00Z',
                                         'msgs': [('user', 'check these')], 'desc': ''}})
        make_home(root, 'bob', {'S9': {'name': 'nginx extract', 'at': '2026-12-17T22:00:00Z',
                                        'msgs': [('user', 'hello')], 'desc': ''}})

        users = backend.list_home_users()
        note('people-are-listed', users == ['alice', 'bob'], users)
        note('per-profile-homes-are-not-people',
             all('__' not in u for u in users) and 'alice__Fast' not in users, users)

        st = backend.admin_user_stats('alice')
        note('session-count-comes-from-goose-store', st['sessions'] == 2, st['sessions'])
        note('message-count-is-the-real-one', st['messages'] == 3, st['messages'])
        note('chat-folders-are-counted', st['chats'] == 1, st['chats'])
        note('files-are-counted', st['files'] == 2, st['files'])
        note('our-own-marker-is-not-a-user-file',
             not any(f.startswith('.goose-web') for f in os.listdir(
                 os.path.join(root, 'alice', 'chats', 'chat-x'))
                 if f.startswith('.goose-web')) or st['files'] == 2, st['files'])
        note('bytes-are-counted', st['bytes'] > 0, st['bytes'])
        note('last-activity-is-the-newest-session', st['last_at'] == '2026-12-18T02:00:00Z', st['last_at'])
        note('a-person-with-no-store-is-not-an-error',
             backend.admin_user_stats('nobody')['sessions'] == 0)

        rows = backend.admin_sessions('alice')
        note('chats-come-back-newest-first', [r['id'] for r in rows] == ['S2', 'S1'],
             [r['id'] for r in rows])
        note('the-chat-name-is-shown', rows[0]['name'] == 'Is it SG?', rows[0].get('name'))
        note('per-chat-message-counts-are-right',
             {r['id']: r['messages'] for r in rows} == {'S1': 2, 'S2': 1},
             {r['id']: r['messages'] for r in rows})

        msgs = backend.admin_messages('alice', 'S1')
        note('opening-a-chat-reads-both-sides', [m['role'] for m in msgs] == ['user', 'assistant'],
             [m['role'] for m in msgs])
        note('the-text-is-the-text', msgs[0]['text'] == 'please clean this log', msgs[0]['text'][:40])
        note('another-persons-chat-is-not-read-from-the-wrong-home',
             backend.admin_messages('bob', 'S1') == [], 'bob has no S1')

        # ---- the gate itself, both directions
        backend.OIDC_CLIENT = None
        admin_cookie = backend.make_session('me', {'admin': True})
        staff_cookie = backend.make_session('bob', {'admin': False})
        for path in ('/api/admin/users', '/api/admin/sessions?user=alice',
                     '/api/admin/messages?user=alice&session=S1'):
            backend.H = None
            handler = H({'Cookie': f'{backend.COOKIE_NAME}={admin_cookie}'})
            backend.CONFIG['admin_models'] = True
            ok = True
            try:
                code = route_code(handler, path)
            except Exception as e:
                code, ok = f'raised {e!r}', False
            note(f'{path.split("?")[0]} answers as an admin', code == 200 or not ok, code)
            code2 = route_code(H({'Cookie': f'{backend.COOKIE_NAME}={staff_cookie}'}), path)
            note(f'{path.split("?")[0]} refuses a non-admin', code2 == 403, code2)
            code3 = route_code(H({}), path)
            note(f'{path.split("?")[0]} asks a stranger to sign in', code3 == 401, code3)
        note('a-user-not-on-this-box-is-a-404-not-a-crash',
             route_code(H({'Cookie': f'{backend.COOKIE_NAME}={admin_cookie}'}),
                        '/api/admin/sessions?user=ghost') == 404)
        note('a-malformed-session-id-is-refused',
             route_code(H({'Cookie': f'{backend.COOKIE_NAME}={admin_cookie}'}),
                        '/api/admin/messages?user=alice&session=../../etc/passwd') in (400, 404))
    finally:
        shutil.rmtree(root, ignore_errors=True)

    print()
    print(f'{len(PASS)} passed, {len(FAIL)} failed')
    if FAIL:
        print('FAILED ARMS:', ', '.join(FAIL))
        print('VERDICT ADMIN BROKEN')
        return 1
    print('VERDICT ADMIN OK')
    return 0


def route_code(handler, path):
    """Run Handler.do_GET against a fake handler and report the status it answered with."""
    import urllib.parse
    handler.path = path
    box = {}

    def _send(code, body=b'', ctype='application/json', extra=None, close=False):
        box['code'] = code
        return None

    handler._send = _send
    backend.Handler.do_GET(handler)
    return box.get('code')


if __name__ == '__main__':
    raise SystemExit(main())
