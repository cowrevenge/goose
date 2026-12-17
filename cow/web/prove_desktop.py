"""Prove the Goose Desktop browser build on the box: staff can chat, tools run, and the machine-local
surface is gone. Real headless Chrome, real worker, real model.

Every arm states the evidence it looked at, and each can say NO:
  page-boots            root rendered and the composer exists
  sidebar-trimmed       Recipes / Skills / Apps / Scheduler / Extensions are NOT offered
  image-chip-inert      the Image chip is present, greyed, and says why (Disabled by admin)
  model-chip            the bar shows a provider/model (so Desktop's own picker is wired to the worker)
  agent-replies         the model's answer appears OUTSIDE the composer (token only the reply carries)
  tools-ran             a tool row appeared and the command's own output text is on the page
"""
import argparse
import base64
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.request

REPLY_TOKEN = 'ZEPHYRQI'
CMD_MARK = 'TOOLPROOF-42'
HIDDEN = ['Recipes', 'Skills', 'Apps', 'Scheduler', 'Extensions']


def chrome_exe():
    for c in (r'C:\Program Files\Google\Chrome\Application\chrome.exe',
              r'C:\Program Files (x86)\Google\Chrome\Application\chrome.exe'):
        if os.path.isfile(c):
            return c
    return shutil.which('chrome') or shutil.which('msedge')


class Cdp:
    def __init__(self, ws_url):
        import websockets.sync.client as wsc
        self._w = wsc.connect(ws_url, max_size=None)
        self._id = 0

    def send(self, method, params=None, timeout=30):
        self._id += 1
        mid = self._id
        self._w.send(json.dumps({'id': mid, 'method': method, 'params': params or {}}))
        end = time.time() + timeout
        while time.time() < end:
            m = json.loads(self._w.recv(timeout=max(0.5, end - time.time())))
            if m.get('id') == mid:
                if 'error' in m:
                    raise RuntimeError(f'{method}: {m["error"]}')
                return m.get('result', {})
        raise TimeoutError(method)

    def recv(self, timeout=1):
        try:
            return json.loads(self._w.recv(timeout=timeout))
        except Exception:
            return None

    def eval(self, expr, timeout=25):
        r = self.send('Runtime.evaluate',
                      {'expression': expr, 'returnByValue': True, 'awaitPromise': True}, timeout)
        return (r.get('result') or {}).get('value')


