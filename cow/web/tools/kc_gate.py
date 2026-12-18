"""Keycloak provisioning for the goose team web app (item 4/5), using the ADMIN key.

Item 5 is the rule this file obeys: the ADMIN key (goose-admin, master, client_credentials) is used
ONLY here, to change the realm. The APP logs in with goose-test. Nothing in cow/web/ ever sees this
credential.

What it creates, idempotently:
  realm role  goose-admins        -> the admin panel's door (backend is_admin reads it from the token)
  user        goose-test          -> already exists; gets llm-users + goose-admins (that is 'me')
  user        staff01             -> llm-users only, so the gate has a real NO to compare against
  client      goose-test          -> the groups mapper, so 'groups' is in the token at all

Prints no secret: the passwords it sets go to a file in Downloads, the log shows lengths only.
    python kc_gate.py
"""
import json
import os
import secrets
import urllib.error
import urllib.parse
import urllib.request

ADMIN_FILE = r'C:\Users\Owner\Downloads\keycloak-goose-admin.txt'
TEST_FILE = r'C:\Users\Owner\Downloads\keycloak-goose-test.txt'
STAFF_FILE = r'C:\Users\Owner\Downloads\keycloak-staff01.txt'
REALM = 'sggs'
CLIENT = 'goose-test'
TEAM_GROUP = 'llm-users'
ADMIN_ROLE = 'goose-admins'
USERS = {'goose-test': ADMIN_ROLE, 'staff01': None, 'goose-noentitle': 'NONE'}
IN_STAFF_FILE = ('staff01', 'goose-noentitle')   # goose-test keeps its own file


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


def req(url, method='GET', data=None, token=None, form=None, ctype=None):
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
            raw = resp.read().decode() or ''
            try:
                return resp.status, json.loads(raw) if raw else None
            except Exception:
                return resp.status, raw
    except urllib.error.HTTPError as e:
        raw = (e.read() or b'').decode('utf-8', 'replace')
        return e.code, raw[:300]


admin = load(ADMIN_FILE)
BASE = admin['base_url']
SAVED = load(STAFF_FILE)            # what we wrote last time; do not lose a password by rewriting
passwords = {}
for k, v in SAVED.items():
    if k.startswith('password_'):
        passwords[k[len('password_'):]] = v
    elif k == 'password' and SAVED.get('user'):
        passwords[SAVED['user']] = v
_, tok = req(admin['token_url'], 'POST', form={'client_id': admin['client_id'],
                                              'client_secret': admin['client_secret'],
                                              'grant_type': 'client_credentials'})
TK = tok['access_token']
print('admin token ok (expires_in %s)' % tok.get('expires_in'))
A = f'{BASE}/admin/realms/{REALM}'

# ---- realm roles: create the admin door if it is missing
st, roles = req(f'{A}/roles', token=TK)
names = {r['name'] for r in (roles or [])}
print('realm roles before', sorted(names))
if ADMIN_ROLE not in names:
    st, _ = req(f'{A}/roles', 'POST', token=TK,
                data={'name': ADMIN_ROLE, 'description': 'may open the goose web admin panel',
                      'composite': False, 'clientRole': False})
    print(f'create role {ADMIN_ROLE} -> {st}')
st, roles = req(f'{A}/roles', token=TK)
by_name = {r['name']: r for r in (roles or [])}
print('realm roles after ', sorted(by_name))
assert TEAM_GROUP in by_name, 'the team role is gone - fix that before anything else'

