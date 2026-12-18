"""Offline control for the sign-in refusal he hit (18 Dec 22:25 JST, screenshot).

His browser sat on `10.0.0.93/oidc/callback?state=...` showing 'Sign-in did not complete'. The box journal
named it:

    /oidc/callback refused: login expired or state unknown - go through /login again      x4
    /oidc/callback refused: Keycloak said error=temporarily_unavailable authentication_expired

Five refusals in thirteen seconds. That is a man pressing Back on a page whose only advice was 'go back and
try again' - and the callback URL is SPENT, so back can never work. Two product defects, both fixed, and
this file is the arm that would have caught them:

  1. oidc.py spent the PKCE state BEFORE the token exchange (`self._states.pop(state)`), so when Keycloak
     shrugged (temporarily_unavailable - the code was never consumed) the attempt was unrecoverable: no
     retry could ever succeed because the verifier was gone. Now the state is PEEKED and only spent when
     the attempt is genuinely dead.
  2. backend.py answered a refusal with a dead-end page. Now a recoverable refusal bounces the browser
     through /login ONCE (a short cookie is the loop guard) and preserves where he was going; a second
     failure shows a page that says so and links to a fresh attempt.

Nothing here touches the network: the seams are `exchange`, `verify_id_token` and `user_of`, and the
decisions under test are `OidcClient.callback`'s state bookkeeping and the module-level
`oidc_refusal_plan` / `retryable_token_error` the shipping code calls.
"""
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import oidc                                    # noqa: E402
import backend                                 # noqa: E402

checks = []


def note(name, ok, detail=''):
    checks.append((name, bool(ok)))
    print(f'  {"PASS" if ok else "FAIL"} {name:<46} {detail}'[:220])


def client_with(exchange_impl):
    c = oidc.Client('http://kc.invalid/realms/sggs', 'goose-test', client_secret='s',
                    redirect_uri='http://10.0.0.93/oidc/callback')
    # Discovery and JWKS are network; the decisions under test are the state bookkeeping in callback(),
    # so stub the transport at the seam and keep begin()/callback() themselves the shipping code.
    c.discovery = lambda force=False: {'authorization_endpoint': 'http://kc.invalid/auth',
                                       'token_endpoint': 'http://kc.invalid/token',
                                       'jwks_uri': 'http://kc.invalid/jwks',
                                       'end_session_endpoint': 'http://kc.invalid/logout'}
    c.exchange = exchange_impl
    c.verify_id_token = lambda tok, nonce=None: {'sub': 'u1', 'nonce': nonce}
    c.user_of = lambda claims: ('staff01', {'llm-users', 'goose-admins'})
    return c


def begin(c):
    """Start a real login attempt so the state, verifier and nonce are the shipping ones."""
    url = c.begin('/chats/42')
    state = url.split('state=')[1].split('&')[0]
    return state


# ---------------------------------------------------------------- 1. state is not burned by an IdP shrug
ok_state = True
c = client_with(lambda code, verifier: (_ for _ in ()).throw(
    oidc.OidcError('token exchange 503: temporarily_unavailable', retry=True)))
st = begin(c)
try:
    c.callback({'state': [st], 'code': ['abc']})
    note('temporarily_unavailable raises', False, 'it should have raised')
except oidc.OidcError as e:
    note('temporarily_unavailable raises', True, str(e)[:70])
    note('...and says it is retryable', getattr(e, 'retry', False), f'retry={getattr(e, "retry", None)}')
kept = st in c._states
note('THE STATE SURVIVES AN IdP SHRUG (the fix)', kept,
     f'states={list(c._states)} - before this fix it was popped before the exchange, so no retry could work')
if kept:
    c.exchange = lambda code, verifier: {'access_token': 'a', 'id_token': 'i'}
    try:
        s = c.callback({'state': [st], 'code': ['abc']})
        note('...and the SAME callback then completes', s['user'] == 'staff01',
             f'user={s.get("user")} next={s.get("next")!r}')
    except oidc.OidcError as e:
        note('...and the SAME callback then completes', False, str(e)[:80])
    note('a completed attempt spends the state (no double-spend)', st not in c._states,
         f'states={list(c._states)}')

# ---------------------------------------------------------------- 2. invalid_grant IS dead: spend it
c = client_with(lambda code, verifier: (_ for _ in ()).throw(
    oidc.OidcError('token exchange 400: invalid_grant', retry=False)))
st = begin(c)
try:
    c.callback({'state': [st], 'code': ['abc']})
except oidc.OidcError:
    pass
note('invalid_grant SPENDS the attempt', st not in c._states,
     'the code really is consumed at Keycloak, so keeping the state would only invite replays')

