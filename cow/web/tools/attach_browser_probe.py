"""What does the browser's own POST /api/attachments actually answer?

Four attach arms went red after the login became real: the composer shows 'A browser can only send the
file itself...'. The server accepts the same payload from a script with the same cookie, so the answer
has to come from the page. Log in, put one real file on the composer, and print the /api/attachments
response body the browser got.
"""
import base64
import json
import os
import sys
import tempfile
import time

WEB = r'C:\goose-src\cow\web'
sys.path.insert(0, WEB)
import prove_desktop as PD     # noqa: E402
import prove_sso as PS         # noqa: E402

base = 'http://10.0.0.93'
staff = PS.load(PS.STAFF_CRED)
user = staff.get('user_staff01') or staff.get('user')
pw = staff.get(f'password_{user}') or staff.get('password')

doc = os.path.join(tempfile.gettempdir(), f'report-{int(time.time())}.doc')
with open(doc, 'wb') as f:
    f.write(b'%PDF-1.4 fake report body\n' * 40)
txt = os.path.join(tempfile.gettempdir(), f'boxproof-{int(time.time())}.txt')
with open(txt, 'w', encoding='utf-8') as f:
    f.write('a line of text for the box\n' * 20)


def run(cdp):
    r = PS.sso_login(cdp, base, user, pw, do_logout=False)
    print('login:', {k: r.get(k) for k in ('at_app', 'fill', 'whoami')})
    cdp.send('Network.enable')
    cdp.send('Page.navigate', {'url': base + '/'})
    time.sleep(6)
    seen = []
    # set the file on the composer's hidden input, the way prove_desktop does
    ok = cdp.eval(f'''(() => {{
        const inputs = Array.from(document.querySelectorAll('input[type=file]'));
        if (!inputs.length) return 'no-input';
        const inp = inputs[0];
        const dt = new DataTransfer();
        {{const f = new File([new Uint8Array({40 * 26})], 'report-probe.doc',
                              {{type: 'application/msword'}});
         dt.items.add(f);}}
        inp.files = dt.files;
        inp.dispatchEvent(new Event('change', {{bubbles: true}}));
        return 'set';
    }})()''')
    print('input:', ok)
    t0 = time.time()
    while time.time() - t0 < 25:
        m = cdp.recv(1)
        if not m:
            continue
        if m.get('method') == 'Network.requestWillBeSent':
            u = (m['params'].get('request') or {}).get('url', '')
            if '/api/attachments' in u:
                seen.append(m['params'].get('requestId'))
                print('  -> POST /api/attachments requested')
        if m.get('method') == 'Network.responseReceived':
            u = (m['params'].get('response') or {}).get('url', '')
            if '/api/attachments' in u:
                rid = m['params'].get('requestId')
                st = (m['params'].get('response') or {}).get('status')
                print('  <- status', st)
                try:
                    body = cdp.send('Network.getResponseBody', {'requestId': rid})
                    print('     body:', str(body.get('body'))[:300])
                except Exception as e:
                    print('     body unavailable:', repr(e)[:120])
    print('composer text:', (cdp.eval('document.body.innerText.slice(0,600)') or '').replace('\n', ' | ')[:400])
    print('api/files:', json.dumps(PD.api_json(base, '/api/files', user=user)[1])[:300])
    return seen


try:
    PS.with_chrome(run)
finally:
    os.path.exists(doc) and os.remove(doc)
    os.path.exists(txt) and os.remove(txt)
