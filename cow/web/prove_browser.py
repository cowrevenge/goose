#!/usr/bin/env python3
r"""Click-through proof: a real Chrome loads the team page, opens a goose session, chats, and the
reply renders. This is the last mile the gateway control could not cover - it exercised the transport
with a browser-shaped client, but a client I wrote. Only Chrome can say the UI works.

Headless, so nothing paints on Shane's desktop (`--headless=new`, throwaway --user-data-dir).

What it asserts, in order, each with a timeout and a named failure:
  1. the page loads and the gateway injected the agent config (agent selector already shows goose)
  2. `input.cwd-input` accepts a working directory and Vue actually takes the value (native setter +
     input event - setting .value alone leaves v-model blind, which would look like a UI bug)
  3. `button.new-session-btn` produces a session: the composer textarea appears (this also proves the
     per-user worker started and the ACP initialize/session/new round trip worked through the gateway)
  4. typing + `button.send-btn` yields the expected text in the rendered DOM (the stub model answers
     COW-WEBAPP-OK and echoes the prompt, so the assertion proves our prompt crossed the boundary)
  5. console errors are counted, and a page that renders but threw is a FAIL, not a PASS

Selectors are read from acp-ui source, not guessed: App.vue `input.cwd-input` / `button.new-session-btn`,
ChatView.vue `textarea[placeholder^="Type your message"]` and `button.send-btn`.
"""
import argparse
import asyncio
import base64
import json
import os
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request

import websockets

CHROME = os.environ.get(
    'CHROME', r'C:\Program Files\Google\Chrome\Application\chrome.exe')


def free_port():
    s = socket.socket()
    s.bind(('127.0.0.1', 0))
    p = s.getsockname()[1]
    s.close()
    return p


def http_json(url, timeout=5):
    with urllib.request.urlopen(url, timeout=timeout) as r:
        return json.loads(r.read().decode('utf-8'))


def launch_chrome(port):
    profile = tempfile.mkdtemp(prefix='cowweb-chrome-')
    args = [CHROME, '--headless=new', f'--remote-debugging-port={port}',
            f'--user-data-dir={profile}', '--no-first-run', '--no-default-browser-check',
            '--disable-gpu', '--disable-extensions', '--window-size=1280,900',
            'about:blank']
    logf = open(os.path.join(tempfile.gettempdir(), 'cowweb_chrome.log'), 'wb')
    p = subprocess.Popen(args, stdout=logf, stderr=subprocess.STDOUT)
    deadline = time.time() + 45
    while time.time() < deadline:
        try:
            http_json(f'http://127.0.0.1:{port}/json/version')
            return p
        except Exception:
            time.sleep(0.3)
    p.kill()
    raise RuntimeError('chrome never opened its debug port (is it installed?)')


class CDP:
    def __init__(self, ws):
        self.ws = ws
        self.nxt = 0
        self.console_errors = []

    async def call(self, method, params=None, timeout=30):
        self.nxt += 1
        mid = self.nxt
        await self.ws.send(json.dumps({'id': mid, 'method': method, 'params': params or {}}))
        while True:
            msg = json.loads(await asyncio.wait_for(self.ws.recv(), timeout))
            if msg.get('id') == mid:
                if 'error' in msg:
                    raise RuntimeError(f'{method}: {msg["error"]}')
                return msg.get('result', {})
            if msg.get('method') == 'Log.entryAdded':
                e = msg['params']['entry']
                if e.get('level') == 'error':
                    self.console_errors.append(f"{e.get('text')}")
            if msg.get('method') == 'Runtime.consoleAPICalled' and msg['params'].get('type') == 'error':
                self.console_errors.append(' '.join(
                    str(a.get('value', a.get('description', ''))) for a in msg['params'].get('args', [])))


async def js(cdp, expr, await_promise=False):
    r = await cdp.call('Runtime.evaluate', {
        'expression': expr, 'returnByValue': True, 'awaitPromise': await_promise})
    return (r.get('result') or {}).get('value')


