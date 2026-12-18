"""The four attach arms that broke: reproduce them with the control's own cookie and show the status.

The run says `attach-uploads-the-file-to-the-box ... visible in /api/files: {}` - an empty dict is what
`.get('files', {})` returns when the call was a 401, so the suspicion is the cookie, not the upload.
Ask the routes directly and print status + body.
"""
import json
import sys
import urllib.request

WEB = r'C:\goose-src\cow\web'
sys.path.insert(0, WEB)
import prove_sso as PS     # noqa: E402

base = 'http://10.0.0.93'
staff = PS.load(PS.STAFF_CRED)
user = staff.get('user_staff01') or staff.get('user')
pw = staff.get(f'password_{user}') or staff.get('password')
ck = PS.login_cookie(base, user, pw)
print('cookie len', len(ck or ''))


def call(path, body=None, method='GET', extra=None):
    h = {'Cookie': f'cowweb_session={ck}', 'Content-Type': 'application/json'}
    h.update(extra or {})
    req = urllib.request.Request(base + path, headers=h, method=method,
                                 data=json.dumps(body).encode() if body is not None else None)
    try:
        with urllib.request.urlopen(req, timeout=45) as r:
            raw = r.read().decode('utf-8', 'replace')
            return r.status, raw[:300]
    except urllib.error.HTTPError as e:
        return e.code, (e.read() or b'').decode('utf-8', 'replace')[:300]
    except Exception as e:
        return 0, f'{type(e).__name__}: {e}'


print('GET  /api/files            ->', call('/api/files'))
st, sess = call('/api/sessions', {'profile': 'Fast'}, 'POST')
print('POST /api/sessions         ->', st, sess[:120])
sid = json.loads(sess).get('session_id')
print('GET  /api/files?session=   ->', call(f'/api/files?session={sid}'))
import base64
b64 = base64.b64encode('proof text\n'.encode()).decode()
print('POST /api/attachments      ->',
      call('/api/attachments', {'name': 'boxproof.txt', 'content_base64': b64, 'session': sid}, 'POST'))
print('POST /api/attachments txt  ->',
      call('/api/attachments', {'name': 'boxproof2.txt', 'text': 'hello from the probe', 'session': sid}, 'POST'))
print('GET  /api/files?session=   ->', call(f'/api/files?session={sid}'))
print('GET  /api/web-config       ->', call('/api/web-config'))
print('GET  /api/profiles         ->', call('/api/profiles')[0])
print('GET  /api/admin/users      ->', call('/api/admin/users')[0], '(403 expected for staff01)')