# ---------------------------------------------------------------- 3. an unknown state asks for /login
c = client_with(lambda code, verifier: {'access_token': 'a', 'id_token': 'i'})
try:
    c.callback({'state': ['never-seen'], 'code': ['abc']})
    note('unknown state refused', False, 'it accepted a state it never issued')
except oidc.OidcError as e:
    note('unknown state refused', True, str(e)[:70])
    note('...and is retryable (a fresh /login fixes it)', getattr(e, 'retry', False))

# ---------------------------------------------------------------- 4. an expired state is gone
c = client_with(lambda code, verifier: {'access_token': 'a', 'id_token': 'i'})
st = begin(c)
c._states[st]['exp'] = time.time() - 1
try:
    c.callback({'state': [st], 'code': ['abc']})
    note('expired state refused', False, 'an expired attempt was accepted')
except oidc.OidcError:
    note('expired state refused', True)
    note('...and is removed, not left to rot', st not in c._states)

# ---------------------------------------------------------------- 4b. a slow human is not an expired attempt
# He was copy-pasting credentials on Keycloak's page when the state expired at 300 s, so the window is 600.
# This arm fails on the old constant: 420 s is inside the new window and outside the old one.
c = client_with(lambda code, verifier: {'access_token': 'a', 'id_token': 'i'})
st = begin(c)
c._states[st]['exp'] = time.time() + oidc.STATE_TTL - 420
try:
    s = c.callback({'state': [st], 'code': ['abc']})
    note('a login attempt 7 minutes old still completes', s['user'] == 'staff01',
         f'STATE_TTL={oidc.STATE_TTL}s')
except oidc.OidcError as e:
    note('a login attempt 7 minutes old still completes', False, str(e)[:80])

# ---------------------------------------------------------------- 5. the retry classifier itself
note('classifier: 503 temporarily_unavailable is retryable',
     oidc.retryable_token_error('token exchange 503: temporarily_unavailable'))
note('classifier: network failure (st=0) is retryable',
     oidc.retryable_token_error('token exchange 0: timed out'))
note('classifier: invalid_grant is NOT',
     not oidc.retryable_token_error('token exchange 400: invalid_grant'),
     'this is the known answer that keeps the rule from meaning "always keep it"')

# ---------------------------------------------------------------- 6. the refusal plan (the page/redirect)
act, target, detail = backend.oidc_refusal_plan(oidc.OidcError('login expired', retry=True),
                                                bounced=False, next_path='/chats/42')
note('recoverable refusal bounces to /login', act == 'bounce' and '/login' in (target or ''),
     f'{act} {target!r}')
note('...and preserves where he was going', 'chats%2F42' in (target or '') or '/chats/42' in (target or ''),
     f'target={target!r}')
act2, _, _ = backend.oidc_refusal_plan(oidc.OidcError('login expired', retry=True),
                                       bounced=True, next_path='/')
note('a SECOND failure does not bounce again (no loop)', act2 == 'page', act2)
act3, _, d3 = backend.oidc_refusal_plan(oidc.OidcError('bad nonce', retry=False),
                                        bounced=False, next_path='/')
note('a non-recoverable refusal shows the page', act3 == 'page' and 'refused' in d3, act3)

# ---------------------------------------------------------------- 7. the cookies round-trip
class Fake:
    def __init__(self, cookie):
        self.headers = {'Cookie': cookie}


h = Fake('cowweb_session=xyz; cowweb_login_bounce=1; cowweb_login_next=%2Fchats%2F42')
note('any_cookie reads the bounce guard', backend.any_cookie(h, 'cowweb_login_bounce') == '1')
note('any_cookie unquotes the destination', backend.any_cookie(h, 'cowweb_login_next') == '/chats/42',
     backend.any_cookie(h, 'cowweb_login_next'))
note('the session cookie is not read as an auxiliary one',
     backend.any_cookie(h, 'cowweb_session') == 'xyz' and backend.any_cookie(h, 'nope') == '')
c2 = backend.aux_cookie('cowweb_login_bounce', '1', max_age=60)['Set-Cookie']
note('the bounce cookie is short-lived and SameSite=Lax',
     'Max-Age=60' in c2 and 'SameSite=Lax' in c2 and 'cowweb_login_bounce=1' in c2, c2[:90])

bad = [n for n, o in checks if not o]
print('=' * 46)
print(f'VERDICT OIDC RETRY {"OK" if not bad else "BROKEN: " + ", ".join(bad)} ({len(checks)} arms)')
sys.exit(0 if not bad else 1)
