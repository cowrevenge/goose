"""sso_login succeeds (whoami says staff01) but sso_cookie returns '' - so Network.getCookies is the
part that lies. Print the raw result and the exception instead of swallowing it.
"""
import sys

WEB = r'C:\goose-src\cow\web'
sys.path.insert(0, WEB)
import prove_sso as PS     # noqa: E402

staff = PS.load(PS.STAFF_CRED)
user = staff.get('user_staff01') or staff.get('user')
pw = staff.get('password_staff01') or staff.get('password')
base = 'http://10.0.0.93'


def probe(cdp):
    res = PS.sso_login(cdp, base, user, pw, do_logout=False)
    print('login:', {k: res.get(k) for k in ('at_app', 'whoami', 'api_status', 'fill')})
    cdp.send('Network.enable')
    for label, params in (('urls list', {'urls': [base + '/']}),
                          ('bare url', {'urls': [base]}),
                          ('no params', {})):
        try:
            r = cdp.send('Network.getCookies', params)
            names = [c.get('name') for c in (r or {}).get('cookies', [])]
            print(f'  {label}: ok cookies={names}')
        except Exception as e:
            print(f'  {label}: RAISED {type(e).__name__}: {str(e)[:160]}')
    try:
        r = cdp.send('Storage.getCookies')
        names = [c.get('name') for c in (r or {}).get('cookies', [])]
        print('  Storage.getCookies:', names)
    except Exception as e:
        print('  Storage.getCookies RAISED', type(e).__name__, str(e)[:140])
    # document.cookie (should be empty for HttpOnly) as the contrast
    print('  document.cookie =', repr(cdp.eval('document.cookie')))
    return res


PS.with_chrome(probe)
