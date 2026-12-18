"""Which attach arm breaks where: reproduce each one's exact path and watch the network.

The refusal sentence lives in useFileDrop.ts, so the CLIENT declined - but a hand-driven .doc upload
from a browser returned 200 with a real path. The difference has to be the composer it landed in and
whether it knew a session id. This asks the three questions separately:

  1. a file dropped on the composer of a chat we created through POST /api/sessions (so a sid exists)
  2. a file dropped on a brand-new chat's composer (no sid yet)
  3. is either file visible to /api/files (with a real cookie) - the arms' own claim

and prints, for each: did a POST /api/attachments happen, its status/body, what the composer shows,
and what /api/files and /api/files?session= list.
"""
import json
import os
import sys
import time
import urllib.parse
import urllib.request

WEB = r'C:\goose-src\cow\web'
sys.path.insert(0, WEB)
import prove_desktop as PD     # noqa: E402
import prove_sso as PS         # noqa: E402

base = 'http://10.0.0.93'
staff = PS.load(PS.STAFF_CRED)
user = staff.get('user_staff01') or staff.get('user')
pw = staff.get(f'password_{user}') or staff.get('password')
CK = PS.login_cookie(base, user, pw)
print('cookie', len(CK or ''), 'chars')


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
        except_ = None
    except urllib.error.HTTPError as e:
        return e.code, {'raw': (e.read() or b'').decode('utf-8', 'replace')[:200]}
    except Exception as e:
        return 0, {'error': repr(e)[:160]}


STAMP = int(time.time())
DOC = f'report-{STAMP}.doc'
TXT = f'boxproof-{STAMP}.txt'


def drop(cdp, fname, ftype, blob_bytes):
    """Hand the composer's hidden input a real File, the way the control does."""
    arr = list(blob_bytes)
    return cdp.eval(f'''(() => {{
        const inputs = Array.from(document.querySelectorAll('input[type=file]'));
        if (!inputs.length) return 'no-input';
        const inp = inputs[inputs.length-1];
        const dt = new DataTransfer();
        const f = new File([new Uint8Array({json.dumps(arr)})], {json.dumps(fname)},
                           {{type: {json.dumps(ftype)}}});
        dt.items.add(f);
        inp.files = dt.files;
        inp.dispatchEvent(new Event('change', {{bubbles: true}}));
        return 'set-on-last-of-' + inputs.length;
    }})()''')


def watch(cdp, seconds=12):
    """Collect /api/attachments requests/responses while the client decides what to do."""
    out = []
    t0 = time.time()
    while time.time() - t0 < seconds:
        m = cdp.recv(1)
        if not m:
            continue
        meth = m.get('method')
        if meth == 'Network.requestWillBeSent':
            u = (m['params'].get('request') or {}).get('url', '')
            if '/api/attachments' in u:
                out.append({'req': u, 'body': (m['params'].get('request') or {}).get('postData', '')[:120]})
        elif meth == 'Network.responseReceived':
            r = m['params'].get('response') or {}
            if '/api/attachments' in (r.get('url') or ''):
                out.append({'status': r.get('status')})
                try:
                    out.append({'body': (cdp.send('Network.getResponseBody',
                                                  {'requestId': m['params']['requestId']})
                                         or {}).get('body', '')[:300]})
                except Exception as e:
                    out.append({'body_err': repr(e)[:100]})
    return out


def scenario(label, url):
    def run(cdp):
        PS.sso_login(cdp, base, user, pw, do_logout=False)
        cdp.send('Network.enable')
        cdp.send('Page.navigate', {'url': url})
        time.sleep(7)
        print(f'\n=== {label}  url={url}')
        print('   composers mounted:', cdp.eval('document.querySelectorAll("input[type=file]").length'))
        print('   drop doc :', drop(cdp, DOC, 'application/msword',
                                    b'\xd0\xcf\x11\xe0' + b'\x00\x01\x02\x03' * 200))
        print('   network  :', json.dumps(watch(cdp, 10))[:600])
        print('   text     :', drop(cdp, TXT, 'text/plain', b'a line of proof text\n' * 30))
        print('   network  :', json.dumps(watch(cdp, 10))[:600])
        row = cdp.eval(r"""(() => {
            const el = document.querySelector('[data-testid="attachment-row"]');
            if (el) return el.innerText;
            const m = (document.body.innerText || '').match(/(report-[0-9]+\.doc|boxproof-[0-9]+\.txt)[^\n]{0,120}/);
            return m ? m[0] : '';
        })()""")
        print('   row      :', str(row)[:200])
        return True
    PS.with_chrome(run)


# 1: a chat with a known session id (created through our own route, so we also have a folder)
st, sess = call('/api/sessions', {'profile': 'Fast'}, 'POST')
sid = (sess or {}).get('session_id')
print('POST /api/sessions ->', st, sid)
scenario('chat WITH a session id', base + '/#/chat?resumeSessionId=' + urllib.parse.quote(str(sid)))
# 2: a brand new chat (the composer has no sid yet)
scenario('brand-new chat (no sid)', base + '/#/hub')

print('\n/api/files (all) ->', json.dumps(call('/api/files')[1])[:400])
print('/api/files?session= ->', json.dumps(call('/api/files?session=' + urllib.parse.quote(str(sid)))[1])[:300])
