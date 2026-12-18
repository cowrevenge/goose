"""Prove the SSO login against the real box and the real Keycloak (item 4).

    python prove_sso.py                       # http://10.0.0.93/
    python prove_sso.py --only http           # skip the browser half
    python prove_sso.py --only browser

Two halves on purpose.

The HTTP half asks the questions a browser cannot answer honestly: does an anonymous page request get
sent to the login, does /api/* answer 401 instead of bouncing into the IdP (a fetch that followed a
302 to Keycloak would die on CORS, not on auth), is /healthz still open for systemd, and - the one
that matters most, because it is the bug that used to be here - is an identity HEADER from a peer we
do not trust still refused? Before the trusted-peer rule, one curl with 'X-Auth-Request-User: boss'
was the entire authentication. Even after that rule, X-Forwarded-User stayed believed until nginx was
made to clear it (see deploy/nginx-goose-web.conf).

The browser half is the actual product: real headless Chrome, real Keycloak login form, real cookies.
ONE FRESH PROFILE PER IDENTITY, because Keycloak keeps its own SSO session and reusing a browser would
answer for whoever logged in first - which is how 'staff01' got a passing-looking line that was really
goose-test. It proves the three outcomes staff will see: an admin gets in, a team member gets in
without the admin panel, and somebody outside the team's group is refused.

Chrome is launched with creationflags so it never paints a window on Shane's desktop (standing rule).
"""
import argparse
import html
import http.cookiejar
import json
import os
import subprocess
import sys
import tempfile
import time
import urllib.error
import re
import urllib.parse
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from prove_desktop import Cdp, chrome_exe      # the CDP client + the local browser path

BOX = 'http://10.0.0.93'
IDP_HOST = '10.0.0.90'
ADMIN_CRED = r'C:\Users\Owner\Downloads\keycloak-goose-test.txt'
STAFF_CRED = r'C:\Users\Owner\Downloads\keycloak-staff01.txt'


def login_cookie(base, user, pw, timeout=30):
    """Run the whole authorization-code flow in Python and return our cowweb_session value.

    This is not a shortcut around the login: it goes to /login, meets Keycloak's real form, posts the
    real credentials to the real action URL (including the hidden fields Keycloak requires), follows
    the code back to /oidc/callback, and only then holds a cookie - the same four server passes a
    browser makes. It exists so a control can ask the backend things outside the page.
    """
    jar = http.cookiejar.CookieJar()
    opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar))

    def get(url, referer=None):
        h = {'User-Agent': 'goose-web-control/1.0', 'Accept': 'text/html,application/json'}
        if referer:
            h['Referer'] = referer
        req = urllib.request.Request(url, headers=h)
        with opener.open(req, timeout=timeout) as r:
            return r.geturl(), r.read().decode('utf-8', 'replace'), dict(r.headers)

    def post(url, form, referer=None):
        h = {'User-Agent': 'goose-web-control/1.0',
             'Content-Type': 'application/x-www-form-urlencoded',
             'Accept': 'text/html,application/xhtml+xml'}
        if referer:
            h['Referer'] = referer
        req = urllib.request.Request(url, data=urllib.parse.urlencode(form).encode(), headers=h)
        with opener.open(req, timeout=timeout) as r:
            return r.geturl(), r.read().decode('utf-8', 'replace'), dict(r.headers)

    here, page, _ = get(base + '/login')
    if 'name="username"' not in page and 'id="username"' not in page:
        here, page, _ = get(here)
    action = None
    m = re.search(r'<form[^>]+action="([^"]+)"', page)
    if m:
        action = html.unescape(m.group(1))
    if not action:
        # Keycloak 26 renders the form with an action we must reconstruct from the page's own fields
        m = re.search(r'action="([^"]+login-actions/authenticate[^"]*)"', page)
        if not m:
            return ''
        action = html.unescape(m.group(1))
    fields = {}
    for name, value in re.findall(r'<input[^>]+name="([^"]+)"[^>]*value="([^"]*)"', page):
        fields[name] = html.unescape(value)
    for name in re.findall(r'<input[^>]+name="([^"]+)"(?![^>]*value=)', page):
        fields.setdefault(name, '')
    fields['username'] = user
    fields['password'] = pw
    here, page, _ = post(action if action.startswith('http') else urllib.parse.urljoin(base, action),
                         fields, referer=here)
    for _ in range(3):
        if '/oidc/callback' in here or base in here:
            break
        Q = chr(34) + chr(39)          # avoid quote-escaping this through two layers of file writes
        pat = '(https?://[^' + Q + ']+/oidc/callback[^' + Q + ']*)'
        m = re.search(pat, page)
        if not m:
            break
        here, page, _ = get(html.unescape(m.group(1)), referer=here)
    for c in jar:
        if c.name == 'cowweb_session' and c.value:
            return c.value
    return ''


