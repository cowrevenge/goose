r"""One profile, one prompt, one verdict - the command contract, without waiting through the whole desktop run.

Why this exists: contract_probe lives NESTED inside prove_desktop.main() (closures over the page and the
argparse namespace), so re-grading Fast after a renderer change means running the entire control. The full run
is still the authority; this is the short loop that says whether a widening took. It uses the SAME
module-level helpers (Cdp, chrome_exe, cdp_click, http_login, browser_login, api_json,
cleanup_control_chats) and the SAME chrome launch shape as tools/permission_probe.py, so it cannot drift from
what the real control does.

Blame is the point of the print, not the verdict: cards=0 means nothing unless it says whether the MODEL
never produced the json steps block or our RENDERER had it and left it as a code block - those are bugs in
different files, and the arm that could not tell them apart is what cost me two runs.

Run:  python C:\goose-src\cow\web\tools\contract_probe_one.py            # Fast
      PROFILE=Deep python C:\goose-src\cow\web\tools\contract_probe_one.py
"""
import json
import os
import re
import socket
import subprocess
import sys
import tempfile
import time
import urllib.parse
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
WEB = os.path.dirname(HERE)
sys.path.insert(0, WEB)
for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding='utf-8', errors='replace')
    except Exception:
        pass

import prove_sso as PS  # noqa: E402
from prove_desktop import (Cdp, api_json, browser_login, cdp_click, chrome_exe,  # noqa: E402
                           cleanup_control_chats, http_login)

BASE = os.environ.get('BASE', 'http://10.0.0.93')
GW = os.environ.get('GW', 'http://10.0.0.93:3281')
USER = os.environ.get('USER_NAME', 'staff01')
PROFILE = os.environ.get('PROFILE', 'Fast')
SECONDS = int(os.environ.get('SECONDS', '300'))

PROMPT = ('I have a kit at $HOME\\Downloads\\kit-999.zip and the script is '
          '$HOME\\Downloads\\kit-999\\kit-999.ps1. Tell me exactly what to run: extract, '
          'dry run, then apply. Follow the team rule for commands, including the json '
          'steps block at the end.')

CHECK = r"""(() => {
  const body = document.body.innerText || '';
  // the <pre> that still holds the contract, verbatim - so a parser fix is written against the ARTIFACT and
  // not against my guess of what the model emitted (my driver said OK once and the control said FAIL twice:
  // the shape varies per run, so print the block or keep guessing forever).
  const pres = [...document.querySelectorAll('pre')].map((n) => (n.innerText || '').trim());
  const stuck = pres.filter((p) => p.includes('"steps"'));
  // Fast has been sending MALFORMED markdown (a <pre> holding only '{"steps":[' while a literal ``` is
  // visible in the page text). Dump the raw neighbourhood: the fix is written against this, not against a
  // guess about where the fence broke.
  const at = body.indexOf('"steps"');
  const around = at >= 0 ? body.slice(Math.max(0, at - 400), at + 900) : '';
  return JSON.stringify({
    cards: document.querySelectorAll('[data-testid=command-step]').length,
    cardCopy: document.querySelectorAll('[data-testid=command-step-copy]').length,
    steps: document.querySelectorAll('[data-testid=command-steps]').length,
    rawJson: body.includes('"steps"'),
    fenced: (body.match(/```/g) || []).length,
    stepsWord: /steps/i.test(body),
    numbered: /^\s*1[.)]/m.test(body),
    chars: body.length,
    stuckCount: stuck.length,
    aroundRaw: around,
    stuckHead: (stuck[0] || '').slice(0, 1800),
    // the tag matters as much as the body: the renderer only turns a fence into cards when the language
    // matches AND the body parses, and I keep having to guess which of the two failed.
    stuckLangs: [...document.querySelectorAll('pre')].filter((n) => (n.innerText || '').includes('"steps"'))
      .map((n) => (n.querySelector('code')?.className || n.className || 'none').slice(0, 60)),
    // THE artifact, not my inference about it. 'rawJson: false' with no text to look at is how I end up
    // guessing at the model's shape for three runs; print the end of the answer (that is where the block is
    // asked to be) and every code block's head, so a parser fix is written against bytes and not folklore.
    tail: body.slice(-1800),
    presAll: pres.map((p) => p.slice(0, 260)).slice(0, 8)
  });
})()"""


def pick_profile(cdp, name):
    """Choose the profile in the bar. The chat is created on whatever is selected, so an ambient default
    left by the last run silently grades a different model than I asked for."""
    cdp.send('Page.navigate', {'url': BASE})
    time.sleep(3)
    got = cdp_click(cdp, '[data-testid=web-model-chip]', f'open chip for {name}')
    if 'clicked' not in str(got):
        return f'chip not clickable: {got}'
    got2 = cdp_click(cdp, f'[data-testid=web-model-{name}]', f'select {name}')
    return f'{got} / {got2}'