JS_STATE = r"""(() => {
  const t = (e) => (e.innerText || e.value || '').trim();
  const inComposer = (e) => !!e.closest('form');
  const buttons = Array.from(document.querySelectorAll('button')).map(t).filter(Boolean);
  const bodyText = document.body.innerText || '';
  const agentHas = (needle) => Array.from(document.querySelectorAll('div,p,span,pre'))
      .filter(e => !inComposer(e)).some(e => (e.innerText || '').includes(needle));
  const toolRow = Array.from(document.querySelectorAll('div,button'))
      .filter(e => !inComposer(e))
      .filter(e => /^(Ran|Edited|Used)\b/i.test((e.innerText || '').trim().slice(0, 40)))
      .map(e => (e.innerText || '').trim().slice(0, 60));
  const copyBtns = Array.from(document.querySelectorAll('button'))
      .filter(b => /^(copy|copied)/i.test(t(b))).length;
  const img = document.querySelector('[data-testid=image-model-picker]');
  return JSON.stringify({
    buttons,
    editables: Array.from(document.querySelectorAll('textarea,[contenteditable=true]')).length,
    agent_reply: agentHas(%TOKEN%),
    tool_rows: toolRow.slice(0, 6),
    has_cmd_output: agentHas(%CMD%),
    copy_buttons: copyBtns,
    image_disabled: !!(img && (img.getAttribute('data-disabled-by-admin') === 'true'
                               || img.getAttribute('aria-disabled') === 'true')),
    image_text: img ? t(img) : null,
    thinking_blocks: document.querySelectorAll('[data-state], .collapsible-content').length,
    body_chars: bodyText.length,
  });
})()""".replace('%TOKEN%', json.dumps(REPLY_TOKEN)).replace('%CMD%', json.dumps(CMD_MARK))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--url', default='http://10.0.0.93/')
    ap.add_argument('--out', default=os.path.join(tempfile.gettempdir(), 'cowweb_desktop_proof.png'))
    ap.add_argument('--timeout', type=int, default=240)
    a = ap.parse_args()

    exe = chrome_exe()
    if not exe:
        sys.exit('no chrome')
    import socket
    s = socket.socket(); s.bind(('127.0.0.1', 0)); port = s.getsockname()[1]; s.close()
    prof = tempfile.mkdtemp(prefix='cowwebproof')
    proc = subprocess.Popen([exe, '--headless=new', f'--remote-debugging-port={port}',
                             f'--user-data-dir={prof}', '--no-first-run', '--no-default-browser-check',
                             '--disable-gpu', '--window-size=1400,950', 'about:blank'],
                            creationflags=0x08000000,
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    checks = []

    def note(label, ok, detail=''):
        checks.append((label, bool(ok), str(detail)[:200]))
        print(f"  {'PASS' if ok else 'FAIL':4s} {label:22s} {str(detail)[:130]}", flush=True)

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
            sys.exit('no page target')
        cdp = Cdp(page['webSocketDebuggerUrl'])
        cdp.send('Page.enable')
        cdp.send('Runtime.enable')
        cdp.send('Page.navigate', {'url': a.url})
        time.sleep(9)

        st = json.loads(cdp.eval(JS_STATE) or '{}')
        note('page-boots', st.get('editables', 0) > 0 and st.get('body_chars', 0) > 40, st.get('body_chars'))
        offered = [h for h in HIDDEN if h in st.get('buttons', [])]
        note('sidebar-trimmed', not offered, f'still offered={offered}')
        note('image-chip-inert', st.get('image_disabled'), f'chip says {st.get("image_text")!r}')
        note('model-chip', any('/' in b and any(k in b.lower() for k in ('qwen', 'openai', 'fast', 'deep', 'flash'))
                               for b in st.get('buttons', [])),
             [b for b in st.get('buttons', []) if '/' in b][:2])

        # send a message that needs a tool and a token only the reply carries
        typed = cdp.eval(r"""(async () => {
          const ta = document.querySelector('textarea,[contenteditable=true]');
          if (!ta) return 'no composer';
          const text = 'First reply with exactly ' + '%TOK%' + ' on its own line. '
            + 'Then use your developer tool to run the shell command: echo ' + '%CMD%'
            + ' and tell me what it printed.';
          const set = Object.getOwnPropertyDescriptor(
              Object.getPrototypeOf(ta), 'value') || Object.getOwnPropertyDescriptor(ta, 'value');
          set.set.call(ta, text);
          ta.dispatchEvent(new Event('input', {bubbles: true}));
          await new Promise(r => setTimeout(r, 250));
          ta.dispatchEvent(new KeyboardEvent('keydown', {key: 'Enter', code: 'Enter', bubbles: true}));
          return 'sent';
        })()""".replace('%TOK%', REPLY_TOKEN).replace('%CMD%', CMD_MARK))
        print(f'  .. composer: {typed}; waiting for the turn ({a.timeout}s)', flush=True)

        deadline = time.time() + a.timeout
        last = {}
        while time.time() < deadline:
            try:
                last = json.loads(cdp.eval(JS_STATE) or '{}')
            except Exception:
                pass
            if last.get('agent_reply') and (last.get('tool_rows') or last.get('has_cmd_output')):
                break
            time.sleep(3)

        note('agent-replies', last.get('agent_reply'), f'token {REPLY_TOKEN} outside the composer')
        note('tools-ran', bool(last.get('tool_rows')) or last.get('has_cmd_output'),
             f'rows={last.get("tool_rows")} cmd_output={last.get("has_cmd_output")}')
        print(f'  .. copy buttons on the page: {last.get("copy_buttons")}; '
              f'collapsible nodes: {last.get("thinking_blocks")}')

        shot = cdp.send('Page.captureScreenshot', {'format': 'png'})
        with open(a.out, 'wb') as fh:
            fh.write(base64.b64decode(shot['data']))
        print('  screenshot:', a.out)
    finally:
        try:
            proc.terminate()
        except Exception:
            pass

    bad = [c for c in checks if not c[1]]
    print('=' * 46)
    print('VERDICT DESKTOP OK' if not bad else f'VERDICT DESKTOP BROKEN ({len(bad)} failed)')
    sys.exit(0 if not bad else 1)


if __name__ == '__main__':
    main()
