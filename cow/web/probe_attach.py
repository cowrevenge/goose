#!/usr/bin/env python3
"""Why does the attach chip row stay empty when CDP hands the file input a real file?

Three candidate causes, and this prints the answer to each instead of guessing:
  1. there is more than one <input type=file> on the page (the hub and a chat view can both mount a
     ChatInput), and DOM.querySelector picked the wrong one;
  2. React's onChange never fired, so useFileDrop was never called;
  3. useFileDrop ran but my WEB branch dropped the item (so the row is empty by my own code).

It records console output too, because 'it errors when try to attach' is what started this.
Read-only apart from the files it creates in a temp dir.
"""
import base64
import json
import os
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request

URL = sys.argv[1] if len(sys.argv) > 1 else 'http://10.0.0.93/'


def chrome_exe():
    for p in (r'C:\Program Files\Google\Chrome\Application\chrome.exe',
              r'C:\Program Files (x86)\Google\Chrome\Application\chrome.exe',
              r'C:\Program Files\Microsoft\Edge\Application\msedge.exe'):
        if os.path.exists(p):
            return p
    return None


class CDP:
    """Same transport the rest of this folder uses: websockets.sync.client (websocket-client is not
    installed here, and one convention for the whole control set is worth the two-line rewrite)."""
    def __init__(self, ws_url):
        import websockets.sync.client as wsc
        self.ws = wsc.connect(ws_url, max_size=None)
        self.n = 0

    def send(self, method, params=None, timeout=30):
        self.n += 1
        mid = self.n
        self.ws.send(json.dumps({'id': mid, 'method': method, 'params': params or {}}))
        end = time.time() + timeout
        while time.time() < end:
            try:
                o = json.loads(self.ws.recv(timeout=max(0.5, end - time.time())))
            except Exception:
                continue
            if o.get('id') == mid:
                if 'error' in o:
                    return {'__error__': o['error']}
                return o.get('result', {})
        return {'__timeout__': True}

    def eval(self, expr, timeout=25):
        r = self.send('Runtime.evaluate',
                      {'expression': expr, 'returnByValue': True, 'awaitPromise': True},
                      timeout=timeout)
        if '__error__' in r or '__timeout__' in r:
            return r
        return (r.get('result') or {}).get('value')