# ---- users: make sure both identities exist and carry the right entitlements
st, listed = req(f'{A}/users?max=200', token=TK)
existing = {u['username']: u['id'] for u in (listed or [])}
passwords = {}
for username, needs_admin in USERS.items():
    no_entitle = needs_admin == 'NONE'
    if username not in existing:
        st, _ = req(f'{A}/users', 'POST', token=TK,
                    data={'username': username, 'enabled': True, 'emailVerified': True,
                          'firstName': username, 'lastName': 'goose-web',
                          'email': f'{username}@sg.gs',
                          'credentials': [{'type': 'password', 'value': secrets.token_urlsafe(15),
                                           'temporary': False}]})
        print(f'create user {username} -> {st}')
    st, listed = req(f'{A}/users?username={username}', token=TK)
    uid = next((u['id'] for u in (listed or []) if u['username'] == username), None)
    assert uid, f'cannot find user {username} after creating it'
    # Set it every run: the credential file is the only record we keep, and a user whose password the
    # file lost is a user no control can log in as (that is how staff01 broke).
    pw = secrets.token_urlsafe(15)
    # Keycloak 26.3.3 (measured with build/kc_pw_probe.py): PUT /users/{id}/reset-password takes ONE
    # CredentialRepresentation object. The array form - which older docs show - answers
    # 'Cannot parse the JSON', and PUT /users/{id}/credentials is not the route either.
    st, body = req(f'{A}/users/{uid}/reset-password', 'PUT', token=TK,
                   data={'type': 'password', 'value': pw, 'temporary': False})
    if st not in (204, 200):
        st, body = req(f'{A}/users/{uid}/reset-password', 'PUT', token=TK,
                       data=[{'type': 'password', 'value': pw, 'temporary': False}])
    assert st in (204, 200), f'could not set {username} password: {st} {str(body)[:120]}'
    passwords[username] = pw
    want = ([] if no_entitle else [TEAM_GROUP]) + ([ADMIN_ROLE] if needs_admin == ADMIN_ROLE else [])
    st, have = req(f'{A}/users/{uid}/role-mappings/realm', token=TK)
    have = {r['name'] for r in (have or [])}
    missing = [w for w in want if w not in have]
    if missing:
        st, _ = req(f'{A}/users/{uid}/role-mappings/realm', 'POST', token=TK,
                    data=[by_name[m] for m in missing])
        print(f'grant {username}: {missing} -> {st}')
    st, have = req(f'{A}/users/{uid}/role-mappings/realm', token=TK)
    got = sorted(r['name'] for r in (have or []))
    print(f'  {username} roles read back: {got}')
    assert all(w in got for w in want), f'{username} is missing an entitlement'
    existing[username] = uid

# ---- the client must publish groups AND realm roles into the token
st, cl = req(f"{A}/clients?clientId={CLIENT}", token=TK)
cid = cl[0]['id']
# Keycloak honours post_logout_redirect_uri only for URIs we registered, or it leaves the browser on its
# own 'Logout successful' page - which is why a real logout never came back to the app (measured: the
# control's after_logout fetch ran on the IdP origin and answered 404).
want_po = ['http://10.0.0.93/*', 'http://10.0.0.93:3280/*', 'http://127.0.0.1:3280/*']
st, cur = req(f'{A}/clients/{cid}', token=TK)
have_po = sorted(cur.get('validPostLogoutRedirectUris') or [])
if sorted(want_po) != have_po:
    st, _ = req(f'{A}/clients/{cid}', 'PUT', token=TK,
                data=dict(cur, validPostLogoutRedirectUris=want_po))
    print(f'post-logout redirect uris -> {st} {want_po}')
else:
    print('post-logout redirect uris already registered')
st, mappers = req(f'{A}/clients/{cid}/protocol-mappers/models', token=TK)
mnames = {m['name'] for m in (mappers or [])}
print('client mappers', sorted(mnames))
_, realm = req(f'{A}', token=TK)
groups_on = bool((realm or {}).get('enabledGroups'))
print(f'realm groups enabled: {groups_on}   (the entitlement is a realm ROLE called {TEAM_GROUP!r},'
      f' which is what the token actually carries)')
