"""Prove the SSO login against the real box and the real Keycloak (item 4).

    python prove_sso.py                       # http://10.0.0.93/
    python prove_sso.py --only http           # skip the browser half

Two halves on purpose.

The HTTP half asks the questions a browser cannot answer honestly: does an anonymous page request get
sent to the login, does /api/* answer 401 instead of bouncing into the IdP (a fetch that followed a
302 to Keycloak would die on CORS, not on auth), is /healthz still open for systemd, and - the one
that matters most, because it is the bug that used to be here - is an identity HEADER from a peer we
do not trust still refused? Before the trusted-peer rule, one curl with 'X-Auth-Request-User: boss'
was the entire authentication.

The browser half is the actual product: real headless Chrome, real Keycloak login form, real cookies,
filled with the goose-test / staff01 / goose-noentitle credentials. It proves the three outcomes that
staff will see: an admin gets in, a team member gets in without the admin panel, and somebody outside
the team's group is refused.

Chrome is launched with creationflags so it never paints a window on Shane's desktop (standing rule).
"""
import argparse
import json
import os
import subprocess
import sys
import tempfile
import time
import urllib.parse
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from prove_desktop import Cdp, chrome_exe      # the CDP client + the local browser path

BOX = 'http://10.0.0.93'
IDP_HOST = '10.0.0.90'
ADMIN_CRED = r'C:\Users\Owner\Downloads\keycloak-goose-test.txt'
STAFF_CRED = r'C:\Users\Owner\Downloads\keycloak-staff01.txt'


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


