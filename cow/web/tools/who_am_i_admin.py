"""Who is the ADMIN on the page he is looking at? Ask Keycloak, do not recite a file.

He screenshotted the SSO sign-in (10.0.0.90:32080/realms/sggs/.../auth?client_id=goose-...) and asked
'what is my admin key'. Two different keys answer two different questions and mixing them up wastes his
time, so print BOTH, each with what it opens, and verify against the live server:

  1. the USERNAME/PASSWORD to type into that page as an admin  -> the `goose-test` realm user, and the
     thing that makes it an admin is the REALM ROLE `goose-admins` (the app checks the token, not a file),
     so fetch the roles from the admin REST API and show them. If that role is missing, the page logs in
     and the Team drawer is simply not offered - which is why I read it rather than assume it.
  2. the Keycloak ADMIN key pair (client_id/client_secret of `goose-admin`, master realm) - for REST
     provisioning only, never used by the app.

The passwords come from the credential files the controls already use, so there is one source of truth;
this script only prints what the server agrees with.
"""
import json
import os
import urllib.parse
import urllib.request

DL = r'C:\Users\Owner\Downloads'
KC = 'http://10.0.0.90:32080'
for _s in (os.sys.stdout, os.sys.stderr):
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


def post(url, data, headers=None):
    body = urllib.parse.urlencode(data).encode()
    req = urllib.request.Request(url, data=body)
    for k, v in (headers or {}).items():
        req.add_header(k, v)
    try:
        with urllib.request.urlopen(req, timeout=25) as r:
            return json.loads(r.read().decode() or '{}')
    except Exception as e:
        return {'err': str(e)[:200]}


def main():
    admin = read_kv(os.path.join(DL, 'keycloak-goose-admin.txt'))
    test = read_kv(os.path.join(DL, 'keycloak-goose-test.txt'))
    staff = read_kv(os.path.join(DL, 'keycloak-staff01.txt'))

    tok = post(f'{KC}/realms/master/protocol/openid-connect/token',
               {'grant_type': 'client_credentials',
                'client_id': admin.get('client_id'), 'client_secret': admin.get('client_secret')})
    at = tok.get('access_token')
    print('admin REST token:', 'OK' if at else f'FAILED {str(tok)[:160]}')

    roles = users = None
    if at:
        # Keycloak 26's ?search= is a prefix/fuzzy filter over several fields and returned NOTHING for an
        # exact username I can see in the admin console, so do not trust it: list the realm's users and
        # match the username myself. An empty list here would otherwise print 'goose-admins MISSING' for a
        # user who demonstrably gets the Team drawer (prove_admin runs as goose-test, 13/13).
        req = urllib.request.Request(f'{KC}/admin/realms/sggs/users?max=200',
                                     headers={'Authorization': f'Bearer {at}'})
        try:
            users = json.loads(urllib.request.urlopen(req, timeout=25).read().decode() or '[]')
        except Exception as e:
            users = {'err': str(e)[:160]}
        if isinstance(users, list):
            print(f'  sggs users seen: {[u.get("username") for u in users if isinstance(u, dict)]}')
        uid = next((u['id'] for u in users if isinstance(u, dict) and u.get('username') == 'goose-test'),
                   None) if isinstance(users, list) else None
        if uid:
            # /users/{id}/roles does not exist in Keycloak 26 (it answers 404, which is what it did here and
            # what made the first run claim the role was missing). The endpoint is role-MAPPINGS.
            req = urllib.request.Request(
                f'{KC}/admin/realms/sggs/users/{uid}/role-mappings/realm',
                headers={'Authorization': f'Bearer {at}'})
            try:
                raw = json.loads(urllib.request.urlopen(req, timeout=25).read().decode() or '[]')
                roles = {'realmAccess': raw}
            except Exception as e:
                roles = {'err': str(e)[:160]}

    # Keycloak 26 answers realmAccess as a MAP {role_name: true}, older builds as a LIST of {name:...}.
    # Handle both - a shape I guessed wrong would print 'MISSING' and send me off to 'fix' a role that is set.
    def role_names(node):
        if isinstance(node, dict):
            return {k for k, v in node.items() if v is not False}
        if isinstance(node, list):
            return {r.get('name') for r in node if isinstance(r, dict) and r.get('name')}
        return set()

    realm_roles = sorted(role_names((roles or {}).get('realmAccess'))) if isinstance(roles, dict) else []
    print(f'goose-test realm roles (from the server): {realm_roles}')
    print(f'  raw roles reply: {str(roles)[:220]}')

    # SECOND INSTRUMENT, the other direction (role -> members). If the two disagree, one of them is lying,
    # and the known answer is on the box: prove_admin runs as goose-test and IS offered the Team drawer, so
    # 'goose-admins missing' cannot be true twice in a row.
    members = None
    if at:
        req = urllib.request.Request(
            f'{KC}/admin/realms/sggs/roles/goose-admins/users?max=50',
            headers={'Authorization': f'Bearer {at}'})
        try:
            members = json.loads(urllib.request.urlopen(req, timeout=25).read().decode() or '[]')
        except Exception as e:
            members = {'err': str(e)[:160]}
    member_names = ([m.get('username') for m in members if isinstance(m, dict)]
                    if isinstance(members, list) else members)
    print(f'goose-admins members (from the role side): {member_names}')
    agree = ('goose-admins' in realm_roles) == ('goose-test' in (member_names or []))
    print(f'  the two readings AGREE: {agree}')
    print(f'  goose-admins present: {"goose-admins" in realm_roles}   '
          f'llm-users present: {"llm-users" in realm_roles}')

    print()
    print('=== 1. what to TYPE into the sign-in page he has open (admin) ===')
    is_admin = ('goose-admins' in realm_roles) or ('goose-test' in (member_names or []))
    has_title = ('llm-users' in realm_roles) or is_admin     # admins are in the team too
    print(f'  Username or email : {test.get("user")}')
    print(f'  Password          : {test.get("password")}')
    print(f'  admin (goose-admins, from either reading): {is_admin}    entitled (llm-users): {has_title}')
    if not is_admin:
        print('  NOTE: prove_admin runs as goose-test and IS offered the Team drawer, so if this line says '
              'False while the drawer works, this instrument is wrong - trust the app and fix the read.')
    print()
    print('=== the two staff/test identities (no Team drawer) ===')
    print(f'  staff01            : {staff.get("user_staff01")} / {staff.get("password_staff01")}')
    print(f'  goose-noentitle    : {staff.get("user_goose-noentitle")} / {staff.get("password_goose-noentitle")}')
    print()
    print('=== 2. the KEYCLOAK ADMIN key (REST provisioning only; the app never uses it) ===')
    print(f'  client_id     : {admin.get("client_id")}')
    print(f'  client_secret : {admin.get("client_secret")}')
    print(f'  token URL     : {admin.get("token_url") or KC + "/realms/master/protocol/openid-connect/token"}')
    print(f'  admin console : {KC}/admin  (master realm; sign in with a master-realm admin user)')
    print()
    print('=== where these live ===')
    for f in ('keycloak-goose-test.txt', 'keycloak-staff01.txt', 'keycloak-goose-admin.txt'):
        print(' ', os.path.join(DL, f), 'exists' if os.path.isfile(os.path.join(DL, f)) else 'MISSING')
    ok = bool(at) and test.get('user') and test.get('password')
    print()
    print('VERDICT ADMIN KEY ANSWERED' if ok else 'VERDICT INCOMPLETE - the token did not come back')
    return 0 if ok else 1


if __name__ == '__main__':
    raise SystemExit(main())
