"""Why does staff's own message paint twice? Measure the frames and the DOM, do not guess.

He reported it on the box (2026-12-18): his message 'Tahts a real bug.. you cannot use TODO lists from
other chats.' rendered as ONE bubble with the text in it TWICE, concatenated with no separator. The
missing separator is the tell: two separate messages render as two bubbles, while appending into an
existing message is exactly `lastContent.text += content.text`
(ui/desktop/src/acp/adapter/messages.ts:68). So this probe asks one narrow, factual question:

  does the client RECEIVE a user_message_chunk whose text it already holds locally, and does that chunk
  carry a messageId/_meta that would have let findMessageForChunk recognise it as the same message?

Two transports are in play (the browser dials the gateway's /acp over WS or SSE depending on the build),
so the capture hooks BOTH as early as possible: Page.addScriptToEvaluateOnNewDocument runs before any
app code and wraps WebSocket delivery and EventSource, pushing every JSON frame that mentions
sessionUpdate into window.__ACP. Nothing in the product is edited - this only observes.

The DOM half decides between the two shapes of the bug. The marker is a string we send ONCE, so the
known answer is total occurrences = 1; 2 inside a single bubble is the append, two bubbles of 1 each is
a duplicate message. Both are printed beside the frames so the cause is named from evidence, and a send
that never rendered is reported INCONCLUSIVE rather than as 'no bug'.

    python doublepost_probe.py [--base http://10.0.0.93]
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

import prove_sso as PS  # noqa: E402  (chrome_exe, with_chrome, sso_login, load, credentials)
from prove_desktop import Cdp  # noqa: E402

BASE = 'http://10.0.0.93'
MARK = 'DOUBLEPOST-7731'

HOOK = r"""(() => {
  if (window.__ACP_HOOKED) return 'already';
  window.__ACP = [];
  window.__ACP_HOOKED = true;
  const push = (dir, data) => {
    try {
      if (typeof data !== 'string' || data.indexOf('sessionUpdate') < 0) return;
      const o = JSON.parse(data);
      const p = (o && o.params) || {};
      const u = p.update || {};
      const c = u.content || {};
      window.__ACP.push({dir: dir, type: u.sessionUpdate || null,
                         messageId: o.messageId || u.messageId || null,
                         hasMeta: !!(u._meta),
                         metaKeys: Object.keys(u._meta || {}).slice(0, 12),
                         userVisible: (u._meta || {}).userVisible,
                         text: typeof c.text === 'string' ? c.text.slice(0, 200) : null,
                         at: Date.now()});
      if (window.__ACP.length > 400) window.__ACP.shift();
    } catch (e) { /* not JSON for us; the relay is a pipe and so are we */ }
  };
  const WS = window.WebSocket;
  if (WS && WS.prototype) {
    const proto = WS.prototype;
    const realAdd = proto.addEventListener;
    proto.addEventListener = function (t, l, o) {
      if (t === 'message' && typeof l === 'function') {
        const wrapped = function (ev) {
          try { push('ws-in', ev && ev.data); } catch (e) {}
          return l.apply(this, arguments);
        };
        wrapped.__orig = l;
        return realAdd.call(this, t, wrapped, o);
      }
      return realAdd.call(this, t, l, o);
    };
    const desc = Object.getOwnPropertyDescriptor(proto, 'onmessage');
    if (desc && desc.set) {
      Object.defineProperty(proto, 'onmessage', {
        configurable: true,
        get() { return this.__om; },
        set(fn) {
          this.__om = fn;
          const wrapped = function (ev) {
            try { push('ws-in', ev && ev.data); } catch (e) {}
            return fn && fn.apply(this, arguments);
          };
          desc.set.call(this, wrapped);
        }
      });
    }
    const realSend = proto.send;
    proto.send = function (d) { try { push('ws-out', d); } catch (e) {} return realSend.apply(this, arguments); };
  }
  const ES = window.EventSource;
  if (ES) {
    const wrap = function (url, opts) {
      const self = new ES(url, opts);
      try {
        self.addEventListener('message', (ev) => { try { push('sse-in', ev && ev.data); } catch (e) {} });
      } catch (e) {}
      return self;
    };
    wrap.prototype = ES.prototype;
    window.EventSource = wrap;
  }
  // The web bundle does NOT use EventSource for ACP - it streams the POST response with fetch, so a
  // hook that stops at WS+ES sees three frames and reports 'no user_message_chunk' for a stream that
  // was never observed. Wrap fetch too, and read the body WITHOUT consuming it (clone).
  const realFetch = window.fetch;
  if (realFetch) {
    window.fetch = function (input, init) {
      const url = typeof input === 'string' ? input : (input && input.url) || '';
      const p = realFetch.apply(this, arguments);
      if (url.indexOf('/acp') < 0) return p;
      try {
        if (init && typeof init.body === 'string') push('fetch-out', init.body);
      } catch (e) {}
      return p.then((res) => {
        try {
          res.clone().text().then((t) => {
            // an SSE body is 'data: {...}' lines; parse each so one frame is one entry
            String(t || '').split('\n').forEach((ln) => {
              if (ln.startsWith('data:')) push('fetch-in', ln.slice(5).trim());
            });
            if (t && t.indexOf('data:') < 0) push('fetch-in', t);
          }).catch(() => {});
        } catch (e) {}
        return res;
      });
    };
  }
  return 'hooked';
})()"""


def log(*a):
    print(*a, flush=True)


def run(cdp, base):
    cdp.send('Page.enable')
    cdp.send('Runtime.enable')
    cdp.send('Network.enable')
    try:
        cdp.send('Page.addScriptToEvaluateOnNewDocument', {'source': HOOK})
    except Exception as e:
        log('hook registration failed:', repr(e)[:160])
    st = PS.load(PS.STAFF_CRED)
    su, sp = st.get('user_staff01'), st.get('password_staff01')
    if not (su and sp):
        log('no staff01 credentials on disk - the probe cannot ask the real app')
        return 2
    r = PS.sso_login(cdp, base, su, sp, do_logout=False)
    log('login:', {k: v for k, v in (r or {}).items() if k in ('at_app', 'refused', 'api_status')})
    # the hook exists only on a document created AFTER it was registered
    cdp.send('Page.navigate', {'url': base + '/'})
    time.sleep(6)
    hooked = cdp.eval('(() => (window.__ACP && window.__ACP_HOOKED) ? "yes" : "no")()')
    log('capture hook on this document:', hooked)
    if hooked != 'yes':
        log('VERDICT PROBE BROKEN - the hook is not on the page, so nothing else printed means anything')
        return 1
    cdp.eval('(() => { window.__ACP.length = 0; return 0; })()')
    sent = cdp.eval(r"""(async () => {
      try { return await window.__gooseWebSend(%s); } catch (e) { return 'ERR ' + String(e); }
    })()""" % json.dumps(f'{MARK} reply with exactly the word PONG and nothing else.'))
    log('sent; session =', str(sent)[:90])

    t0 = time.time()
    best = None
    while time.time() - t0 < 150:
        got = cdp.eval(r"""(() => {
          const mark = %s;
          const nodes = Array.from(document.querySelectorAll('[data-testid=message-container]'));
          const withMark = nodes.filter(n => (n.innerText || '').includes(mark));
          const per = withMark.map(n => ((n.innerText || '').split(mark).length - 1));
          const frames = (window.__ACP || []).filter(f =>
              (f.text || '').indexOf(mark) >= 0 || f.type === 'user_message_chunk');
          const answered = (document.body.innerText || '').indexOf('PONG') >= 0;
          return JSON.stringify({bubbles: withMark.length, per: per, total_nodes: nodes.length,
                                 answered: answered,
                                 frames: frames.slice(0, 12),
                                 frame_count: (window.__ACP || []).length,
                                 types: (function(){const m={};(window.__ACP||[]).forEach(f=>{m[f.type]=(m[f.type]||0)+1});return m;})()});
        })()""" % json.dumps(MARK)) or '{}'
        j = json.loads(got)
        # do NOT stop at the first bubble: that is the optimistic echo, and the duplicate arrives with
        # the stream. Wait until the agent answered (or the clock runs out) and report the WORST state.
        if j.get('bubbles') and j.get('answered'):
            best = j
            break
        if j.get('bubbles') and (best is None or sum(j.get('per') or []) > sum(best.get('per') or [])):
            best = j
        time.sleep(3)
    if best is None:
        log('VERDICT PROBE INCONCLUSIVE - the marker never rendered (a send failure, not a duplicate)')
        return 1
    if True:
        log('frames naming the marker, or any user_message_chunk:')
        for f in (best.get('frames') or []):
            log('   ', json.dumps(f)[:320])
        log(f"  frames seen={best.get('frame_count')} by type={best.get('types')} "
            f"message_nodes={best.get('total_nodes')} answered={best.get('answered')}")
        occ = best['per']
        total = sum(occ)
        log('=' * 46)
        log(f'marker bubbles={best["bubbles"]} occurrences per bubble={occ} total={total} (we sent it ONCE)')
        if total == 1 and best['bubbles'] == 1:
            log('VERDICT NO DOUBLE POST - the client holds one message with the text once')
            return 0
        if max(occ) >= 2:
            log('VERDICT DOUBLE POST = APPEND: one bubble holds it twice, so the client received a')
            log('        user_message_chunk for text it already had and merged it in (messages.ts:68).')
            return 0
        log('VERDICT DOUBLE POST = TWO MESSAGES: the client holds two user messages with the same text.')
        log('        If no user_message_chunk frame appears above, the second copy is ours (a second')
        log('        local add), not the worker - and the fix is in the client, not the adapter.')
        return 0


def main():
    base = BASE
    if '--base' in sys.argv:
        base = sys.argv[sys.argv.index('--base') + 1].rstrip('/')
    if not PS.chrome_exe():
        log('no chrome on this box')
        return 2
    return PS.with_chrome(lambda cdp: run(cdp, base))


if __name__ == '__main__':
    sys.exit(main())
