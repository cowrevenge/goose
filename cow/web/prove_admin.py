"""Control for the Team (admin) drawer in the browser build (item 6).

Logs in through Keycloak as the ADMIN identity in real headless Chrome, then asks the questions Shane
actually set: does the left panel list every person on this box, does clicking one show their chat
names, does clicking a chat open it, does it say plainly that this is somebody else's conversation,
and are the stats real numbers rather than decoration? It also asserts the NEGATIVE that makes the
gate worth having: the same drawer is not offered to a staff member who lacks the role.

Credentials come from the Downloads files (the goose-test key for the admin identity, staff01 for the
plain one) - the Keycloak ADMIN key is never used here; that is item 5.

    python prove_admin.py
"""
import argparse
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import prove_sso as PS     # noqa: E402  (Cdp, chrome_exe, with_chrome, sso_login, load)

BASE = 'http://10.0.0.93'


def seed_a_chat(base, user, pw, text='Reply with exactly the word ADMINTOUR and nothing else.'):
    """Give one person a chat WITH a message in it, so the transcript arm can fail.

    Measured: the box had one stored chat and it had 0 messages, so 'clicking a chat opens it' could
    only ever report zero turns - an arm that cannot fail on a working feature. We create the chat
    through the app's own routes (as that person, via a real login) and wait for the turn to finish.
    """
    import json
    import urllib.request

    ck = PS.login_cookie(base, user, pw)
    if not ck:
        return False, 'no cookie'
    hdr = {'Cookie': f'cowweb_session={ck}', 'Content-Type': 'application/json'}

    def call(path, body=None, method='GET'):
        req = urllib.request.Request(base + path, headers=hdr, method=method,
                                     data=json.dumps(body).encode() if body is not None else None)
        try:
            with urllib.request.urlopen(req, timeout=60) as r:
                raw = r.read().decode('utf-8', 'replace')
                try:
                    return r.status, json.loads(raw)
                except Exception:
                    return r.status, {'raw': raw[:200]}
        except Exception as e:
            return 0, {'error': repr(e)[:160]}

    st, sess = call('/api/sessions', {'profile': 'Fast'}, 'POST')
    sid = (sess or {}).get('session_id') or (sess or {}).get('sessionId')
    if not sid:
        return False, f'create {st} {str(sess)[:120]}'
    st, job = call(f'/api/sessions/{sid}/prompt', {'text': text}, 'POST')
    if st != 200:
        return False, f'prompt {st} {str(job)[:120]}'
    for _ in range(90):
        st, js = call(f'/api/sessions/{sid}/messages')
        msgs = (js or {}).get('messages') or (js or {}).get('updates') or []
        if msgs:
            return True, f'{sid} has {len(msgs)} message(s)'
        time.sleep(2)
    return False, f'{sid} produced no messages'


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--base', default=BASE)
    # The gateway is where the chat allocations live, and cleanup needs it to know what this run created.
    ap.add_argument('--gateway', default=os.environ.get('GW', 'http://10.0.0.93:3281'))
    a = ap.parse_args()
    base = a.base.rstrip('/')
    checks = []

    def note(label, ok, detail=''):
        checks.append((label, bool(ok)))
        print(f"  {'PASS' if ok else 'FAIL':4s} {label:40s} {str(detail)[:130]}", flush=True)

    admin = PS.load(PS.ADMIN_CRED)
    staff = PS.load(PS.STAFF_CRED)
    au = admin.get('user')
    ap_ = admin.get('password')
    su = staff.get('user_staff01') or staff.get('user')
    sp = staff.get(f'password_{su}') or staff.get('password')
    note('credentials-are-on-disk', bool(au and ap_ and su and sp), f'admin={au} staff={su}')

    # --- seed: an admin walk over an empty box proves nothing about opening a chat
    seeded, detail = (False, 'no staff credentials')
    if su and sp:
        try:
            seeded, detail = seed_a_chat(base, su, sp)
        except Exception as e:
            seeded, detail = False, repr(e)[:160]
    note('a-chat-with-a-real-message-exists', seeded, detail)

    # --- the admin sees the drawer and can walk it
    def as_admin(cdp):
        # do_logout=False: sso_login ends with a real logout (that is its own arm in prove_sso), and an
        # arm that logs the tester out before asking anything else reports 'not signed in' on a box
        # that works.
        r = PS.sso_login(cdp, base, au, ap_, do_logout=False)
        who = cdp.eval('''fetch('/whoami',{credentials:'include'}).then(r=>r.json())''') or {}
        out = {'logged_in': who.get('user') == au, 'admin': bool(who.get('admin')),
               'button': False, 'people': [], 'chats': [], 'opened': None, 'banner': '',
               'stats_line': '',
               # if the login itself failed, the arms below would all fail with no reason. Keep the
               # login's own evidence in the result so one run tells us which step broke.
               'login': {k: r.get(k) for k in ('at_app', 'fill', 'url', 'refused',
                                               'refused_reason', 'body', 'api_status')}}
        for _ in range(20):
            if cdp.eval('''!!document.querySelector('[data-testid="web-admin-toggle"]')'''):
                out['button'] = True
                break
            time.sleep(0.6)
        if not out['button']:
            return out
        cdp.eval('''document.querySelector('[data-testid="web-admin-toggle"]').click()''')
        for _ in range(20):
            names = cdp.eval('''Array.from(document.querySelectorAll('[data-testid^="web-admin-user-"]'))
                                  .map(e => e.textContent || '')''') or []
            if names:
                out['people'] = names
                break
            time.sleep(0.5)
        # click the staff person and read their chats
        target = cdp.eval(f'''(() => {{
            const b = document.querySelector({chr(39)}[data-testid="web-admin-user-{su}"]{chr(39)});
            if (b) {{ b.click(); return true; }} return false;
        }})()''')
        out['clicked_user'] = bool(target)
        for _ in range(20):
            chats = cdp.eval('''Array.from(document.querySelectorAll('[data-testid^="web-admin-chat-"]'))
                                 .map(e => (e.textContent || '').trim())''') or []
            if chats:
                out['chats'] = chats
                break
            time.sleep(0.5)
        first = cdp.eval('''(() => { const b = document.querySelector('[data-testid^="web-admin-chat-"]');
                                 if (!b) return null; b.click(); return b.getAttribute('data-testid'); })()''')
        out['clicked_chat'] = first
        for _ in range(24):
            turns = cdp.eval('''document.querySelectorAll('[data-testid^="web-admin-turn-"]').length''') or 0
            if turns:
                out['opened'] = int(turns)
                break
            time.sleep(0.5)
        # textContent, not innerText: an element that is present but not laid out reports '' for
        # innerText in headless Chrome, and cdp.eval then handed back None - which read as 'the banner
        # is missing' on a panel that had it.
        out['banner'] = cdp.eval('''(document.querySelector('[data-testid="web-admin-transcript-banner"]')?.textContent || '')''') or ''
        out['panel'] = bool(cdp.eval('''!!document.querySelector('[data-testid="web-admin-panel"]')'''))
        # 'the admin panel is hidden by the collapse button' (Shane, 18 Dec). AppLayout paints the
        # navigation-collapse button at zIndex Z_INDEX.HEADER (100) in the top-left corner - on top of this
        # drawer's header. Only a HIT TEST proves that, so ask the browser what is actually at the pixels we
        # need: the 'Team' title and the Close button must resolve INSIDE the panel.
        # returnByValue gives the object back directly, so no JSON.parse/json.loads in Python - and the
        # last time I wrapped it in json.loads this file had no module-level `json` import (it is local to
        # seed_a_chat) and the arm crashed the run with a NameError instead of reporting.
        out['cover'] = cdp.eval(r"""(() => {
          const panel = document.querySelector('[data-testid=web-admin-panel]');
          if (!panel) return { missing: true };
          const b = panel.getBoundingClientRect();
          const at = (x, y) => {
            const e = document.elementFromPoint(x, y);
            return { tag: e ? e.tagName : null,
                     cls: e ? String(e.className || '').slice(0, 70) : null,
                     in_panel: !!(e && panel.contains(e)) };
          };
          const close = panel.querySelector('[data-testid=web-admin-close]');
          const cb = close ? close.getBoundingClientRect() : null;
          const nav = document.querySelector('button[title*="navigation" i], button[aria-label*="navigation" i]');
          const tb = nav ? nav.getBoundingClientRect() : null;
          return {
            panel_box: { x: Math.round(b.left), y: Math.round(b.top), w: Math.round(b.width), h: Math.round(b.height) },
            panel_z: getComputedStyle(panel).zIndex,
            title_at: at(b.left + 24, b.top + 16),
            refresh_at: (() => { const r = panel.querySelector('[data-testid=web-admin-refresh]');
                                 if (!r) return null; const q = r.getBoundingClientRect();
                                 return at(q.left + q.width / 2, q.top + q.height / 2); })(),
            close_at: cb ? at(cb.left + cb.width / 2, cb.top + cb.height / 2) : null,
            nav_toggle_box: tb ? { x: Math.round(tb.left), y: Math.round(tb.top),
                                   w: Math.round(tb.width), h: Math.round(tb.height),
                                   z: getComputedStyle(nav.parentElement || nav).zIndex } : null,
          }; })()""") or {}
        out['error'] = cdp.eval('''(document.querySelector('[data-testid="web-admin-error"]')?.textContent || '')''') or ''
        return out

    adm = PS.with_chrome(as_admin) if (au and ap_) else {}
    note('admin: signed-in', adm.get('logged_in') is True, f"login={adm.get('login')}")
    note('admin: sees-the-team-button', adm.get('button') is True, adm.get('error'))
    people = adm.get('people') or []
    note('admin: panel-lists-every-person',
         any(su in p for p in people) and any(au in p for p in people), people)
    note('admin: stats-are-real-numbers-not-decoration',
         all(any(t in p for t in ('chats', 'msgs', 'files')) for p in people) if people else False,
         people[:1])
    note('admin: clicking-a-person-shows-their-chats', bool(adm.get('chats')), (adm.get('chats') or [])[:3])
    note('admin: clicking-a-chat-opens-it', bool(adm.get('opened')), f"turns={adm.get('opened')}")
    note('admin: the-collapse-button-does-not-cover-the-drawer',
         bool((adm.get('cover') or {}).get('title_at', {}).get('in_panel')) and
         bool((adm.get('cover') or {}).get('close_at', {}).get('in_panel')) and
         bool((adm.get('cover') or {}).get('refresh_at', {}).get('in_panel')),
         str(adm.get('cover'))[:260])
    note('admin: it-says-whose-conversation-this-is',
         'read-only' in str(adm.get('banner')).lower() and su in str(adm.get('banner')),
         adm.get('banner'))
    # the audit promise is part of the product claim (backend logs ADMIN-VIEW lines), so the banner that
    # makes it visible to the admin is asserted too - a promise nobody checks is a rumour
    note('admin: the-banner-says-the-view-is-logged', 'logged' in str(adm.get('banner')).lower(),
         adm.get('banner'))

    # --- the staff member must not be offered the drawer at all
    def as_staff(cdp):
        PS.sso_login(cdp, base, su, sp, do_logout=False)
        who = cdp.eval('''fetch('/whoami',{credentials:'include'}).then(r=>r.json())''') or {}
        time.sleep(2.5)
        has = cdp.eval('''!!document.querySelector('[data-testid="web-admin-toggle"]')''')
        denied = None
        try:
            denied = cdp.eval('''fetch('/api/admin/users',{credentials:'include'}).then(r=>r.status)''')
        except Exception:
            denied = None
        return {'user': who.get('user'), 'admin': bool(who.get('admin')),
                'button': bool(has), 'users_status': denied,
                'login': {k: (PS.LAST_LOGIN or {}).get(k) for k in
                          ('at_app', 'fill', 'url', 'refused', 'refused_reason', 'body', 'api_status')}}

    stf = PS.with_chrome(as_staff) if (su and sp) else {}
    note('staff: signed-in-but-not-admin', stf.get('user') == su and stf.get('admin') is False, stf)
    note('staff: is-not-offered-the-drawer', stf.get('button') is False, stf.get('button'))
    note('staff: the-route-refuses-them-anyway', stf.get('users_status') == 403,
         stf.get('users_status'))

    # Same rule as prove_desktop: a control that litters gets turned off, and this one seeds a chat on
    # purpose so 'clicking a chat opens it' can fail. Delete what we created, through the product's DELETE.
    try:
        from prove_desktop import cleanup_control_chats
        cleanup_control_chats(base, a.gateway, su or 'staff01')
    except Exception as e:
        print(f'  .. admin control cleanup did not run: {type(e).__name__}: {e!r}', flush=True)

    bad = [c for c in checks if not c[1]]
    print()
    print(f'{len(checks) - len(bad)} passed, {len(bad)} failed')
    if bad:
        print('FAILED ARMS:', ', '.join(c[0] for c in bad))
        print('VERDICT ADMIN PANEL BROKEN')
        return 1
    print('VERDICT ADMIN PANEL OK')
    return 0


if __name__ == '__main__':
    sys.exit(main())
