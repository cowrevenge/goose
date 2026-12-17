"""Prove the Goose Desktop browser build on the box: staff can chat, tools run, and the machine-local
surface is gone. Real headless Chrome, real worker, real model.

Every arm states the evidence it looked at, and each can say NO:
  page-boots            root rendered and the composer exists
  sidebar-trimmed       Recipes / Skills / Apps / Scheduler / Extensions are NOT offered
  image-chip-inert      the Image chip is present, greyed, and says why (Disabled by admin)
  model-chip            the bar shows a provider/model (so Desktop's own picker is wired to the worker)
  agent-replies         the model's answer appears OUTSIDE the composer (token only the reply carries)
  tools-ran             a tool row appeared and the command's own output text is on the page
  thinking-stamped      the gateway reports what it put on that prompt (profile Flash => enable_thinking False)
  settings-nav          Settings offers Models/Chat/Prompts/Keyboard/Auth and NOT Agent/App
  settings-models-ours  Models lists OUR profiles with hosts/model/thinking visible, plus Add and Save
  settings-save-persisted  editing a hint in the panel and clicking Save changes the file the gateway
                        reads (confirmed by asking /api/admin/profiles, then restored)
  settings-auth-blank   Auth shows none of Desktop's local 'Provider Credentials' surface
  thinking-chip-present / thinking-menu-opens / thinking-reaches-the-worker /
  thinking-sent-with-each-token
                        the chip is Desktop's own control (Off/Low/Medium/High), it sends ACP
                        session/set_config_option configId=thinking_effort (the gateway that forwarded
                        it says so), and the next prompt carries enable_thinking for that level even on a
                        profile whose default is thinking off
  loop-toggle-present   the composer's Loop control is there in a chat (staff switch it like Desktop)
  dictation-not-shown   no mic / voice / dictation button anywhere outside the composer
  image-says-off-only   the Image chip reads just 'Off'; 'Disabled by admin' is a hover tooltip
  context-from-the-model  the counter denominator is the profile's context (262k on Flash), not
                        Desktop's 128000 fallback
  extensions-page / extensions-catalogue-hidden
                        the Extensions page is there with Default + Available sections, and the 'Add
                        custom extension' / 'Browse extensions' buttons are not
  extensions-switch-persisted / extensions-change-the-agent / extensions-back-on
                        flipping the Developer card's switch rewrites that user's own goose config
                        (the gateway reads the file the worker uses), the next turn produces NO tool
                        card, and switching it back on restores it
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
EXT_OFF_MARK = 'EXTOFF'            # used with the developer extension switched OFF
# Machine-local surfaces a staff browser must not offer. 'Extensions' is deliberately NOT here: staff
# choose which tools their agent has (that is the job), they just do not add MCP servers from a tab -
# asserted separately below as has_add_custom / has_browse being false.
HIDDEN = ['Recipes', 'Skills', 'Apps', 'Scheduler']


JS_EXTENSIONS = r"""(() => {
  const norm = (e) => (e.innerText || '').trim();
  // the card whose heading is exactly this extension's name, then the switch nearest it
  const label = %NAME%;
  const leaf = [...document.querySelectorAll('h1,h2,h3,h4,h5,p,span,div')]
      .filter((e) => e.children.length === 0 && norm(e) === label).pop();
  if (!leaf) return JSON.stringify({ ok: false, why: 'no card labelled ' + label });
  let n = leaf, sw = null;
  for (let i = 0; i < 7 && n; i++) { sw = n.querySelector('[role=switch]'); if (sw) break; n = n.parentElement; }
  if (!sw) return JSON.stringify({ ok: false, why: 'no switch near the label' });
  const b = sw.getBoundingClientRect();
  return JSON.stringify({ ok: true, checked: sw.getAttribute('aria-checked'),
                          x: b.x + b.width / 2, y: b.y + b.height / 2 });
})()"""


def js_page_facts():
    """What the page says about the controls Shane asked for, read from the DOM."""
    return r"""(() => {
      const t = (e) => (e.innerText || e.value || '').trim();
      const norm = (e) => ((e.getAttribute('aria-label') || e.title || e.innerText ||
                            e.getAttribute('data-testid') || e.type || '') + '').toLowerCase();
      const inComposer = (e) => !!e.closest('form');
      const buttons = Array.from(document.querySelectorAll('button,[role=button]')).map(t).filter(Boolean);
      const img = document.querySelector('[data-testid=image-model-picker]');
      const think = document.querySelector('[data-testid=thinking-picker]');
      const loop = Array.from(document.querySelectorAll('button,[role=button],[role=switch]'))
          .find((e) => /loop/i.test(t(e)));
      const mic = Array.from(document.querySelectorAll('button,[role=button]'))
          .filter((e) => !inComposer(e))
          .filter((e) => /voice|dictation|microphone/.test(norm(e))
                      || (e.querySelector && e.querySelector('svg[lucide=microphone]')));
      const counter = ((document.body.innerText || '').match(/\d+\s*\/\s*\d+[km]?/i) || [null])[0];
      return JSON.stringify({
        buttons,
        image_text: img ? t(img) : null,
        image_disabled: !!(img && img.getAttribute('data-disabled-by-admin') === 'true'),
        thinking_chip: think ? t(think) : null,
        thinking_items: Array.from(document.querySelectorAll('[data-testid^=web-thinking-]'))
            .map((e) => e.getAttribute('data-testid')),
        loop_text: loop ? t(loop).slice(0, 40) : null,
        mic_buttons: mic.map((e) => norm(e)).slice(0, 5),
        token_counter: counter,
        has_default_extensions: (document.body.innerText || '').includes('Default Extensions'),
        has_available_extensions: (document.body.innerText || '').includes('Available Extensions'),
        has_add_custom: (document.body.innerText || '').includes('Add custom extension'),
        has_browse: (document.body.innerText || '').includes('Browse extensions'),
      });
    })()"""


def api_json(base, path, user=None, method='GET', body=None, timeout=25):
    """Ask our BACKEND directly (not the page) so a settings arm proves the write landed server-side.
    The browser cannot reach this with the identity header unless nginx set it, so on the box this runs
    with GOOSE_WEB_DEV_USER=staff01 and the header is accepted from localhost."""
    h = {'Content-Type': 'application/json', 'Accept': 'application/json'}
    if user:
        h['X-Auth-Request-User'] = user
    req = urllib.request.Request(base.rstrip('/') + path, method=method, headers=h,
                                 data=json.dumps(body).encode() if body is not None else None)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, json.loads(r.read().decode('utf-8', 'replace'))
    except urllib.error.HTTPError as e:
        raw = e.read().decode('utf-8', 'replace')
        try:
            return e.code, json.loads(raw)
        except Exception:
            return e.code, {'raw': raw[:200]}
    except Exception as e:
        return 0, {'error': repr(e)[:160]}


def cdp_click(cdp, selector, label):
    """Click by real pointer events: Radix tabs/menus answer pointer events, not element.click()."""
    box = cdp.eval(f"""(() => {{const e=document.querySelector({json.dumps(selector)});
                        if(!e) return null; const b=e.getBoundingClientRect();
                        if(!b.width || !b.height) return null;
                        return JSON.stringify({{x:b.x+b.width/2, y:b.y+b.height/2}});}})()""")
    if not box:
        return f'{label}: no element for {selector}'
    pt = json.loads(box)
    for mtype in ('mousePressed', 'mouseReleased'):
        cdp.send('Input.dispatchMouseEvent', {'type': mtype, 'x': pt['x'], 'y': pt['y'],
                                              'button': 'left', 'clickCount': 1})
    return f'{label}: clicked'


def cdp_set_input(cdp, selector, value):
    """Set a controlled React input the way the app itself does: native setter + input event."""
    return cdp.eval("""(() => {
        const el = document.querySelector(%SEL%);
        if (!el) return 'no element';
        el.focus();
        const proto = el.tagName === 'TEXTAREA' ? HTMLTextAreaElement.prototype : HTMLInputElement.prototype;
        const set = Object.getOwnPropertyDescriptor(proto, 'value');
        if (set && set.set) set.set.call(el, %VAL%); else el.value = %VAL%;
        el.dispatchEvent(new Event('input', {bubbles: true}));
        el.dispatchEvent(new Event('change', {bubbles: true}));
        return el.value;
    })()""".replace('%SEL%', json.dumps(selector)).replace('%VAL%', json.dumps(str(value))))


JS_SETTINGS = r"""(() => {
  const t = (e) => (e.innerText || '').trim();
  const tabs = Array.from(document.querySelectorAll('[role=tab]')).map(t).filter(Boolean);
  const rows = Array.from(document.querySelectorAll('[data-testid^=team-model-row-]'))
      .map(e => e.getAttribute('data-testid'));
  // An <input>'s value is NOT part of innerText, so a panel that shows hosts in inputs would read as
  // 'hosts hidden' if I only looked at body text. Collect both.
  const inputs = Array.from(document.querySelectorAll('input,textarea'));
  const allText = (document.body.innerText || '') + ' ' + inputs.map(i => i.value || '').join(' ');
  return JSON.stringify({
    tabs,
    rows_count: rows.length,
    input_count: inputs.length,
    team_rows: rows,
    has_add: !!document.querySelector('[data-testid=team-model-add]'),
    has_save: !!document.querySelector('[data-testid=team-model-save]'),
    saved_note: (() => { const s = document.querySelector('[data-testid=team-models-saved]');
                         return s ? t(s) : null; })(),
    error: (() => { const s = document.querySelector('[data-testid=team-models-error]');
                    return s ? t(s) : null; })(),
    shows_our_labels: allText.includes('sg.gs/'),
    shows_hosts: allText.includes('%HOST%'),
    // the thinking Switch per row: aria-checked is the honest read of a Radix switch (innerText of a
    // button is empty), and profiles.yaml says Fast=on, Flash=off, so this can fail in both directions.
    switches: Array.from(document.querySelectorAll('[data-testid^=team-model-thinking-]'))
        .map((e) => [e.getAttribute('data-testid'), e.getAttribute('aria-checked')]),
  });
})()"""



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

        # ---- Settings, web build: App + Agent gone, Auth blank, Models is OUR catalogue ------------
        # Each arm asks for evidence the browser cannot fake, and the write arm confirms server-side
        # through /api/admin/profiles (the file the gateway actually reads), not by trusting the page.
        code_admin, admin_before = api_json(a.url, '/api/admin/profiles', user='staff01')
        if code_admin != 200:
            note('settings-models-ours', False, f'GET /api/admin/profiles -> {code_admin} {admin_before}')
        else:
            rows_before = admin_before.get('profiles') or []
            names_before = [r.get('name') for r in rows_before]
            host_sample = next((str(r.get('host', '')) for r in rows_before if r.get('host')), 'zz-no-host')
            print(f'  .. backend says profiles={names_before} default={admin_before.get("default")}',
                  flush=True)

            def click_text(role, text):
                rect = cdp.eval("""(() => {
                  const want = %TXT%.toLowerCase();
                  const sel = %SEL%;
                  const seen = new Set([...document.querySelectorAll(sel),
                                        ...document.querySelectorAll('button')]);
                  const els = [...seen];
                  const e = els.find((x) => (x.innerText || '').trim().toLowerCase() === want);
                  if (!e) return null;
                  const b = e.getBoundingClientRect();
                  if (!b.width || !b.height) return null;
                  return JSON.stringify({ x: b.x + b.width / 2, y: b.y + b.height / 2 });
                })()""".replace('%TXT%', json.dumps(text)).replace('%SEL%', json.dumps(f'[role={role}]')))
                if not rect:
                    return f'no {role} named {text!r}'
                p = json.loads(rect)
                for mtype in ('mousePressed', 'mouseReleased'):
                    cdp.send('Input.dispatchMouseEvent', {'type': mtype, 'x': p['x'], 'y': p['y'],
                                                          'button': 'left', 'clickCount': 1})
                return f'clicked {role} {text!r}'

            print('  .. opening Settings:', cdp.eval(r"""(() => {
                  const norm=(e)=>(e.getAttribute('aria-label')||e.title||e.innerText||'').toString().trim();
                  const b=Array.from(document.querySelectorAll('button,[role=button]')).find(x=>/^settings$/i.test(norm(x)));
                  if(!b) return 'no Settings button';
                  b.click(); return 'clicked';
                })()"""), flush=True)
            time.sleep(2.0)
            js = JS_SETTINGS.replace('%HOST%', host_sample)
            s1 = json.loads(cdp.eval(js) or '{}')
            tabs = [x.lower() for x in (s1.get('tabs') or [])]
            need = {'models', 'chat', 'prompts', 'keyboard', 'auth'}
            gone = {'agent', 'app'}
            note('settings-nav', need.issubset(set(tabs)) and not (gone & set(tabs)),
                 f'tabs={s1.get("tabs")}')

            print('  ..', click_text('tab', 'Models'), flush=True)
            time.sleep(1.5)
            s2 = json.loads(cdp.eval(js) or '{}')
            want_rows = {f'team-model-row-{n}' for n in names_before}
            note('settings-models-ours',
                 want_rows.issubset(set(s2.get('team_rows') or []))
                 and s2.get('has_add') and s2.get('has_save') and s2.get('shows_our_labels')
                 and s2.get('shows_hosts'),
                 f'rows={s2.get("team_rows")} add={s2.get("has_add")} save={s2.get("has_save")} '
                 f'our_labels={s2.get("shows_our_labels")} hosts_visible={s2.get("shows_hosts")}')

            shot2 = cdp.send('Page.captureScreenshot', {'format': 'png'})
            with open(a.out + '.models.png', 'wb') as fh:
                fh.write(base64.b64decode(shot2['data']))
            print('  .. settings screenshot:', a.out + '.models.png', flush=True)

            # the switch state is a claim about profiles.yaml, so read it off the page, not my code
            sw = {k: v for k, v in (s2.get('switches') or [])}
            want_sw = {'team-model-thinking-Fast': 'true', 'team-model-thinking-Flash': 'false'}
            note('settings-thinking-shown',
                 all(sw.get(k) == v for k, v in want_sw.items()) and len(sw) == len(names_before),
                 f'switches={sw} profiles={len(names_before)}')

            # write through the panel, then confirm in the file the gateway reads, then restore
            marker = f'proof-{int(time.time())}'
            target = names_before[0]
            old_hint = next((r.get('hint', '') for r in rows_before if r.get('name') == target), '')
            setter = f"""(() => {{
                const row = document.querySelector('[data-testid=team-model-row-{target}]');
                if (!row) return 'no row';
                const ins = Array.from(row.querySelectorAll('input'));
                const el = ins[1];                       // name, hint, host, model, context, max
                if (!el) return 'no hint input (inputs=' + ins.length + ')';
                el.focus();
                const set = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value');
                if (set && set.set) set.set.call(el, {json.dumps(marker)}); else el.value = {json.dumps(marker)};
                el.dispatchEvent(new Event('input', {{bubbles: true}}));
                el.dispatchEvent(new Event('change', {{bubbles: true}}));
                return el.value;
            }})()"""
            print('  .. panel set hint to:', cdp.eval(setter), flush=True)
            print('  ..', cdp_click(cdp, '[data-testid=team-model-save]', 'save'), flush=True)
            saved_note = None
            for _ in range(12):
                time.sleep(1.5)
                s3 = json.loads(cdp.eval(js) or '{}')
                saved_note = s3.get('saved_note')
                if saved_note or s3.get('error'):
                    break
            code_now, now = api_json(a.url, '/api/admin/profiles', user='staff01')
            landed = next((r.get('hint') for r in (now.get('profiles') or [])
                           if r.get('name') == target), None)
            note('settings-save-persisted', landed == marker and bool(saved_note),
                 f'saved_note={saved_note!r} error={s3.get("error")!r} server_hint={landed!r}')
            # put it back the same way, so the control leaves the box as it found it
            cdp.eval(setter.replace(json.dumps(marker), json.dumps(old_hint)))
            cdp_click(cdp, '[data-testid=team-model-save]', 'restore save')
            time.sleep(3.0)
            code_back, back = api_json(a.url, '/api/admin/profiles', user='staff01')
            restored = next((r.get('hint') for r in (back.get('profiles') or [])
                             if r.get('name') == target), None)
            print(f'  .. restored hint to {restored!r} (was {old_hint!r})', flush=True)

            print('  ..', click_text('tab', 'Auth'), flush=True)
            time.sleep(1.5)
            auth_page = cdp.eval(r"""(() => {
                const m = document.querySelector('main') || document.body;
                return (m.innerText || '').replace(/\s+/g, ' ').slice(0, 400);
            })()""") or ''
            # Desktop's Auth page is unmistakable; blanking the tab means it must NOT appear
            leaked = [w for w in ('Provider Credentials', 'stored locally by goose', 'Secret store')
                      if w in auth_page]
            note('settings-auth-blank', not leaked, f'leaked={leaked} text={auth_page[:120]!r}')

            # App and Agent must not be reachable even by deep link
            for label in ('Agent', 'App'):
                r = click_text('tab', label)
                print(f'  .. open {label}: {r}', flush=True)
            time.sleep(1.0)
            after = json.loads(cdp.eval(js) or '{}')
            atabs = {x.lower() for x in (after.get('tabs') or [])}
            # must be able to say NO two ways: the removed tabs absent AND the page still up (a blank
            # Settings page would satisfy 'no App/Agent' and prove nothing - it did exactly that once)
            note('settings-app-agent-gone',
                 not (gone & atabs) and need.issubset(atabs),
                 f'tabs={after.get("tabs")}')

        # ---- the four things Shane asked for, read off the chat page ---------------------------
        # Settings is an OVERLAY inside the same page: ChatInput stays mounted underneath it, so facts
        # read now describe covered elements - the thinking trigger has a box but a click lands on the
        # overlay, and the composer's counter is not the visible text. Close it first and prove it closed.
        for typ in ('keyDown', 'keyUp'):
            cdp.send('Input.dispatchKeyEvent', {'type': typ, 'key': 'Escape', 'code': 'Escape',
                                                'windowsVirtualKeyCode': 27, 'nativeVirtualKeyCode': 27})
        time.sleep(1.5)
        closed = cdp.eval(r"""(() => document.querySelectorAll('[role=tab]').length)()""")
        print(f'  .. closed settings (role=tab count now {closed})', flush=True)

        def wait_idle(label, timeout=150):
            """Desktop hides the composer's left cluster while a turn runs ('goose is working on it'),
            so facts or a click taken during a turn read a half-built bar. Wait for the quiet moment."""
            end = time.time() + timeout
            while time.time() < end:
                busy = cdp.eval(r"""(() => /is working on it|Thinking\.\.\.|Running a command/i.test(
                              (document.body.innerText || '')))()""")
                if busy is False:
                    return True
                time.sleep(2)
            print(f'  .. {label}: still busy after {timeout}s', flush=True)
            return False

        wait_idle('before composer facts')
        facts = json.loads(cdp.eval(js_page_facts()) or '{}')
        note('thinking-chip-present',
             str(facts.get('thinking_chip') or '') in ('Off', 'Low', 'Medium', 'High'),
             f'chip={facts.get("thinking_chip")!r}')
        note('loop-toggle-present',
             bool(facts.get('loop_text')) and 'loop' in str(facts.get('loop_text')).lower(),
             f'loop={facts.get("loop_text")!r}')
        note('dictation-not-shown', not facts.get('mic_buttons'),
             f'mic buttons={facts.get("mic_buttons")}')
        note('image-says-off-only',
             bool(facts.get('image_disabled')) and str(facts.get('image_text') or '').strip() == 'Off',
             f'chip text={facts.get("image_text")!r}')
        # the composer's context number must be OUR profile's, not Desktop's 128k fallback. Flash is the
        # profile this control selects, and profiles.yaml says 262144 -> the counter reads 262k.
        note('context-from-the-model',
             bool(facts.get('token_counter')) and '128k' not in facts['token_counter']
             and '262k' in facts['token_counter'],
             f'counter={facts.get("token_counter")} (Flash context is 262144)')

        # ---- the thinking chip must change what the worker is sent ------------------------------
        picked = cdp_click(cdp, '[data-testid=thinking-picker]', 'open thinking')
        print(f'  .. {picked}', flush=True)
        time.sleep(1.2)
        opened = json.loads(cdp.eval(js_page_facts()) or '{}')
        note('thinking-menu-opens', {'web-thinking-high', 'web-thinking-low'}
             .issubset(set(opened.get('thinking_items') or [])), f'items={opened.get("thinking_items")}')
        cdp_click(cdp, '[data-testid=web-thinking-high]', 'choose High')
        # prove it crossed the boundary: the gateway is the process that forwards to the worker, and it
        # records the ACP methods it saw (never the prompt text).
        effort_seen = None
        for _ in range(10):
            time.sleep(1.0)
            try:
                rpc = json.load(urllib.request.urlopen(f'{a.gateway}/gateway/debug-rpc', timeout=10))
            except Exception as e:
                rpc = []
                print(f'  .. debug-rpc unavailable: {e!r}', flush=True)
                break
            mine = [r for r in rpc if r.get('user') == 'staff01'
                    and r.get('config_id') == 'thinking_effort']
            if mine and mine[-1].get('value') == 'high':
                effort_seen = mine[-1]
                break
        note('thinking-reaches-the-worker', bool(effort_seen), f'last={effort_seen}')
        # and it must be SENT WITH THE TURN: choosing High on a profile whose default is thinking off
        # (Flash) has to flip enable_thinking on the next prompt, or the control is a decoration.
        hook2 = cdp.eval(r"""(async () => {
          if (typeof window.__gooseWebSend !== 'function') return 'no hook';
          try { return 'started=' + String(await window.__gooseWebSend('Reply with the word BANANA41 only.', [])); }
          catch (e) { return 'failed: ' + String(e).slice(0, 120); }
        })()""")
        print(f'  .. turn after choosing High: {hook2}', flush=True)
        stamp_after = None
        deadline2 = time.time() + 120
        while time.time() < deadline2:
            time.sleep(2)
            try:
                stamps2 = json.load(urllib.request.urlopen(f'{a.gateway}/gateway/debug-thinking', timeout=10))
            except Exception:
                break
            mine2 = [s for s in stamps2 if s.get('user') == 'staff01']
            if mine2 and mine2[-1].get('effort') == 'high':
                stamp_after = mine2[-1]
                break
        note('thinking-sent-with-each-token',
             bool(stamp_after) and stamp_after.get('enable_thinking') is True,
             f'stamp={stamp_after}')

        # ---- Extensions: the page, the switches, and whether they change the agent ---------------
        print('  .. opening Extensions:', cdp.eval(r"""(() => {
          const t=(e)=>(e.innerText||'').trim();
          const b=Array.from(document.querySelectorAll('button,[role=button],a')).find(x=>/^extensions$/i.test(t(x)));
          if(!b) return 'no Extensions nav item';
          b.click(); return 'clicked';
        })()"""), flush=True)
        time.sleep(3.0)
        ex = json.loads(cdp.eval(js_page_facts()) or '{}')
        note('extensions-page',
             ex.get('has_default_extensions') and ex.get('has_available_extensions'),
             f'default={ex.get("has_default_extensions")} available={ex.get("has_available_extensions")}')
        note('extensions-catalogue-hidden',
             not ex.get('has_add_custom') and not ex.get('has_browse'),
             f'add_custom={ex.get("has_add_custom")} browse={ex.get("has_browse")}')

        def dev_switch():
            return json.loads(cdp.eval(JS_EXTENSIONS.replace('%NAME%', json.dumps('Developer'))) or '{}')

        def api_extensions():
            try:
                return json.load(urllib.request.urlopen(
                    f'{a.gateway}/gateway/debug-extensions?user=staff01', timeout=10))
            except Exception as e:
                print(f'  .. debug-extensions unavailable: {e!r}', flush=True)
                return {}

        def developer_enabled():
            return (api_extensions().get('extensions') or {}).get('developer', {}).get('enabled')

        def set_developer(want):
            """Click the card's switch until the WORKER HOME says what we asked for. The server file is
            the authority - the page could show a switch that never wrote anything."""
            for _ in range(3):
                if bool(developer_enabled()) is want:
                    return True, developer_enabled()
                s = dev_switch()
                if not s.get('ok'):
                    return False, s.get('why')
                for mtype in ('mousePressed', 'mouseReleased'):
                    cdp.send('Input.dispatchMouseEvent', {'type': mtype, 'x': s['x'], 'y': s['y'],
                                                          'button': 'left', 'clickCount': 1})
                for _ in range(15):
                    time.sleep(1.0)
                    if bool(developer_enabled()) is want:
                        return True, developer_enabled()
            return False, developer_enabled()

        print(f'  .. server says developer enabled={developer_enabled()} '
              f'(config exists={api_extensions().get("exists")})', flush=True)
        ok_off, state_off = set_developer(False)
        note('extensions-switch-persisted', ok_off,
             f'developer enabled in the worker home after the switch = {state_off}')

        if ok_off:
            # the behavioural half: with the tool gone, the same request must not produce a card.
            # A NEW chat is started, so no tool row from the earlier turn can satisfy this by mistake.
            mark = f'{EXT_OFF_MARK}-{int(time.time())}'
            cdp.eval(r"""(async () => {
              if (typeof window.__gooseWebSend !== 'function') return 'no hook';
              try { return 'started=' + String(await window.__gooseWebSend(%TXT%, [])); }
              catch (e) { return 'failed: ' + String(e).slice(0, 120); }
            })()""".replace('%TXT%', json.dumps(
                'Use your developer tool to run the shell command: echo '
                f'{mark} and tell me what it printed.')))
            tool_rows = None
            deadline3 = time.time() + 150
            while time.time() < deadline3:
                time.sleep(3)
                st3 = json.loads(cdp.eval(JS_STATE) or '{}')
                rows = [r for r in (st3.get('tool_rows') or []) if EXT_OFF_MARK in r or mark in r]
                busy = cdp.eval(r"""(() => /working on it|Running|Thinking/i.test(
                            (document.body.innerText || '')))()""")
                if rows:
                    tool_rows = rows
                    break
                if busy is False and st3.get('body_chars', 0) > 60:
                    tool_rows = []
                    break
            note('extensions-change-the-agent', tool_rows == [],
                 f'tool rows with developer OFF = {tool_rows}')
        else:
            note('extensions-change-the-agent', False, 'never got the switch off')

        ok_on, state_on = set_developer(True)
        note('extensions-back-on', ok_on, f'developer enabled now = {state_on}')

        # ---- switching the model must change WHICH model answers (the 404 Shane hit) --------------
        # Each switch opens the chip, picks a profile, starts a NEW chat and reads the answer. The tell
        # for the bug is in the reply text itself ('Resource not found ... does not exist'), and the
        # authority for which worker served it is the gateway that forwarded the call.
        def pick_profile(name):
            cdp_click(cdp, '[data-testid=web-model-chip]', f'open chip for {name}')
            time.sleep(1.2)
            got = cdp_click(cdp, f'[data-testid=web-model-{name}]', f'choose {name}')
            time.sleep(1.5)
            return got

        switch_rows = {}
        for want in ('Deep', 'Flash', 'Fast'):
            marker = f'SWITCH-{want.upper()}-{int(time.time())}'
            picked = pick_profile(want)
            cdp.eval(r"""(async () => {
              if (typeof window.__gooseWebSend !== 'function') return 'no hook';
              try { return 'started=' + String(await window.__gooseWebSend(%TXT%, [])); }
              catch (e) { return 'failed: ' + String(e).slice(0, 120); }
            })()""".replace('%TXT%', json.dumps(f'Reply with only the word {marker} and nothing else.')))
            answered, errored = False, None
            deadline4 = time.time() + 150
            while time.time() < deadline4:
                time.sleep(3)
                probe = cdp.eval(r"""(() => {
                  const leaves = [...document.querySelectorAll('div,p,span,pre')]
                      .filter((e) => !e.children.length);
                  const hit = leaves.some((e) => (e.innerText || '').includes(%MARK%));
                  const bad = leaves.map((e) => (e.innerText || ''))
                      .find((s) => /Resource not found|does not exist|404|no way on/i.test(s));
                  return JSON.stringify({ hit, bad: bad ? bad.slice(0, 160) : null });
                })()""".replace('%MARK%', json.dumps(marker)))
                pr = json.loads(probe or '{}')
                if pr.get('bad'):
                    errored = pr['bad']
                    break
                if pr.get('hit'):
                    answered = True
                    break
            try:
                rpc4 = json.load(urllib.request.urlopen(f'{a.gateway}/gateway/debug-rpc', timeout=10))
            except Exception:
                rpc4 = []
            prompts = [r for r in rpc4 if r.get('user') == 'staff01'
                       and str(r.get('method', '')).endswith('session/prompt')]
            served = prompts[-1].get('profile') if prompts else None
            try:
                homes = json.load(urllib.request.urlopen(
                    f'{a.gateway}/gateway/debug-homes?user=staff01', timeout=10)).get('profiles', {})
            except Exception:
                homes = {}
            home = (homes.get(want) or {}).get('home') or ''
            switch_rows[want] = {'picked': picked, 'answered': answered, 'error': errored,
                                 'gateway_served': served, 'home': home.rsplit('/', 1)[-1]}
            print(f'  .. switch {want}: {switch_rows[want]}', flush=True)
            note(f'switch-{want}-answered', answered and not errored,
                 f'error={errored} gateway_served={served}')
            note(f'switch-{want}-routed-to-its-own-home',
                 served == want and home.endswith(f'__{want}'),
                 f'gateway said profile={served} home={home}')
        homes_all = {k: (v or {}).get('home') for k, v in (homes or {}).items()}
        note('profile-homes-are-isolated',
             len(set(homes_all.values())) == len(homes_all) and all(
                 v and v.endswith(f'__{k}') for k, v in homes_all.items()),
             f'homes={homes_all}')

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
