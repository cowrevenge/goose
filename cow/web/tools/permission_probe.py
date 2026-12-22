"""Fast driver for the permission-card and mid-turn-reload arms (cow/web/approval_arms.py).

Why: prove_desktop runs those arms inside a ~30 minute sweep, and the first round of the permission arms needed
three edits to get right (the card never appeared at all until I found that GOOSE_MODE 'auto' makes the ACP
provider answer its own permission request). Iterating that slowly means guessing. This boots its own browser,
runs ONLY those arms against the shipped bundle, and answers in about four minutes - calling the SAME
ApprovalArms class, so a pass here is the same claim as a pass there.

  python tools/permission_probe.py                 # permission arms + the reload arm
  python tools/permission_probe.py --permission-only
  python tools/permission_probe.py --user staff01 --url http://10.0.0.93/
"""
import argparse
import json
import os
import re
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))   # cow/web
from prove_desktop import (Cdp, api_json, browser_login, cdp_click, chrome_exe,  # noqa: E402
                           cleanup_control_chats, open_chat)
from approval_arms import ApprovalArms  # noqa: E402

checks = []


def note(label, ok, detail=''):
    checks.append((label, bool(ok), str(detail)[:200]))
    print(f"  {'PASS' if ok else 'FAIL':4s} {label:34s} {str(detail)[:150]}", flush=True)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--url', default='http://10.0.0.93/')
    ap.add_argument('--gateway', default='http://10.0.0.93:3281')
    ap.add_argument('--user', default='staff01')
    ap.add_argument('--profile', default='Fast')
    ap.add_argument('--permission-only', action='store_true')
    ap.add_argument('--reload-only', action='store_true',
                    help='run just the mid-turn F5 arm (the fast loop while fixing it)')
    a = ap.parse_args()
    base = a.url.rstrip('/')

    exe = chrome_exe()
    if not exe:
        print('VERDICT NO CHROME')
        return 2
    s = socket.socket(); s.bind(('127.0.0.1', 0)); port = s.getsockname()[1]; s.close()
    prof = tempfile.mkdtemp(prefix='cowwebperm')
    proc = subprocess.Popen([exe, '--headless=new', f'--remote-debugging-port={port}',
                             f'--user-data-dir={prof}', '--no-first-run', '--no-default-browser-check',
                             '--disable-gpu', '--window-size=1400,950', 'about:blank'],
                            creationflags=0x08000000,
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        tabs = None
        for _ in range(80):
            try:
                tabs = json.load(urllib.request.urlopen(f'http://127.0.0.1:{port}/json/list', timeout=2))
                if tabs:
                    break
            except Exception:
                time.sleep(0.4)
        page = next((t for t in (tabs or []) if t.get('type') == 'page'), None)
        if not page:
            print('VERDICT NO PAGE TARGET')
            return 2
        cdp = Cdp(page['webSocketDebuggerUrl'])
        cdp.send('Page.enable'); cdp.send('Runtime.enable'); cdp.send('Network.enable')
        # sign in for real: since the login became Keycloak, a header is not an identity from a stranger.
        # Two identities, as prove_desktop learned: the HTTP login gives THIS process its cookie, the form
        # fill gives the TAB its own session - only one of the two leaves the page sitting on Keycloak's form.
        from prove_desktop import http_login
        ok_login = 'no credentials'
        try:
            from prove_sso import load as _load_cred, STAFF_CRED, ADMIN_CRED, sso_cookie
            _c, _ad = _load_cred(STAFF_CRED), _load_cred(ADMIN_CRED)
            _u = a.user if _c.get(f'user_{a.user}') else (_c.get('user') or _ad.get('user') or 'staff01')
            _p = _c.get(f'password_{_u}') or _c.get('password') or _ad.get('password')
            if _p:
                http_login(base, _u, _p)
                br = browser_login(cdp, base, _u, _p)
                ok_login = {k: br.get(k) for k in ('at_app', 'refused', 'refused_reason', 'fill')}
                note('browser-tab-is-signed-in', bool(br.get('at_app')) and not br.get('refused'), ok_login)
        except Exception as e:
            ok_login = f'{type(e).__name__}: {e!r}'[:120]
        print(f'  login: {str(ok_login)[:160]}', flush=True)
        cdp.send('Page.navigate', {'url': base})
        time.sleep(5)

        def go_hub(why):
            cdp.send('Page.navigate', {'url': base})
            time.sleep(3)
            print(f'  .. hub ({why})', flush=True)

        def pick_profile(name):
            """Choose the profile in the bar (the arms assume Fast: Deep takes minutes per answer and Flash has
            thinking off, and the ambient default is whatever the last run left)."""
            go_hub(f'picking {name}')
            got = cdp_click(cdp, '[data-testid=web-model-chip]', f'open chip for {name}')
            if 'clicked' not in str(got):
                return f'chip not clickable ({got})'
            time.sleep(1.2)
            got = cdp_click(cdp, f'[data-testid=web-model-{name}]', f'choose {name}')
            return f'clicked {name}' if 'clicked' in str(got) else f'row not clickable ({got})'

        def start_turn(prompt_text, profile=None):
            want = profile or a.profile
            picked = pick_profile(want)
            sid, seam = '', ''
            for _try in range(3):
                seam = cdp.eval(r"""(async () => {
                  if (typeof window.__gooseWebSend !== 'function') return 'no hook';
                  try { return 'started=' + String(await window.__gooseWebSend(%TXT%, [])); }
                  catch (e) { return 'failed: ' + String(e).slice(0, 120); }
                })()""".replace('%TXT%', json.dumps(prompt_text)))
                m = re.search(r'started=([A-Za-z0-9_:.-]+)', str(seam or ''))
                if m:
                    sid = m.group(1)
                    break
                # 'started=' means the page SENT it; only our parsing failed. Firing again would create a
                # second chat with the same prompt and a second approval for the same command - which is
                # exactly what the gateway journal showed, and what made the arm grade a card it had caused
                # twice. Retry only on a page that says it did not send at all.
                if 'started=' in str(seam or ''):
                    print(f'  .. start_turn: the page sent it but named no chat ({str(seam)[:80]!r})',
                          flush=True)
                    break
                time.sleep(4)
            return sid, picked, str(seam)[:120]

        def open_chat_page(sid, why):
            try:
                open_chat(cdp, sid)
                time.sleep(3)
                return True
            except Exception as e:
                print(f'  .. could not open {sid} ({why}): {e!r}', flush=True)
                return False

        # the bundle has to expose the hook at all, or every arm below is measuring nothing
        has_hook = cdp.eval(r"""(() => typeof window.__gooseWebPermissions)()""")
        note('shipped-bundle-exposes-the-permission-hook', str(has_hook) == 'object', f'typeof={has_hook}')

        def journal():
            try:
                return json.load(urllib.request.urlopen(f'{a.gateway}/gateway/debug-rpc', timeout=10)) or []
            except Exception:
                return []

        arms = ApprovalArms(cdp=cdp, note=note, start_turn=start_turn, open_chat=open_chat_page,
                            click=lambda sel, lbl: cdp_click(cdp, sel, lbl),
                            # the session-filtered view AND the whole user journal: a reply the gateway could
                            # not pair to a request carries no sessionId, and filtering on it hides those rows.
                            rpc=lambda sid: [r for r in journal()
                                             if r.get('user') == a.user and r.get('session_id') == sid],
                            rpc_all=lambda: [r for r in journal() if r.get('user') == a.user])
        if a.permission_only:
            arms.run_permission_arms()
        elif a.reload_only:
            # run_all(base) is what normally sets self.home; the fast loop must not forget it or the arm
            # dies on 'ApprovalArms object has no attribute home' and reports a bug that is not there.
            arms.home = base
            arms.run_reload_arm()
        else:
            arms.run_all(base)
    finally:
        try:
            proc.terminate()
        except Exception:
            pass
        try:
            gone, total = cleanup_control_chats(base, a.gateway, a.user)
            print(f'  cleanup: removed {gone} of {total}')
        except Exception as e:
            print(f'  cleanup raised {type(e).__name__}: {e!r}')

    bad = [c for c in checks if not c[1]]
    print('=' * 46)
    print('VERDICT PERMISSION ARMS OK' if not bad else f'VERDICT PERMISSION ARMS BROKEN ({len(bad)} failed)')
    return 0 if not bad else 1


if __name__ == '__main__':
    raise SystemExit(main())
