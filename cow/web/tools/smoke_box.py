"""Does a chat still work end-to-end right now? One POST, one prompt, one DELETE, one look.

The 12-minute control is for shipping a round; this is the 20-second 'did the box survive what I just did
to it' check, which is what I need after clearing every session and restarting both services. It uses the
backend's own routes (the same ones prove_files_api drives) and fails loudly with the status + body.
"""
import json
import sys
import time
import urllib.parse
import urllib.request

BASE = 'http://10.0.0.93'
USER = 'staff01'


def call(path, method='GET', body=None, timeout=240):
    h = {'Accept': 'application/json', 'X-Auth-Request-User': USER}
    data = json.dumps(body).encode() if body is not None else None
    if data:
        h['Content-Type'] = 'application/json'
    req = urllib.request.Request(BASE + path, method=method, headers=h, data=data)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, r.read().decode('utf-8', 'replace')
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode('utf-8', 'replace')[:200]
    except Exception as e:
        return 'ERR', repr(e)[:200]


def main():
    fails = []

    def note(name, ok, detail=''):
        print(f'{"PASS" if ok else "FAIL"} {name}  {str(detail)[:150]}')
        if not ok:
            fails.append(name)

    c, raw = call('/api/sessions', 'POST', {'profile': 'Fast'})
    sid = ''
    try:
        sid = json.loads(raw).get('session_id', '')
    except Exception:
        pass
    print(f'SID={sid}')
    note('session-created', c == 200 and bool(sid), f'{c} {raw[:90]}')
    if sid:
        c, raw = call(f'/api/sessions/{urllib.parse.quote(sid)}/prompt', 'POST',
                      {'text': 'Reply with the single word SMOKEOK and nothing else.'})
        note('prompt-accepted', c == 200, f'{c} {raw[:90]}')
        seen = ''
        for _ in range(40):
            time.sleep(3)
            c, raw = call(f'/api/sessions/{urllib.parse.quote(sid)}/messages')
            if 'SMOKEOK' in (raw or ''):
                seen = 'SMOKEOK'
                break
        note('reply-came-back', seen == 'SMOKEOK', f'looked in /api/sessions/<id>/messages')
        c, raw = call(f'/api/sessions/{urllib.parse.quote(sid)}', 'DELETE')
        note('chat-deleted', c == 200, f'{c} {raw[:120]}')
    c, raw = call('/healthz')
    note('healthz', c == 200, raw[:60])
    print()
    print('VERDICT BOX SMOKE OK' if not fails else f'VERDICT BOX SMOKE BROKEN: {fails}')
    return 0 if not fails else 1


if __name__ == '__main__':
    sys.exit(main())
