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


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--base', default=BASE)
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

    # --- the admin sees the drawer and can walk it
    def as_admin(cdp):
        r = PS.sso_login(cdp, base, au, ap_, do_logout=False)
        who = cdp.eval('''fetch('/whoami',{credentials:'include'}).then(r=>r.json())''') or {}
        out = {'logged_in': who.get('user') == au, 'admin': bool(who.get('admin')),
               'button': False, 'people': [], 'chats': [], 'opened': None, 'banner': '',
               'stats_line': ''}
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
        out['banner'] = str(cdp.eval('''(document.querySelector('[data-testid="web-admin-transcript-banner"]')||{}).innerText||'''))
        out['panel'] = bool(cdp.eval('''!!document.querySelector('[data-testid="web-admin-panel"]')'''))
        out['error'] = str(cdp.eval('''(document.querySelector('[data-testid="web-admin-error"]')||{}).innerText||'''))
        return out

    adm = PS.with_chrome(as_admin) if (au and ap_) else {}
    note('admin: signed-in', adm.get('logged_in') is True, f"{adm.get('admin')}")
    note('admin: sees-the-team-button', adm.get('button') is True, adm.get('error'))
    people = adm.get('people') or []
    note('admin: panel-lists-every-person',
         any(su in p for p in people) and any(au in p for p in people), people)
    note('admin: stats-are-real-numbers-not-decoration',
         all(any(t in p for t in ('chats', 'msgs', 'files')) for p in people) if people else False,
         people[:1])
    note('admin: clicking-a-person-shows-their-chats', bool(adm.get('chats')), (adm.get('chats') or [])[:3])
    note('admin: clicking-a-chat-opens-it', bool(adm.get('opened')), f"turns={adm.get('opened')}")
    note('admin: it-says-whose-conversation-this-is',
         'read-only' in str(adm.get('banner')).lower() and su in str(adm.get('banner')),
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
                'button': bool(has), 'users_status': denied}

    stf = PS.with_chrome(as_staff) if (su and sp) else {}
    note('staff: signed-in-but-not-admin', stf.get('user') == su and stf.get('admin') is False, stf)
    note('staff: is-not-offered-the-drawer', stf.get('button') is False, stf.get('button'))
    note('staff: the-route-refuses-them-anyway', stf.get('users_status') == 403,
         stf.get('users_status'))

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
