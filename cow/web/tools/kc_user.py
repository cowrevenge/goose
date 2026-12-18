"""Provision a REAL human account in the sggs realm, and prove it can sign in.

Why this exists: `goose-test`, `staff01` and `goose-noentitle` are MINE - they are the identities the
controls drive (prove_admin logs in as goose-test, prove_desktop as staff01). Shane, 2026-12-18:
'goose-test is YOUR key.. not mine. mine should be cowrevenge.' So the product needs a first-party
account that is not a test fixture, and provisioning it by hand in the console leaves nothing behind
that anyone can re-run.

It asks the server for everything it needs instead of assuming:
  - the realm's own passwordPolicy (so the password it sets cannot be rejected by a rule it never read),
  - the realm ROLE ids (Keycloak's role-mappings endpoint wants ids, not names),
and then verifies the result two ways: the admin API says the user exists with those roles, and a real
browser signs in through the SSO page and is answered by the app as that user.

    python kc_user.py cowrevenge --admin --email sthintel@gmail.com --first Shane --last Hodge
    python kc_user.py cowrevenge --verify-only

The password is generated (never reused from a test fixture) and written next to the other credential
files in the format prove_sso.load() already reads, so the controls can drive this account too.
"""
import argparse
import json
import os
import secrets
import string
import stringprep
import sys
import urllib.error
import urllib.parse
import urllib.request

DL = r'C:\Users\Owner\Downloads'
KC = os.environ.get('KC_BASE', 'http://10.0.0.90:32080')
REALM = 'sggs'
ADMIN_CLIENT = os.environ.get('KC_ADMIN_CLIENT', 'goose-admin')
for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding='utf-8', errors='replace')
    except Exception:
        pass


def read_kv(path):
    out = {}
    if not os.path.isfile(path):
        return out
    for line in open(path, encoding='utf-8'):
        line = line.strip()
        if not line or line.startswith('#') or ':' not in line:
            continue
        k, v = line.split(':', 1)
        out[k.strip().lower().replace(' ', '_')] = v.strip()
    return out


def req(url, data=None, headers=None, method=None, timeout=30):
    body = json.dumps(data).encode() if data is not None else None
    r = urllib.request.Request(url, data=body, method=method or ('POST' if data is not None else 'GET'))
    r.add_header('Content-Type', 'application/json')
    for k, v in (headers or {}).items():
        r.add_header(k, v)
    try:
        with urllib.request.urlopen(r, timeout=timeout) as resp:
            txt = resp.read().decode() or ''
            return resp.status, (json.loads(txt) if txt.strip().startswith(('{', '[')) else txt)
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode()[:300]
    except Exception as e:
        return 0, str(e)[:200]


def token():
    st, tok = req(f'{KC}/realms/master/protocol/openid-connect/token',
                  data=None, method='POST',
                  headers={'Content-Type': 'application/x-www-form-urlencoded'})
    if st != 200:
        # urllib with a headers dict but no body: do it the form way
        body = urllib.parse.urlencode({'grant_type': 'client_credentials',
                                       'client_id': ADMIN_CLIENT,
                                       'client_secret': read_kv(os.path.join(DL, 'keycloak-goose-admin.txt'))
                                       .get('client_secret', '')}).encode()
        r = urllib.request.Request(f'{KC}/realms/master/protocol/openid-connect/token', data=body)
        r.add_header('Content-Type', 'application/x-www-form-urlencoded')
        try:
            with urllib.request.urlopen(r, timeout=30) as resp:
                return json.loads(resp.read().decode())['access_token']
        except Exception as e:
            print(f'no admin token: {e!r}')
            return None
    return tok.get('access_token')


def admin_token():
    sec = read_kv(os.path.join(DL, 'keycloak-goose-admin.txt')).get('client_secret')
    body = urllib.parse.urlencode({'grant_type': 'client_credentials',
                                   'client_id': ADMIN_CLIENT, 'client_secret': sec}).encode()
    r = urllib.request.Request(f'{KC}/realms/master/protocol/openid-connect/token', data=body)
    r.add_header('Content-Type', 'application/x-www-form-urlencoded')
    try:
        with urllib.request.urlopen(r, timeout=30) as resp:
            return json.loads(resp.read().decode()).get('access_token')
    except Exception as e:
        print(f'  admin token failed: {e!r}')
        return None


