"""Does the composer tell the backend WHICH chat a file belongs to?

The four red arms all come down to one question with two possible answers:
  (a) the page posts /api/attachments with a `session` field  -> the file lands in the chat folder;
  (b) it posts without one                                    -> the file lands in uploads/ and the
      per-session list is empty, which is exactly what the arms report.
Print the request body the browser actually sends, plus what the backend then lists.
"""
import json
import sys
import time
import urllib.parse
import urllib.request

WEB = r'C:\goose-src\cow\web'
sys.path.insert(0, WEB)
import prove_sso as PS     # noqa: E402

base = 'http://10.0.0.93'
staff = PS.load(PS.STAFF_CRED)
user = staff.get('user_staff01') or staff.get('user')
pw = staff.get(f'password_{user}') or staff.get('password')
CK = PS.login_cookie(base, user, pw)


def call(path, body=None, method='GET'):
    h = {'Cookie': f'cowweb_session={CK}', 'Content-Type': 'application/json'}
    req = urllib.request.Request(base + path, headers=h, method=method,
                                 data=json.dumps(body).encode() if body is not None else None)
    try:
        with urllib.request.urlopen(req, timeout=45) as r:
            raw = r.read().decode('utf-8', 'replace')
            try:
                return r.status, json.loads(raw)
            except Exception:
                return r.status, {'raw': raw[:200]}
    except urllib.error.HTTPError as e:
        return e.code, {'raw': (e.read() or b'').decode('utf-8', 'replace')[:200]}
    except Exception as e:
        return 0, {'error': repr(e)[:160]}


STAMP = int(time.time())
DOC = f'report-{STAMP}.doc'
TXT = f'boxproof-{STAMP}.txt'


def run(cdp):
    PS.sso_login(cdp, base, user, pw, do_logout=False)
    cdp.send('Network.enable')
    st, sess = call('/api/sessions', {'profile': 'Fast'}, 'POST')
    sid = (sess or {}).get('session_id')
    print('created session', st, sid)
    cdp.eval(r"""(() => { window.location.hash = '#/pair?resumeSessionId=' + %S%;
                          return window.location.hash; })()""".replace('%S%', json.dumps(sid)))
    time.sleep(8)
    print('route   :', cdp.eval('location.href'))
    print('inputs  :', cdp.eval('document.querySelectorAll("[data-testid=attach-file-input]").length'))
    print('textareas:', cdp.eval('document.querySelectorAll("textarea").length'))

    def drop(fname, ftype, blob):
        return cdp.eval(f'''(() => {{
            const inputs = Array.from(document.querySelectorAll('[data-testid=attach-file-input]'));
            if (!inputs.length) return 'no-input';
            const inp = inputs[inputs.length-1];
            const dt = new DataTransfer();
            dt.items.add(new File([new Uint8Array({json.dumps(list(blob))})], {json.dumps(fname)},
                                  {{type: {json.dumps(ftype)}}}));
            inp.files = dt.files;
            inp.dispatchEvent(new Event('change', {{bubbles: true}}));
            return 'set (of ' + inputs.length + ')';
        }})()''')

    for label, fname, ftype, blob in (
            ('doc', DOC, 'application/msword', b'\xd0\xcf\x11\xe0' + b'\x00\x01\x02\x03' * 200),
            ('txt', TXT, 'text/plain', b'proof text line\n' * 30)):
        print(f'\n--- drop {label} {fname}: {drop(fname, ftype, blob)}')
        t0 = time.time()
        seen = []
        while time.time() - t0 < 12:
            m = cdp.recv(1)
            if not m:
                continue
            if m.get('method') == 'Network.requestWillBeSent':
                r = m['params'].get('request') or {}
                if '/api/attachments' in (r.get('url') or ''):
                    body = r.get('postData') or ''
                    keys = []
                    try:
                        keys = sorted(json.loads(body).keys())
                        has_sid = bool(json.loads(body).get('session'))
                    except Exception:
                        has_sid = False
                    seen.append({'keys': keys, 'has_session': has_sid,
                                 'sid': (json.loads(body).get('session') if has_sid else None)})
            if m.get('method') == 'Network.responseReceived':
                rr = m['params'].get('response') or {}
                if '/api/attachments' in (rr.get('url') or ''):
                    try:
                        b = (cdp.send('Network.getResponseBody',
                                      {'requestId': m['params']['requestId']}) or {}).get('body', '')
                        seen.append({'status': rr.get('status'), 'body': b[:200]})
                    except Exception as e:
                        seen.append({'status': rr.get('status'), 'body_err': repr(e)[:80]})
        print('   network:', json.dumps(seen)[:700])
        print('   row    :', str(cdp.eval(r"""(() => {
            const el = document.querySelector('[data-testid="attachment-row"]');
            if (el) return el.innerText;
            const m = (document.body.innerText||'').match(/(report-[0-9]+\.doc|boxproof-[0-9]+\.txt)[^\n]{0,140}/);
            return m ? m[0] : '';
        })()"""))[:200])
    print('\n/api/files          ->', json.dumps(call('/api/files')[1])[:300])
    print('/api/files?session= ->', json.dumps(call('/api/files?session=' + urllib.parse.quote(str(sid)))[1])[:300])
    return True


PS.with_chrome(run)