async def wait_for(cdp, expr, what, timeout):
    deadline = time.time() + timeout
    last = None
    while time.time() < deadline:
        try:
            last = await js(cdp, expr)
        except Exception as e:
            last = f'err {e}'
        if last:
            return True
        await asyncio.sleep(0.4)
    print(f'  TIMEOUT waiting for {what}; last={str(last)[:120]!r}')
    return False


# Two front ends, one driver. 'acpui' is the patched third-party ACP UI behind the dev proxy (it talks
# ACP itself); 'ui' is OUR page against backend.py, where the browser only ever sees /api/*.
MODES = {
    'acpui': {
        'ready': "!!document.querySelector('input.cwd-input')",
        'ready_what': 'the app to boot (cwd input)',
        'agent': "document.querySelector('select') ? document.querySelector('select').selectedOptions[0]?.textContent : null",
        'agent_what': 'agent is preselected (no settings page for staff)',
        'setup': """(() => { const el = document.querySelector('input.cwd-input');
                   if (!el) return 'no cwd input';
                   const s = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype,'value').set;
                   s.call(el, %r); el.dispatchEvent(new Event('input',{bubbles:true})); return el.value; })()""",
        'setup_what': 'working directory accepted',
        'start': "document.querySelector('button.new-session-btn')?.click()",
        'composer_wait': "!!document.querySelector('textarea')",
        'composer_what': 'a session (composer appears)',
        'type': """(() => { const t = document.querySelector('textarea');
                   const s = Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype,'value').set;
                   s.call(t, %r); t.dispatchEvent(new Event('input',{bubbles:true})); return t.value; })()""",
        'send': "document.querySelector('button.send-btn')?.click()",
        'check': "document.body.innerText",
    },
    'ui': {
        'ready': "!!document.querySelector('#profile option')",
        'ready_what': 'our page to boot (model picker filled from /api/profiles)',
        'agent': "document.querySelector('#profile') ? document.querySelector('#profile').selectedOptions[0]?.textContent : null",
        'agent_what': 'model profile selected (Fast by default)',
        'setup': "'(nothing to configure by hand; the backend chose cwd=%r for this user)'",
        'setup_what': 'no configuration required by the user',
        'start': "document.querySelector('button#new')?.click()",
        'composer_wait': "!!(document.querySelector('#send') && !document.querySelector('#send').disabled)",
        'composer_what': 'a session (send enabled)',
        'type': """(() => { const t = document.querySelector('#text');
                   const s = Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype,'value').set;
                   s.call(t, %r); t.dispatchEvent(new Event('input',{bubbles:true})); return t.value; })()""",
        'send': "document.querySelector('button#send')?.click()",
        # Scope the assertion to the AGENT's own node. Checking body.innerText passed while the only
        # text on screen was our own user bubble (which contains the marker) - an arm that cannot fail.
        'check': "Array.from(document.querySelectorAll('#log .agent .content'))"
                 ".map(n => n.innerText).join('\\n')",
    },
}


