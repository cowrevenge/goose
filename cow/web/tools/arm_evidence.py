"""Answer three questions the browser control raised, in ONE Chrome session.

  1. Why does [data-testid=web-files-toggle] report a 0x0 box (covered=None)? The watermark arm needs to
     know whether the button is genuinely unreachable (product) or merely not laid out at the moment I
     measured (my timing). Print the rect AND the ancestor chain with each one's computed display and
     visibility - that distinguishes 'behind something' from 'its container is hidden'.

  2. After deleting a chat, does it come BACK? Print where the marker is found: in the history list, in
     the tab strip, or nowhere. A deleted chat still open as a TAB is not 'still on the server', and my
     arm has to stop confusing the two.

  3. What does localStorage hold for the Loop goal after a save in one chat? Print the keys with the
     goose.loop.lastGoal prefix and their values, so the per-chat claim is read from the store rather
     than from a guess about which sessionId the component used.

    python arm_evidence.py [--base http://10.0.0.93]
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
from prove_desktop import Cdp, open_chat  # noqa: E402

BASE = 'http://10.0.0.93'
MARK = 'EVIDENCE-6621'
DELETE_MARK = 'EVIDEL-6622'


def log(*a):
    print(*a, flush=True)


def chain(cdp, sel):
    # .replace, not % -formatting: the script contains the literal '%S%' token AND percentage-looking
    # text, and Python reads '%S' as a broken format specifier (ValueError: unsupported format 'S').
    return cdp.eval(r"""(() => {
      const e = document.querySelector(%S%);
      if (!e) return JSON.stringify({present: false});
      const out = [];
      let n = e, depth = 0;
      while (n && depth < 10) {
        const cs = getComputedStyle(n);
        const r = n.getBoundingClientRect();
        out.push({ tag: n.tagName, cls: String(n.className || '').slice(0, 60),
                   display: cs.display, visibility: cs.visibility, opacity: cs.opacity,
                   w: Math.round(r.width), h: Math.round(r.height) });
        n = n.parentElement; depth++;
      }
      const r = e.getBoundingClientRect();
      return JSON.stringify({ present: true, w: r.width, h: r.height, chain: out });
    })()""".replace('%S%', json.dumps(sel)))


def run(cdp, base):
    cdp.send('Page.enable')
    cdp.send('Runtime.enable')
    st = PS.load(PS.STAFF_CRED)
    su, sp = st.get('user_staff01'), st.get('password_staff01')
    r = PS.sso_login(cdp, base, su, sp, do_logout=False)
    log('login:', {k: v for k, v in (r or {}).items() if k in ('at_app', 'api_status', 'refused')})
    cdp.send('Page.navigate', {'url': base + '/'})
    time.sleep(6)

    # 1) the files toggle's own layout story, on a chat that is open and at rest
    sent = cdp.eval(r"""(async () => {
      try { return await window.__gooseWebSend(%s); } catch (e) { return 'ERR ' + String(e); }
    })()""" % json.dumps(f'{MARK} answer with only the token ZQPLRT5 and nothing else.'))
    sid = str(sent or '')
    sid = sid.split('started=')[-1] if 'started=' in sid else sid
    log('chat:', sid[:60])
    time.sleep(8)
    for label in ('at rest', 'after a beat'):
        log(f'toggle {label}:', str(chain(cdp, '[data-testid=web-files-toggle]'))[:900])
        time.sleep(3)

    # 2) the Loop goal keys after a save
    loop = cdp.eval(r"""(() => {
      const out = {};
      for (let i = 0; i < Object.keys(localStorage).length; i++) {
        const k = Object.keys(localStorage)[i];
        if (k.indexOf('goose.loop') === 0) out[k] = (localStorage.getItem(k) || '').slice(0, 60);
      }
      return JSON.stringify(out);
    })()""")
    log('loop keys before any save:', loop)
    cdp.eval(r"""(() => {
      const all = Array.from(document.querySelectorAll('[data-testid=loop-toggle]'));
      const vis = all.filter((e) => { const b = e.getBoundingClientRect(); return b.width > 4; });
      const e = vis[vis.length - 1];
      if (!e) return 'no toggle';
      const r = e.getBoundingClientRect();
      ['mousePressed', 'mouseReleased'].forEach((t) => {
        e.dispatchEvent(new MouseEvent(t, { bubbles: true, clientX: r.x + 4, clientY: r.y + 4 }));
      });
      return 'clicked';
    })()""")
    time.sleep(2)
    typed = cdp.eval(r"""(() => {
      const all = Array.from(document.querySelectorAll('[data-testid=loop-goal]'));
      const t = all.filter((e) => { const b = e.getBoundingClientRect(); return b.width > 4; }).pop();
      if (!t) return 'no card';
      const d = Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, 'value');
      d.set.call(t, %G%);
      t.dispatchEvent(new Event('input', { bubbles: true }));
      return 'typed';
    })()""".replace('%G%', json.dumps('LOOP SAVE EVIDENCE')))
    save = cdp.eval(r"""(() => {
      const all = Array.from(document.querySelectorAll('[data-testid=loop-save]'));
      const b = all.filter((e) => { const r = e.getBoundingClientRect(); return r.width > 4; }).pop();
      if (!b) return 'no save button';
      b.click(); return 'clicked';
    })()""")
    time.sleep(1.5)
    log('loop after save:', typed, save, cdp.eval(r"""(() => {
      const out = {};
      Object.keys(localStorage).filter((k) => k.indexOf('goose.loop') === 0)
        .forEach((k) => { out[k] = (localStorage.getItem(k) || '').slice(0, 60); });
      return JSON.stringify(out);
    })()"""))

    # 3) delete a chat and ask where its title went
    sent2 = cdp.eval(r"""(async () => {
      try { return await window.__gooseWebSend(%s); } catch (e) { return 'ERR ' + String(e); }
    })()""" % json.dumps(f'Remember {DELETE_MARK}. Reply OK.'))
    sid2 = str(sent2 or '').split('started=')[-1]
    log('chat to delete:', sid2[:60])
    time.sleep(10)
    delres = cdp.eval(r"""(async () => {
      try {
        const r = await fetch('/api/sessions/' + encodeURIComponent(%S%), {method: 'DELETE',
          credentials: 'include'});
        return r.status + ' ' + (await r.text()).slice(0, 200);
      } catch (e) { return 'ERR ' + String(e); }
    })()""".replace('%S%', json.dumps(sid2)))
    log('DELETE said:', delres)
    cdp.send('Page.navigate', {'url': base + '/'})
    time.sleep(8)
    where = cdp.eval(r"""(() => {
      const mark = %M%;
      const hits = [];
      const walk = (el, depth, path) => {
        if (depth > 14 || hits.length > 8) return;
        for (const c of el.children) {
          const own = Array.from(c.childNodes).some((n) => n.nodeType === 3
                    && (n.textContent || '').includes(mark));
          const cls = String(c.className || '').slice(0, 50);
          if (own) hits.push(path + ' > ' + c.tagName + '.' + cls);
          else if ((c.innerText || '').includes(mark)) walk(c, depth + 1, path + ' > ' + c.tagName);
        }
      };
      walk(document.body, 0, 'body');
      const nav = document.querySelector('nav, [class*=sidebar], [class*=Navigation]');
      return JSON.stringify({ hits, nav_has: (nav && nav.innerText || '').includes(mark),
                              tabs: Array.from(document.querySelectorAll('[role=tab]'))
                                .map((t) => (t.innerText || '').slice(0, 24)) });
    })()""".replace('%M%', json.dumps(DELETE_MARK)))
    log('after reload the deleted title is found at:', json.dumps(where)[:900])
    return 0


def main():
    base = BASE
    if '--base' in sys.argv:
        base = sys.argv[sys.argv.index('--base') + 1].rstrip('/')
    return PS.with_chrome(lambda cdp: run(cdp, base))


if __name__ == '__main__':
    sys.exit(main())