def main():
    exe = chrome_exe()
    if not exe:
        print('VERDICT NO CHROME')
        return 2
    s = socket.socket(); s.bind(('127.0.0.1', 0)); port = s.getsockname()[1]; s.close()
    prof = tempfile.mkdtemp(prefix='cowwebcontract')
    proc = subprocess.Popen([exe, '--headless=new', f'--remote-debugging-port={port}',
                             f'--user-data-dir={prof}', '--no-first-run', '--no-default-browser-check',
                             '--disable-gpu', '--window-size=1400,950', 'about:blank'],
                            creationflags=0x08000000,
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    cdp = None
    ok = False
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
            print('VERDICT NO PAGE TARGET')
            return 2
        cdp = Cdp(page['webSocketDebuggerUrl'])
        cdp.send('Page.enable'); cdp.send('Runtime.enable'); cdp.send('Network.enable')

        cred = PS.load(PS.STAFF_CRED)
        pw = cred.get(f'password_{USER}') or cred.get('password')
        tok = http_login(BASE, USER, pw)
        # api_json builds its Cookie from prove_desktop.SSO_COOKIE, a global normally set by
        # prove_desktop.main(); this driver never runs main(), so without this every /api call is anonymous
        # (measured: profile POST 401 while the page itself was signed in - a control lie, not a product bug).
        import prove_desktop as PD
        if tok:
            PD.SSO_COOKIE = str(tok)
        br = browser_login(cdp, BASE, USER, pw)
        print('  login:', {k: br.get(k) for k in ('at_app', 'refused')}, flush=True)

        code, body = api_json(BASE, '/api/profile', user=USER, method='POST', body={'profile': PROFILE})
        picked = pick_profile(cdp, PROFILE)
        print(f'  profile POST {code}; chip: {str(picked)[:120]}', flush=True)

        cdp.send('Page.navigate', {'url': BASE})
        time.sleep(4)
        sent = cdp.eval(r"""(async () => {
          if (typeof window.__gooseWebSend !== 'function') return 'no hook';
          try { return 'started=' + String(await window.__gooseWebSend(%T%, [], [])); }
          catch (e) { return 'failed: ' + String(e).slice(0, 140); } })()""".replace('%T%', json.dumps(PROMPT)))
        m = re.search(r'started=([A-Za-z0-9_:.-]+)', str(sent or ''))
        sid = m.group(1) if m else ''
        print(f'  sent via seam: sid={sid} {str(sent)[:80]}', flush=True)

        deadline = time.time() + SECONDS
        seen = None
        # THE INSTRUMENT LIE THIS FIX REMOVES (measured 22 Dec): breaking on chars>900 stopped the poll on the
        # FIRST partial answer, and the contract is asked for AT THE END of the reply, so the run printed
        # 'MODEL DID NOT PRODUCE THE BLOCK' for a model that was still writing it. Prove the answer is FINISHED
        # before blaming the model: the page text must stop growing across STABLE polls, and only then is
        # 'no json on the page' an observation about the model rather than about my loop.
        STABLE = 3
        last_chars = -1
        stable = 0
        while time.time() < deadline:
            time.sleep(5)
            if sid:
                cdp.send('Page.navigate',
                         {'url': f'{BASE}/#/pair?resumeSessionId={urllib.parse.quote(sid)}'})
                time.sleep(3)
            raw = cdp.eval(CHECK)
            try:
                seen = json.loads(raw) if isinstance(raw, str) else None
            except Exception:
                seen = None
            if not seen:
                continue
            if seen.get('cards'):
                break                       # the thing we are grading happened; stop looking
            ch = int(seen.get('chars') or 0)
            if ch and ch == last_chars:
                stable += 1
            else:
                stable = 0
                last_chars = ch
            if ch > 200 and stable >= STABLE:
                break                       # settled: whatever is on the page is the whole answer
        print(f'  page says: {seen}', flush=True)
        print(f'  stuckLangs: {seen.get("stuckLangs") if seen else None}', flush=True)
        print(f'  presAll: {json.dumps(seen.get("presAll"))[:1200] if seen else None}', flush=True)
        print('  stuckHead>>>', (seen or {}).get('stuckHead', '')[:1400], flush=True)
        print('  aroundRaw>>>', (seen or {}).get('aroundRaw', '')[:1600], flush=True)
        print('  ANSWER TAIL>>>', (seen or {}).get('tail', '')[:1700], flush=True)
        s = seen or {}
        if s.get('cards') and s.get('cardCopy'):
            ok = True
            detail = f'CARDS RENDERED {s}'
        elif s.get('rawJson') or s.get('fenced'):
            detail = f'UI DID NOT RENDER THE CONTRACT (the json is on the page as text) {s}'
        else:
            detail = f'MODEL DID NOT PRODUCE THE BLOCK {s}'
        print(f'  .. command contract [{PROFILE}] ok={ok} :: {detail[:320]}', flush=True)
    finally:
        try:
            if os.environ.get('NOOP_CLEANUP') == '1':
                # a full prove_desktop run may be in flight on the same box, and it is reading ITS chats from
                # the same per-user list - a control that tidies up can break a control that is still running.
                print('  cleanup skipped (NOOP_CLEANUP=1) - delete these chats by hand or on the next run',
                      flush=True)
            else:
                gone, total = cleanup_control_chats(BASE, GW, USER)
                print(f'  chats cleaned: {gone} of {total}', flush=True)
        except Exception as e:
            print(f'  cleanup raised {type(e).__name__}: {e!r}', flush=True)
        for closer in (lambda: cdp and cdp.close(), lambda: proc.terminate()):
            try:
                closer()
            except Exception:
                pass
    print('VERDICT CONTRACT %s %s' % (PROFILE.upper(), 'OK' if ok else 'BROKEN'))
    return 0 if ok else 1


if __name__ == '__main__':
    sys.exit(main())
