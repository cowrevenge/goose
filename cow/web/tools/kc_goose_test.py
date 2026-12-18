"""Create the goose-test key (and a test principal) in the sggs realm - idempotent, prints no secrets.

His instruction: 'begin keycloak session integration.. one Goose-test key, one admin key (me)' then
'use goose test key where appropriate instead of admin key'. So this makes the NON-admin identity real:

  client  goose-test   confidential, standard flow ON (a browser can log in with it), PKCE S256,
                       service account ON (so a script can mint its own token for controls),
                       redirect http://10.0.0.93/* and http://127.0.0.1:3280/* (local proving),
                       group membership mapped into the token so the app can read 'llm-users'.
  user    goose-test   a realm user in group llm-users with a password we set here, so the browser
                       control can complete a real Keycloak login instead of trusting my word.

The admin key (goose-admin, master, client_credentials) is used ONLY to call the admin API and is never
printed; from here on, anything that needs a token for the app itself uses goose-test. Secrets go to
keycloak-goose-test.txt locally and to the box env file, never to stdout.
"""
import json
import os
import re
import secrets
import string
import sys
import urllib.error
import urllib.parse
import urllib.request

ADMIN_FILE = r"C:\Users\Owner\Downloads\keycloak-goose-admin.txt"
OUT_FILE = r"C:\Users\Owner\Downloads\keycloak-goose-test.txt"
BOX = 'opsadmin@10.0.0.93'
REALM = 'sggs'
CLIENT = 'goose-test'
USER = 'goose-test'
GROUP = 'llm-users'
ORIGINS = ['http://10.0.0.93', 'http://10.0.0.93:3280', 'http://127.0.0.1:3280']
REDIRECTS = ['http://10.0.0.93/*', 'http://10.0.0.93:3280/*', 'http://127.0.0.1:3280/*']
SECRETISH = re.compile(r"secret|token|password|credential", re.I)


def redact(o):
    if isinstance(o, dict):
        return {k: (f'<{len(str(v))} chars>' if SECRETISH.search(str(k)) else redact(v)) for k, v in o.items()}
    if isinstance(o, list):
        return [redact(x) for x in o][:20]
    return o


def load_admin():
    cfg = {}
    for line in open(ADMIN_FILE, encoding='utf-8', errors='replace'):
        s = line.strip()
        if not s or ':' not in s:
            continue
        k, v = s.split(':', 1)
        k = k.strip().lower().replace(' ', '_')
        v = v.strip()
        if k in ('base_url', 'token_url', 'client_id', 'client_secret', 'grant_type'):
            cfg[k] = v
    for need in ('base_url', 'client_id', 'client_secret'):
        if need not in cfg:
            sys.exit(f'FATAL: {need} missing from {ADMIN_FILE}')
    cfg.setdefault('token_url', cfg['base_url'].rstrip('/') + '/realms/master/protocol/openid-connect/token')
    cfg.setdefault('grant_type', 'client_credentials')
    return cfg


CFG = load_admin()
BASE = CFG['base_url'].rstrip('/')


def token():
    data = urllib.parse.urlencode({'client_id': CFG['client_id'], 'client_secret': CFG['client_secret'],
                                   'grant_type': CFG['grant_type']}).encode()
    req = urllib.request.Request(CFG['token_url'], data=data,
                                 headers={'Content-Type': 'application/x-www-form-urlencoded'})
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.loads(r.read().decode())['access_token']


def call(method, path, body=None):
    req = urllib.request.Request(BASE + path,
                                 data=json.dumps(body).encode() if body is not None else None,
                                 method=method,
                                 headers={'Authorization': 'Bearer ' + token(),
                                          'Content-Type': 'application/json',
                                          'Accept': 'application/json'})
    try:
        with urllib.request.urlopen(req, timeout=40) as r:
            raw = r.read().decode() or 'null'
            return r.status, (json.loads(raw) if raw != 'null' else None)
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode()[:400]


def password():
    a = string.ascii_letters + string.digits
    return ''.join(secrets.choice(a) for _ in range(18)) + 'A1!'


