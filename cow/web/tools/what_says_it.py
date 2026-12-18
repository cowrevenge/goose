"""Print, per message node, WHAT it actually is - so a red arm is attributed before anything is 'fixed'.

Two claims are on the table and they share one root question: is the second copy of his message a real
duplicate user message, or is it the reasoning block quoting his prompt back?

  A. DOUBLE POST     prove_desktop's arm counts two [data-testid=message-container] nodes containing the
                     marker; the standalone probe (same page, same seam) counts one. One of them is
                     measuring the wrong thing.
  C. TWO COLLAPSES   his screenshot shows 'Thought' wrapping 'Thinking' wrapping the text, and the body
                     showed his own prompt - which is also what would make a marker search hit two nodes.

So this dumps, for every node that contains the marker: its tag/class, whether the words Thought/Thinking
appear inside it, how many collapse buttons sit above its text, and the text head. It also dumps the
collapse structure of the LAST agent turn so the nesting for C is visible rather than assumed.

    python what_says_it.py [--base http://10.0.0.93]
"""
import json
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
WEB = os.path.dirname(HERE)
sys.path.insert(0, WEB)
for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding='utf-8', errors='replace')
    except Exception:
        pass

import prove_sso as PS  # noqa: E402
from prove_desktop import Cdp  # noqa: E402

BASE = 'http://10.0.0.93'
MARK = 'WHATNODE-8802'
# The reply word must NOT appear in the prompt, or 'the agent answered' is satisfied by our own bubble.
# My first probe asked for 'PONG' in a message that said "reply with exactly the word PONG", so it
# called the turn answered at the optimistic echo and reported bubbles=1 for a page that had two.
REPLY = 'ZQPLRT7'

DUMP = r"""(() => {
  const mark = %M%;
  const reply = %R%;
  const nodes = Array.from(document.querySelectorAll('[data-testid=message-container]'));
  const isUser = (n) => (n.className || '').split(/\s+/).includes('user');
  const withMark = nodes.filter(n => (n.innerText || '').includes(mark));
  const assistantAnswered = nodes.filter((n) => !isUser(n))
    .some(n => (n.innerText || '').includes(reply));
  const describe = (n) => {
    const t = (n.innerText || '').replace(/\s+/g, ' ').trim();
    return {
      tag: n.tagName,
      role: isUser(n) ? 'user' : 'assistant',
      cls: String(n.className || '').slice(0, 120),
      hasThoughtWord: /\bThought\b/.test(t),
      hasThinkingWord: /\bThinking\b/.test(t),
      collapseButtons: Array.from(n.querySelectorAll('button')).filter(
        (b) => /Thought|Thinking|Show more|Show less|expand|collapse/i.test(b.innerText || '')
      ).map((b) => (b.innerText || '').replace(/\s+/g, ' ').trim().slice(0, 28)),
      buttons: Array.from(n.querySelectorAll('button')).length,
      details: n.querySelectorAll('details').length,
      len: t.length,
      head: t.slice(0, 160),
    };
  };
  // the last agent turn: count how many nested collapse headers stand above the reasoning text
  const last = nodes[nodes.length - 1];
  let nesting = null;
  if (last) {
    const headers = Array.from(last.querySelectorAll('button,summary,[role=button]'))
      .filter((b) => /^(Thought|Thinking|Reasoning)/i.test((b.innerText || '').trim()))
      .map((b) => {
        let depth = 0, p = b.parentElement;
        while (p && p !== last) { depth++; p = p.parentElement; }
        return { label: (b.innerText || '').replace(/\s+/g, ' ').trim().slice(0, 30), depth };
      });
    nesting = { headers, last_text_head: (last.innerText || '').replace(/\s+/g, ' ').trim().slice(0, 200) };
  }
  return JSON.stringify({ total_nodes: nodes.length, matched: withMark.map(describe), nesting });
})()""".replace('%M%', json.dumps(MARK))


def log(*a):
    print(*a, flush=True)


def run(cdp, base):
    cdp.send('Page.enable')
    cdp.send('Runtime.enable')
    st = PS.load(PS.STAFF_CRED)
    su, sp = st.get('user_staff01'), st.get('password_staff01')
    r = PS.sso_login(cdp, base, su, sp, do_logout=False)
    log('login:', {k: v for k, v in (r or {}).items() if k in ('at_app', 'api_status', 'refused')})
    cdp.send('Page.navigate', {'url': base + '/'})
    time.sleep(6)
    sent = cdp.eval(r"""(async () => {
      try { return await window.__gooseWebSend(%s); } catch (e) { return 'ERR ' + String(e); }
    })()""" % json.dumps(f'{MARK} answer with only the token {REPLY} and nothing else.'))
    log('sent; session =', str(sent)[:80])
    t0 = time.time()
    best = None
    while time.time() - t0 < 150:
        j = json.loads(cdp.eval(DUMP) or '{}')
        # 'answered' must be judged on an ASSISTANT node: the prompt itself contains the reply token,
        # so a body-text search is satisfied by our own bubble (that is how the first version of this
        # probe called bubbles=1 on a page that had two).
        answered = j.get('assistant_answered')
        if j.get('matched') and answered:
            best = j
            break
        if j.get('matched') and best is None:
            best = j
        time.sleep(3)
    if not best:
        log('VERDICT PROBE INCONCLUSIVE - nothing rendered')
        return 1
    log(f"message nodes on the page: {best.get('total_nodes')}   nodes containing the marker: "
        f"{len(best.get('matched') or [])}")
    for i, m in enumerate(best.get('matched') or []):
        log(f'  node[{i}] tag={m["tag"]} len={m["len"]} Thought={m["hasThoughtWord"]} '
            f'Thinking={m["hasThinkingWord"]} details={m["details"]} buttons={m["buttons"]}')
        log(f'          collapseHeaders={m["collapseButtons"]}')
        log(f'          class={m["cls"]}')
        log(f'          text={m["head"]!r}')
    log('nesting in the last message node:')
    log('  ', json.dumps(best.get('nesting'), ensure_ascii=False)[:700])
    log('=' * 46)
    matched = best.get('matched') or []
    if len(matched) == 1:
        log('VERDICT ONE NODE carries the marker - no double post on this path; the prove_desktop arm '
            'that counted 2 measured a different moment (or a different page state).')
    else:
        quote = [m for m in matched if m['hasThinkingWord'] or m['hasThoughtWord']]
        if quote and len(quote) < len(matched):
            log(f'VERDICT the extra node(s) are REASONING blocks quoting the prompt '
                f'({len(quote)} of {len(matched)} carry Thought/Thinking) - the user message itself is '
                f'not duplicated, so fix the ARM to count user bubbles, and fix the thinking nesting '
                f'separately.')
        else:
            log('VERDICT genuinely duplicated user content - both nodes look like messages, so the '
                'duplicate is real and the adapter/composer is the place to fix.')
    return 0


def main():
    base = BASE
    if '--base' in sys.argv:
        base = sys.argv[sys.argv.index('--base') + 1].rstrip('/')
    return PS.with_chrome(lambda cdp: run(cdp, base))


if __name__ == '__main__':
    sys.exit(main())