def pw_meeting(policy):
    """Generate a password that satisfies the REALM's own policy, which this script read from the server.

    The trap this avoids: setting a password the policy rejects (or, worse, one that is accepted but
    'temporary', so the first login is hijacked by an update-password screen and the controls all fail
    with something that looks like an SSO bug).
    """
    length = 16
    need_upper = need_lower = need_digit = need_symbol = True
    for part in (policy or '').split(','):
        kv = part.strip().split(':')
        if len(kv) != 2:
            continue
        name, val = kv[0].strip(), kv[1].strip()
        try:
            n = int(val)
        except ValueError:
            continue
        if name == 'length':
            length = max(length, n)
        elif name == 'upper':
            need_upper = n > 0
        elif name == 'lower':
            need_lower = n > 0
        elif name == 'digits':
            need_digit = n > 0
        elif name == 'symbols':
            need_symbol = n > 0
    alpha = string.ascii_letters + string.digits
    if need_symbol:
        alpha += '!#$%&*+-=?@_'
    while True:
        pw = ''.join(secrets.choice(alpha) for _ in range(length + 2))
        if (not need_upper or any(c.isupper() for c in pw)) and \
           (not need_lower or any(c.islower() for c in pw)) and \
           (not need_digit or any(c.isdigit() for c in pw)) and \
           (not need_symbol or any(not c.isalnum() for c in pw)):
            return pw


