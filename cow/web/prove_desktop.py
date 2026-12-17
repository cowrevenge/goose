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

REPLY_TOKEN = 'ZEPHYR77'          # the prompt never contains this string, so any hit is agent-produced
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
  // Occurrences at LEAF level, so the user's own bubble cannot satisfy an arm meant to prove the
  // AGENT answered (this exact false pass bit the simple page's control earlier).
  const leafHits = (needle) => Array.from(document.querySelectorAll('div,p,span,pre,li'))
      .filter(e => !inComposer(e))
      .filter(e => (e.innerText || '').includes(needle))
      .filter(e => !Array.from(e.children).some(c => (c.innerText || '').includes(needle))).length;
  const toolRow = Array.from(document.querySelectorAll('div,button'))
      .filter(e => !inComposer(e))
      .filter(e => /^(Ran|Edited|Used|Read|Searched|Running|Executing|Tool)\b/i.test((e.innerText || '').trim().slice(0, 40)))
      .map(e => (e.innerText || '').trim().slice(0, 60));
  const copyBtns = Array.from(document.querySelectorAll('button'))
      .filter(b => /^(copy|copied)/i.test(t(b))).length;
  const img = document.querySelector('[data-testid=image-model-picker]');
  return JSON.stringify({
    buttons,
    editables: Array.from(document.querySelectorAll('textarea,[contenteditable=true]')).length,
    agent_reply: leafHits(%TOKEN%) >= 1,
    tool_rows: toolRow.slice(0, 6),
    has_cmd_output: leafHits(%CMD%) >= 2,
    copy_buttons: copyBtns,
    image_disabled: !!(img && (img.getAttribute('data-disabled-by-admin') === 'true'
                               || img.getAttribute('aria-disabled') === 'true')),
    image_text: img ? t(img) : null,
    chip: (() => { const c = document.querySelector('[data-testid=web-model-chip]');
                   return c ? t(c) : null; })(),
    chip_items: Array.from(document.querySelectorAll('[data-testid^=web-model-]'))
        .map(e => e.getAttribute('data-testid')).filter(x => x !== 'web-model-chip'),
    thinking_blocks: document.querySelectorAll('[data-state], .collapsible-content').length,
    body_chars: bodyText.length,
  });
})()""".replace('%TOKEN%', json.dumps(REPLY_TOKEN)).replace('%CMD%', json.dumps(CMD_MARK))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--url', default='http://10.0.0.93/')
    ap.add_argument('--out', default=os.path.join(tempfile.gettempdir(), 'cowweb_desktop_proof.png'))
    ap.add_argument('--timeout', type=int, default=240)
    ap.add_argument('--gateway', default='http://10.0.0.93:3281',
                    help='gateway origin, to ask it what it stamped on the prompt')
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
        cdp.send('Network.enable')
        ws_seen, net_seen = [], []
        ws_frames = {'sent': 0, 'recv': 0}
        cdp.send('Page.navigate', {'url': a.url})
        t0 = time.time()
        while time.time() - t0 < 9:
            m = cdp.recv(1)
            if not m:
                continue
            meth = m.get('method')
            if meth == 'Network.webSocketCreated':
                ws_seen.append(m['params'].get('url'))
            elif meth == 'Network.webSocketFrameSent':
                ws_frames['sent'] += 1
            elif meth == 'Network.webSocketFrameReceived':
                ws_frames['recv'] += 1
            elif meth == 'Network.requestWillBeSent':
                u = (m['params'].get('request') or {}).get('url', '')
                if ':3281' in u or '/acp' in u:
                    net_seen.append(((m['params'].get('request') or {}).get('method'), u[:90]))

        st = json.loads(cdp.eval(JS_STATE) or '{}')
        note('page-boots', st.get('editables', 0) > 0 and st.get('body_chars', 0) > 40, st.get('body_chars'))
        offered = [h for h in HIDDEN if h in st.get('buttons', [])]
        note('sidebar-trimmed', not offered, f'still offered={offered}')
        note('image-chip-inert', st.get('image_disabled'), f'chip says {st.get("image_text")!r}')
        note('model-chip', str(st.get('chip') or '').startswith('sg.gs/'), st.get('chip'))
        # open it: Radix menus answer POINTER events, not a bare .click() (that produced items=[] and
        # nearly convinced me the chip was broken)
        box = cdp.eval("""(() => {const c=document.querySelector('[data-testid=web-model-chip]');
                          if(!c) return null; const b=c.getBoundingClientRect();
                          return JSON.stringify({x:b.x+b.width/2, y:b.y+b.height/2});})()""")
        if box:
            pt = json.loads(box)
            for mtype in ('mousePressed', 'mouseReleased'):
                cdp.send('Input.dispatchMouseEvent', {'type': mtype, 'x': pt['x'], 'y': pt['y'],
                                                      'button': 'left', 'clickCount': 1})
            time.sleep(1.5)
        st2 = json.loads(cdp.eval(JS_STATE) or '{}')
        items = [i for i in (st2.get('chip_items') or []) if i.startswith('web-model-')]
        want = {'web-model-Fast', 'web-model-Deep', 'web-model-Flash'}
        note('chip-lists-profiles', want.issubset(set(items)), f'items={items}')
        # choose Flash from the list - thinking is OFF for that profile, which the stamp arm proves
        fbox = cdp.eval("""(() => {const i=document.querySelector('[data-testid=web-model-Flash]');
                          if(!i) return null; const b=i.getBoundingClientRect();
                          return JSON.stringify({x:b.x+b.width/2, y:b.y+b.height/2});})()""")
        if fbox:
            fp = json.loads(fbox)
            for mtype in ('mousePressed', 'mouseReleased'):
                cdp.send('Input.dispatchMouseEvent', {'type': mtype, 'x': fp['x'], 'y': fp['y'],
                                                      'button': 'left', 'clickCount': 1})
            chose = 'clicked Flash'
        else:
            chose = 'no Flash item'
        print(f'  .. chip select: {chose}', flush=True)
        time.sleep(1.2)

        # send a message that needs a tool and a token only the reply carries.
        # Focus the composer, then use REAL input events (Input.insertText + key events): React's own
        # handlers do not fire reliably for a synthetic value assignment plus a dispatched KeyboardEvent.
        text = (f'Reply with the word made of the letters Z E P H Y R followed by 77, on its own line. '
                f'Then use your developer tool to run the shell command: echo {CMD_MARK} '
                f'and tell me exactly what it printed.')
        focused = cdp.eval(r"""(() => {
          const ta = document.querySelector('textarea,[contenteditable=true]');
          if (!ta) return 'no composer';
          ta.focus();
          return ta.tagName;
        })()""")
        cdp.send('Input.insertText', {'text': text})
        time.sleep(0.6)
        # A DOM keydown is what their handler listens for. CDP 'rawKeyDown' does NOT produce one with
        # key set; 'keyDown' + 'char' + 'keyUp' does. Also keep the React-visible value in sync in case
        # insertText did not register with the controlled component.
        cdp.eval(r"""(() => {
          const ta = document.querySelector('textarea,[contenteditable=true]');
          if (!ta) return 'no ta';
          ta.focus();
          // React only sees a text change that comes through a real editing command or the native
          // setter + an input event. Input.insertText alone left their context counter at 0/128k, i.e.
          // the value never entered the component's state and Send was a no-op.
          try { document.execCommand('insertText', false, %TXT%); } catch (e) {}
          const v = ta.value || ta.innerText || '';
          if (!v) {
            const set = Object.getOwnPropertyDescriptor(Object.getPrototypeOf(ta), 'value');
            if (set && set.set) set.set.call(ta, %TXT%);
          }
          ta.dispatchEvent(new Event('input', {bubbles: true}));
          return (ta.value || '').slice(0, 40);
        })()""".replace('%TXT%', json.dumps(text)))
        for typ in ('keyDown', 'char', 'keyUp'):
            params = {'type': typ, 'key': 'Enter', 'code': 'Enter',
                      'windowsVirtualKeyCode': 13, 'nativeVirtualKeyCode': 13}
            if typ == 'char':
                params['text'] = '\r'
            cdp.send('Input.dispatchKeyEvent', params)
        # their send control, wherever it lives in the composer card
        clicked = cdp.eval(r"""(() => {
          const norm = (e) => (e.getAttribute('aria-label') || e.title || e.innerText ||
                               e.getAttribute('data-testid') || e.type || '').toString();
          const all = Array.from(document.querySelectorAll('button,[role=button]'));
          const info = all.map(b => norm(b)).filter(Boolean).slice(0, 25);
          const b = all.find(x => /send|submit/i.test(norm(x)));
          if (b) { b.click(); return 'clicked ' + norm(b) + ' | buttons=' + JSON.stringify(info); }
          return 'no send control found | buttons=' + JSON.stringify(info);
        })()""")
        print(f'  .. composer focused={focused} submit={clicked}; waiting for the turn ({a.timeout}s)',
              flush=True)
        print(f'  .. transport evidence: websockets={ws_seen} acp_http={net_seen[:6]}', flush=True)

        # Second chance, and the deterministic one: the web build's own submit seam
        # (window.__gooseWebSend from src/web/webSubmit.ts) runs Desktop's createSession +
        # ADD_ACTIVE_SESSION, so a real turn starts without depending on synthetic keystrokes.
        hook = cdp.eval(r"""(async () => {
          if (typeof window.__gooseWebSend !== 'function') return 'no hook';
          try {
            const id = await window.__gooseWebSend(%TXT%, []);
            return 'hook started session=' + String(id).slice(0, 24);
          } catch (e) { return 'hook failed: ' + String(e).slice(0, 140); }
        })()""".replace('%TXT%', json.dumps(text)))
        print(f'  .. submit: {hook}', flush=True)

        deadline = time.time() + a.timeout
        last = {}
        while time.time() < deadline:
            m = cdp.recv(0.5)
            if m:
                if m.get('method') == 'Network.webSocketCreated':
                    ws_seen.append(m['params'].get('url'))
                elif m.get('method') == 'Network.webSocketFrameSent':
                    ws_frames['sent'] += 1
                elif m.get('method') == 'Network.webSocketFrameReceived':
                    ws_frames['recv'] += 1
                elif m.get('method') == 'Network.requestWillBeSent':
                    u = (m['params'].get('request') or {}).get('url', '')
                    if ':3281' in u or '/acp' in u:
                        net_seen.append(((m['params'].get('request') or {}).get('method'), u[:90]))
            try:
                last = json.loads(cdp.eval(JS_STATE) or '{}')
            except Exception:
                pass
            if last.get('agent_reply') and last.get('has_cmd_output') and last.get('tool_rows'):
                break
            time.sleep(3)

        diag = cdp.eval(r"""(() => {
          const ta = document.querySelector('textarea,[contenteditable=true]');
          const m = (document.body.innerText || '').match(/(\d+)\s*\/\s*(\d+)k/);
          return JSON.stringify({
            ta_value: ta ? (ta.value || ta.innerText || '').slice(0, 60) : null,
            token_counter: m ? m[0] : null,
            body_tail: (document.body.innerText || '').replace(/\s+/g, ' ').slice(-700),
          });
        })()""")
        try:
            d = json.loads(diag or '{}')
        except Exception:
            d = {'raw': str(diag)[:500]}
        print(f'  .. ws frames: {ws_frames}   textarea holds: {d.get("ta_value")!r}   '
              f'token counter: {d.get("token_counter")}', flush=True)
        print(f'  .. page says: {str(d.get("body_tail"))[:600]}', flush=True)

        note('agent-replies', last.get('agent_reply'), f'token {REPLY_TOKEN} outside the composer')
        note('tools-ran', bool(last.get('tool_rows')) and last.get('has_cmd_output'),
             f'rows={last.get("tool_rows")} cmd_output_leaves={last.get("has_cmd_output")}')
        # The thinking decision is proved by asking the process that made it, not by reading my code.
        try:
            stamps = json.load(urllib.request.urlopen(f'{a.gateway}/gateway/debug-thinking', timeout=10))
        except Exception as e:
            stamps = []
            print(f'  .. debug-thinking unavailable: {e!r}', flush=True)
        mine = [s for s in stamps if s.get('user') == 'staff01']
        last_stamp = mine[-1] if mine else None
        note('thinking-stamped', bool(last_stamp) and last_stamp.get('enable_thinking') is False,
             f'last={last_stamp}')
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
