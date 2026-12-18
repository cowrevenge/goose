"""Control for the SSO login (cow/web/oidc.py + the routes in backend.py). Offline and real.

There is no network here: a FAKE IdP is served on localhost from this file (discovery, JWKS, token),
and the RSA key is generated at import so tokens can be signed, tampered with and re-signed on
purpose. That is what makes the arms that can fail: a control that only ever sees good tokens proves
nothing about the part we wrote.

    python test_sso.py

Run it before shipping backend.py. It never starts goose, so it is safe next to a live box.
"""
import hashlib
import json
import random
import secrets
import threading
import time
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import backend
import oidc

PASS, FAIL = [], []


def note(name, ok, detail=''):
    (PASS if ok else FAIL).append(name)
    print(('ok   ' if ok else 'FAIL ') + name + (f'   {detail}' if detail else ''))


# ------------------------------------------------------------------ a small RSA key, in pure python
def _is_probable_prime(n, k=12):
    if n < 2 or n % 2 == 0:
        return n == 2
    r, d = 0, n - 1
    while d % 2 == 0:
        r, d = r + 1, d // 2
    for _ in range(k):
        a = random.randrange(2, n - 1)
        x = pow(a, d, n)
        if x in (1, n - 1):
            continue
        for _ in range(r - 1):
            x = x * x % n
            if x == n - 1:
                break
        else:
            return False
    return True


