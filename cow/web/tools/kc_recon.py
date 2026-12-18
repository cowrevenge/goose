"""What does Keycloak actually have for us right now? (read-only; prints no secrets)

Before creating a goose-test client or turning on login, ask the server. Every field printed here is a
non-secret; anything secretish is reduced to its length, because this output ends up in a transcript.

    python kc_recon.py
"""
import json
import re
import sys
import urllib.error
import urllib.parse
import urllib.request

ADMIN_FILE = r"C:\Users\Owner\Downloads\keycloak-goose-admin.txt"
SECRETISH = re.compile(r"secret|token|password|credential", re.I)


def redact(obj):
    if isinstance(obj, dict):
        return {k: (f'<{len(str(v))} chars>' if SECRETISH.search(str(k)) else redact(v))
                for k, v in obj.items()}
    if isinstance(obj, list):
        return [redact(x) for x in obj][:25]
    return obj


def load(path=ADMIN_FILE):
    cfg = {}
    for line in open(path, encoding='utf-8', errors='replace'):
        s = line.strip()
        if not s or ':' not in s:
            continue
        k, v = s.split(':', 1)
        k = k.strip().lower().replace(' ', '_')
        v = v.strip()
        if k in ('base_url', 'token_url', 'client_id', 'client_secret', 'grant_type', 'realm'):
            cfg[k] = v
    for need in ('base_url', 'client_id', 'client_secret'):
        if need not in cfg:
            sys.exit(f'FATAL: {need} missing from {path}')
    cfg.setdefault('token_url', cfg['base_url'].rstrip('/')
                   + '/realms/master/protocol/openid-connect/token')
    cfg.setdefault('grant_type', 'client_credentials')
    return cfg


def post_form(url, fields):
    data = urllib.parse.urlencode(fields).encode()
    req = urllib.request.Request(url, data=data, headers={'Content-Type': 'application/x-www-form-urlencoded'})
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.loads(r.read().decode())


def admin_get(cfg, path):
    tok = post_form(cfg['token_url'], {
        'client_id': cfg['client_id'], 'client_secret': cfg['client_secret'],
        'grant_type': cfg.get('grant_type', 'client_credentials')})['access_token']
    req = urllib.request.Request(cfg['base_url'].rstrip('/') + path,
                                 headers={'Authorization': 'Bearer ' + tok})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return r.status, json.loads(r.read().decode() or 'null')
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode()[:300]


def main():
    cfg = load()
    print('base_url  :', cfg['base_url'])
    print('admin cid :', cfg['client_id'], '(secret', len(cfg['client_secret']), 'chars)')
    for realm in ('sggs', 'master'):
        c, users = admin_get(cfg, f'/admin/realms/{realm}/clients?max=200')
        print(f'\n== realm {realm}: clients HTTP {c}')
        if isinstance(users, list):
            for cl in users:
                if any(k in (cl.get('clientId') or '') for k in ('goose', 'llm', 'web')):
                    print('  ', json.dumps(redact({k: cl.get(k) for k in (
                        'clientId', 'name', 'enabled', 'publicClient', 'protocol',
                        'redirectUris', 'webOrigins', 'baseUrl', 'rootUrl',
                        'standardFlowEnabled', 'serviceAccountsEnabled', 'fullScopeAllowed',
                        'clientAuthenticatorType', 'attributes')})))
        else:
            print('   ', str(users)[:200])
        c, grp = admin_get(cfg, f'/admin/realms/{realm}/groups?max=100')
        names = [g.get('name') for g in grp] if isinstance(grp, list) else grp
        print(f'   groups HTTP {c}: {names}')
    for realm in ('sggs',):
        c, disc = admin_get(cfg, f'/realms/{realm}/.well-known/openid-configuration')
        if c == 200 and isinstance(disc, dict):
            print(f'\n== discovery {realm}')
            for k in ('issuer', 'authorization_endpoint', 'token_endpoint',
                      'introspection_endpoint', 'end_session_endpoint', 'jwks_uri'):
                print('  ', k, '=', disc.get(k))
        else:
            print(f'\n== discovery {realm} HTTP {c}', str(disc)[:150])
    return 0


if __name__ == '__main__':
    sys.exit(main())