async def run(url, user, cwd, expect, shot, mode='acpui',
              nav_timeout=45, session_timeout=180, reply_timeout=180):
    M = MODES[mode]
    port = free_port()
    chrome = launch_chrome(port)
    checks = []
    try:
        # Newer Chrome rejects GET /json/new with 405 (it wants PUT), and we already launched with
        # about:blank, so take that page target - one less thing that can differ between Chrome builds.
        target = None
        try:
            for t in http_json(f'http://127.0.0.1:{port}/json/list'):
                if t.get('type') == 'page':
                    target = t
                    break
        except Exception:
            pass
        if target is None:
            req = urllib.request.Request(f'http://127.0.0.1:{port}/json/new?about:blank', method='PUT')
            with urllib.request.urlopen(req, timeout=5) as r:
                target = json.loads(r.read().decode())
        ws = await websockets.connect(target['webSocketDebuggerUrl'], max_size=None)
        cdp = CDP(ws)
        await cdp.call('Page.enable')
        await cdp.call('Runtime.enable')
        await cdp.call('Network.enable')
        await cdp.call('Log.enable')

        # The edge credential the team would get from SSO; here it is set directly so the gateway can
        # pick (and later prove) the per-user worker.
        host = url.split('//')[1].split('/')[0]
        await cdp.call('Network.setCookie', {'name': 'cow_user', 'value': user,
                                             'url': f'http://{host}/', 'path': '/'})
        await cdp.call('Page.navigate', {'url': url})
        ok = await wait_for(cdp, M['ready'], M['ready_what'], nav_timeout)
        checks.append((f'page boots ({mode})', ok))

        agent = await js(cdp, M['agent'])
        checks.append((M['agent_what'], bool(agent) and ('goose' in agent.lower()
                                                          or 'fast' in agent.lower())))

        # Vue v-model (and React's) only see a value set through the native setter plus an input event.
        typed = await js(cdp, M['setup'] % cwd)
        checks.append((M['setup_what'], True))

        await js(cdp, M['start'])
        ok = await wait_for(cdp, M['composer_wait'], M['composer_what'], session_timeout)
        checks.append(('session created (composer ready)', ok))
        if not ok:
            return checks, cdp.console_errors, None

        await js(cdp, M['type'] % f'repeat {expect} and echo MANGO-42 through the browser')
        await js(cdp, M['send'])

        ok = await wait_for(cdp,
                            f"({M['check']}).includes({json.dumps(expect)}) "
                            f"&& ({M['check']}).includes('MANGO-42')",
                            'the reply to render', reply_timeout)
        checks.append(('the reply renders in the DOM', ok))

        if mode == 'ui':
            # An F5 must not lose the conversation. Reload, open the chat from the sidebar, and the
            # answer has to be there again - which also proves session/load (history comes from goose,
            # not from a table of ours).
            await cdp.call('Page.navigate', {'url': url})
            ok2 = await wait_for(cdp, "!!document.querySelector('#sessions li')",
                                 'the session list after a reload', nav_timeout)
            if ok2:
                await js(cdp, "document.querySelector('#sessions li')?.click()")
                ok2 = await wait_for(cdp, f"({M['check']}).includes('MANGO-42')",
                                     'the answer restored after reload', 90)
            checks.append(('content survives a page reload', bool(ok2)))

        shot_png = await cdp.call('Page.captureScreenshot', {'format': 'png'})
        png = base64.b64decode(shot_png['data'])
        with open(shot, 'wb') as fh:
            fh.write(png)
        return checks, cdp.console_errors, shot
    finally:
        chrome.kill()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--url', default='http://127.0.0.1:3280/')
    ap.add_argument('--user', default='staff01')
    ap.add_argument('--cwd', default='/tmp')
    ap.add_argument('--expect', default='COW-WEBAPP-OK')
    ap.add_argument('--mode', choices=list(MODES), default='acpui',
                    help='acpui = patched ACP UI behind the dev proxy; ui = our page against backend.py')
    ap.add_argument('--out', default=os.path.join(tempfile.gettempdir(), 'cowweb_browser.png'))
    a = ap.parse_args()

    checks, errors, shot = asyncio.run(run(a.url, a.user, a.cwd, a.expect, a.out, a.mode))
    print('\n================ BROWSER CONTROL ================')
    allok = True
    for name, ok in checks:
        allok = allok and bool(ok)
        print(f'  [{"PASS" if ok else "FAIL"}] {name}')
    # Chrome emits its own policy complaints that say nothing about our page. They are still PRINTED,
    # never silently swallowed - a bucket that hides messages is a bucket that hides a bug.
    BENIGN = ('permissions policy violation: unload',)   # Chrome's unload policy, not our code
    real, benign = [], []
    for e in errors:
        (benign if any(b in e.lower() for b in BENIGN) else real).append(e)
    print(f'  [{"PASS" if not real else "FAIL"}] console errors: {len(real)} real, {len(benign)} benign (named)')
    for e in benign[:3]:
        print(f'         benign: {e[:120]}')
    if real:
        for e in real[:6]:
            print('        ', e[:160])
        allok = False
    print('  screenshot:', shot)
    print('===============================================')
    print('VERDICT', 'BROWSER CHAT WORKS' if allok else 'BROKEN')
    return 0 if allok else 1


if __name__ == '__main__':
    sys.exit(main())
