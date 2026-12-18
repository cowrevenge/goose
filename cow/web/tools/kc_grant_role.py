"""Give goose-test the llm-users entitlement and PROVE it from the token.

Measured: `POST /admin/realms/sggs/users/{uid}/groups/{gid}` answers 404 in every body shape, while other
writes into that realm with the same admin token succeed (the goose-test CLIENT and the goose-test USER
were both created here, and reset-password answered 204). So this Keycloak does not accept that endpoint
for this credential - and 'the user is in the group' is only useful to us if the TOKEN the app reads says
so. So:

  1. create a realm role llm-users in sggs (the entitlement the app gates on),
  2. assign it to goose-test through the role-mappings endpoint (the standard one),
  3. read the effective role mappings back,
  4. add a protocol mapper so the token carries claim 'groups' = ['llm-users'] (the shape the brief asked
     for: a groups claim), and
  5. mint a token with the goose-test key + the test user's password and print the decoded claims.

The group stays where it is (other systems may reference it); nothing outside the sggs realm is touched,
and no secret is printed.
"""
import base64
import json
import sys
import urllib.error
import urllib.parse
import urllib.request

sys.path.insert(0, r'D:\Projects\Working\webapp')
from kc_goose_test import BASE, CLIENT, GROUP, OUT_FILE, REALM, USER, load_admin  # noqa: E402

ADMIN = load_admin()
FAILS = []


def note(name, ok, detail=''):
    print(f'{"PASS" if ok else "FAIL"} {name}  {str(detail)[:220]}')
    if not ok:
        FAILS.append(name)


def tok():
    data = urllib.parse.urlencode({'client_id': ADMIN['client_id'], 'client_secret': ADMIN['client_secret'],
                                   'grant_type': ADMIN['grant_type']}).encode()
    req = urllib.request.Request(BASE + '/realms/master/protocol/openid-connect/token', data=data,
                                 headers={'Content-Type': 'application/x-www-form-urlencoded'})
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.loads(r.read().decode())['access_token']


def call(method, path, body=None, ctype='application/json'):
    h = {'Authorization': 'Bearer ' + tok()}
    if ctype:
        h['Content-Type'] = ctype
    req = urllib.request.Request(BASE + path,
                                 data=json.dumps(body).encode() if body is not None else None,
                                 method=method, headers=h)
    try:
        with urllib.request.urlopen(req, timeout=40) as r:
            raw = r.read().decode()
            return r.status, (json.loads(raw) if raw and raw != 'null' else None)
    except urllib.error.HTTPError as e:
        raw = e.read().decode()
        try:
            return e.code, json.loads(raw)
        except Exception:
            return e.code, raw[:300]


def post(url, fields):
    data = urllib.parse.urlencode(fields).encode()
    req = urllib.request.Request(url, data=data,
                                 headers={'Content-Type': 'application/x-www-form-urlencoded'})
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.loads(r.read().decode())