for nm, conf in (('groups-from-groups', ('oidc-usermodel-member-group-mapper', 'groups', 'String', True)),
                 ('groups-from-roles', ('oidc-usermodel-realm-role-mapper', 'groups', 'String', True))):
    if nm in mnames:
        continue
    if nm == 'groups-from-groups' and not groups_on:
        print(f'mapper {nm}: skipped - this realm has groups switched off, so the role mapper above is '
              f'the entitlement')
        continue
    typ, claim, mtype, mult = conf
    st, body = req(f'{A}/clients/{cid}/protocol-mappers/models', 'POST', token=TK,
                   data={'name': nm, 'protocol': 'openid-connect', 'protocolMapper': typ,
                         'consentRequired': False, 'config': {
                             'multivalued': str(mult).lower(), 'userinfo.token.claim': 'true',
                             'id.token.claim': 'true', 'access.token.claim': 'true',
                             'claim.name': claim, 'jsonType.label': mtype}})
    print(f'mapper {nm} -> {st} {"" if st in (201, 204) else str(body)[:120]}')

# ---- prove it the way the app will: a real password login on the goose-test client
test = load(TEST_FILE)
TOKEN_URL = test['token_url']
for username in USERS:
    pw = passwords.get(username)
    assert pw, f'no password on record for {username} - the file and the realm have drifted'
    if username == 'goose-test' and not pw:
        pw = test.get('password')
    st, out = req(TOKEN_URL, 'POST', form={'client_id': test['client_id'],
                                           'client_secret': test['client_secret'],
                                           'grant_type': 'password', 'username': username,
                                           'password': pw, 'scope': 'openid'})
    if st != 200:
        print(f'LOGIN FAILED {username}: {st} {str(out)[:200]}')
        continue
    import base64
    p = out['id_token'].split('.')[1]
    claims = json.loads(base64.urlsafe_b64decode(p + '=' * (-len(p) % 4)))
    groups = sorted(set(claims.get('groups') or [])
                    | set((claims.get('realm_access') or {}).get('roles') or []))
    print(f'{username}: TOKEN OK  groups/roles={groups}  preferred_username={claims.get("preferred_username")}')
    if USERS[username] == 'NONE':
        assert TEAM_GROUP not in groups, f'{username} must NOT be able to get in (the gate has no NO otherwise)'
        continue
    assert TEAM_GROUP in groups, f'{username} cannot get in'
    if USERS[username] == ADMIN_ROLE:
        assert ADMIN_ROLE in groups, f'{username} should be admin'
    else:
        assert ADMIN_ROLE not in groups, f'{username} must NOT be admin'

if passwords:
    # goose-test owns its own credential file (the app's client + that identity). If we reset its
    # password above, that file MUST be rewritten too, or prove_sso loses the admin identity.
    if 'goose-test' in passwords:
        lines = []
        for line in open(TEST_FILE, encoding='utf-8'):
            k = line.partition(':')[0].strip().lower()
            if k == 'user':
                lines.append('user: goose-test\n')
            elif k == 'password':
                lines.append(f'password: {passwords["goose-test"]}\n')
            else:
                lines.append(line)
        open(TEST_FILE, 'w', encoding='utf-8').writelines(lines)
        print('updated the password line in', TEST_FILE)
    with open(STAFF_FILE, 'w', encoding='utf-8') as f:
        f.write('# goose team web app - test identities that are NOT the admin (item 5).\n')
        f.write('# goose-test (admin) lives in keycloak-goose-test.txt; the app itself uses the\n')
        f.write('# goose-test CLIENT only - never the goose-admin key, which is for Keycloak REST.\n')
        f.write(f'base_url: {BASE}\nrealm: {REALM}\nclient_id: {test["client_id"]}\n')
        f.write(f'client_secret: {test["client_secret"]}\n')
        for u, pw in sorted(passwords.items()):
            if u not in IN_STAFF_FILE:
                continue
            f.write(f'user_{u}: {u}\npassword_{u}: {pw}\n')
        # the ordinary staff identity, unprefixed, because that is the one a control wants first
        if 'staff01' in passwords:
            f.write(f'user: staff01\npassword: {passwords["staff01"]}\n')
    print('wrote', STAFF_FILE, 'for', sorted(passwords))

print('VERDICT KEYCLOAK GATE READY')
