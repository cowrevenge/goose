"""Why does prove_desktop's login step get 0 cookies when prove_sso's own browser half passes?

Run the exact same helper twice: once through prove_sso.with_chrome (which works) and once through
prove_desktop's own Chrome launch, and print the login result each time. A difference between the two
is the answer; guessing at it cost me the last 12-minute run.
"""
import os
import sys

WEB = r'C:\goose-src\cow\web'
sys.path.insert(0, WEB)

import prove_sso as PS     # noqa: E402


def show(label, got):
    print(f'--- {label}')
    for k in ('at_app', 'refused', 'refused_reason', 'detail', 'url', 'whoami', 'admin',
              'api_status', 'body'):
        if k in got:
            print(f'    {k}={got[k]!r}')


staff = PS.load(PS.STAFF_CRED)
admin = PS.load(PS.ADMIN_CRED)
print('staff file keys', sorted(staff.keys()))
user = staff.get('user_staff01') or staff.get('user')
pw = staff.get('password_staff01') or staff.get('password')
print('using user', user, 'password chars', len(pw or ''))

base = 'http://10.0.0.93'
res = PS.with_chrome(lambda cdp: PS.sso_login(cdp, base, user, pw))
show('prove_sso.with_chrome (the path that passed)', res)

# now the same call made from a prove_desktop-like context
import prove_desktop as PD     # noqa: E402
res2 = PD.__dict__.get('_probe_login')
print('\nprove_desktop imported ok; calling its own login helper')


def pd_login():
    import socket
    import subprocess
    import tempfile
    s = socket.socket(); s.bind(('127.0.0.1', 0)); port = s.getsockname()[1]; s.close()
    prof = tempfile.mkdtemp(prefix='cowwebprobe')
    proc = subprocess.Popen([PD.chrome_exe(), '--headless=new', f'--remote-debugging-port={port}',
                             f'--user-data-dir={prof}', '--no-first-run', '--no-default-browser-check',
                             '--disable-gpu', '--window-size=1400,950', 'about:blank'],
                            creationflags=0x08000000,
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        import json
        import time
        import urllib.request
        tabs = None
        for _ in range(80):
            try:
                tabs = json.load(urllib.request.urlopen(f'http://127.0.0.1:{port}/json/list', timeout=2))
                if tabs:
                    break
            except Exception:
                time.sleep(0.4)
        page = next((t for t in (tabs or []) if t.get('type') == 'page'), None)
        cdp = PD.Cdp(page['webSocketDebuggerUrl'])
        cdp.send('Page.enable'); cdp.send('Runtime.enable'); cdp.send('Network.enable')
        # exactly what prove_desktop does
        from prove_sso import sso_cookie
        import prove_sso as PS2
        ck = sso_cookie(cdp, base, user, pw)
        print('    LAST_LOGIN:', {k: v for k, v in (PS2.LAST_LOGIN or {}).items()})
        # and again WITHOUT Network.enable, to isolate whether enabling it is the difference
        cdp2 = PD.Cdp(page['webSocketDebuggerUrl'])
        cdp2.send('Page.enable'); cdp2.send('Runtime.enable')
        ck2 = sso_cookie(cdp2, base, user, pw)
        print('    without Network.enable ->', bool(ck2), {k: v for k, v in (PS2.LAST_LOGIN or {}).items()})
        return {'cookie': bool(ck), 'len': len(ck or ''), 'no_network': bool(ck2)}
    finally:
        try:
            proc.terminate(); proc.wait(timeout=10)
        except Exception:
            proc.kill()


print(pd_login())