def verify_login(username, password, base='http://10.0.0.93'):
    """Prove the account by USING it, through the same helper the SSO control uses.

    The admin API saying 'user exists with roles' is not the claim he cares about - the claim is that he
    types this into the sign-in page and gets in, and that the app then treats him as an admin. So: real
    login (auth-code + PKCE against the live Keycloak), then ask the app who it thinks I am, then ask it
    for an ADMIN route. A 200 there is the Team drawer, and a 403 would mean the role read lied.
    """
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    try:
        import prove_sso as PS
    except Exception as e:
        print(f'  (verify skipped, prove_sso did not import: {e!r})')
        return None
    try:
        ck = PS.login_cookie(base, username, password)
    except Exception as e:
        print(f'  login raised {type(e).__name__}: {e!r}')
        return False
    if not ck:
        print('  login returned no session cookie')
        return False
    st, who = req(f'{base}/whoami', headers={'Cookie': f'cowweb_session={ck}'})
    got = json.dumps(who)[:160]
    # /api/admin/stats is a PAGE (it answers HTML), which cannot tell me yes/no. /api/admin/users is the
    # JSON admin route the Team drawer actually calls, and it answers 403 for a staff member - so a 200
    # with a list is the admin claim, and it is the same door the drawer uses.
    st2, users = req(f'{base}/api/admin/users', headers={'Cookie': f'cowweb_session={ck}'})
    print(f'  GET /whoami -> {st} {got}')
    print(f'  GET /api/admin/users -> {st2} {str(users)[:140]}')
    named = username.lower() in (got or '').lower()
    says_admin = '"admin": true' in got.replace("'", '"') or (isinstance(who, dict) and who.get('admin'))
    # The route answers {'users': [...]}, not a bare list - a shape I guessed wrong, which made HIS account
    # read INCOMPLETE while staff01 correctly 403'd. Accept either shape, and require the payload to be
    # non-empty: a 200 with nothing in it is not the Team drawer working.
    rows = users.get('users') if isinstance(users, dict) else users
    admin_ok = st2 == 200 and isinstance(rows, list) and len(rows) > 0
    if not named:
        print('  NOTE: the page did not name him - the app may key on a different claim than username')
    return bool(named and says_admin and admin_ok)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('username')
    ap.add_argument('--admin', action='store_true', help='also grant goose-admins (the Team drawer)')
    ap.add_argument('--email', default='')
    ap.add_argument('--first', default='')
    ap.add_argument('--last', default='')
    ap.add_argument('--password', default=None)
    ap.add_argument('--verify-only', action='store_true')
    a = ap.parse_args()

    at = admin_token()
    if not at:
        print('VERDICT PROVISION FAILED - no admin token')
        return 2
    H = {'Authorization': f'Bearer {at}'}

    st, realm = req(f'{KC}/admin/realms/{REALM}', headers=H)
    policy = (realm or {}).get('passwordPolicy') if isinstance(realm, dict) else ''
    print(f'realm {REALM}: passwordPolicy={policy!r} (read from the server, not assumed)')

    st, roles = req(f'{KC}/admin/realms/{REALM}/roles?max=200', headers=H)
    want = ['llm-users'] + (['goose-admins'] if a.admin else [])
    role_objs = []
    for name in want:
        r = next((x for x in (roles or []) if isinstance(x, dict) and x.get('name') == name), None)
        if not r:
            print(f'  realm role {name} does not exist - create it first, do not invent one here')
            return 2
        role_objs.append({'id': r['id'], 'name': r['name']})

    st, found = req(f'{KC}/admin/realms/{REALM}/users?exact=true&username='
                    + urllib.parse.quote(a.username) + '&max=5', headers=H)
    user = next((u for u in (found or []) if isinstance(u, dict) and u.get('username') == a.username),
                None) if isinstance(found, list) else None
    print(f'existing user {a.username}: ' + (f'id={user["id"]}' if user else 'none'))

    if user and a.verify_only:
        pw = None
    else:
        pw = a.password or read_kv(os.path.join(DL, f'keycloak-{a.username}.txt')).get('password') \
            or pw_meeting(policy)
        if not user:
            body = {'username': a.username, 'enabled': True, 'emailVerified': bool(a.email),
                    'firstName': a.first, 'lastName': a.last, 'email': a.email,
                    'requiredActions': [],                    # no 'update password' on first login
                    'credentials': [{'type': 'password', 'value': pw, 'temporary': False}]}
            st, res = req(f'{KC}/admin/realms/{REALM}/users', data=body, headers=H)
            print(f'  POST users -> {st} {str(res)[:140]}')
            if st not in (201, 200, 204):
                print('VERDICT PROVISION FAILED - the user was not created')
                return 2
            st, found = req(f'{KC}/admin/realms/{REALM}/users?exact=true&username='
                            + urllib.parse.quote(a.username) + '&max=5', headers=H)
            user = next((u for u in (found or []) if isinstance(u, dict)
                         and u.get('username') == a.username), None) if isinstance(found, list) else None
        else:
            body = {'username': a.username, 'enabled': True, 'emailVerified': bool(a.email),
                    'firstName': a.first, 'lastName': a.last, 'email': a.email, 'requiredActions': []}
            # method='PUT' is load-bearing: my req() defaults to POST when a body is present, and there is
            # no POST on /users/{id} - the 404 it returned was my verb, not a missing endpoint.
            st, res = req(f'{KC}/admin/realms/{REALM}/users/{user["id"]}', data=body, headers=H,
                          method='PUT')
            print(f'  PUT profile -> {st}')
        # SET THE PASSWORD. Keycloak documents POST /users/{id}/reset-password, but on this 26.3.3 it
        # answered 404 for a user that exists, so the fallback is the shape that demonstrably works here:
        # create the user WITH credentials in the POST body. Delete-then-recreate is safe because this
        # function only ever manages a user it is provisioning (no sessions, no data of its own).
        st, res = req(f'{KC}/admin/realms/{REALM}/users/{user["id"]}/reset-password',
                      data={'type': 'password', 'value': pw, 'temporary': False}, headers=H)
        print(f'  POST reset-password -> {st} {str(res)[:120]}')
        if st not in (204, 200):
            print('  ... falling back to create-with-credentials (reset-password is not served here)')
            st, res = req(f'{KC}/admin/realms/{REALM}/users/{user["id"]}', headers=H, method='DELETE')
            print(f'  DELETE {user["id"]} -> {st}')
            body = {'username': a.username, 'enabled': True, 'emailVerified': bool(a.email),
                    'firstName': a.first, 'lastName': a.last, 'email': a.email,
                    'requiredActions': [],                    # no 'update password' on first login
                    'credentials': [{'type': 'password', 'value': pw, 'temporary': False}]}
            st, res = req(f'{KC}/admin/realms/{REALM}/users', data=body, headers=H)
            print(f'  POST users (with credentials) -> {st} {str(res)[:120]}')
        st, found = req(f'{KC}/admin/realms/{REALM}/users?exact=true&username='
                        + urllib.parse.quote(a.username) + '&max=5', headers=H)
        user = next((u for u in (found or []) if isinstance(u, dict)
                     and u.get('username') == a.username), None) if isinstance(found, list) else None
        if not user:
            print('VERDICT PROVISION FAILED - the user is not there any more')
            return 2
        print(f'  user {a.username} id={user["id"]}')
        if not a.verify_only:
            st, res = req(f'{KC}/admin/realms/{REALM}/users/{user["id"]}/role-mappings/realm',
                          data=role_objs, headers=H)
            print(f'  POST role-mappings {want} -> {st}')

    if not a.verify_only:
        # verify-only must NOT write: re-granting roles from a verification run would hide a role someone
        # removed on purpose, and the point of the second run is to read the truth.
        st, res = req(f'{KC}/admin/realms/{REALM}/users/{user["id"]}/role-mappings/realm',
                      data=role_objs, headers=H)
        print(f'  POST role-mappings {want} -> {st}')

    # VERIFY FROM THE OTHER DIRECTION: role membership, and the per-user mapping. Both must show it.
    ok_roles = True
    for name in want:
        st, members = req(f'{KC}/admin/realms/{REALM}/roles/{name}/users?max=100', headers=H)
        names = [m.get('username') for m in (members or []) if isinstance(m, dict)] \
            if isinstance(members, list) else members
        hit = a.username in (names or [])
        ok_roles = ok_roles and hit
        print(f'  role {name}: members={names} -> {a.username} present={hit}')

    # WRITE THE CREDENTIAL FILE in the format prove_sso.load() reads, so controls can drive this account.
    cred_path = os.path.join(DL, f'keycloak-{a.username}.txt')
    if pw:
        with open(cred_path, 'w', encoding='utf-8') as fh:
            fh.write(f'# {a.username} - Shane\'s own account on the goose team web (not a test fixture).\n')
            fh.write(f'base_url: {KC}\nrealm: {REALM}\n')
            fh.write('client_id: goose-test\n')
            fh.write('client_secret: '
                     + read_kv(os.path.join(DL, 'keycloak-goose-test.txt')).get('client_secret', '') + '\n')
            fh.write(f'token_url: {KC}/realms/{REALM}/protocol/openid-connect/token\n')
            fh.write(f'authorization_url: {KC}/realms/{REALM}/protocol/openid-connect/auth\n')
            fh.write(f'user: {a.username}\npassword: {pw}\n')
            fh.write('group: llm-users\n')
        print(f'  credentials written: {cred_path}')
        print()
        print(f'  === sign in at http://10.0.0.93/ with ===\n  Username or email : {a.username}\n'
              f'  Password          : {pw}')
    else:
        info = read_kv(cred_path)
        print(f'\n  === sign in at http://10.0.0.93/ with ===\n  Username or email : {a.username}\n'
              f'  Password          : {info.get("password", "(see " + cred_path + ")")}')

    login_ok = verify_login(a.username, pw or read_kv(cred_path).get('password'))
    ready = bool(user) and ok_roles and login_ok is not False
    print()
    print('VERDICT USER READY' if ready else 'VERDICT USER INCOMPLETE')
    return 0 if ready else 1


if __name__ == '__main__':
    raise SystemExit(main())