def load(path):
    d = {}
    if not os.path.isfile(path):
        return d
    for line in open(path, encoding='utf-8'):
        line = line.strip()
        if not line or line.startswith('#') or ':' not in line:
            continue
        k, _, v = line.partition(':')
        d[k.strip().lower().replace(' ', '_')] = v.strip()
    return d


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """The status WE care about is the first one. urllib's default follow swallowed the 302 and handed
    back the IdP's eventual answer, which made two honest arms look like failures."""
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


_NO = urllib.request.build_opener(_NoRedirect)


def raw(url, headers=None, method='GET', timeout=25, limit=4000):
    """One request, no cookie jar, no automatic redirect: the status IS the answer here."""
    req = urllib.request.Request(url, headers=headers or {}, method=method)
    try:
        with _NO.open(req, timeout=timeout) as r:
            return r.status, dict(r.headers), r.read(limit).decode('utf-8', 'replace')
    except urllib.error.HTTPError as e:
        return e.code, dict(e.headers or {}), (e.read() or b'').decode('utf-8', 'replace')[:limit]
    except Exception as e:
        return 0, {}, f'{type(e).__name__}: {e}'


def follow(url, timeout=30, max_hops=6):
    """Walk the redirect chain by hand and hand back where we landed.

    urllib's own handler returned 0 for a page that was plainly there; one raw() per hop is
    deterministic, and the last body is the one we assert on (Keycloak's form is bigger than a page of
    JSON, so the read limit is raised here)."""
    here, status, body = url, 0, ''
    for _ in range(max_hops):
        status, headers, body = raw(here, timeout=timeout, limit=200000)
        loc = headers.get('Location') or headers.get('location') or ''
        if status not in (301, 302, 303, 307, 308) or not loc:
            return status, here, body
        here = urllib.parse.urljoin(here, loc)
    return status, here, body