def main():
    print('keycloak', BASE, 'realm', REALM)
    # 1. the client, idempotently
    c, found = call('GET', f'/admin/realms/{REALM}/clients?clientId={CLIENT}')
    existing = (found or [None])[0] if isinstance(found, list) and found else None
    spec = {
        'clientId': CLIENT, 'name': 'goose team web (test key)', 'enabled': True,
        'protocol': 'openid-connect', 'publicClient': False,
        'standardFlowEnabled': True, 'implicitFlowEnabled': False,
        'directAccessGrantsEnabled': True, 'serviceAccountsEnabled': True,
        'fullScopeAllowed': False, 'clientAuthenticatorType': 'client-secret',
        'redirectUris': REDIRECTS, 'webOrigins': ORIGINS,
        'baseUrl': 'http://10.0.0.93/',
        'attributes': {'pkceMethod': 'S256', 'use.jwks.url': 'false'},
    }
    if existing:
        print('client exists, updating')
        spec['id'] = existing['id']
        st, body = call('PUT', f'/admin/realms/{REALM}/clients/{existing["id"]}', spec)
        print('  PUT', st)
        uuid = existing['id']
    else:
        st, body = call('POST', f'/admin/realms/{REALM}/clients', spec)
        print('  POST', st, str(body)[:120])
        c, found = call('GET', f'/admin/realms/{REALM}/clients?clientId={CLIENT}')
        if not (isinstance(found, list) and found):
            sys.exit('FATAL: created the client but cannot read it back')
        uuid = found[0]['id']

    # verify by reading it back - a 201 is not evidence
    c, back = call('GET', f'/admin/realms/{REALM}/clients/{uuid}')
    ok = c == 200 and back and back.get('clientId') == CLIENT and back.get('standardFlowEnabled') \
        and back.get('serviceAccountsEnabled')
    print('read-back', c, json.dumps(redact({k: (back or {}).get(k) for k in (
        'clientId', 'enabled', 'standardFlowEnabled', 'serviceAccountsEnabled',
        'redirectUris', 'webOrigins', 'publicClient')})))
    if not ok:
        sys.exit('FATAL: the client did not come back as specified')

    # 2. its secret, written to a file (never printed)
    c, sec = call('GET', f'/admin/realms/{REALM}/clients/{uuid}/client-secret')
    client_secret = (sec or {}).get('value') or ''
    if c != 200 or not client_secret:
        sys.exit(f'FATAL: could not read the client secret (HTTP {c})')

    # 3. group membership -> token claim, so the app can gate on llm-users
    c, mappers = call('GET', f'/admin/realms/{REALM}/clients/{uuid}/protocol-mappers/models')
    names = {m.get('name') for m in (mappers or [])}
    if 'groups' not in names:
        st, _b = call('POST', f'/admin/realms/{REALM}/clients/{uuid}/protocol-mappers/models', {
            'name': 'groups', 'protocol': 'openid-connect',
            'protocolMapper': 'oidc-group-membership-mapper',
            'config': {'full.path': 'false', '.id': 'group-membership-mapper',
                       'claim.name': 'groups', 'access.token.claim': 'true',
                       'id.token.claim': 'true', 'userinfo.token.claim': 'true'}})
        print('  groups mapper', st)
    c, mappers = call('GET', f'/admin/realms/{REALM}/clients/{uuid}/protocol-mappers/models')
    print('  mappers:', [m.get('protocolMapper') for m in (mappers or [])])

    # 4. a realm user so a browser can complete a REAL login
    c, u = call('GET', f'/admin/realms/{REALM}/users?username={USER}&exact=true')
    pw = password()
    if isinstance(u, list) and u:
        uid = u[0]['id']
        print('user exists', uid[:8])
    else:
        st, body = call('POST', f'/admin/realms/{REALM}/users', {
            'username': USER, 'enabled': True, 'email': 'goose-test@sg.gs',
            'emailVerified': True, 'firstName': 'Goose', 'lastName': 'Test'})
        print('  user POST', st, str(body)[:100])
        c, u = call('GET', f'/admin/realms/{REALM}/users?username={USER}&exact=true')
        if not (isinstance(u, list) and u):
            sys.exit('FATAL: user not readable back')
        uid = u[0]['id']
    st, _b = call('PUT', f'/admin/realms/{REALM}/users/{uid}/reset-password',
                  {'type': 'password', 'value': pw, 'temporary': False})
    print('  password set', st)
    c, g = call('GET', f'/admin/realms/{REALM}/groups?search={GROUP}')
    gid = (g or [{}])[0].get('id') if isinstance(g, list) and g else None
    if gid:
        c, mine = call('GET', f'/admin/realms/{REALM}/users/{uid}/groups')
        if not any(x.get('id') == gid for x in (mine or [])):
            st, _b = call('POST', f'/admin/realms/{REALM}/users/{uid}/groups/{gid}', {})
            print('  group join', st)
        c, mine = call('GET', f'/admin/realms/{REALM}/users/{uid}/groups')
        print('  groups:', [x.get('name') for x in (mine or [])])
    else:
        print('  WARNING: group', GROUP, 'not found')

    lines = [f'base_url: {BASE}',
             f'realm: {REALM}',
             f'client_id: {CLIENT}',
             f'client_secret: {client_secret}',
             f'token_url: {BASE}/realms/{REALM}/protocol/openid-connect/token',
             f'authorization_url: {BASE}/realms/{REALM}/protocol/openid-connect/auth',
             f'introspection_url: {BASE}/realms/{REALM}/protocol/openid-connect/token/introspect',
             f'end_session_url: {BASE}/realms/{REALM}/protocol/openid-connect/logout',
             f'user: {USER}',
             f'password: {pw}',
             f'group: {GROUP}']
    with open(OUT_FILE, 'w', encoding='utf-8') as fh:
        fh.write('\n'.join(lines) + '\n')
    os.chmod(OUT_FILE, 0o600)
    print('\nwrote', OUT_FILE, '(never printed; contains the secret and the test password)')

    # 5. prove the key works by MINTING a token with it (service account)
    data = urllib.parse.urlencode({'client_id': CLIENT, 'client_secret': client_secret,
                                   'grant_type': 'client_credentials'}).encode()
    req = urllib.request.Request(f'{BASE}/realms/{REALM}/protocol/openid-connect/token',
                                 data=data, headers={'Content-Type': 'application/x-www-form-urlencoded'})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            t = json.loads(r.read().decode())
        print('TOKEN OK: expires_in', t.get('expires_in'), 'scope', str(t.get('scope'))[:60],
              'token len', len(t.get('access_token') or ''))
    except Exception as e:
        print('FATAL: the goose-test key cannot mint a token:', repr(e)[:200])
        return 1
    print('\nVERDICT GOOSE-TEST KEY READY')
    return 0


if __name__ == '__main__':
    sys.exit(main())