def raw(url, headers=None, method='GET', timeout=25):
    """One request, no cookie jar, no automatic redirect: the status IS the answer here."""
    req = urllib.request.Request(url, headers=headers or {}, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, dict(r.headers), r.read(4000).decode('utf-8', 'replace')
    except urllib.error.HTTPError as e:
        return e.code, dict(e.headers or {}), (e.read() or b'').decode('utf-8', 'replace')[:4000]
    except Exception as e:
        return 0, {}, f'{type(e).__name__}: {e}'


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--base', default=BOX)
    ap.add_argument('--only', default='', choices=['', 'http', 'browser'])
    a = ap.parse_args()
    base = a.base.rstrip('/')
    checks = []

    def note(label, ok, detail=''):
        checks.append((label, bool(ok)))
        print(f"  {'PASS' if ok else 'FAIL':4s} {label:38s} {str(detail)[:120]}", flush=True)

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
        st, h, b = raw(base + '/oidc/callback?state=bogus&code=bogus')
        note('a-forged-callback-does-not-log-you-in', st == 401, st)
        st, h, b = raw(base + '/api/sessions')
        note('api-without-identity-is-401', st == 401, f'{st} {b[:60]}')
        st, h, b = raw(base + '/api/profiles')
        note('profiles-need-a-login-too', st == 401, st)
        st, h, b = raw(base + '/healthz')
        note('healthz-stays-open-for-systemd', st == 200, st)
        st, h, b = raw(base + '/api/sessions', headers={'X-Auth-Request-User': 'goose-test'})
        note('an-identity-header-from-strangers-is-refused', st == 401,
             f'{st} - this used to be the whole login')
        st, h, b = raw(base + '/api/sessions', headers={'X-Forwarded-User': 'goose-test'})
        note('the-same-for-x-forwarded-user', st == 401, st)
        st, h, b = raw(base + '/api/sessions',
                       headers={'Cookie': 'cowweb_session=not-a-real-session-value'})
        note('a-forged-cookie-is-refused', st == 401, st)
        st, h, b = raw(base + '/api/sessions',
                       headers={'Authorization': 'Bearer not.a.token'})
        note('a-forged-bearer-token-is-refused', st == 401, st)

    # ------------------------------------------------------------------ browser half
    if a.only in ('', 'browser'):
        admin = load(ADMIN_CRED)
        staff = load(STAFF_CRED)
        people = []
        if admin.get('user') and admin.get('password'):
            people.append(('goose-test (admin)', admin['user'], admin['password']))
        for u in ('staff01', 'goose-noentitle'):
            if staff.get(f'user_{u}') and staff.get(f'password_{u}'):
                people.append((u, staff[f'user_{u}'], staff[f'password_{u}']))
        if not people:
            note('credentials-are-present', False, f'{ADMIN_CRED} / {STAFF_CRED}')
        exe = chrome_exe()
        if not exe:
            note('chrome-is-installed', False)
        else:
            import socket
            s = socket.socket(); s.bind(('127.0.0.1', 0)); port = s.getsockname()[1]; s.close()
            prof = tempfile.mkdtemp(prefix='cowwebsso')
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
                    note('chrome-responded-to-cdp', False)
                else:
                    cdp = Cdp(page['webSocketDebuggerUrl'])
                    cdp.send('Page.enable')
                    cdp.send('Runtime.enable')
                    for label, user, pw in people:
                        got = sso_login(cdp, base, user, pw)
                        if label == 'goose-noentitle':
                            note(f'{label}: refused-outside-the-group',
                                 got.get('refused') is True, json.dumps(got)[:140])
                            continue
                        note(f'{label}: reaches-the-app-through-keycloak',
                             got.get('at_app') is True, json.dumps(got)[:140])
                        note(f'{label}: the-backend-knows-who-they-are',
                             got.get('whoami') == user, f"{got.get('whoami')}")
                        want_admin = label.endswith('(admin)')
                        note(f'{label}: admin-panel-flag-is-{str(want_admin).lower()}',
                             got.get('admin') is want_admin, got.get('admin'))
                        # a real authenticated API call from inside the page
                        note(f'{label}: can-read-their-own-api', got.get('api_ok') is True,
                             got.get('api_status'))
                        if label == 'staff01':
                            note(f'{label}: logout-really-ends-the-session',
                                 got.get('after_logout') == 401, got.get('after_logout'))
                        # the page must not be able to read the session cookie (HttpOnly)
                        note(f'{label}: session-cookie-is-httponly', got.get('cookie_visible') is False,
                             got.get('cookie_visible'))
            finally:
                try:
                    proc.terminate(); proc.wait(timeout=10)
                except Exception:
                    proc.kill()

    bad = [c for c in checks if not c[1]]
    print()
    print(f'{len(checks) - len(bad)} passed, {len(bad)} failed')
    if bad:
        print('FAILED ARMS:', ', '.join(c[0] for c in bad))
        print('VERDICT SSO PROOF BROKEN')
        return 1
    print('VERDICT SSO PROOF OK')
    return 0


def sso_login(cdp, base, user, pw):
    """Drive Keycloak's own form and report what the app did with the result."""
    out = {'at_app': False, 'whoami': None, 'admin': None, 'api_ok': False,
           'api_status': None, 'after_logout': None, 'cookie_visible': None, 'refused': False}
    cdp.send('Page.navigate', {'url': base + '/login'})
    on_idp = False
    for _ in range(60):
        url = cdp.eval('location.href') or ''
        if IDP_HOST in url:
            on_idp = True
            break
        if '/login' not in url and base in url:
            break                     # already logged in from a previous profile run
        time.sleep(0.5)
    if on_idp:
        filled = cdp.eval(f'''(() => {{
            const u = document.querySelector('input[name="username"]');
            const p = document.querySelector('input[name="password"]');
            if (!u || !p) return 'no-form';
            u.value = {json.dumps(user)}; p.value = {json.dumps(pw)};
            const b = document.querySelector('button#kc-login') ||
                      document.querySelector('input[type=submit]') ||
                      (u.form && u.form.querySelector('button'));
            if (!b) return 'no-button';
            b.click(); return 'clicked';
        }})()''')
        if filled != 'clicked':
            out['detail'] = filled
            return out
    for _ in range(80):
        url = cdp.eval('location.href') or ''
        body = cdp.eval('document.body ? document.body.innerText.slice(0,400) : ""') or ''
        if base in url and 'not in the goose team group' not in body.lower():
            if url.rstrip('/') != base:
                cdp.send('Page.navigate', {'url': base + '/'})
            out['at_app'] = True
            break
        if 'not in the goose team group' in body.lower():
            out['refused'] = True
            out['at_app'] = False
            return out
        time.sleep(0.5)
    if not out['at_app']:
        out['url'] = cdp.eval('location.href')
        return out
    w = cdp.eval('''fetch('/whoami',{credentials:'include'}).then(r=>r.status===200?r.json():{status:r.status})''')
    if isinstance(w, dict):
        out['whoami'] = w.get('user')
        out['admin'] = w.get('admin')
    s = cdp.eval('''fetch('/api/profiles',{credentials:'include'}).then(r=>r.status)''')
    out['api_status'] = s
    out['api_ok'] = s == 200
    out['cookie_visible'] = cdp.eval('''/cowweb_session=/.test(document.cookie)''')
    lo = cdp.eval('''fetch('/api/logout',{method:'POST',credentials:'include'})
                    .then(r=>r.json()).then(j=>j.logout||'/')''')
    if lo:
        cdp.send('Page.navigate', {'url': base + '/login'})
        time.sleep(1.0)
    out['after_logout'] = cdp.eval('''fetch('/api/sessions',{credentials:'include'}).then(r=>r.status)''')
    return out


if __name__ == '__main__':
    sys.exit(main())