def main():
    exe = chrome_exe()
    if not exe:
        sys.exit('no chrome')
    s = socket.socket(); s.bind(('127.0.0.1', 0)); port = s.getsockname()[1]; s.close()
    prof = tempfile.mkdtemp(prefix='attachprobe')
    proc = subprocess.Popen([exe, '--headless=new', f'--remote-debugging-port={port}',
                             f'--user-data-dir={prof}', '--no-first-run',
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
                time.sleep(0.5)
        ws = next((t['webSocketDebuggerUrl'] for t in (tabs or []) if t.get('type') == 'page'), None)
        cdp = CDP(ws)
        cdp.send('Page.enable')
        cdp.send('Runtime.enable')
        cdp.send('DOM.enable')
        cdp.send('Log.enable')
        cdp.send('Page.navigate', {'url': URL})
        time.sleep(9)
        # go to the hub so the composer is laid out the way staff see it
        print('hub:', cdp.eval(r"""(() => {
          const t=(e)=>(e.innerText||'').trim();
          const b=Array.from(document.querySelectorAll('button,[role=button]')).find(x=>/^new chat$/i.test(t(x)));
          if (b) { b.click(); return 'clicked'; } return 'no New Chat'; })()"""))
        time.sleep(4)

        print('inputs:', cdp.eval(r"""(() => {
          const all = Array.from(document.querySelectorAll('input[type=file]'));
          return JSON.stringify(all.map(i => ({
            testid: i.getAttribute('data-testid'), accept: i.getAttribute('accept'),
            inForm: !!i.closest('form'), visibleParent: !!(i.offsetParent) })));
        })()"""))
        print('button:', cdp.eval(r"""(() => {
          const b = document.querySelector('[data-testid=attach-file-button]');
          if (!b) return 'none';
          const r = b.getBoundingClientRect();
          return JSON.stringify({x: Math.round(r.x), y: Math.round(r.y),
                                 w: Math.round(r.width), h: Math.round(r.height)});
        })()"""))

        d = tempfile.mkdtemp(prefix='attachprobe-files')
        txt = os.path.join(d, 'maillog.txt')
        with open(txt, 'w', encoding='utf-8') as fh:
            fh.write('ip=203.0.113.9 PROBE-ATTACH-77\n' * 30)

        # set on EVERY file input, not just the first - cause 1
        doc = cdp.send('DOM.getDocument', {})
        res = cdp.send('DOM.querySelectorAll',
                       {'nodeId': (doc.get('root') or {}).get('nodeId'),
                        'selector': 'input[type=file]'})
        ids = (res or {}).get('nodeIds') or []
        print('querySelectorAll input[type=file] ->', ids)
        for nid in ids:
            r = cdp.send('DOM.setFileInputFiles', {'files': [txt], 'nodeId': nid})
            print(f'  setFileInputFiles nodeId={nid} ->', r)
        time.sleep(4)

        print('row:', cdp.eval(r"""(() => {
          const r = document.querySelector('[data-testid=attachment-row]');
          return r ? (r.innerText||'').replace(/\s+/g,' ').slice(0,220) : null; })()"""))
        print('page says PROBE-ATTACH-77 anywhere:',
              cdp.eval(r"""(() => (document.body.innerText||'').includes('PROBE-ATTACH-77'))()"""))
        # which gate decides? Desktop's rejectUnsupportedFiles fires when appConfig says the backend is
        # external, and web.tsx SETS that flag from /api/web-config - so print the truth instead of
        # reasoning about it, because the two gates produce different messages and I need to know which
        # one the user sees.
        print('appConfig:', cdp.eval(r"""(() => {
          const a = window.appConfig;
          if (!a || typeof a.get !== 'function') return 'no appConfig';
          return JSON.stringify({EXTERNAL: a.get('GOOSE_EXTERNAL_BACKEND'),
                                 WORKDIR: a.get('GOOSE_WORKING_DIR')});
        })()"""))
        print('chips by class scan:', cdp.eval(r"""(() => {
          const t=(e)=>(e.innerText||'').replace(/\s+/g,' ').trim();
          return JSON.stringify(Array.from(document.querySelectorAll('div,span'))
            .filter(e=>!e.children.length && /maillog/.test(t(e))).map(e=>t(e)).slice(0,5)); })()"""))
        # ---- the binary case: what does the user ACTUALLY see? --------------------------------------
        bdoc = os.path.join(d, 'report.doc')
        with open(bdoc, 'wb') as fh:
            fh.write(b'\xd0\xcf\x11\xe0' + b'\x00\x01\x02\x03' * 200)
        for nid in ids:
            print('  set binary ->', cdp.send('DOM.setFileInputFiles',
                                              {'files': [bdoc], 'nodeId': nid}))
        # poll fast: a toast dismisses itself, and 'nothing appeared' vs 'I read too late' are
        # different failures
        for attempt in range(8):
            time.sleep(1)
            print(f'  t+{attempt + 1}s', cdp.eval(r"""(() => {
              const t=(e)=>(e.innerText||'').replace(/\s+/g,' ').trim();
              const leaves = Array.from(document.querySelectorAll('div,span,p'))
                  .filter((e)=>!e.children.length &&
                          /browser can only send|Only images can be attached|report\.doc/.test(t(e)))
                  .map(t).slice(0,6);
              const r = document.querySelector('[data-testid=attachment-row]');
              return JSON.stringify({leaves,
                  toastText: Array.from(document.querySelectorAll('[data-sonner-toast],[role=status],[role=alert]'))
                      .map(t).join(' || ').slice(0, 200),
                    row: r ? (r.innerText||'').replace(/\s+/g,' ').slice(0,160) : null,
                    toastHost: !!document.querySelector('[data-sonner-toast],[role=status],[role=alert]'),
                    bodyHasReason: (document.body.innerText||'').includes('browser can only send')});
            })()"""))

        # ---- can Enter submit the composer with the attachment? (this is what killed the control run
        #      with no traceback, so reproduce it where the exception prints) ----
        try:
            ta = cdp.eval(r"""(() => { const ta=document.querySelector('textarea');
                                         if(!ta) return 'none'; ta.focus(); return String(ta.value||''); })()""")
            print('textarea before Enter:', repr(str(ta)[:80]))
            for typ in ('keyDown', 'keyUp'):
                r = cdp.send('Input.dispatchKeyEvent',
                             {'type': typ, 'key': 'Enter', 'code': 'Enter',
                              'windowsVirtualKeyCode': 13, 'nativeVirtualKeyCode': 13,
                              'text': '\r', 'unmodifiedText': '\r'})
                print(f'  {typ} ->', r)
            time.sleep(12)
            print('after Enter, body mentions PROBE-ATTACH-77:',
                  cdp.eval(r"""(() => (document.body.innerText||'').includes('PROBE-ATTACH-77'))()"""))
            print('after Enter, chat view?', cdp.eval(r"""(() => location.hash)()"""))
        except Exception as e:
            import traceback
            print('ENTER FAILED:', repr(e))
            traceback.print_exc()

        shot = cdp.send('Page.captureScreenshot', {'format': 'png'})
        out = os.path.join(tempfile.gettempdir(), 'attach_probe.png')
        with open(out, 'wb') as fh:
            fh.write(base64.b64decode(shot['data']))
        print('screenshot:', out)
    finally:
        try:
            proc.terminate()
        except Exception:
            pass


if __name__ == '__main__':
    main()
