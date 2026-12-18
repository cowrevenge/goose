"""Attach the built-in CLIENT SCOPES to goose-test, then prove the token carries the entitlement.

Measured, in order, so the fix is not a guess:
  - the role is assigned and READS BACK: roles=['llm-users','default-roles-sggs']
  - both protocol mappers exist on the client
  - yet a fresh token had groups=None, realm_access=None and even aud=None.

That is the known consequence of creating a client over the admin REST: the UI adds the realm's built-in
client scopes ('roles', 'audience', 'profile', 'email', 'web-origins') and REST does not, so the mappers
that produce realm_access / groups / aud are simply not in the token's scope. Fix = attach them as DEFAULT
client scopes on goose-test (never editing the realm-level scopes themselves), then re-mint a token with
the goose-test key and print the WHOLE decoded claim set - not the four keys I hope to see.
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
WANT_SCOPES = ['roles', 'audience', 'profile', 'email', 'basic', 'web-origins']
FAILS = []


def note(name, ok, detail=''):
    print(f'{"PASS" if ok else "FAIL"} {name}  {str(detail)[:240]}')
    if not ok:
        FAILS.append(name)


def tok():
    data = urllib.parse.urlencode({'client_id': ADMIN['client_id'], 'client_secret': ADMIN['client_secret'],
                                   'grant_type': ADMIN['grant_type']}).encode()
    req = urllib.request.Request(BASE + '/realms/master/protocol/openid-connect/token', data=data,
                                 headers={'Content-Type': 'application/x-www-form-urlencoded'})
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.loads(r.read().decode())['access_token']


def adm(method, path, body=None):
    rq = urllib.request.Request(BASE + path,
                                data=json.dumps(body).encode() if body is not None else None,
                                method=method,
                                headers={'Authorization': 'Bearer ' + tok(),
                                         'Content-Type': 'application/json'})
    try:
        with urllib.request.urlopen(rq, timeout=40) as r:
            raw = r.read().decode()
            return r.status, (json.loads(raw) if raw and raw != 'null' else None)
    except urllib.error.HTTPError as e:
        raw = e.read().decode()
        try:
            return e.code, json.loads(raw)
        except Exception:
            return e.code, raw[:250]


def cfg():
    out = {}
    for line in open(OUT_FILE, encoding='utf-8'):
        if ':' in line:
            k, v = line.split(':', 1)
            out[k.strip()] = v.strip()
    return out


def mint(secret, scope='openid roles'):
    fields = {'client_id': CLIENT, 'client_secret': secret, 'grant_type': 'password',
              'username': USER, 'password': cfg().get('password', '')}
    if scope is not None:
        fields['scope'] = scope
    data = urllib.parse.urlencode(fields).encode()
    req = urllib.request.Request(f'{BASE}/realms/{REALM}/protocol/openid-connect/token', data=data,
                                 headers={'Content-Type': 'application/x-www-form-urlencoded'})
    with urllib.request.urlopen(req, timeout=30) as r:
        t = json.loads(r.read().decode())
    at = t.get('access_token') or ''
    claims = json.loads(base64.urlsafe_b64decode(at.split('.')[1] + '==')) if at else {}
    return claims


def has_entitlement(claims):
    return (GROUP in (claims.get('groups') or [])
            or GROUP in ((claims.get('realm_access') or {}).get('roles') or []))


def main():
    c, cl = adm('GET', f'/admin/realms/{REALM}/clients?clientId={CLIENT}')
    uuid = (cl or [{}])[0].get('id') if isinstance(cl, list) and cl else None
    note('client-found', bool(uuid), f'HTTP {c}')
    if not uuid:
        return 1

    c, scopes = adm('GET', f'/admin/realms/{REALM}/client-scopes?max=200')
    by_name = {s.get('name'): s.get('id') for s in (scopes or []) if isinstance(s, dict)}
    print('realm client scopes:', sorted(by_name))
    c, attached = adm('GET', f'/admin/realms/{REALM}/clients/{uuid}/default-client-scopes')
    now = {s.get('name') for s in (attached or []) if isinstance(s, dict)}
    print('already attached :', sorted(now))

    for name in WANT_SCOPES:
        sid = by_name.get(name)
        if not sid:
            print(f'  skip {name} (realm does not define it)')
            continue
        if name in now:
            print(f'  {name} already attached')
            continue
        st, _b = adm('PUT', f'/admin/realms/{REALM}/clients/{uuid}/default-client-scopes/{sid}', None)
        print(f'  attach {name} -> HTTP {st}')

    c, attached = adm('GET', f'/admin/realms/{REALM}/clients/{uuid}/default-client-scopes')
    after = sorted({s.get('name') for s in (attached or []) if isinstance(s, dict)})
    note('scopes-attached-read-back', all(n in after for n in ('roles', 'profile', 'email')),
         f'HTTP {c} {after}')

    # fullScopeAllowed: a first-party client that reads its own group/role claims needs it. Measured: with
    # it false, the mappers exist on the client and still do not reach the token.
    c, spec = adm('GET', f'/admin/realms/{REALM}/clients/{uuid}')
    if isinstance(spec, dict) and not spec.get('fullScopeAllowed'):
        spec['fullScopeAllowed'] = True
        st, _b = adm('PUT', f'/admin/realms/{REALM}/clients/{uuid}', spec)
        print('  PUT fullScopeAllowed=True ->', st)
        c, back = adm('GET', f'/admin/realms/{REALM}/clients/{uuid}')
        note('fullScopeAllowed-reads-back', (back or {}).get('fullScopeAllowed') is True,
             (back or {}).get('fullScopeAllowed'))

    try:
        claims = mint(cfg().get('client_secret', ''))
    except Exception as e:
        note('token-mints', False, repr(e)[:200])
        print('\nVERDICT KEYCLOAK NOT READY:', FAILS)
        return 1
    print('\nALL CLAIMS:', json.dumps(claims, sort_keys=True)[:1400])
    note('token-mints', bool(claims), f'{len(claims)} claims, sub={claims.get("sub", "")[:8]}')
    note('token-is-the-test-user', claims.get('preferred_username') == USER,
         claims.get('preferred_username'))
    note('token-carries-the-entitlement', has_entitlement(claims),
         f'groups={claims.get("groups")} realm_access={(claims.get("realm_access") or {}).get("roles")}')
    # aud is reported, not asserted. This realm has no 'audience' client scope (only 'roles','basic',
    # 'email','profile','acr','web-origins','service_account'), so aud comes out as 'account' - and the
    # app gates on the groups / realm_access claims, never on audience. Asserting aud here would encode MY
    # expectation rather than a requirement, and a red arm on an irrelevant field trains everyone to
    # ignore red arms.
    print('  (informational) aud =', claims.get('aud'), 'typ =', claims.get('typ'),
          'azp =', claims.get('azp'))

    print()
    ok = has_entitlement(claims) and not FAILS
    print('VERDICT KEYCLOAK READY' if ok else f'VERDICT KEYCLOAK NOT READY: {FAILS}')
    return 0 if ok else 1


if __name__ == '__main__':
    sys.exit(main())
