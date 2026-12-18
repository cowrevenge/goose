"""Which password-set endpoint does THIS Keycloak accept? Measured, not guessed.

reset-password said 'Cannot parse the JSON', which means the route exists and my payload shape is
wrong (an array vs a single credentialRepresentation), so print the version and try the shapes.
"""
import json
import secrets
import urllib.error
import urllib.parse
import urllib.request

ADMIN_FILE = r'C:\Users\Owner\Downloads\keycloak-goose-admin.txt'
REALM = 'sggs'


def load(path):
    d = {}
    for line in open(path, encoding='utf-8'):
        line = line.strip()
        if not line or line.startswith('#') or ':' not in line:
            continue
        k, _, v = line.partition(':')
        key = k.strip().lower().replace(' ', '_')
        if key.startswith('keycloak'):
            continue
        d[key] = v.strip()
    return d


def req(url, method='GET', data=None, token=None, form=None):
    body = None
    headers = {}
    if form is not None:
        body = urllib.parse.urlencode(form).encode()
        headers['Content-Type'] = 'application/x-www-form-urlencoded'
    elif data is not None:
        body = json.dumps(data).encode()
        headers['Content-Type'] = 'application/json'
    if token:
        headers['Authorization'] = 'Bearer ' + token
    r = urllib.request.Request(url, data=body, headers=headers, method=method)
    try:
        with urllib.request.urlopen(r, timeout=25) as resp:
            # NEVER slice before json.loads: a truncated token is a JSONDecodeError that looks like a
            # server failure (this exact bug cost me a round in kc_join_debug and again here).
            return resp.status, (resp.read().decode() or '')
    except urllib.error.HTTPError as e:
        return e.code, (e.read() or b'').decode('utf-8', 'replace')
    except Exception as e:
        return 0, f'{type(e).__name__}: {e}'


admin = load(ADMIN_FILE)
BASE = admin['base_url']
_, tok = req(admin['token_url'], 'POST', form={'client_id': admin['client_id'],
                                               'client_secret': admin['client_secret'],
                                               'grant_type': 'client_credentials'})
TK = json.loads(tok)['access_token']
A = f'{BASE}/admin/realms/{REALM}'
st, v = req(f'{BASE}/admin/serverinfo', token=TK)
try:
    print('version', json.loads(v).get('systemInfo', {}).get('version'))
except Exception:
    print('serverinfo', st, v[:120])

st, users = req(f'{A}/users?username=staff01', token=TK)
uid = json.loads(users)[0]['id']
print('staff01 uid', uid)
pw = secrets.token_urlsafe(15)

for label, method, path, data in (
        ('reset-password [array]', 'PUT', f'/users/{uid}/reset-password',
         [{'type': 'password', 'value': pw, 'temporary': False}]),
        ('reset-password {credential:..}', 'PUT', f'/users/{uid}/reset-password',
         {'credential': {'type': 'password', 'value': pw, 'temporary': False}}),
        ('reset-password single obj', 'PUT', f'/users/{uid}/reset-password',
         {'type': 'password', 'value': pw, 'temporary': False}),
        ('credentials PUT [array]', 'PUT', f'/users/{uid}/credentials',
         [{'type': 'password', 'value': pw, 'temporary': False}]),
        ('user PUT with credentials', 'PUT', f'/users/{uid}',
         {'username': 'staff01', 'enabled': True,
          'credentials': [{'type': 'password', 'value': pw, 'temporary': False}]}),
):
    st, body = req(A + path, method, token=TK, data=data)
    print(f'{label:30s} -> {st} {body[:90]}')
    if st in (200, 204):
        break

# prove it by logging in with the goose-test client
tfile = load(r'C:\Users\Owner\Downloads\keycloak-goose-test.txt')
test = load(r'C:\Users\Owner\Downloads\keycloak-goose-test.txt')
st, body = req(test['token_url'], 'POST', form={'client_id': test['client_id'],
                                                'client_secret': test['client_secret'],
                                                'grant_type': 'password', 'username': 'staff01',
                                                'password': pw, 'scope': 'openid'})
print('staff01 password grant ->', st, 'TOKEN' if st == 200 else body[:140])
print('NEW_PASSWORD', pw)
