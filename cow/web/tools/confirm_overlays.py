"""Fast confirmation that the two top-of-chat overlays are gone on the live box.

This is the check that should have been one call: open the page, enter a chat, count the watermark anchors
and the Electron drag strip, and ask what a real click at the Chat-files button's own centre would hit.
No 56-arm control, no model turns.
"""
import json
import os
import socket
import subprocess
import sys
import tempfile
import time
import urllib.parse
import urllib.request

sys.path.insert(0, r'C:\goose-src\cow\web')
from prove_desktop import Cdp, chrome_exe  # noqa: E402  reuse the proven launcher, do not re-invent it

URL = 'http://10.0.0.93/'
CREATE_NO_WINDOW = 0x08000000


def last_sid():
    """A chat to open, created if the box is empty.

    After 'clear all sessions' there are no chats at all, and a click test against a page with no chat
    reports 'no toggle' - which is my instrument failing, not the feature. So ask for one through the
    product's own route rather than skipping the claim.
    """
    try:
        d = json.load(urllib.request.urlopen('http://10.0.0.93:3281/gateway/debug-chats', timeout=15))
        s = [x.get('session') for x in d.get('allocations') or [] if x.get('session')]
        if s:
            return s[-1]
    except Exception:
        pass
    try:
        req = urllib.request.Request(URL.rstrip('/') + '/api/sessions', method='POST',
                                     headers={'Content-Type': 'application/json',
                                              'X-Auth-Request-User': 'staff01'},
                                     data=json.dumps({'profile': 'Fast'}).encode())
        return json.loads(urllib.request.urlopen(req, timeout=240).read().decode()).get('session_id', '')
    except Exception as e:
        print('could not make a chat to test in:', repr(e)[:120])
        return ''


def main():
    sid = sys.argv[1] if len(sys.argv) > 1 else last_sid()
    exe = chrome_exe()
    s = socket.socket(); s.bind(('127.0.0.1', 0)); port = s.getsockname()[1]; s.close()
    prof = tempfile.mkdtemp(prefix='confirm_overlay')
    proc = subprocess.Popen([exe, '--headless=new', f'--remote-debugging-port={port}',
                             f'--user-data-dir={prof}', '--no-first-run', '--no-default-browser-check',
                             '--disable-gpu', '--window-size=1400,950', 'about:blank'],
                            creationflags=CREATE_NO_WINDOW,
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    fails = []
    try:
        tabs = None
        for _ in range(60):
            try:
                tabs = json.load(urllib.request.urlopen(f'http://127.0.0.1:{port}/json/list', timeout=2))
                if tabs:
                    break
            except Exception:
                time.sleep(0.4)
        page = next((t for t in (tabs or []) if t.get('type') == 'page'), None)
        cdp = Cdp(page['webSocketDebuggerUrl'])
        cdp.send('Page.enable')
        cdp.send('Runtime.enable')
        target = URL + ('#/pair?resumeSessionId=' + sid if sid else '')
        cdp.send('Page.navigate', {'url': target})
        time.sleep(11)
        js = r"""(() => {
          const q = (s) => document.querySelectorAll(s).length;
          const t = document.querySelector('[data-testid=web-files-toggle]');
          let hit = 'no toggle';
          if (t) {
            const r = t.getBoundingClientRect();
            if (r.width < 4 || r.height < 4) hit = 'toggle has no size';
            else {
              const el = document.elementFromPoint(r.x + r.width / 2, r.y + r.height / 2);
              hit = (el === t || t.contains(el)) ? 'the toggle itself'
                  : (el ? 'COVERED BY ' + el.tagName + '.' + String(el.className||'').slice(0,40) : 'nothing');
            }
          }
          return JSON.stringify({
            sid: location.hash.slice(0, 60),
            goose_docs_anchors: q('a[href*="goose-docs.ai"]'),
            goose_word_spans: Array.from(document.querySelectorAll('span')).filter(
              (x) => (x.innerText||'').trim() === 'goose').length,
            drag_strips: q('.titlebar-drag-region'),
            toggle: !!t,
            click_hits: hit,
          }); })()"""
        got = json.loads(cdp.eval(js) or '{}')
        print(json.dumps(got, indent=1))
        for k, want in (('goose_docs_anchors', 0), ('drag_strips', 0), ('goose_word_spans', 0)):
            ok = got.get(k) == want
            print(f'{"PASS" if ok else "FAIL"} {k} == {want} (got {got.get(k)})')
            if not ok:
                fails.append(k)
        ok = got.get('toggle') and got.get('click_hits') == 'the toggle itself'
        print(f'{"PASS" if ok else "FAIL"} a real click at the Chat-files centre hits the button '
              f'(got {got.get("click_hits")})')
        if not ok:
            fails.append('click_hits')
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=10)
        except Exception:
            proc.kill()
    print()
    print('VERDICT OVERLAYS GONE' if not fails else f'VERDICT OVERLAYS STILL THERE: {fails}')
    return 0 if not fails else 1


if __name__ == '__main__':
    sys.exit(main())
