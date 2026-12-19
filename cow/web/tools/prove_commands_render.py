"""Does the app really draw commands the way the reference does? (fenced block per command + copy button)

Shane, 19 Dec, called this an ALL requirement and pasted the rule for the harness. The rule is written to
every goose home (gateway.ensure_agents_rules -> <home>/config/AGENTS.md, proven by tools/agents_rules_box.py),
and MarkdownContent already draws fenced blocks with a copy button (unit-tested). What was unproven is the
END OF THE CHAIN: that a real turn on the real fleet answers a numbered-steps request with actual fenced
blocks, and that the browser renders the button.

This control answers that, and it ATTRIBUTES a failure instead of just failing:
  - no fenced block AND no backticks in the answer  -> the model ignored the rule (harness/model lane);
  - backticks in the answer but no rendered block    -> the UI is not rendering markdown (product bug);
  - a block with no copy button                      -> the UI half regressed (product bug).

Run: python tools/prove_commands_render.py          (against http://10.0.0.93/)
"""
import json
import os
import re
import sys
import time

sys.path.insert(0, r'C:\goose-src\cow\web')
for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding='utf-8', errors='replace')
    except Exception:
        pass
import prove_sso as PS  # noqa: E402
from prove_desktop import Cdp, cleanup_control_chats  # noqa: E402

BASE = os.environ.get('BASE', 'http://10.0.0.93')
GATEWAY = os.environ.get('GW', 'http://10.0.0.93:3281')
USER = os.environ.get('USER_NAME', 'staff01')

PROMPT = ('I have a kit at $HOME\\Downloads\\kit-999.zip and the script is '
          '$HOME\\Downloads\\kit-999\\kit-999.ps1. Tell me exactly what to run: three numbered steps, '
          'one command per step, each command in its own fenced code block with a language tag.')


def probe(cdp, cred):
    PS.sso_login(cdp, BASE, cred.get('user') or USER, cred.get('password'), do_logout=False)
    time.sleep(3)
    cdp.eval(r"""(() => { const b = Array.from(document.querySelectorAll('button,[role=button]'))
        .find((x) => /new chat/i.test((x.innerText||'') + (x.getAttribute('aria-label')||'')));
        if (b) { b.click(); return true; } return false; })()""")
    time.sleep(3)
    sent = cdp.eval(r"""(async () => {
      if (typeof window.__gooseWebSend !== 'function') return 'no hook';
      try { return 'started=' + String(await window.__gooseWebSend(%T%, [], [])); }
      catch (e) { return 'failed: ' + String(e).slice(0, 120); } })()""".replace('%T%', json.dumps(PROMPT)))
    m = re.search(r'started=([A-Za-z0-9_:.-]+)', str(sent or ''))
    sid = m.group(1) if m else ''
    print(f'  .. turn started: {str(sent)[:70]} session={sid}', flush=True)
    if sid:
        try:
            cdp.send('Page.navigate', {'url': f'{BASE}/#/pair?resumeSessionId={sid}'})
            time.sleep(4)
        except Exception:
            pass

    deadline = time.time() + 300
    last = {}
    while time.time() < deadline:
        time.sleep(5)
        raw = cdp.eval(r"""(() => {
          const zone = document.querySelector('[data-drop-zone]') || document.body;
          const pres = Array.from(zone.querySelectorAll('pre'));
          const copy = zone.querySelectorAll('[data-testid=markdown-copy-code]');
          // the assistant's own words, so a missing block can be blamed on the right side
          const txt = (zone.innerText || '');
          return JSON.stringify({ pres: pres.length, copy: copy.length,
                                  sample: pres.length ? (pres[0].innerText || '').replace(/\s+/g,' ').trim().slice(0,110) : '',
                                  backticks: (txt.match(/```/g) || []).length,
                                  numbered: /[0-9]+\./.test(txt),
                                  body_chars: txt.length }); })()""")
        if raw is None:
            last = {'error': 'CDP connection died'}
            break
        last = json.loads(raw or '{}')
        if int(last.get('pres') or 0) > 0:
            break
    return {'sid': sid, 'last': last}


def main():
    cred = PS.load(PS.STAFF_CRED)
    user = cred.get('user') or USER
    d = PS.with_chrome(lambda cdp: probe(cdp, cred))
    last = (d or {}).get('last') or {}
    pres = int(last.get('pres') or 0)
    copy = int(last.get('copy') or 0)
    ticks = int(last.get('backticks') or 0)
    print(f'\n  blocks={pres} copy_buttons={copy} raw_backticks_in_answer={ticks} '
          f'numbered={last.get("numbered")} sample={str(last.get("sample"))[:100]!r} {last.get("error") or ""}')
    if pres == 0 and ticks > 0:
        print('  ATTRIBUTION: the model wrote fences but the page shows raw backticks -> UI is not rendering markdown')
    elif pres == 0:
        print('  ATTRIBUTION: no fences at all -> the model ignored the AGENTS.md rule (harness/model lane)')
    elif copy < pres:
        print('  ATTRIBUTION: blocks render but the copy button is missing -> UI regression')
    ok = pres > 0 and copy >= 1
    try:
        cleanup_control_chats(BASE, GATEWAY, user)
    except Exception as e:
        print(f'  cleanup failed: {e!r}')
    print('VERDICT', 'COMMANDS RENDER OK' if ok else 'COMMANDS RENDER BROKEN')
    return 0 if ok else 1


if __name__ == '__main__':
    raise SystemExit(main())