def with_chrome(fn):
    """One throwaway headless Chrome, run fn(cdp) in it, and be sure it is gone afterwards.

    creationflags=0x08000000 is the standing rule: no window may ever appear on Shane's desktop.
    """
    import socket
    s = socket.socket(); s.bind(('127.0.0.1', 0)); port = s.getsockname()[1]; s.close()
    prof = tempfile.mkdtemp(prefix='cowwebsso')
    exe = chrome_exe()
    proc = subprocess.Popen(
        [exe, '--headless=new', f'--remote-debugging-port={port}',
         f'--user-data-dir={prof}', '--no-first-run', '--no-default-browser-check',
         '--disable-gpu', '--window-size=1400,950', 'about:blank'],
        creationflags=0x08000000, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        tabs = None
        for _ in range(80):
            try:
                tabs = json.load(urllib.request.urlopen(
                    f'http://127.0.0.1:{port}/json/list', timeout=2))
                if tabs:
                    break
            except Exception:
                time.sleep(0.4)
        page = next((t for t in (tabs or []) if t.get('type') == 'page'), None)
        if not page:
            return {'error': 'no cdp page'}
        cdp = Cdp(page['webSocketDebuggerUrl'])
        cdp.send('Page.enable')
        cdp.send('Runtime.enable')
        return fn(cdp)
    finally:
        try:
            proc.terminate(); proc.wait(timeout=10)
        except Exception:
            proc.kill()


def sso_login(cdp, base, user, pw, do_logout=True):
    """Drive Keycloak's own form and report what the app did with the result."""
    out = {'at_app': False, 'whoami': None, 'admin': None, 'api_ok': False,
           'api_status': None, 'after_logout': None, 'cookie_visible': None,
           'refused': False, 'refused_reason': ''}
    cdp.send('Page.navigate', {'url': base + '/login'})
    on_idp = False
    for _ in range(60):
        url = cdp.eval('location.href') or ''
        if IDP_HOST in url:
            on_idp = True
            break
        if base in url and '/login' not in url:
            break                        # Keycloak still had a session for this person
        time.sleep(0.5)
    if on_idp:
        # Poll for the form. location.href names the IdP before the page is complete, and one shot at
        # querySelector is how a working login looked broken (the button list then showed Keycloak's
        # own 'Show password' control, i.e. we were still standing on the form we never filled).
        filled = 'no-form'
        for _ in range(20):
            filled = cdp.eval(f'''(() => {{
                const u = document.querySelector('input[name="username"]');
                const p = document.querySelector('input[name="password"]');
                if (!u || !p) return 'no-form';
                u.value = {json.dumps(user)}; p.value = {json.dumps(pw)};
                u.dispatchEvent(new Event('input', {{bubbles: true}}));
                p.dispatchEvent(new Event('input', {{bubbles: true}}));
                const b = document.querySelector('button#kc-login') ||
                          document.querySelector('input[type=submit]') ||
                          (u.form && u.form.querySelector('button'));
                if (!b) return 'no-button';
                b.click(); return 'clicked';
            }})()''')
            if filled == 'clicked':
                break
            time.sleep(0.6)
        out['fill'] = filled
        if filled != 'clicked':
            out['detail'] = filled
            out['url'] = cdp.eval('location.href')
            out['body'] = (cdp.eval('document.body ? document.body.innerText.slice(0,300) : ""') or '')
            return out
    for _ in range(90):
        url = cdp.eval('location.href') or ''
        body = cdp.eval('document.body ? document.body.innerText.slice(0,400) : ""') or ''
        low = body.lower()
        if 'not in the goose team group' in low or 'sign-in did not complete' in low:
            out['refused'] = True
            out['refused_reason'] = 'group' if 'group' in low else 'error'
            out['body'] = body[:140]
            return out
        if base in url and '/login' not in url:
            if url.rstrip('/') != base:
                cdp.send('Page.navigate', {'url': base + '/'})
                time.sleep(0.5)
            out['at_app'] = True
            break
        time.sleep(0.5)
    if not out['at_app']:
        out['url'] = cdp.eval('location.href')
        return out
    w = cdp.eval('''fetch('/whoami',{credentials:'include'})
                   .then(r=>r.status===200?r.json():{status:r.status})''')
    if isinstance(w, dict):
        out['whoami'] = w.get('user')
        out['admin'] = w.get('admin')
    s = cdp.eval('''fetch('/api/profiles',{credentials:'include'}).then(r=>r.status)''')
    out['api_status'] = s
    out['api_ok'] = s == 200
    out['cookie_visible'] = cdp.eval('''/cowweb_session=/.test(document.cookie)''')
    if not do_logout:
        # The caller only wants the session (an arm that continues in this tab must not be logged out of
        # it). Note this is the RETURN, not merely a do_logout= parameter - the first version added the
        # parameter, printed 'do_logout present: True' from grep of the signature, and still logged out.
        return out
    lo = cdp.eval('''fetch('/api/logout',{method:'POST',credentials:'include'})
                    .then(r=>r.json()).then(j=>j.logout||'/')''')
    if lo:
        # Go through Keycloak's end_session, and come BACK to our origin before asking again: fetching
        # a relative '/api/sessions' while the document is still on the IdP asks the IdP (404), which is
        # what made this arm fail on a logout that worked.
        cdp.send('Page.navigate', {'url': lo if str(lo).startswith('http') else base + str(lo)})
        back = False
        for _ in range(40):
            if base in (cdp.eval('location.href') or ''):
                back = True
                break
            time.sleep(0.5)
        out['logout_returned'] = back
        # Land on a page that is OURS and does not redirect: '/' bounces to /login to Keycloak, so a
        # relative fetch there runs on the IdP's origin and answers 404 (measured). /healthz is open,
        # same-origin, and never redirects - the right place to ask 'is my session really gone?'.
        cdp.send('Page.navigate', {'url': base + '/healthz'})
        time.sleep(1.0)
        out['after_logout'] = cdp.eval('''fetch('/api/sessions',{credentials:'include'}).then(r=>r.status)''')
    return out


LAST_LOGIN = {}


def sso_cookie(cdp, base, user, pw):
    """Log in through Keycloak in this tab and return our cowweb_session value.

    The other controls (prove_desktop.py) ask the backend directly with urllib; now that a header is
    not an identity, they need the same cookie the browser has. Reading it out of the browser's own jar
    is the honest way to get it - and Network.getCookies sees HttpOnly cookies, which document.cookie
    deliberately cannot.
    """
    global LAST_LOGIN
    LAST_LOGIN = sso_login(cdp, base, user, pw, do_logout=False) or {}
    try:
        cdp.send('Network.enable')
    except Exception:
        pass
    for _ in range(20):
        try:
            jar = cdp.send('Network.getCookies', {'urls': [base + '/']}) or {}
        except Exception:
            jar = {}
        for c in jar.get('cookies') or []:
            if c.get('name') == 'cowweb_session' and c.get('value'):
                return c['value']
        time.sleep(0.5)
    return ''


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--base', default=BOX)
    ap.add_argument('--only', default='', choices=['', 'http', 'browser'])
    a = ap.parse_args()
    base = a.base.rstrip('/')
    checks = []

    def note(label, ok, detail=''):
        checks.append((label, bool(ok)))
        print(f"  {'PASS' if ok else 'FAIL':4s} {label:40s} {str(detail)[:120]}", flush=True)

    # ------------------------------------------------------------------ HTTP half
    if a.only in ('', 'http'):
        st, h, b = raw(base + '/')
        note('anonymous-page-goes-to-the-login', st in (301, 302)
             and '/login' in (h.get('Location') or ''), f'{st} -> {h.get("Location")}')
        st, h, b = raw(base + '/login')
        loc = h.get('Location') or ''
        q = urllib.parse.parse_qs(urllib.parse.urlsplit(loc).query) if loc else {}
        note('login-bounces-to-keycloak', st in (301, 302) and IDP_HOST in loc,
             f'{st} {urllib.parse.urlsplit(loc).netloc}')
        note('login-sends-our-client-and-pkce',
             q.get('client_id') == ['goose-test'] and q.get('code_challenge_method') == ['S256']
             and q.get('code_challenge') and q.get('state') and q.get('nonce'),
             sorted(q))
        st2, final, page = follow(base + '/login')
        has_user = 'name="username"' in page or 'id="username"' in page
        has_pass = 'name="password"' in page or 'id="password"' in page
        note('keycloak-renders-a-login-form', st2 == 200 and has_user and has_pass,
             f'{st2} user={has_user} pass={has_pass} bytes={len(page)}')
        note('the-idp-accepted-our-auth-request', 'error=' not in final, final[:120])
        # A forged callback must not LOG HIM IN - that is the claim, and 401 was only ever a proxy for it.
        # Since the dead-end fix a recoverable refusal answers 302 to /login, so assert the invariant
        # directly: no session cookie is minted, the redirect goes to the sign-in (never into the app), and
        # with the bounce guard already set it must come back 401 rather than loop.
        st, h, b = raw(base + '/oidc/callback?state=bogus&code=bogus')
        setc = '; '.join(v for k, v in h.items() if k.lower() == 'set-cookie') if isinstance(h, dict) else str(h)
        minted = 'cowweb_session=' in setc and 'cowweb_session=;' not in setc
        loc = (h.get('Location') or h.get('location') or '') if isinstance(h, dict) else ''
        safe_redirect = st == 302 and loc.startswith('/login')
        note('a-forged-callback-does-not-log-you-in',
             (st == 401 or safe_redirect) and not minted,
             f'{st} minted_session_cookie={minted} location={loc[:60]!r}')
        st2, h2, b2 = raw(base + '/oidc/callback?state=bogus&code=bogus',
                          headers={'Cookie': 'cowweb_login_bounce=1'})
        note('a-second-forged-callback-is-a-page-not-a-loop', st2 == 401,
             f'{st2} - the bounce guard must end the retry')
        for path in ('/api/sessions', '/api/profiles', '/api/web-config'):
            st, h, b = raw(base + path)
            note(f'{path} needs a login', st == 401, f'{st} {b[:50]}')
        st, h, b = raw(base + '/healthz')
        note('healthz-stays-open-for-systemd', st == 200, st)
        st, h, b = raw(base + '/api/sessions', headers={'X-Auth-Request-User': 'goose-test'})
        note('an-identity-header-from-strangers-is-refused', st == 401,
             f'{st} - this used to be the whole login')
        st, h, b = raw(base + '/api/sessions', headers={'X-Forwarded-User': 'goose-test'})
        note('x-forwarded-user-is-not-believed', st == 401, st)
        st, h, b = raw(base + '/api/sessions',
                       headers={'Cookie': 'cowweb_session=not-a-real-session-value'})
        note('a-forged-cookie-is-refused', st == 401, st)
        st, h, b = raw(base + '/api/sessions', headers={'Authorization': 'Bearer not.a.token'})
        note('a-forged-bearer-token-is-refused', st == 401, st)

    # ------------------------------------------------------------------ browser half
    if a.only in ('', 'browser'):
        admin = load(ADMIN_CRED)
        staff = load(STAFF_CRED)
        people = []
        if admin.get('user') and admin.get('password'):
            people.append(('goose-test (admin)', admin['user'], admin['password'], True))
        for u, want_admin in (('staff01', False), ('goose-noentitle', None)):
            if staff.get(f'user_{u}') and staff.get(f'password_{u}'):
                people.append((u, staff[f'user_{u}'], staff[f'password_{u}'], want_admin))
        if not people:
            note('credentials-are-present', False, f'{ADMIN_CRED} / {STAFF_CRED}')
        note('chrome-is-installed', bool(chrome_exe()))
        for label, user, pw, want_admin in people:
            if not chrome_exe():
                break
            got = with_chrome(lambda cdp: sso_login(cdp, base, user, pw))
            if want_admin is None:
                note(f'{label}: refused-outside-the-group', got.get('refused') is True,
                     json.dumps(got)[:150])
                continue
            note(f'{label}: reaches-the-app-through-keycloak', got.get('at_app') is True,
                 json.dumps(got)[:150])
            note(f'{label}: the-backend-knows-who-they-are', got.get('whoami') == user,
                 f'{got.get("whoami")}')
            note(f'{label}: admin-panel-flag-is-{str(want_admin).lower()}',
                 got.get('admin') is want_admin, got.get('admin'))
            note(f'{label}: can-read-their-own-api', got.get('api_ok') is True,
                 got.get('api_status'))
            note(f'{label}: session-cookie-is-httponly', got.get('cookie_visible') is False,
                 got.get('cookie_visible'))
            if want_admin is False:
                note(f'{label}: logout-really-ends-the-session',
                     got.get('after_logout') == 401, got.get('after_logout'))

    bad = [c for c in checks if not c[1]]
    print()
    print(f'{len(checks) - len(bad)} passed, {len(bad)} failed')
    if bad:
        print('FAILED ARMS:', ', '.join(c[0] for c in bad))
        print('VERDICT SSO PROOF BROKEN')
        return 1
    print('VERDICT SSO PROOF OK')
    return 0


if __name__ == '__main__':
    sys.exit(main())
