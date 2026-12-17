"""Look at the Goose Desktop browser build in real headless Chrome: screenshot + console + DOM facts.

Why this exists: prove_browser.py knows the selectors of OUR simple page (#text/#send/#profile). The
Desktop build is a different DOM, and guessing its selectors produced false passes before (the standing
lesson: an arm that cannot fire is an arm that did not run). This dumps what is actually on the page so
the desktop mode is written against the rendered DOM, not against a hope.
"""
import argparse
import json
import os
import subprocess
import sys
import tempfile
import time
import urllib.request

CHROME = [r'C:\Program Files\Google\Chrome\Application\chrome.exe',
          r'C:\Program Files (x86)\Google\Chrome\Application\chrome.exe']


def chrome_exe():
    for c in CHROME:
        if os.path.isfile(c):
            return c
    import shutil
    return shutil.which('chrome') or shutil.which('msedge')


def cdp_port(probe_timeout=25):
    import socket
    s = socket.socket(); s.bind(('127.0.0.1', 0)); port = s.getsockname()[1]; s.close()
    return port


class Cdp:
    def __init__(self, port, ws_url):
        import websockets.sync.client as wsc
        self._wsc = wsc
        self.ws = wsc.connect(ws_url, max_size=None)
        self._id = 0

    def send(self, method, params=None, timeout=30):
        self._id += 1
        mid = self._id
        self.ws.send(json.dumps({'id': mid, 'method': method, 'params': params or {}}))
        deadline = time.time() + timeout
        while time.time() < deadline:
            msg = json.loads(self.ws.recv(timeout=max(0.5, deadline - time.time())))
            if msg.get('id') == mid:
                if 'error' in msg:
                    raise RuntimeError(f'{method}: {msg["error"]}')
                return msg.get('result', {})
        raise TimeoutError(method)

    def eval(self, expr, timeout=20):
        r = self.send('Runtime.evaluate',
                      {'expression': expr, 'returnByValue': True, 'awaitPromise': True}, timeout)
        return (r.get('result') or {}).get('value')


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--url', default='http://10.0.0.93/')
    ap.add_argument('--out', default=os.path.join(tempfile.gettempdir(), 'cowweb_desktop.png'))
    ap.add_argument('--wait', type=int, default=18)
    a = ap.parse_args()

    exe = chrome_exe()
    if not exe:
        sys.exit('no chrome/edge found')
    port = cdp_port()
    profile = tempfile.mkdtemp(prefix='cowwebpeek')
    cmd = [exe, '--headless=new', f'--remote-debugging-port={port}', f'--user-data-dir={profile}',
           '--no-first-run', '--no-default-browser-check', '--disable-gpu',
           '--window-size=1400,900', 'about:blank']
    proc = subprocess.Popen(cmd, creationflags=0x08000000,
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    console = []
    try:
        for _ in range(60):
            try:
                tabs = json.load(urllib.request.urlopen(f'http://127.0.0.1:{port}/json/list', timeout=2))
                break
            except Exception:
                time.sleep(0.5)
        else:
            sys.exit('chrome never answered /json/list')
        page = next((t for t in tabs if t.get('type') == 'page'), None)
        if not page:
            sys.exit('no page target')
        cdp = Cdp(port, page['webSocketDebuggerUrl'])
        cdp.send('Page.enable')
        cdp.send('Runtime.enable')
        cdp.send('Network.enable')
        cdp.send('Page.navigate', {'url': a.url})
        t0 = time.time()
        while time.time() - t0 < a.wait:
            try:
                msg = json.loads(cdp.ws.recv(timeout=1))
            except Exception:
                continue
            if msg.get('method') == 'Runtime.consoleAPICalled':
                txt = ' '.join(str(x.get('value', x.get('description', ''))) for x in msg['params'].get('args', []))
                console.append((msg['params'].get('type'), txt[:220]))
            elif msg.get('method') == 'Runtime.exceptionThrown':
                d = msg['params'].get('exceptionDetails', {})
                console.append(('exception', (d.get('exception') or {}).get('description')
                                or d.get('text', '')[:220]))

        facts = cdp.eval("""(() => {
          const q = (s) => Array.from(document.querySelectorAll(s));
          const txt = (e) => (e.innerText || e.value || '').trim().slice(0, 80);
          const boxes = q('[contenteditable="true"], textarea');
          const btns = q('button').map(b => txt(b)).filter(Boolean);
          const testids = q('[data-testid]').map(e => e.getAttribute('data-testid'));
          return JSON.stringify({
            title: document.title,
            root_children: (document.getElementById('root') || {children: []}).children.length,
            body_chars: (document.body.innerText || '').length,
            editables: boxes.map(b => ({tag: b.tagName, ph: b.getAttribute('placeholder')})),
            buttons: btns.slice(0, 40),
            testids: Array.from(new Set(testids)).slice(0, 40),
            modelish: q('[class*=text-text-primary], [aria-haspopup=listbox]').map(e => txt(e)).filter(t => /Fast|Deep|Flash|Model|Image|Loop/i.test(t)).slice(0, 12),
            agent_msgs: q('[data-testid*=message], .markdown-body, [class*=prose]').length,
          });
        })()""")
        shot = cdp.send('Page.captureScreenshot', {'format': 'png'})
        import base64
        with open(a.out, 'wb') as fh:
            fh.write(base64.b64decode(shot['data']))

        print('== page facts')
        try:
            print(json.dumps(json.loads(facts), indent=2)[:3000])
        except Exception:
            print('RAW:', str(facts)[:1200])
        print('\n== console (last 25)')
        for kind, t in console[-25:]:
            print(f'  [{kind}] {t}')
        print('\nscreenshot:', a.out)
    finally:
        try:
            proc.terminate()
        except Exception:
            pass


if __name__ == '__main__':
    main()