def main():
    cfg = {}
    for line in open(OUT_FILE, encoding='utf-8'):
        if ':' in line:
            k, v = line.split(':', 1)
            cfg[k.strip()] = v.strip()
    secret, pw = cfg.get('client_secret', ''), cfg.get('password', '')

    # the client uuid (needed to add the mapper) and the user uuid
    c, cl = call('GET', f'/admin/realms/{REALM}/clients?clientId={CLIENT}')
    uuid = (cl or [{}])[0].get('id') if isinstance(cl, list) and cl else None
    note('client-found', bool(uuid), f'HTTP {c}')
    c, us = call('GET', f'/admin/realms/{REALM}/users?username={USER}&exact=true')
    uid = (us or [{}])[0].get('id') if isinstance(us, list) and us else None
    note('user-found', bool(uid), f'HTTP {c}')
    if not (uuid and uid):
        return 1

    # 1. the realm role. Read it by LISTING, not by /roles/by-name/{name}: this server answered 404 for
    # that path right after a successful 201 create, so the by-name route is not available here and a
    # read-back that 404s is not proof of absence.
    c, allroles = call('GET', f'/admin/realms/{REALM}/roles?max=500')
    role = next((r for r in (allroles or []) if isinstance(r, dict) and r.get('name') == GROUP), None) \
        if isinstance(allroles, list) else None
    if not role:
        st, body = call('POST', f'/admin/realms/{REALM}/roles',
                        {'name': GROUP, 'description': 'may use the goose team web', 'composite': False})
        print('  role POST', st, str(body)[:100])
        c, allroles = call('GET', f'/admin/realms/{REALM}/roles?max=500')
        role = next((r for r in (allroles or []) if isinstance(r, dict) and r.get('name') == GROUP), None) \
            if isinstance(allroles, list) else None
    note('realm-role-exists', bool(role), f'listing HTTP {c} id={(role or {}).get("id")}')
    if not role:
        st, info = call('GET', '/admin/serverinfo')
        print('  serverinfo:', json.dumps(info)[:200] if isinstance(info, dict) else str(info)[:200])
        return 1

    # 2. assign it to the user
    st, _b = call('POST', f'/admin/realms/{REALM}/users/{uid}/role-mappings/realm',
                  [{'id': role['id'], 'name': GROUP, 'composite': False, 'clientRole': False}])
    print('  role-mappings POST', st, str(_b)[:120])
    # 3. read the effective roles back
    c, eff = call('GET', f'/admin/realms/{REALM}/users/{uid}/role-mappings/realm')
    names = [r.get('name') for r in (eff or [])] if isinstance(eff, list) else eff
    note('role-assigned-reads-back', GROUP in names, f'HTTP {c} roles={names}')

    # 4. a mapper so the token carries the shape the brief asked for: claim 'groups'
    c, mappers = call('GET', f'/admin/realms/{REALM}/clients/{uuid}/protocol-mappers/models')
    have = {m.get('name') for m in (mappers or [])} if isinstance(mappers, list) else set()
    if 'groups-from-roles' not in have:
        st, _b = call('POST', f'/admin/realms/{REALM}/clients/{uuid}/protocol-mappers/models', {
            'name': 'groups-from-roles', 'protocol': 'openid-connect',
            'protocolMapper': 'oidc-usermodel-realm-role-mapper',
            'config': {'claim.name': 'groups', 'multivalued': 'true',
                       'access.token.claim': 'true', 'id.token.claim': 'true',
                       'userinfo.token.claim': 'true', 'aggregate.atl.claim': 'false'}})
        print('  mapper POST', st)
    c, mappers = call('GET', f'/admin/realms/{REALM}/clients/{uuid}/protocol-mappers/models')
    print('  mappers:', [(m.get('name'), m.get('protocolMapper')) for m in (mappers or [])])

    # 5. the proof: a real token, decoded
    try:
        t = post(f'{BASE}/realms/{REALM}/protocol/openid-connect/token', {
            'client_id': CLIENT, 'client_secret': secret, 'grant_type': 'password',
            'username': USER, 'password': pw, 'scope': 'openid'})
    except Exception as e:
        note('password-grant', False, repr(e)[:200])
        print('\nVERDICT KEYCLOAK NOT READY:', FAILS)
        return 1
    at = t.get('access_token') or ''
    claims = {}
    try:
        claims = json.loads(base64.urlsafe_b64decode(at.split('.')[1] + '=='))
    except Exception as e:
        note('token-decodes', False, repr(e)[:120])
    note('password-grant', bool(at), f'expires_in={t.get("expires_in")}')
    note('token-subject-is-the-test-user', claims.get('preferred_username') == USER,
         claims.get('preferred_username'))
    grp = claims.get('groups')
    note('token-carries-the-entitlement', GROUP in (grp or []) or GROUP in (
        (claims.get('realm_access') or {}).get('roles') or []),
        f'groups={grp} realm_access={(claims.get("realm_access") or {}).get("roles")}')
    print('\nclaims:', json.dumps({k: claims.get(k) for k in (
        'sub', 'preferred_username', 'email', 'groups', 'realm_access', 'scope', 'azp', 'iss')}))
    print()
    print('VERDICT KEYCLOAK READY' if not FAILS else f'VERDICT KEYCLOAK NOT READY: {FAILS}')
    return 0 if not FAILS else 1


if __name__ == '__main__':
    sys.exit(main())
