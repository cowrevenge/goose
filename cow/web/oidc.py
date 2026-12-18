"""SSO for the goose team web app: the OpenID Connect authorization-code + PKCE flow, stdlib only.

Why this file exists
====================
Shane's item 4, 2026-12-18: 'begin keycloak session integration.. one Goose-test key, one admin
key (me)', then 'your job is to fix keycloak to work... you have full access'. The clients, the realm
user and the entitlement were created and proven from the admin REST, but the browser still got a
page with no identity: backend.py had --oidc/--issuer/--client-id flags, a cookie jar, and a comment
saying 'the SSO layer (or our own OIDC callback)' - and no callback. Nothing in the repo ever
redirected anyone to Keycloak, so 'SSO works' meant 'the IdP is configured'.

So this is that callback. One class, no dependencies (the brief's rule for this process is stdlib +
PyYAML; the YAML is only read for the model catalogue), because the thing it has to be right about -
verifying a token before handing a staff member a shell on our own box - is not something to delegate
to a wheel we cannot patch on a Sunday.

Against what
============
IdP      http://10.0.0.90:32080  realm 'sggs'   (measured: discovery answers 200 from the app box)
client   goose-test   confidential, standard flow, PKCE S256, redirect http://10.0.0.93/*
entitle  the token must carry 'llm-users' (the group we created for the team), otherwise 403
admin    the realm role 'goose-admins' decides who may see the admin panel (item 6)

Two ways a token is accepted, and both are verified
===================================================
1. the browser flow: we redirect to Keycloak, the code comes back to /oidc/callback, we exchange it
   for an id_token and CHECK IT (signature against the realm's JWKS, iss, aud, azp, exp/nbf, and the
   nonce we minted). The cookie we then mint is our own session - that is the only credential the
   browser ever holds after that.
2. a bearer token on the API (staff tools, and the box-side controls): verified the same way, or by
   the realm's introspection endpoint when the token has no kid to look up. Cached briefly by token
   hash so a chatty page does not hammer the IdP, with a TTL that never outlives the token itself.

Measured facts that shaped this file
====================================
- The realm has NO 'audience' client scope, so `aud` is 'account' (the client's own service account
  name), not 'goose-test'. Requiring aud == client_id would reject every good token: verify_aud is
  therefore only on when the claim names a client we recognise, and `azp` is checked instead. A
  control asserts this on a real token rather than trusting the comment.
- The group we need arrives in the 'groups' claim (an oidc-usermodel-group-mapper), not
  realm_access.roles - which is None on a user token here. groups_of() reads both anyway so the day
  somebody attaches the roles scope does not break login.
- Keycloak's own logout is the end_session_endpoint with id_token_hint + post_logout_redirect_uri.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import re
import secrets
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

DISCOVERY_TTL = 300.0
JWKS_TTL = 300.0
# A login attempt is not a machine race, it is a person: after /login the browser is sitting on KEYCLOAK's
# page typing a password. Five minutes was measured to be too tight for that (he was copy-pasting a new
# account's credentials and came back to 'login expired or state unknown' x4), so the window is ten. The
# state is still single-use and still never carries anything secret - the verifier lives here, not in the URL.
STATE_TTL = 600.0
CACHE_TTL = 60.0                  # bearer verification cache
CACHE_MAX = 200
CLOCK_SKEW = 60.0
NAME_RE = re.compile(r'^[A-Za-z0-9._-]{1,64}$')


class OidcError(Exception):
    """Raised with a message that names the fix. It goes to the journal and, where safe, to the page.

    `retry` says something the caller cannot infer from the text: whether the SAME login attempt can be
    tried again. Keycloak answering `temporarily_unavailable` is the IdP shrugging, not the login being
    wrong, and the old code destroyed the PKCE verifier on the way out - so the browser was left on a dead
    callback URL with 'go back and try again' as its only option (measured: 5 refusals in 13 seconds).
    """

    def __init__(self, message, retry=False):
        super().__init__(message)
        self.retry = bool(retry)


# What the token endpoint says when the problem is the IdP, not the login. Matched on the message this
# file raises, so a new wording is a visible miss rather than a silently non-retryable refusal.
RETRYABLE_TOKEN_MARKS = ('temporarily_unavailable', 'token exchange 0', 'token exchange 5',
                         'timed out', 'connection reset', 'connection refused', 'unavailable')


def retryable_token_error(message):
    m = str(message).lower()
    return any(k in m for k in RETRYABLE_TOKEN_MARKS)


def _b64u_bytes(s):
    s = str(s).strip().replace('-', '+').replace('_', '/')
    return base64.b64decode(s + '=' * (-len(s) % 4))


def _b64u_str(b):
    return base64.urlsafe_b64encode(b).rstrip(b'=').decode()


def _http(url, data=None, headers=None, timeout=8.0):
    """POST/GET and hand back (status, parsed-json-or-raw-text). Never raises for a 4xx - a token
    endpoint refusal carries the reason Keycloak actually wants, and the caller shows it."""
    req = urllib.request.Request(url, data=data, headers=headers or {})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            raw = r.read()
            body = raw.decode('utf-8', 'replace')
            try:
                return r.status, json.loads(body or '{}')
            except Exception:
                return r.status, body
    except urllib.error.HTTPError as e:
        raw = e.read() or b''
        body = raw.decode('utf-8', 'replace')
        try:
            return e.code, json.loads(body or '{}')
        except Exception:
            return e.code, body
    except Exception as e:
        raise OidcError(f'{urlsplit(url)}: {type(e).__name__}: {str(e)[:160]}')


def urlsplit(url):
    try:
        return urllib.parse.urlsplit(url).netloc
    except Exception:
        return '?'


# -------------------------------------------------------------------- RS256, by hand (PKCS#1 v1.5)
#
# DER DigestInfo prefix for SHA-256, then the digest; the padded block must equal this byte for byte.
_SHA256_PREFIX = bytes.fromhex('3031300d060960864801650304020105000420')


def rsa_verify(n, e, message, signature):
    """True iff `signature` is a valid RSASSA-PKCS1-v1_5 / SHA-256 signature by the key (n, e)."""
    try:
        if not n or not e:
            return False
        k = (n.bit_length() + 7) // 8
        s = int.from_bytes(signature, 'big')
        if s >= n:
            return False
        em = pow(s, e, n).to_bytes(k, 'big')
        digest = hashlib.sha256(message).digest()
        # EM = 0x00 || 0x01 || PS || 0x00 || T, and T is the DER DigestInfo plus the 32-byte digest.
        # PS is whatever is left - get the arithmetic wrong by two and every good signature is refused.
        pad = k - 3 - 32 - len(_SHA256_PREFIX)
        if pad < 8:
            return False
        want = b'\x00\x01' + b'\xff' * pad + b'\x00' + _SHA256_PREFIX + digest
        return hmac.compare_digest(em, want)
    except Exception:
        return False


class Client:
    """One OIDC client on one realm. Thread safe: the HTTP server is threaded."""

    def __init__(self, issuer, client_id, client_secret='', redirect_uri='',
                 post_logout_redirect='', scope='openid profile email',
                 require_group='llm-users', admin_group='goose-admins', timeout=8.0,
                 log=lambda *a: None):
        # Tolerate the spelling an operator will inevitably try: a DISCOVERY URL. Measured: the box's
        # own /etc/default/goose-web shipped with GOOSE_WEB_OIDC=.../.well-known/openid-configuration,
        # and appending discovery to THAT is a 404 that looks like 'Keycloak is down'.
        self.issuer = (issuer or '').rstrip('/')
        for suffix in ('/.well-known/openid-configuration', '/.well-known/openid-configuration/'):
            if self.issuer.endswith(suffix):
                self.issuer = self.issuer[:-len(suffix)].rstrip('/')
        self.issuer = self.issuer.rstrip('/')
        self.client_id = client_id or ''
        self.client_secret = client_secret or ''
        self.redirect_uri = redirect_uri or ''
        self.post_logout_redirect = post_logout_redirect or ''
        self.scope = scope or 'openid'
        self.require_group = (require_group or '').strip()
        self.admin_group = (admin_group or '').strip()
        self.timeout = timeout
        self.log = log
        self._lock = threading.Lock()
        self._disc = None
        self._disc_at = 0.0
        self._jwks = None
        self._jwks_at = 0.0
        self._states = {}
        self._cache = {}

    # ------------------------------------------------------------------ discovery / keys
    def discovery(self, force=False):
        with self._lock:
            if self._disc and not force and time.time() - self._disc_at < DISCOVERY_TTL:
                return self._disc
        if not self.issuer:
            raise OidcError('no issuer configured (GOOSE_WEB_OIDC)')
        url = self.issuer + '/.well-known/openid-configuration'
        st, body = _http(url, timeout=self.timeout)
        if st != 200 or not isinstance(body, dict) or 'authorization_endpoint' not in body:
            raise OidcError(f'discovery {st} from {urlsplit(url)}: '
                            f'{str(body)[:160] if isinstance(body, str) else "no authorization_endpoint"}')
        with self._lock:
            self._disc, self._disc_at = body, time.time()
        return body

    def endpoint(self, name, required=True):
        d = self.discovery()
        v = d.get(name)
        if not v and required:
            raise OidcError(f'discovery has no {name} - is {self.issuer} a realm (not /auth)?')
        return v or ''

    def _keys(self, force=False):
        with self._lock:
            if self._jwks and not force and time.time() - self._jwks_at < JWKS_TTL:
                return self._jwks
        st, body = _http(self.endpoint('jwks_uri'), timeout=self.timeout)
        keys = {}
        if st == 200 and isinstance(body, dict):
            for j in body.get('keys') or []:
                if j.get('kty') != 'RSA' or not j.get('n') or not j.get('e'):
                    continue
                try:
                    keys[j.get('kid')] = (int.from_bytes(_b64u_bytes(j['n']), 'big'),
                                          int.from_bytes(_b64u_bytes(j['e']), 'big'))
                except Exception:
                    continue
        if not keys:
            raise OidcError(f'jwks {st} from {self.endpoint("jwks_uri")!r} carried no RSA keys')
        with self._lock:
            self._jwks, self._jwks_at = keys, time.time()
        return keys

    # ------------------------------------------------------------------ the browser flow
    def begin(self, next_path='', redirect_uri=None):
        """Make a login attempt and return the URL to send the browser to.

        PKCE S256 is not decoration: the client is confidential but the redirect lands in a browser
        on a shared LAN, and code_verifier keeps a stolen code unusable. The nonce binds the id_token
        to THIS attempt, which is what stops an old (or someone else's) token replaying as you.
        """
        ru = redirect_uri or self.redirect_uri
        if not ru:
            raise OidcError('no redirect_uri configured (GOOSE_WEB_PUBLIC_URL or --redirect-uri)')
        verifier = _b64u_str(secrets.token_bytes(48))
        challenge = _b64u_str(hashlib.sha256(verifier.encode()).digest())
        state = secrets.token_urlsafe(18)
        nonce = secrets.token_urlsafe(18)
        with self._lock:
            now = time.time()
            for k in [k for k, v in self._states.items() if v['exp'] < now]:
                self._states.pop(k, None)
            self._states[state] = {'verifier': verifier, 'nonce': nonce,
                                   'next': next_path or '/', 'exp': now + STATE_TTL}
        params = {'client_id': self.client_id, 'redirect_uri': ru, 'response_type': 'code',
                  'scope': self.scope, 'state': state, 'nonce': nonce,
                  'code_challenge': challenge, 'code_challenge_method': 'S256'}
        return self.endpoint('authorization_endpoint') + '?' + urllib.parse.urlencode(params)

    def callback(self, query):
        """Finish a login. `query` is parse_qs output. Returns the session dict or raises OidcError."""
        state = (query.get('state') or [''])[0]
        code = (query.get('code') or [''])[0]
        err = (query.get('error') or [''])[0]
        if err:
            # `retry` is the whole point of this line: Keycloak's own error codes split into 'the IdP
            # shrugged' (try a fresh trip) and 'the login was wrong'. Guessing wrong here strands him on a
            # dead page (measured: authentication_expired, five times, while he pressed Back).
            raise OidcError(f'Keycloak said error={err} '
                            f'{(query.get("error_description") or [""])[0][:120]}',
                            retry=retryable_token_error(err) or 'expired' in str(err))
        if not state or not code:
            raise OidcError('callback has no code/state')
        with self._lock:
            st = self._states.get(state)               # PEEK. Spending it before the exchange is what
        if not st or st['exp'] < time.time():          # stranded the browser on a dead callback URL.
            with self._lock:
                self._states.pop(state, None)          # an expired/unknown attempt is gone either way
            raise OidcError('login expired or state unknown - go through /login again', retry=True)
        try:
            tok = self.exchange(code, st['verifier'])
        except OidcError as e:
            # The only question here is whether this attempt is still alive. If Keycloak shrugged
            # (temporarily_unavailable / a 5xx / the network), the code was never spent and the PKCE
            # verifier is still the thing that would let the SAME callback succeed on a retry - keep it
            # until its own expiry. If the IdP said invalid_grant, the code really is gone: spend it.
            if not retryable_token_error(e):
                with self._lock:
                    self._states.pop(state, None)
            raise
        with self._lock:
            self._states.pop(state, None)              # single use, ONCE IT WORKED
        if 'id_token' not in tok:
            raise OidcError('token endpoint answered without an id_token')
        claims = self.verify_id_token(tok['id_token'], st['nonce'])
        user, groups = self.user_of(claims)
        return {'user': user, 'groups': groups,
                'admin': self.is_admin(groups), 'access_token': tok.get('access_token') or '',
                'id_token': tok['id_token'], 'next': st['next']}

    def exchange(self, code, verifier):
        data = {'grant_type': 'authorization_code', 'code': code,
                'redirect_uri': self.redirect_uri, 'client_id': self.client_id,
                'code_verifier': verifier}
        if self.client_secret:
            data['client_secret'] = self.client_secret
        body = urllib.parse.urlencode(data).encode()
        st, out = _http(self.endpoint('token_endpoint'), data=body, timeout=self.timeout,
                        headers={'Content-Type': 'application/x-www-form-urlencoded'})
        if st != 200 or not isinstance(out, dict) or 'access_token' not in out:
            detail = out.get('error_description') or out.get('error') or str(out)[:160] \
                if isinstance(out, dict) else str(out)[:160]
            # invalid_grant = the code was spent, so the attempt is dead and the state should go with it.
            # Anything matching retryable_token_error (5xx, temporarily_unavailable, our own network
            # failure where st==0) means the code may still be good - leave the state for one retry.
            raise OidcError(f'token exchange {st}: {detail}',
                            retry=retryable_token_error(f'{st} {detail}'))
        return out

    def logout_url(self, id_token='', next_path='/'):
        ep = self.endpoint('end_session_endpoint', required=False)
        if not ep:
            return next_path or '/'
        q = {'post_logout_redirect_uri': self.post_logout_redirect or next_path or '/'}
        if id_token:
            q['id_token_hint'] = id_token
        q['client_id'] = self.client_id
        return ep + '?' + urllib.parse.urlencode(q)

    # ------------------------------------------------------------------ verification
    def verify_id_token(self, token, nonce=None, require_aud=True):
        """Check signature and claims. Fail closed: any doubt raises."""
        try:
            h64, p64, s64 = token.split('.')
        except Exception:
            raise OidcError('id_token is not a JWT')
        try:
            header = json.loads(_b64u_bytes(h64))
            claims = json.loads(_b64u_bytes(p64))
        except Exception as e:
            raise OidcError(f'id_token segments do not parse: {type(e).__name__}')
        if str(header.get('alg', '')).upper() not in ('RS256',):
            raise OidcError(f'id_token alg {header.get("alg")!r}: we only accept RS256')
        # Keycloak's id_token carries typ:"ID", not "JWT" (measured against the real realm; my offline
        # control signed typ=JWT and so never saw this). Refuse the typ that WOULD be an attack - a
        # refresh token or an access token presented as an id_token - and accept the two honest spellings.
        if str(claims.get('typ', 'JWT')).upper() not in ('JWT', 'ID', ''):
            raise OidcError(f'id_token typ {claims.get("typ")!r}')
        msg = (h64 + '.' + p64).encode()
        sig = _b64u_bytes(s64)
        kid = header.get('kid')
        keys = self._keys()
        key = keys.get(kid)
        if key is None:
            keys = self._keys(force=True)               # the realm rotated its key under us
            key = keys.get(kid)
        if key is None:
            raise OidcError(f'no JWKS key for kid {kid!r}')
        if not rsa_verify(key[0], key[1], msg, sig):
            raise OidcError('signature does not verify')
        now = time.time()
        if claims.get('exp') and now > float(claims['exp']) + CLOCK_SKEW:
            raise OidcError('token expired')
        if claims.get('nbf') and now + CLOCK_SKEW < float(claims['nbf']):
            raise OidcError('token not yet valid')
        if str(claims.get('iss', '')).rstrip('/') != self.issuer:
            raise OidcError(f'iss {claims.get("iss")!r} != {self.issuer!r}')
        if nonce is not None and claims.get('nonce') != nonce:
            raise OidcError('nonce does not match this login attempt')
        if require_aud:
            aud = claims.get('aud')
            auds = {aud} if isinstance(aud, str) else set(aud or [])
            # The realm has no 'audience' client scope, so aud is 'account'. Accept that (and the
            # client's own name) and lean on azp + the signature; refuse anything else, which is the
            # case that would let another realm client's token in.
            ok = {self.client_id, self.issuer.rsplit('/', 1)[-1], 'account', self.client_id + '-service-account'}
            if auds and not (auds & ok):
                raise OidcError(f'aud {sorted(auds)} is not this app')
        if claims.get('azp') and claims['azp'] != self.client_id:
            raise OidcError(f'azp {claims["azp"]!r} is not {self.client_id!r}')
        return claims

    def claims_from_bearer(self, token):
        """Verify an Authorization: Bearer token. Cached by hash for CACHE_TTL, never past exp."""
        if not token:
            return None
        key = hashlib.sha256(token.encode()).hexdigest()
        now = time.time()
        with self._lock:
            hit = self._cache.get(key)
            if hit and hit[0] > now:
                return hit[1]
        claims = None
        try:
            claims = self.verify_id_token(token, nonce=None)
            if claims.get('typ') not in ('Bearer', 'JWT', None):
                claims = None
        except OidcError as e:
            self.log(f'bearer jwt path refused: {e}; trying introspection')
        if claims is None:
            claims = self.introspect(token)
        if claims is None:
            with self._lock:
                self._cache.pop(key, None)
            return None
        exp = float(claims.get('exp') or (now + CACHE_TTL))
        with self._lock:
            if len(self._cache) > CACHE_MAX:
                self._cache.clear()
            self._cache[key] = (min(exp, now + CACHE_TTL), claims)
        return claims

    def introspect(self, token):
        ep = self.endpoint('introspection_endpoint', required=False)
        if not ep or not self.client_id:
            return None
        data = {'token': token, 'client_id': self.client_id}
        if self.client_secret:
            data['client_secret'] = self.client_secret
        st, out = _http(ep, data=urllib.parse.urlencode(data).encode(), timeout=self.timeout,
                        headers={'Content-Type': 'application/x-www-form-urlencoded'})
        if st == 200 and isinstance(out, dict) and out.get('active'):
            return out
        return None

    # ------------------------------------------------------------------ identity + entitlement
    def user_of(self, claims):
        user = str(claims.get('preferred_username') or claims.get('email') or '').strip().lower()
        if not user:
            sub = str(claims.get('sub') or '')
            user = 'kc-' + hashlib.sha256(sub.encode()).hexdigest()[:12] if sub else ''
        if not NAME_RE.match(user):
            raise OidcError(f'username {user!r} is not usable as a home directory name')
        return user, self.groups_of(claims)

    @staticmethod
    def groups_of(claims):
        """Every entitlement the token can carry, in one flat set.

        Keycloak puts groups in 'groups' only if a mapper asked for it, roles in realm_access /
        resource_access, and this realm does the first. Read all three so whichever way the realm is
        configured tomorrow, staff still get in - and so a missing claim is a refusal, not a surprise.
        """
        out = set()
        for g in (claims.get('groups') or []):
            out.add(str(g))
        for g in ((claims.get('realm_access') or {}).get('roles') or []):
            out.add(str(g))
        for rc in (claims.get('resource_access') or {}).values():
            for g in ((rc or {}).get('roles') or []):
                out.add(str(g))
        return {g.strip('/') for g in out if g}

    def entitled(self, groups):
        if not self.require_group:
            return True
        want = self.require_group.lower()
        return any(want == g.lower() or g.lower().endswith('/' + want) for g in groups)

    def is_admin(self, groups):
        if not self.admin_group:
            return False
        want = self.admin_group.lower()
        return any(want == g.lower() or g.lower().endswith('/' + want) for g in groups)


def secret_from(arg):
    """Accept a secret directly, or '@<path>' to read it from a file the service account owns.

    The unit file is world-readable through systemd's EnvironmentFile unless we do this, and the
    client secret is the thing that lets someone mint tokens as our app.
    """
    v = (arg or '').strip()
    if v.startswith('@'):
        try:
            with open(v[1:], 'r', encoding='utf-8') as f:
                for line in f:
                    line = line.strip()
                    if line and not line.startswith('#'):
                        if ':' in line and line.split(':')[0].strip().lower() in (
                                'client_secret', 'client secret'):
                            return line.split(':', 1)[1].strip()
                        return line
        except Exception as e:
            raise SystemExit(f'FATAL: client secret file {v[1:]!r} unreadable: {e}')
    return v