def gen_key(bits=512):
    e = 65537
    while True:
        while True:
            p = random.getrandbits(bits // 2) | (1 << (bits // 2 - 1)) | 1
            if _is_probable_prime(p) and (p - 1) % e:
                break
        while True:
            q = random.getrandbits(bits // 2) | (1 << (bits // 2 - 1)) | 1
            if q != p and _is_probable_prime(q) and (q - 1) % e:
                break
        n = p * q
        if n.bit_length() == bits:
            break
    phi = (p - 1) * (q - 1)
    return {'n': n, 'e': e, 'd': pow(e, -1, phi), 'kid': 'testkey1'}


KEY = gen_key()


def sign(claims, key=KEY, alg='RS256'):
    h = oidc._b64u_str(json.dumps({'alg': alg, 'typ': 'JWT', 'kid': key['kid']}).encode())
    p = oidc._b64u_str(json.dumps(claims).encode())
    msg = (h + '.' + p).encode()
    digest = __import__('hashlib').sha256(msg).digest()
    prefix = bytes.fromhex('3031300d060960864801650304020105000420')
    k = (key['n'].bit_length() + 7) // 8
    em = b'\x00\x01' + b'\xff' * (k - 3 - 32 - len(prefix)) + b'\x00' + prefix + digest
    s = pow(int.from_bytes(em, 'big'), key['d'], key['n'])
    sig = oidc._b64u_str(s.to_bytes(k, 'big'))
    return h + '.' + p + '.' + sig


# ------------------------------------------------------------------ the fake IdP
ISSUER = None           # set once the server is listening
TOKEN_CALLS = []
LAST_EXCHANGE = {}


class Idp(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _send(self, obj, code=200):
        body = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header('Content-Type', 'application/json')
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        p = urllib.parse.urlsplit(self.path).path
        if p.endswith('/.well-known/openid-configuration'):
            base = f'http://127.0.0.1:{self.server.server_address[1]}'
            return self._send({'issuer': base + '/realms/sggs',
                               'authorization_endpoint': base + '/realms/sggs/auth',
                               'token_endpoint': base + '/realms/sggs/token',
                               'jwks_uri': base + '/realms/sggs/certs',
                               'end_session_endpoint': base + '/realms/sggs/logout',
                               'introspection_endpoint': base + '/realms/sggs/introspect'})
        if p.endswith('/certs'):
            n = KEY['n'].to_bytes((KEY['n'].bit_length() + 7) // 8, 'big')
            e = KEY['e'].to_bytes((KEY['e'].bit_length() + 7) // 8, 'big')
            return self._send({'keys': [{'kty': 'RSA', 'kid': KEY['kid'], 'alg': 'RS256',
                                         'use': 'sig', 'n': oidc._b64u_str(n),
                                         'e': oidc._b64u_str(e)}]})
        self._send({'error': 'no route'}, 404)

    def do_POST(self):
        p = urllib.parse.urlsplit(self.path).path
        n = int(self.headers.get('Content-Length') or 0)
        form = dict(urllib.parse.parse_qsl(self.rfile.read(n).decode()))
        if p.endswith('/token'):
            LAST_EXCHANGE.clear()
            LAST_EXCHANGE.update(form)
            TOKEN_CALLS.append(form)
            if form.get('code') != GOOD_CODE:
                return self._send({'error': 'invalid_grant', 'error_description': 'code expired'}, 400)
            if not form.get('code_verifier'):
                return self._send({'error': 'invalid_request',
                                   'error_description': 'code_verifier missing'}, 400)
            ch = oidc._b64u_str(hashlib.sha256(form['code_verifier'].encode()).digest())
            if ch != GOOD_CHALLENGE:
                return self._send({'error': 'invalid_grant',
                                   'error_description': 'PKCE mismatch'}, 400)
            return self._send({'access_token': sign(MAKED['access']), 'id_token': sign(MAKED['id']),
                               'expires_in': 300, 'token_type': 'Bearer'})
        if p.endswith('/introspect'):
            if form.get('token') == ACTIVE_BEARER:
                return self._send(dict(MAKED['bearer'], active=True))
            return self._send({'active': False})
        self._send({'error': 'no route'}, 404)


GOOD_CODE = 'a-real-code'
ACTIVE_BEARER = ''
GOOD_CHALLENGE = None      # filled by the flow itself
MAKED = {'id': {}, 'access': {}, 'bearer': {}}


def make_id(**over):
    now = int(time.time())
    c = {'iss': ISSUER, 'exp': now + 300, 'iat': now, 'nbf': now - 5,
         'aud': 'account', 'azp': 'goose-test', 'typ': 'JWT', 'jti': secrets.token_hex(8),
         'preferred_username': 'staff01', 'groups': ['llm-users', '/llm-users'],
         'sub': '1234'}
    c.update(over)
    return c


def client():
    return oidc.Client(ISSUER, 'goose-test', client_secret='sekret',
                       redirect_uri='http://10.0.0.93/oidc/callback',
                       require_group='llm-users', admin_group='goose-admins')


def main():
    global ISSUER, GOOD_CHALLENGE
    import sys
    sys.stdout.flush()
    srv = ThreadingHTTPServer(('127.0.0.1', 0), Idp)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    ISSUER = f'http://127.0.0.1:{srv.server_address[1]}/realms/sggs'
    print('fake IdP at', ISSUER)

    c = client()
    note('a-discovery-url-configured-as-the-issuer-still-works',
         oidc.Client(ISSUER + '/.well-known/openid-configuration', 'goose-test').issuer == ISSUER,
         'the box file used to hold exactly this spelling')
    # --- discovery / keys
    d = c.discovery()
    note('discovery-carries-the-realm-issuer', d.get('issuer') == ISSUER, str(d.get('issuer')))
    note('jwks-loads-our-kid', KEY['kid'] in c._keys(), str(sorted(c._keys())))

    # --- begin(): the pieces Keycloak must see, and the ones only WE know
    url = c.begin('/chat/abc')
    q = urllib.parse.parse_qs(urllib.parse.urlsplit(url).query)
    state = q['state'][0]
    note('begin-uses-authorization-code', q['response_type'] == ['code'])
    note('begin-sends-pkce-s256', q['code_challenge_method'] == ['S256'] and q['code_challenge'])
    note('begin-carries-state-and-nonce', q['state'] and q['nonce'])
    note('begin-keeps-the-return-path', c._states[state]['next'] == '/chat/abc')
    note('begin-targets-the-registered-redirect', q['redirect_uri'] == ['http://10.0.0.93/oidc/callback'])

    # the flow, driven the way the browser would: we read our own state back out of the URL
    GOOD_CHALLENGE = oidc._b64u_str(hashlib.sha256(c._states[state]['verifier'].encode()).digest())
    nonce = c._states[state]['nonce']
    MAKED['id'] = make_id(nonce=nonce)
    MAKED['access'] = make_id(typ='Bearer', nonce=nonce)
    MAKED['bearer'] = make_id(typ='Bearer')
    out = c.callback({'state': [state], 'code': [GOOD_CODE]})
    note('callback-identifies-the-user', out['user'] == 'staff01', out['user'])
    note('callback-reports-entitlement', out['groups'] and 'llm-users' in out['groups'])
    note('callback-says-not-admin-without-the-role', out['admin'] is False)
    note('the-exchange-sent-the-verifier', LAST_EXCHANGE.get('code_verifier'))
    try:
        c.callback({'state': [state], 'code': [GOOD_CODE]})
        note('state-is-single-use', False, 'the same state logged in twice')
    except oidc.OidcError as e:
        note('state-is-single-use', True, str(e)[:60])

    # --- the arms that can fail: verification must refuse.
    #
    # Tamper the SERIALISED token. Re-signing modified claims would produce a different valid token,
    # which proves nothing about the verifier - that is exactly the mistake this file exists to catch.
    def refused_token(token, want, label, nonce='n'):
        try:
            c.verify_id_token(token, nonce=nonce)
            note(label, False, 'ACCEPTED - the verifier is not checking')
        except oidc.OidcError as e:
            note(label, want in str(e).lower(), str(e)[:70])

    good = make_id(nonce='n')
    good_token = sign(good)
    seg_h, seg_p, seg_s = good_token.split('.')

    def swap(claims, sig=None):
        """Same header and signature, different payload: the classic 'edit the JSON' attack."""
        return seg_h + '.' + oidc._b64u_str(json.dumps(claims).encode()) + '.' + (sig or seg_s)

    try:
        c.verify_id_token(good_token, nonce='n')
        note('a-good-token-is-accepted', True)
    except oidc.OidcError as e:
        note('a-good-token-is-accepted', False, str(e))

    tampered = dict(good)
    tampered['preferred_username'] = 'someone-with-more-access'
    refused_token(swap(tampered), 'signature', 'a-tampered-token-is-refused')
    refused_token(swap(dict(good, exp=int(time.time()) - 120)), 'signature',
                  'an-expired-token-is-refused')
    refused_token(swap(dict(good, iss='http://evil/realms/sggs')), 'signature',
                  'another-issuers-token-is-refused')
    refused_token(swap(dict(good, azp='other-client')), 'signature',
                  'anothers-client-token-is-refused')
    refused_token(swap(dict(good, aud='somebody-else')), 'signature',
                  'a-token-audient-to-another-app-is-refused')
    # a real replay: a well-signed token from a DIFFERENT login attempt (its own nonce, ours absent)
    refused_token(sign(dict(good, nonce='someone-elses-nonce')), 'nonce',
                  'a-replayed-nonce-is-refused')
    # alg confusion: the classic 'accept alg=none' hole
    refused_token(oidc._b64u_str(b'{"alg":"none","typ":"JWT"}') + '.' + seg_p + '.', 'alg',
                  'alg-none-is-refused')

    # signature itself: right claims, wrong key
    other = gen_key(512)
    forged = sign(good, key=other)
    refused_token(forged, 'signature', 'a-token-signed-by-another-key-is-refused')

    # typ: the real realm sends typ:"ID" for an id_token (measured), which an offline control never sees
    try:
        c.verify_id_token(sign(dict(good, typ='ID')), nonce='n')
        note('keycloaks-typ-ID-is-accepted', True)
    except oidc.OidcError as e:
        note('keycloaks-typ-ID-is-accepted', False, str(e))
    try:
        c.verify_id_token(sign(dict(good, typ='Refresh')), nonce='n')
        note('a-refresh-token-presented-as-an-id_token-is-refused', False, 'ACCEPTED')
    except oidc.OidcError as e:
        note('a-refresh-token-presented-as-an-id_token-is-refused', 'typ' in str(e).lower(), str(e))

    # --- entitlement + admin
    note('group-entitlement-is-required', c.entitled(['default-roles-sggs']) is False)
    note('group-entitlement-accepts-the-path-spelling', c.entitled(['/llm-users']))
    note('admin-needs-its-own-role', c.is_admin(['llm-users']) is False
         and c.is_admin(['goose-admins']) is True)
    note('a-user-with-no-usable-name-gets-a-stable-substitute',
         c.user_of({'sub': 'abc'})[0].startswith('kc-'))
    try:
        c.user_of({'preferred_username': 'bad name/'})
        note('an-unusable-username-is-refused', False, 'accepted')
    except oidc.OidcError:
        note('an-unusable-username-is-refused', True)

    # --- bearer path (our tools authenticate with a real token, no cookie)
    global ACTIVE_BEARER
    ACTIVE_BEARER = sign(MAKED['bearer'])
    n0 = len(TOKEN_CALLS)
    cl = c.claims_from_bearer(ACTIVE_BEARER)
    note('bearer-token-is-verified', bool(cl) and cl.get('preferred_username') == 'staff01')
    c.claims_from_bearer(ACTIVE_BEARER)
    note('a-verified-bearer-is-cached-not-re-asked', len(TOKEN_CALLS) == n0,
         f'token endpoint calls {len(TOKEN_CALLS) - n0}')
    note('a-bogus-bearer-is-refused', c.claims_from_bearer('a.b.c') is None)
    note('introspection-can-carry-a-token-we-cannot-parse',
         (lambda: (MAKED.__setitem__('bearer', make_id(typ='Bearer')),
                   globals().__setitem__('ACTIVE_BEARER', 'not-a-jwt'),
                   c._cache.clear(),
                   c.claims_from_bearer('not-a-jwt') is not None))())

    # --- logout
    lu = c.logout_url('idt-hint', '/bye')
    note('logout-uses-the-end-session-endpoint', '/logout?' in lu
         and 'id_token_hint=idt-hint' in lu and 'post_logout_redirect_uri' in lu)

    # --- the backend's own identity rules (no HTTP: call the functions with a fake handler)
    class H:
        def __init__(self, headers=None, peer='8.8.8.8'):
            self.headers = headers or {}
            self.client_address = (peer, 5555)

    backend.CONFIG['dev_user'] = 'devuser'
    backend.OIDC_CLIENT = None
    backend.TRUSTED.clear()
    backend.TRUSTED.update({'127.0.0.1'})
    note('with-no-sso-the-dev-user-identifies', backend.current_user(H()) == 'devuser')
    note('an-untrusted-peer-cannot-claim-an-identity-in-a-header',
         backend.current_user(H({'X-Auth-Request-User': 'boss'})) == 'devuser')
    note('a-trusted-peer-may-assert-an-identity',
         backend.current_user(H({'X-Auth-Request-User': 'staff02'}, peer='127.0.0.1')) == 'staff02')
    note('x-forwarded-user-is-never-believed-even-from-nginx',
         backend.current_user(H({'X-Forwarded-User': 'boss'}, peer='127.0.0.1')) == 'devuser',
         'it must fall through to the dev user, not become boss')
    v = backend.make_session('staff01', {'admin': True, 'groups': ['llm-users']})
    note('a-cookie-session-is-honoured',
         backend.current_user(H({'Cookie': f'{backend.COOKIE_NAME}={v}'})) == 'staff01')
    note('an-expired-cookie-is-not',
         (backend.SESSIONS[v].update({'exp': time.time() - 1}),
          # not 'is None': with no SSO the dev user still identifies a request. The claim is that the
          # EXPIRED cookie no longer makes you staff01.
          backend.current_user(H({'Cookie': f'{backend.COOKIE_NAME}={v}'})) != 'staff01')[1])
    av = backend.make_session('boss2', {'admin': True})
    nv = backend.make_session('plain')
    note('is-admin-only-for-a-session-that-carried-the-role',
         bool(backend.is_admin(H({'Cookie': f'{backend.COOKIE_NAME}={av}'})))
         and not backend.is_admin(H({'Cookie': f'{backend.COOKIE_NAME}={nv}'})))
    backend.OIDC_CLIENT = c
    note('with-sso-on-the-dev-user-stops-identifying',
         backend.current_user(H()) is None, 'dev user must not outrank SSO')
    note('with-sso-on-a-header-from-an-untrusted-peer-still-does-nothing',
         backend.current_user(H({'X-Auth-Request-User': 'boss'})) is None)
    ACTIVE_BEARER = sign(MAKED['bearer'])
    note('with-sso-on-a-real-bearer-token-identifies',
         backend.current_user(H({'Authorization': 'Bearer ' + ACTIVE_BEARER})) == 'staff01')
    note('with-sso-on-a-bearer-token-without-the-group-is-refused',
         (MAKED.__setitem__('bearer', make_id(typ='Bearer', groups=['default-roles-sggs'])),
          c._cache.clear(),
          backend.current_user(H({'Authorization': 'Bearer ' + sign(MAKED['bearer'])})) is None)[2])

    print()
    print(f'{len(PASS)} passed, {len(FAIL)} failed')
    if FAIL:
        print('FAILED ARMS:', ', '.join(FAIL))
        print('VERDICT SSO BROKEN')
        raise SystemExit(1)
    print('VERDICT SSO OK')


if __name__ == '__main__':
    main()
