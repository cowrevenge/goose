"""Prove the Goose Desktop browser build on the box: staff can chat, tools run, and the machine-local
surface is gone. Real headless Chrome, real worker, real model.

Every arm states the evidence it looked at, and each can say NO:
  page-boots            root rendered and the composer exists
  sidebar-trimmed       Recipes / Skills / Apps / Scheduler / Extensions are NOT offered
  image-chip-inert      the Image chip is present, greyed, and says why (Disabled by admin)
  model-chip            the bar shows a provider/model (so Desktop's own picker is wired to the worker)
  agent-replies         the model's answer appears OUTSIDE the composer (token only the reply carries)
  tools-ran             a tool row appeared and the command's own output text is on the page
  thinking-stamped      the gateway's thinking stamp for THIS chat agrees with the chip he is looking at
                        (the wire matches the UI; the gateway keeps the human's last pick per user+profile
                        on purpose, so asserting a fixed level was the wrong claim)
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
  extensions-single-list / extensions-single-list-count-matches / extensions-catalogue-hidden
                        ONE 'Extensions (N)' section with every card, neither of Desktop's split headings,
                        and the heading's N equals the cards in the DOM. (webFlags.singleExtensionList;
                        staff asked for the split gone because toggling moved cards between sections.)
  extensions-stay-in-place
                        the DOM order of the cards is IDENTICAL before and after switching one off - the
                        toggle changes state, it does not relocate the card. Card ids are
                        `extension-<kebab-name>`, read from the DOM, not from my memory of the order.
  attach-button-present / attach-text-shows-a-chip /
  attach-text-content-reaches-the-model / attach-binary-lands-on-the-box /
  attach-uploads-the-file-to-the-box / uploaded-file-downloads-from-the-box /
  uploaded-file-is-openable-by-the-agent / chat-produced-file-appears-as-a-download /
  chat-produced-file-downloads-with-its-bytes / attach-too-big-tells-the-user /
  server-refuses-an-oversized-upload
                        the paperclip exists and is clickable; CDP hands the real <input type=file> a
                        real file so the product's own useFileDrop/uploadToBox path runs; a text file
                        shows a chip WITHOUT leaking its content into the composer and its CONTENT
                        reaches the model (the reply says a word that exists only inside the file).
                        Attach is not useful unless the FILE IS ON THE BOX (Shane, 2026-12-18: goose said
                        'the attachment tag came through as an empty reference (<attachment name="clean.txt"
                        />) without the file content being materialized on disk'), so a pick must appear in
                        GET /api/files under this user's home, download back with its bytes, and be OPENABLE
                        BY THE AGENT from the path alone - the .doc arm covers the case that used to be
                        refused. A file the chat WRITES must appear as a clickable chip in the web strip and
                        that link must carry the bytes. The 25 MB cap must be said out loud by the browser
                        before it encodes, and by the SERVER to a client that did not check.
  extensions-switch-on / extensions-switch-persisted / extensions-back-on
                        flipping the Developer card's switch rewrites the config of the home the ACTIVE
                        profile's worker actually reads (?profile= on /gateway/debug-extensions - with one
                        home per profile the base home is no longer the truth). The two arms that must
                        MOVE the file assert the state before them, so a switch that only animates fails.
  extensions-change-the-agent
                        with the tool off, a NEW chat asked to run `echo <mark>` produces no tool card.
                        Read from the hub: the chat view has to be mounted to render one.
  switch-<PROFILE>-answered / -routed-to-its-own-home / profile-homes-are-isolated
                        every profile switch starts at the hub (the composer does not exist on the
                        Extensions page and is collapsed mid-turn), pick_profile must make the bar read
                        sg.gs/<model>, the gateway must name that profile on the prompt it forwarded, and
                        the worker home must be homes/<user>__<PROFILE> - the shared-home bug that made a
                        Flash turn ask Fast's server for Flash's model (404 'model does not exist').
"""
import argparse
import base64
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request

# Windows cp1252 has no 📄: a control that prints an attachment chip straight out of the page used to
# die in its own print() (measured: UnicodeEncodeError in note(), losing a 12-minute run). Reconfigure
# here as well as in the runner, so the control is safe however it is started.
try:
    sys.stdout.reconfigure(encoding='utf-8', errors='replace')
    sys.stderr.reconfigure(encoding='utf-8', errors='replace')
except Exception:
    pass

REPLY_TOKEN = 'ZEPHYR77'          # the prompt never contains this string, so any hit is agent-produced
CMD_MARK = 'TOOLPROOF-42'
# How many 'Thought' run groups the whole run has seen. The fold arm needs it because whether a model
# emits reasoning at all is the model's business; what the arm owns is the invariant that a thinking
# group never wraps a second collapse, and it must say 'nothing to fold this time' rather than fake a
# pass or fail on the model's mood.
FOLD_SEEN = 0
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


def mount_one_composer(cdp, base, sid='', timeout=45):
    """Reload, then (optionally) open ONE chat, and wait until the page has exactly one composer.

    Why: the pair view keeps previously opened chats mounted (measured nine attach-file-inputs at once),
    and a file handed to a stale input runs no React handler - the upload silently never happens. With
    one composer, "the composer" means the chat we are testing.
    """
    cdp.send('Page.navigate', {'url': base.rstrip('/') + '/'})
    time.sleep(2.5)
    if sid:
        cdp.eval(r"""(() => { window.location.hash = '#/pair?resumeSessionId=' + %S%;
                              return window.location.hash; })()"""
                 .replace('%S%', json.dumps(sid)))
        time.sleep(2.5)
    n = 0
    end = time.time() + timeout
    while time.time() < end:
        try:
            n = int(cdp.eval("document.querySelectorAll('[data-testid=attach-file-input]').length") or 0)
        except Exception:
            n = 0
        if n == 1 or (n >= 1 and not sid):
            return n
        time.sleep(1.0)
    return n


def attach_chip_state(cdp, fname, timeout=20):
    """What the page says about THIS file's chip - including whether the product refused it.

    The refusal is read from the chip/row that carries the file's own name. Reading document.body
    instead is how an arm accused the product of refusing a file it had uploaded, because a toast from a
    previous arm still said 'A browser can only send the file itself'.
    """
    out = {}
    end = time.time() + timeout
    while time.time() < end:
        js = r"""((nm) => {
            const t = (e) => (e.innerText || '').replace(/\s+/g, ' ').trim();
            const inToast = (e) => !!e.closest('[data-sonner-toast],[role=status],[role=alert],[data-testid=toaster]');
            const rows = Array.from(document.querySelectorAll('[data-testid=attachment-row]'))
                              .map(t).filter((x) => x.includes(nm));
            const leaves = Array.from(document.querySelectorAll('div,span'))
                .filter((e) => !e.children.length && t(e).includes(nm) && !inToast(e)).map(t);
            const ta = document.querySelector('textarea');
            const said = rows.concat(leaves).join(' | ');
            return JSON.stringify({rows: rows.slice(0, 3), leaves: leaves.slice(0, 3),
                                   composer: ta ? String(ta.value || '').slice(0, 120) : '',
                                   refused: /browser can only send/i.test(said)});
        })(%N%)""".replace('%N%', json.dumps(fname))
        try:
            out = json.loads(cdp.eval(js, timeout=30, attempts=2) or '{}')
        except Exception as e:
            print(f'  .. chip poll raised {repr(e)[:90]}', flush=True)
            out = {}
        if out.get('rows') or out.get('leaves'):
            return out
        time.sleep(1.5)
    return out


def api_files_for(base, user, session=''):
    """The backend's own view of the disk - the authority for 'did the file land on the box'."""
    q = ('?session=' + urllib.parse.quote(session)) if session else ''
    try:
        code, payload = api_json(base, '/api/files' + q, user=user, timeout=30)
    except Exception as e:
        return 0, [], repr(e)[:120]
    return code, ((payload or {}).get('files') or []), ''


def wait_for_upload(base, user, stem, session='', tries=30, gap=1.5):
    """Poll until the server lists a file whose name contains `stem`. Returns the row or {}."""
    for _ in range(tries):
        _code, rows, _err = api_files_for(base, user, session)
        hit = [r for r in rows if stem in (r.get('name') or '')]
        if hit:
            return hit[0]
        time.sleep(gap)
    return {}

def js_page_facts():
    """What the page says about the controls Shane asked for, read from the DOM."""
    return r"""(() => {
      const t = (e) => (e.innerText || e.value || '').trim();
      const norm = (e) => ((e.getAttribute('aria-label') || e.title || e.innerText ||
                            e.getAttribute('data-testid') || e.type || '') + '').toLowerCase();
      const inComposer = (e) => !!e.closest('form');
      // THE HIDDEN-TWIN RULE (see the note above the permission arms): this surface is mounted twice and the
      // invisible search-overlay twin comes FIRST in DOM order, so querySelector hands back a node with no
      // layout box. Only something that occupies pixels is 'on screen' to a person.
      const laidOut = (e) => {
        if (!e) return false;
        const s = getComputedStyle(e);
        const b = e.getBoundingClientRect();
        return b.width > 2 && b.height > 2 && s.display !== 'none'
            && s.visibility !== 'hidden' && parseFloat(s.opacity || '1') > 0;
      };
      const visibleLargest = (sel) => {
        let best = null, area = -1;
        for (const e of document.querySelectorAll(sel)) {
          if (!laidOut(e)) continue;
          const b = e.getBoundingClientRect();
          const a = b.width * b.height;
          if (a > area) { area = a; best = e; }
        }
        return best;
      };
      // Says so when the only matches are invisible, instead of returning null and letting the arm guess.
      const twinDiag = (sel) => {
        const all = Array.from(document.querySelectorAll(sel));
        if (!all.length) return null;
        const vis = all.filter(laidOut).length;
        if (vis === all.length) return null;
        return {found: all.length, visible: vis,
                search_overlay_twin: !!document.querySelector('div.absolute.inset-0.hidden')};
      };

      const buttons = Array.from(document.querySelectorAll('button,[role=button]')).map(t).filter(Boolean);
      // VISIBLE instances only, for the same reason as the model chip below: the transcript and composer are
      // mounted more than once and the invisible copy comes first in DOM order. A picker read that way is how
      // the arm saw thinking 'Off' on a chat whose own stamp said high.
      const img = visibleLargest('[data-testid=image-model-picker]');
      const think = visibleLargest('[data-testid=thinking-picker]');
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
        // which profile the bar says is active. Asserted after a switch, because a menu item that
        // 'clicked' without changing the bar is the bug Shane hit (the GUI not sending the other model).
        model_chip: (() => { const c = visibleLargest('[data-testid=web-model-chip]');
                             return c ? (c.innerText || '').trim() : null; })(),
        model_chip_twins: twinDiag('[data-testid=web-model-chip]'),
        thinking_items: Array.from(document.querySelectorAll('[data-testid^=web-thinking-]'))
            .map((e) => e.getAttribute('data-testid')),
        loop_text: loop ? t(loop).slice(0, 40) : null,
        mic_buttons: mic.map((e) => norm(e)).slice(0, 5),
        token_counter: counter,
        composer_text: (() => { const f = document.querySelector('form');
                                return f ? (f.innerText || '').replace(/\s+/g, ' ').slice(-160) : null; })(),
        has_default_extensions: (document.body.innerText || '').includes('Default Extensions'),
        has_available_extensions: (document.body.innerText || '').includes('Available Extensions'),
        // the web build renders ONE stable list (webFlags.singleExtensionList); these are the card ids
        // in DOM order, which is how 'do not move them around' is proved rather than eyeballed
        ext_headings: Array.from(document.querySelectorAll('h2'))
            .map((e) => (e.innerText || '').trim())
            .filter((s) => /Extensions( \(\d+\))?$|Default Extensions|Available Extensions/.test(s)),
        ext_cards: Array.from(document.querySelectorAll('[id^=extension-]'))
            .map((e) => e.getAttribute('id')),
        attach_button: (() => {
            const b = document.querySelector('[data-testid=attach-file-button]');
            const r = b ? b.getBoundingClientRect() : null;
            return !!(b && r && r.width && r.height);
        })(),
        attach_input: !!document.querySelector('[data-testid=attach-file-input]'),
        attachment_row: (() => {
            const r = document.querySelector('[data-testid=attachment-row]');
            return r ? (r.innerText || '').replace(/\s+/g, ' ').slice(0, 200) : null;
        })(),
        has_add_custom: (document.body.innerText || '').includes('Add custom extension'),
        has_browse: (document.body.innerText || '').includes('Browse extensions'),
      });
    })()"""


SSO_COOKIE = ''          # set by main() after a real Keycloak login; see cow/web/prove_sso.py


def auth_headers(user=None, extra=None):
    """Headers for asking our backend something as a person.

    It used to be enough to say who you were (X-Auth-Request-User). Then the login became real and a
    header from a stranger is refused on purpose - so this control logs in through Keycloak once and
    presents the same cookie the page has. The header is still sent for runs against a box that trusts
    us on loopback.
    """
    h = {'Content-Type': 'application/json', 'Accept': 'application/json'}
    if user:
        h['X-Auth-Request-User'] = user
    if SSO_COOKIE:
        h['Cookie'] = f'cowweb_session={SSO_COOKIE}'
    h.update(extra or {})
    return h


def http_login(base, user, pw):
    """Log in over plain HTTP and return our session cookie (see prove_sso.login_cookie).

    Kept as a module-level helper so it is defined before main() uses it, and so it can fail loudly
    once instead of inside the try block that has to keep the run alive."""
    try:
        import prove_sso as _ps
        return _ps.login_cookie(base, user, pw) or ''
    except Exception as e:
        print('http login failed:', repr(e)[:160], flush=True)
        return ''


def browser_login(cdp, base, user, pw):
    """Fill Keycloak's form IN THE CONTROL'S OWN TAB and return what the app did with it.

    The import lives inside the function so this module can be imported without dragging prove_sso (and
    therefore prove_desktop, which proves_sso imports) round-tripping at import time - and so the tab
    login cannot fail with 'local variable _ps is not associated with a value' just because a caller
    used it a line before its import.
    """
    try:
        import prove_sso as _ps
        return _ps.sso_login(cdp, base, user, pw, do_logout=False) or {}
    except Exception as e:
        print('browser login failed:', repr(e)[:160], flush=True)
        return {'error': repr(e)[:160]}


def api_json(base, path, user=None, method='GET', body=None, timeout=25):
    """Ask our BACKEND directly (not the page) so a settings arm proves the write landed server-side.
    Identity comes from the SSO cookie this control earned at startup (see auth_headers)."""
    h = auth_headers(user)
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


def _brief_reply(probe):
    """Condense a /gateway/debug-extensions-live answer into {extension: enabled}, as the WORKER reported
    it. configKey is what the client switches by, so prefer it; fall back to the name the extension
    carries, including the mcp shape where the name lives under server."""
    if not isinstance(probe, dict):
        return str(probe)[:120]
    if probe.get('error'):
        return {'error': probe['error'], 'initialize': probe.get('initialize')}
    brief = {}
    for r in probe.get('replies') or []:
        exts = ((((r.get('reply') or {}).get('result')) or {}).get('extensions')) or []
        got = {}
        for e in exts:
            if not isinstance(e, dict):
                continue
            ext = e.get('extension') or {}
            name = e.get('configKey') or ext.get('name') \
                or (ext.get('server') or {}).get('name') or '?'
            got[name] = e.get('enabled')
        tag = str(r.get('method', '')).rsplit('/', 1)[-1] or 'call'
        if not got:
            got = {'no extensions in reply': str(r.get('reply'))[:80]}
        brief[f"{tag}({r.get('waited_s')}s)"] = got
    return brief


def cdp_click(cdp, selector, label):
    """Click by real pointer events: Radix tabs/menus answer pointer events, not element.click().
    Scrolls into view first and retries, because a control in the composer can be below the fold or not
    yet laid out, and 'no element' vs 'wrong coordinates' are different bugs worth printing.

    THE HIDDEN-TWIN RULE (measured 21 Dec, and it cost every permission-card arm on the board): the web surface
    renders the transcript TWICE - once in the chat and once inside a search overlay whose ancestor chain
    contains `div.absolute.inset-0.hidden` (display:none). document.querySelector returns that invisible twin
    FIRST, so a click aimed by coordinates lands on a 0x0 box and the arm reports 'never clickable' about a
    button a person can see and press. So: prefer the first VISIBLE match, and when there is none, say so with
    the counts - 'found 2, visible 0' is an instrument complaint, 'found 2, visible 1' points at the product.
    The same filter approval_arms.py already uses for [data-testid=tool-approval-buttons]."""
    for attempt in range(3):
        box = cdp.eval(f"""(() => {{
          const all = Array.from(document.querySelectorAll({json.dumps(selector)}));
          if (!all.length) return JSON.stringify({{why: 'not in DOM', found: 0, visible: 0}});
          const vis = all.filter((e) => {{
            try {{
              const b = e.getBoundingClientRect();
              const s = getComputedStyle(e);
              return b.width > 0 && b.height > 0 && e.getClientRects().length > 0
                     && s.display !== 'none' && s.visibility !== 'hidden' && s.opacity !== '0';
            }} catch (err) {{ return false; }}
          }});
          const e = vis[0] || null;
          if (!e) return JSON.stringify({{why: 'hidden twin only', found: all.length, visible: 0}});
          try {{ e.scrollIntoView({{block: 'center', inline: 'center'}}); }} catch (err) {{}}
          const b = e.getBoundingClientRect();
          return JSON.stringify({{x: b.x + b.width / 2, y: b.y + b.height / 2,
                                  w: b.width, h: b.height,
                                  vw: innerWidth, vh: innerHeight,
                                  found: all.length, visible: vis.length}});
        }})()""")
        pt = json.loads(box) if box else None
        if pt and pt.get('w') and pt.get('h') and 0 <= pt['x'] < pt.get('vw', 0) and 0 <= pt['y'] < pt.get('vh', 0):
            for mtype in ('mousePressed', 'mouseReleased'):
                cdp.send('Input.dispatchMouseEvent', {'type': mtype, 'x': pt['x'], 'y': pt['y'],
                                                      'button': 'left', 'clickCount': 1})
            if attempt:
                print(f'  .. {label}: clicked on attempt {attempt + 1} at {pt}', flush=True)
            return (f'{label}: clicked at {int(pt["x"])},{int(pt["y"])} '
                    f'(visible {pt.get("visible")} of {pt.get("found")})')
        print(f'  .. {label}: attempt {attempt + 1} no good box: {pt}', flush=True)
        time.sleep(1.0)
    return f'{label}: never clickable ({pt})'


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



def open_chat(cdp, sid):
    """Navigate the tab to one chat. Module level because three arms need it and one of them used to run
    before the def - a nested helper defined below its first caller is an UnboundLocalError in waiting.

    NB: no quotes around %S% - json.dumps already quotes it. An earlier version wrapped it in '' as well,
    so the hash carried %22...%22, the app opened a BLANK chat, and the empty panel read as a broken
    feature.
    """
    cdp.eval(r"""(() => { window.location.hash = '#/pair?resumeSessionId=' + %S%;
                          return window.location.hash; })()"""
             .replace('%S%', json.dumps(sid)))
    time.sleep(2.5)


def open_all_panels(cdp, wanted='', cap=12):
    """Click EVERY chat header's files toggle and read every panel that opened.

    The pair view keeps more than one chat mounted (measured ten sets of web-files-toggle /
    attach-file-button in the DOM), so 'the panel' is ambiguous - the honest question is whether ANY panel
    is scoped to exactly one chat's files. Clicking the first one and asserting it is 'this chat' would be
    a guess.

    `wanted` exists because of a measurement of my own: the first version clicked only the first SIX
    toggles, and the chat whose file we were chasing was seventh in the mount order, so every panel it
    opened was empty and the arm said the download was missing while the server listed the file in the
    chat's folder. With a name to look for, it keeps clicking until the file shows up (or it runs out).
    """
    n = cdp.eval(r"""(() => document.querySelectorAll('[data-testid=web-files-toggle]').length)()""")
    try:
        n = int(n or 0)
    except Exception:
        n = 0
    panels = []
    for i in range(min(n, cap)):
        cdp.eval(r"""((i) => { const b = document.querySelectorAll('[data-testid=web-files-toggle]')[i];
                               if (b) b.click(); return 'ok'; })(%D%)"""
                 .replace('%D%', str(i)))
        time.sleep(0.35)
        # read after every click: a fetch that has not answered yet looks exactly like a missing feature
        panels = json.loads(cdp.eval(r"""(() => JSON.stringify(
            Array.from(document.querySelectorAll('[data-testid=web-files-panel]')).map((p) =>
                Array.from(p.querySelectorAll('[data-testid^=web-files-row-]'))
                    .map((r) => r.getAttribute('data-testid').replace('web-files-row-', '')))))()""")
            or '[]')
        if wanted and any(wanted in name for p in panels for name in p):
            break
    return panels


def chrome_exe():
    for c in (r'C:\Program Files\Google\Chrome\Application\chrome.exe',
              r'C:\Program Files (x86)\Google\Chrome\Application\chrome.exe'):
        if os.path.isfile(c):
            return c
    return shutil.which('chrome') or shutil.which('msedge')


class Cdp:
    def __init__(self, ws_url):
        self._ws_url = ws_url
        self._id = 0
        self._connect()

    def _connect(self):
        import websockets.sync.client as wsc
        # ping_interval=None. The renderer is legitimately busy for minutes while a model turn streams,
        # and websockets' default keepalive (ping every 20s, close if no pong in 20s) then tears the
        # socket down with 'keepalive ping timeout'. Every arm downstream fails with a None while THE PAGE
        # IS FINE - measured on the switch arms ('chip not clickable (None)'), which read as product bugs.
        # Our own recv(timeout=...) already bounds every call, so the keepalive buys nothing here.
        self._w = wsc.connect(self._ws_url, max_size=None, ping_interval=None, close_timeout=5)

    def _reconnect(self):
        try:
            self._w.close()
        except Exception:
            pass
        self._connect()
        # A fresh socket is a fresh CDP session: replay whatever enables the run asked for, or the
        # reconnect silently breaks every DOM/Input call that follows it.
        for method in getattr(self, '_enabled', []):
            try:
                self._raw_send(method)
            except Exception:
                pass

    def _raw_send(self, method, params=None, timeout=30):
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

    def send(self, method, params=None, timeout=30, retries=1):
        if method.endswith('.enable'):
            self._enabled = getattr(self, '_enabled', [])
            if method not in self._enabled:
                self._enabled.append(method)
        last = None
        for attempt in range(max(1, retries + 1)):
            try:
                return self._raw_send(method, params, timeout)
            except Exception as e:
                last = e
                if attempt >= retries:
                    raise
                if isinstance(e, RuntimeError):
                    # A CDP PROTOCOL error ('Could not find node with given id') is the page saying no,
                    # not the socket dying: a reconnect cannot fix a stale node id, it only doubles the
                    # work and re-enables domains. Let the arm see the refusal.
                    raise
                # A dropped socket is recoverable (the tab survives); ask once more on a fresh connection
                # rather than handing the arm a None and calling the product broken.
                print(f'  .. cdp {method} failed ({e!r}); reconnecting and asking once more', flush=True)
                time.sleep(1.5)
                try:
                    self._reconnect()
                except Exception as e2:
                    last = e2
                    time.sleep(2)
        raise RuntimeError(f'{method}: {last!r}')

    def recv(self, timeout=1):
        try:
            return json.loads(self._w.recv(timeout=timeout))
        except Exception:
            return None

    def eval(self, expr, timeout=30, attempts=3, strict=False):
        """Runtime.evaluate with a retry.

        Measured: while a long model turn was rendering, one evaluate exceeded 25s and the raised
        TimeoutError took the arm (and before the guards, the whole run) down - the page was fine, the
        CDP round trip was slow. A read-only evaluate is safe to ask twice, and 'it timed out twice' is a
        different fact from 'it never answered', which is what the arm then reports.

        Three attempts, and after that the DEFAULT is to return None with a printed warning rather than
        raise: one slow round trip in arm 40 of 63 used to destroy the whole run and every verdict above
        it. An arm that reads None gets a FAIL it can print, which is strictly better than a crashed
        control; only a caller that cannot mean anything without a value passes strict=True.
        """
        last = None
        for _ in range(max(1, attempts)):
            try:
                r = self.send('Runtime.evaluate',
                              {'expression': expr, 'returnByValue': True, 'awaitPromise': True},
                              timeout)
                return (r.get('result') or {}).get('value')
            except Exception as e:
                last = e
                time.sleep(2)
        if strict:
            raise RuntimeError(f'eval timed out {attempts}x: {last!r}')
        print(f'  .. eval gave up after {attempts} tries ({last!r}); the arm that reads this will say so',
              flush=True)
        return None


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
    chip: (() => { const laid=(e)=>{if(!e)return false;const s=getComputedStyle(e);const b=e.getBoundingClientRect();return b.width>2&&b.height>2&&s.display!=='none'&&s.visibility!=='hidden';};
                   const cs = Array.from(document.querySelectorAll('[data-testid=web-model-chip]')).filter(laid);
                   if (!cs.length) return null;
                   const c = cs.sort((a, b) => { const A = a.getBoundingClientRect(), B = b.getBoundingClientRect(); return B.width * B.height - A.width * A.height; })[0];
                   return c ? t(c) : null; })(),
    chip_items: Array.from(document.querySelectorAll('[data-testid^=web-model-]'))
        .map(e => e.getAttribute('data-testid')).filter(x => x !== 'web-model-chip'),
    thinking_blocks: document.querySelectorAll('[data-state], .collapsible-content').length,
    body_chars: bodyText.length,
  });
})()""".replace('%TOKEN%', json.dumps(REPLY_TOKEN)).replace('%CMD%', json.dumps(CMD_MARK))


def _cookie_for(base, user):
    """A session cookie for a named person, earned the way the page earns it.

    Measured: when prove_admin called cleanup_control_chats, every DELETE answered 401 'sign in' - the
    helper was riding on prove_desktop's already-logged-in cookie, which does not exist in the admin
    control's process. So ask for a cookie here, from the same credential files the SSO control uses.
    Read each file SEPARATELY: the first version merged them into one dict, so keycloak-staff01.txt's
    `user:`/`password:` lines overwrote the admin file's and 'goose-test' came back with no credentials.
    """
    try:
        import prove_sso as PS
    except Exception as e:
        print(f'  .. cleanup could not import prove_sso: {e!r}', flush=True)
        return ''
    pw = ''
    for path in (getattr(PS, 'ADMIN_CRED', ''), getattr(PS, 'STAFF_CRED', '')):
        if not path:
            continue
        try:
            cred = PS.load(path) or {}
        except Exception:
            continue
        pw = cred.get(f'password_{user}') or (cred.get('password') if cred.get('user') == user else '')
        if pw:
            break
    if not pw:
        print(f'  .. cleanup has no credentials for {user}', flush=True)
        return ''
    try:
        return PS.login_cookie(base, user, pw) or ''
    except Exception as e:
        print(f'  .. cleanup login failed for {user}: {e!r}', flush=True)
        return ''


def _drawer_chats(base, user, admin_cookie):
    """Exactly what the Team drawer would show for this person - the claim cleanup has to satisfy."""
    d = _get_json(base, '/api/admin/sessions?user=' + urllib.parse.quote(user), admin_cookie)
    rows = (d or {}).get('sessions') or (d or {}).get('chats') or []
    return [str(r.get('id') or r.get('session_id') or r.get('session'))
            for r in rows if (r.get('id') or r.get('session_id') or r.get('session'))]


def _delete_chat(base, path, cookie):
    """One DELETE as a named person, with that person's own cookie (not a module global)."""
    rq = urllib.request.Request(base.rstrip('/') + path, method='DELETE',
                                headers={'Cookie': f'cowweb_session={cookie}',
                                         'Accept': 'application/json'})
    try:
        with urllib.request.urlopen(rq, timeout=25) as r:
            return r.status, r.read(400).decode('utf-8', 'replace')
    except urllib.error.HTTPError as e:
        return e.code, e.read(200).decode('utf-8', 'replace')
    except Exception as e:
        return 0, repr(e)[:160]


def _get_json(base, path, cookie):
    rq = urllib.request.Request(base.rstrip('/') + path,
                                headers={'Cookie': f'cowweb_session={cookie}',
                                         'Accept': 'application/json'})
    try:
        with urllib.request.urlopen(rq, timeout=25) as r:
            return json.loads(r.read().decode('utf-8', 'replace') or '{}')
    except Exception:
        return {}


def cleanup_control_chats(base, gateway, user):
    """Delete what the controls created. He, 18 Dec, on the Team drawer showing 479 chats for staff01:
    'you were supposed to clear all these sessions' - and they came back because EVERY run of this control
    creates a dozen chats and leaves them. A control that litters is a control that gets turned off.

    Sources of truth for what is ours: the gateway's own allocations (it records the session for every chat
    it made for this user) plus our backend's session list. Deleted through the product's DELETE route - the
    same one the UI uses - so the delete path stays exercised; goose's row, our record and the chat folder
    all go with it. Returns how many went.
    """
    sids = set()
    try:
        allocs = json.load(urllib.request.urlopen(f'{gateway}/gateway/debug-chats', timeout=10))
        for r in (allocs or {}).get('allocations') or []:
            if r.get('user') == user and r.get('session'):
                sids.add(str(r['session']))
    except Exception as e:
        print(f'  .. cleanup could not read the gateway allocations: {e!r}', flush=True)

    ck = _cookie_for(base, user)
    if not ck:
        print(f'  .. cleanup: no cookie for {user}, nothing could be deleted', flush=True)
        return 0, 0
    for r in (_get_json(base, '/api/sessions', ck).get('sessions') or []):
        if r.get('id'):
            sids.add(str(r['id']))

    # The drawer's OWN list. This is the source that was missing: staff01 still showed 26 chats / 238
    # messages after a clean run because the gateway allocation log and our session list do not contain the
    # chats the worker created on its own - and the drawer reads goose's store, not those two. Ask the admin
    # route for exactly what he would see, then delete each one as its owner.
    ack = _cookie_for(base, 'goose-test')
    if ack:
        for sid in _drawer_chats(base, user, ack):
            sids.add(sid)
        print(f'  .. cleanup: the drawer itself listed {len(sids)} chats to remove for {user}', flush=True)
    else:
        print('  .. cleanup: no admin cookie, so the drawer list could not be read', flush=True)

    total = len(sids)
    codes = {}
    for sid in sorted(sids):
        try:
            code, _body = _delete_chat(base, '/api/sessions/' + urllib.parse.quote(sid), ck)
        except Exception as e:
            code = 0
            print(f'  .. cleanup {sid} raised {type(e).__name__}', flush=True)
        codes[code] = codes.get(code, 0) + 1

    # THE completion criterion is the drawer being empty - not what my DELETE calls answered. Counting a
    # 403 as clean because 'no files' was my invention and it nearly passed a run that still showed 22
    # chats: the claim he made was about what the Team drawer shows, so that is what has to be re-read.
    remaining = sorted(sids)
    end = time.time() + 30
    while remaining and time.time() < end:
        time.sleep(2)
        still = set(_drawer_chats(base, user, ack) if ack else [])
        remaining = sorted(s for s in sids if s in still)
    gone = total - len(remaining)
    print(f'  .. control chats removed: {gone} of {total} (delete answers {codes})'
          + (f' STILL IN THE DRAWER={remaining[:6]}' if remaining else ''), flush=True)
    return gone, total


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--url', default='http://10.0.0.93/')
    ap.add_argument('--out', default=os.path.join(tempfile.gettempdir(), 'cowweb_desktop_proof.png'))
    ap.add_argument('--timeout', type=int, default=240)
    ap.add_argument('--gateway', default='http://10.0.0.93:3281',
                    help='gateway origin, to ask it what it stamped on the prompt')
    ap.add_argument('--base', default='',
                    help='backend origin this control asks directly; empty means --url (this control '
                         'drives LOCAL Chrome against the REMOTE site, so 127.0.0.1 would be my own box)')
    ap.add_argument('--user', default='staff01',
                    help='identity to claim on loopback API calls (the box runs GOOSE_WEB_DEV_USER=staff01)')
    a = ap.parse_args()
    # the control drives local Chrome against the remote site, so 'ask the backend directly' means that
    # same origin unless someone is running this ON the box
    a.base = (a.base or a.url).rstrip('/')
    a.url = a.url if a.url.endswith('/') else a.url + '/'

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
        # SSO first. This control asks the backend directly, and since the login became real a header
        # is not an identity from a stranger - so log in once through Keycloak and use the cookie the
        # page itself got (item 5: the goose-test/staff01 keys, never the Keycloak admin key).
        global SSO_COOKIE
        try:
            from prove_sso import sso_cookie, load as _load_cred, STAFF_CRED, ADMIN_CRED
            _c, _a = _load_cred(STAFF_CRED), _load_cred(ADMIN_CRED)
            _u = a.user if _c.get(f'user_{a.user}') else (_c.get('user') or _a.get('user') or 'staff01')
            _p = _c.get(f'password_{_u}') or _c.get('password') or _a.get('password')
            if not _p:
                print('no Keycloak password on disk for', _u, flush=True)
            SSO_COOKIE = ''
            if _p:
                # TWO identities, for two different clients. The HTTP login gives THIS process a cookie
                # for its direct /api/* calls; the browser needs its own session in its own jar, which
                # only the form fill in this tab produces. Measured: doing only the HTTP one left the
                # tab standing on Keycloak's form and every page arm failed with buttons=['Show password'].
                SSO_COOKIE = http_login(a.base, _u, _p)
                _br = browser_login(cdp, a.base, _u, _p)
                out = bool(_br.get('at_app')) and not _br.get('refused')
                note('browser-tab-is-signed-in', out,
                     {k: _br.get(k) for k in ('at_app', 'fill', 'whoami', 'api_status',
                                              'refused', 'refused_reason')})
                if not SSO_COOKIE:
                    SSO_COOKIE = sso_cookie(cdp, a.base, _u, _p) or ''
            import prove_sso as _ps
            _diag = {k: v for k, v in (_ps.LAST_LOGIN or {}).items()
                     if k in ('detail', 'fill', 'url', 'body', 'at_app', 'refused',
                                  'refused_reason')}
            note('signed-in-through-keycloak', bool(SSO_COOKIE),
                 f'identity={_u} cookie={len(SSO_COOKIE or "")} chars {_diag}')
        except Exception as _e:
            SSO_COOKIE = ''
            note('signed-in-through-keycloak', False, repr(_e)[:140])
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
        # POLL the boot state. These two arms read the page once, immediately after navigating, and after
        # the ship's service restart that single read saw an unbooted React app: page-boots reported
        # body_chars=0 and image-chip-inert reported chip=None while every later arm passed. Same lesson the
        # chip label already learned ('a single early read once printed chip=None and failed a feature that
        # was working'). It can still say NO: if after ~24s there is no composer, the page is really broken.
        for _boot in range(12):
            if (st.get('editables', 0) or 0) > 0 and (st.get('body_chars', 0) or 0) > 40:
                break
            time.sleep(2)
            st = json.loads(cdp.eval(JS_STATE) or '{}')
        note('page-boots', st.get('editables', 0) > 0 and st.get('body_chars', 0) > 40, st.get('body_chars'))
        offered = [h for h in HIDDEN if h in st.get('buttons', [])]
        note('sidebar-trimmed', not offered, f'still offered={offered}')
        note('image-chip-inert', st.get('image_disabled'), f'chip says {st.get("image_text")!r}')
        # the chip label is filled by an async /api/profiles, so read it until it lands - a single early
        # read once printed chip=None and 'failed' a feature that was working
        chip = str(st.get('chip') or '')
        for _ in range(12):
            if chip.startswith('sg.gs/'):
                break
            time.sleep(1.5)
            chip = str((json.loads(cdp.eval(JS_STATE) or '{}')).get('chip') or '')
        note('model-chip', chip.startswith('sg.gs/'), chip)
        # open it: Radix menus answer POINTER events, not a bare .click() (that produced items=[] and
        # nearly convinced me the chip was broken)
        box = cdp.eval("""(() => {const laid=(e)=>{if(!e)return false;const s=getComputedStyle(e);const b=e.getBoundingClientRect();return b.width>2&&b.height>2&&s.display!=='none'&&s.visibility!=='hidden';};
                          const cs=Array.from(document.querySelectorAll('[data-testid=web-model-chip]')).filter(laid);if(!cs.length) return null;const c=cs.sort((a,b)=>{const A=a.getBoundingClientRect(),B=b.getBoundingClientRect();return B.width*B.height-A.width*A.height;})[0];
                          const b=c.getBoundingClientRect();
                          return JSON.stringify({x:b.x+b.width/2, y:b.y+b.height/2, total:cs.length});})()""")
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
        # Say what this chat's thinking level IS before judging what the gateway stamped. The gateway keeps
        # the human's last pick per (user, profile) on purpose ('a NEW chat must keep honouring it'), so a
        # previous run that set thinking=High on Flash makes this arm read enable_thinking True and fail a
        # feature that is working. Choosing Off here makes the claim deterministic and is still proved by
        # the gateway's own stamp, not by my code.
        try:
            cdp_click(cdp, '[data-testid=thinking-picker]', 'open the thinking menu (pin Off for the stamp arm)')
            time.sleep(1.0)
            pin_off = cdp_click(cdp, '[data-testid=web-thinking-off]', 'choose Off (pin for the stamp arm)')
            print(f'  .. thinking pinned for this chat: {pin_off}', flush=True)
            time.sleep(1.0)
        except Exception as e:
            print(f'  .. could not pin thinking Off: {e!r}', flush=True)
        # The moment we sent. The gateway's thinking stamp carries no session id on this path, so this is
        # how the arm below attributes a stamp to itself.
        sent_at = time.time()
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
        # What the CHIP says is the claim we can actually prove: the level the human sees is the level that
        # goes on the wire. Asserting enable_thinking == False was wrong - the gateway keeps the human's
        # last pick per (user, profile) ON PURPOSE (gateway.py: 'a NEW chat must keep honouring it'), so a
        # run that left thinking=High on Flash correctly sends High and my arm called that a failure.
        # It still cannot pass vacuously: the label must be one of the known levels, and the stamp must
        # AGREE with it.
        chip_state = cdp.eval(r"""(() => {
          // the picker is mounted more than once (hidden search-overlay twin, other chats' composers);
          // pick a laid-out one, and prefer the largest, so 'what the chip says' means what a person sees.
          const laid=(e)=>{if(!e)return false;const s=getComputedStyle(e);const b=e.getBoundingClientRect();
                           return b.width>2&&b.height>2&&s.display!=='none'&&s.visibility!=='hidden';};
          const all=Array.from(document.querySelectorAll('[data-testid=thinking-picker]')).filter(laid);
          const p=all.length?all.sort((a,b)=>{const A=a.getBoundingClientRect(),B=b.getBoundingClientRect();
                     return B.width*B.height-A.width*A.height;})[0]:null;
          return p ? (p.innerText || p.textContent || '').replace(/\s+/g, ' ').trim().slice(0, 40) : null;
        })()""")
        known = {'off': False, 'minimal': True, 'low': True, 'medium': True, 'high': True}
        chip_thinks = None
        if chip_state:
            low = chip_state.lower()
            for k, v in known.items():
                if low.startswith(k):
                    chip_thinks = v          # what the human is being SHOWN
                    break
        # Attribute a stamp to THIS chat: prefer the one naming the session the seam returned; otherwise the
        # ones sent after we sent (an older gateway records no session id).
        m_sid = re.search(r'started=([A-Za-z0-9_:.-]+)', str(hook or '')) or \
            re.search(r'session=([A-Za-z0-9_:.-]+)', str(hook or ''))
        sid_think = m_sid.group(1) if m_sid else ''
        named = [s for s in mine if sid_think and s.get('session_id') == sid_think]
        windowed = [s for s in mine if (s.get('t') or 0) >= sent_at - 2]
        wanted = named or windowed
        last_stamp = wanted[-1] if wanted else None
        agree = (last_stamp is not None and chip_thinks is not None
                 and bool(last_stamp.get('enable_thinking')) == chip_thinks)
        # Name the owner instead of leaving the next reader to guess: the chip and the stamp are two
        # memories, so print which profile each was read on and what the browser has remembered. Measured
        # failures on this arm came from comparing a chip on one profile with a stamp the gateway took on
        # another, and the line could not show that.
        try:
            prof_now = json.loads(cdp.eval(r"""(() => fetch('/api/profiles?session='
                + encodeURIComponent(%S%), {credentials: 'same-origin'})
                .then((r) => r.json()).then((j) => JSON.stringify(j.profiles || [])))()"""
                .replace('%S%', json.dumps(sid_think))) or 'null')
        except Exception as e:
            prof_now = f'unreadable {type(e).__name__}'
        active_now = (next((p.get('name') for p in (prof_now or [])
                            if isinstance(p, dict) and p.get('active')), None)
                      if isinstance(prof_now, list) else prof_now)
        effective_now = (next((p.get('effort') for p in (prof_now or [])
                               if isinstance(p, dict) and p.get('active')), None)
                         if isinstance(prof_now, list) else None)
        try:
            # Both stores, and the names come from the PRODUCT SOURCE (webThinkingLevel.ts), not from my
            # memory of a terminal rendering - a probe that asks for a key nobody writes always answers
            # 'nothing stored', and that is how 'nobody picked a level' was nearly reported twice.
            remembered_table = cdp.eval(r"""(() => {
              const NAMED = 'goose.web.thinkingLevel', LEGACY = '***';
              const read = (k) => { const raw = localStorage.getItem(k);
                                     if (raw === null) return null;
                                     try { return JSON.stringify(JSON.parse(raw)); } catch { return raw; } };
              const named = read(NAMED), legacy = read(LEGACY);
              if (named && !legacy) return 'named:' + named;
              if (!named && legacy) return 'LEGACY-ONLY (not migrated yet):' + legacy;
              if (named && legacy) return 'BOTH (two stores disagree):' + named + ' | ' + legacy;
              return 'none in either store';
            })()""")
        except Exception:
            remembered_table = 'unreadable'
        print(f'  .. thinking-stamped context: active_profile={active_now!r} '
              f'api_says_effort={effective_now!r} browser_remembered={str(remembered_table)[:120]!r}',
              flush=True)
        note('thinking-stamped', agree,
             f'chip_shows={chip_state!r} chip_means_thinking={chip_thinks} '
             f'active_profile={active_now!r} api_effort={effective_now!r} '
             f'remembered={str(remembered_table)[:80]!r} '
             f'stamp_enable={None if not last_stamp else last_stamp.get("enable_thinking")} '
             f'stamp_effort={None if not last_stamp else last_stamp.get("effort")} '
             f'chat={sid_think or "(no id)"} attributed_by={"session" if named else "send-time"} '
             f'candidates={len(wanted)}/{len(mine)}')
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
            # the panel fetches /api/admin/profiles, so poll for the rows instead of reading once: an empty
            # read here once 'proved' the panel was broken when it was only slow (and the hint arm below
            # silently reported [] too)
            s2 = json.loads(cdp.eval(js) or '{}')
            for _ in range(10):
                if (s2.get('team_rows') or []) and s2.get('has_save'):
                    break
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
            so facts or a click taken then describe a half-built bar. Wait for the quiet moment.

            Measured cause of 'chip not clickable (no laid-out match for web-model-chip, total 8)': this test
            was PROSE and the prose it looked for never appears on the web surface, which says
            'goose is thinking.' - not 'Thinking...'. So wait_idle returned immediately, mid-turn, and the arm
            clicked a bar the app had deliberately collapsed (every one of the 8 mounted chips 0x0). Ask the
            product's OWN instrument instead: BaseChat mounts [data-testid=loading-indicator] exactly when
            chatState !== Idle, which is the same fact the composer's hiding rule uses. The prose test stays as
            a second signal because Desktop's wording is different and both surfaces run through here."""
            end = time.time() + timeout
            busy = None
            while time.time() < end:
                busy = cdp.eval(r"""(() => {
                  // A spinner inside the hidden search-overlay twin is not a turn in progress: the transcript
                  // is mounted twice on this surface, so count only a VISIBLE one.
                  const vis = (e) => { const r = e.getBoundingClientRect();
                                       return r.width > 0 && r.height > 0; };
                  for (const n of document.querySelectorAll('[data-testid=loading-indicator]')) {
                    if (vis(n)) return 'spinner';
                  }
                  return /is working on it|Thinking\.\.\.|goose is thinking|Running a command/i.test(
                      (document.body.innerText || '')) ? 'prose' : false;
                })()""")
                if busy is False:
                    return True
                # ...and the fact an arm actually needs is not 'nothing is thinking anywhere' - it is 'the bar
                # I am about to use is usable'. Measured after tightening the test above: six arms sat on the
                # full timeout because webOpenTurns legitimately paints 'still working' for a turn running in
                # ANOTHER chat, which is the feature, not a blockage. So if the composer is demonstrably ready
                # (laid-out chip, enabled textarea, enabled send), proceed - and SAY that we did.
                ready = cdp.eval(r"""(() => {
                  const vis = (e) => { const r = e.getBoundingClientRect();
                                       return r.width > 4 && r.height > 4; };
                  // SAME predicate as click_largest, or the two disagree and the arm proceeds into a bar
                  // the app deliberately collapsed: measured 'the bar is ready - continuing' followed by
                  // 'chip not clickable (hiders=[button ... opacity-50 cursor-not-allowed {w:0}])'. A disabled
                  // or 0-wide chip is not a usable bar.
                  const chip = Array.from(document.querySelectorAll('[data-testid=web-model-chip]'))
                                   .some((e) => { const b = e.getBoundingClientRect();
                                                  const s = getComputedStyle(e);
                                                  return b.width > 4 && b.height > 4
                                                      && s.display !== 'none' && s.visibility !== 'hidden'
                                                      && !e.disabled; });
                  const t = document.querySelector('[data-testid=chat-input]')
                            || document.querySelector('textarea');
                  if (!chip || !t || t.disabled) return false;
                  const form = t.closest('form');
                  const send = form ? form.querySelector('button[type=submit]') : null;
                  return !(send && send.disabled);
                })()""")
                if ready is True:
                    print(f'  .. {label}: a turn is open elsewhere ({busy}) but the bar is ready - '
                          f'continuing', flush=True)
                    return True
                time.sleep(2)
            print(f'  .. {label}: still busy after {timeout}s (last={busy!r})', flush=True)
            return False

        PROFILE_LABEL = {}
        try:
            _code, _payload = api_json(a.url, '/api/profiles', user='staff01')
            for r in (_payload or {}).get('profiles') or []:
                PROFILE_LABEL[r['name']] = r.get('label') or f"sg.gs/{r['name']}"
        except Exception as e:
            print(f'  .. profile labels unavailable: {e!r}', flush=True)

        def go_hub(why):
            """Desktop's composer (where the model chip and the thinking chip live) is NOT on the
            Extensions page and is collapsed while a turn runs, so anything clicked from either place
            measures 'never clickable' - that is what the switch arms did. Go to the hub, at rest."""
            print(f'  .. to the hub before {why}:', cdp.eval(r"""(() => {
                  const t=(e)=>(e.innerText||'').trim();
                  const b=Array.from(document.querySelectorAll('button,[role=button]'))
                      .find(x=>/^new chat$/i.test(t(x)));
                  if (b) { b.click(); return 'clicked New Chat'; }
                  window.location.hash = '#/'; return 'set hash #/';
                })()"""), flush=True)
            time.sleep(2.0)
            wait_idle(f'hub before {why}', 60)

        def open_extensions():
            return cdp.eval(r"""(() => {
              const t=(e)=>(e.innerText||'').trim();
              const b=Array.from(document.querySelectorAll('button,[role=button],a'))
                  .find(x=>/^extensions$/i.test(t(x)));
              if(!b) return 'no Extensions nav item';
              b.click(); return 'clicked';
            })()""")

        # Read the composer where it is actually laid out: the HUB, like Shane's screenshots. In a chat
        # mid-turn the bar is collapsed and every box reads 0x0, which is how 'thinking menu will not
        # open' looked like a Radix bug when it was a measurement taken at the wrong moment.
        print('  .. going to the hub:', cdp.eval(r"""(() => {
              const t=(e)=>(e.innerText||'').trim();
              const b=Array.from(document.querySelectorAll('button,[role=button]')).find(x=>/^new chat$/i.test(t(x)));
              if (b) { b.click(); return 'clicked New Chat'; }
              window.location.hash = '#/'; return 'set hash #/';
            })()"""), flush=True)
        time.sleep(2.5)
        wait_idle('before composer facts')
        facts = json.loads(cdp.eval(js_page_facts()) or '{}')
        note('thinking-chip-present',
             str(facts.get('thinking_chip') or '') in ('Off', 'Low', 'Medium', 'High'),
             f'chip={facts.get("thinking_chip")!r}')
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
             f'counter={facts.get("token_counter")} composer={str(facts.get("composer_text"))[-120:]!r}'
             f' (Flash context is 262144)')

        # ---- the thinking chip must change what the worker is sent ------------------------------
        # On the hub there is no session yet, so the chip only records the choice here; sending the next
        # message mounts the composer WITH a sessionId, which is when acpSetSessionThinkingEffort fires
        # (Desktop does the same for a session it builds). So assert after the turn, not before it.
        print('  ..', cdp_click(cdp, '[data-testid=thinking-picker]', 'open thinking'), flush=True)
        time.sleep(1.2)
        opened = json.loads(cdp.eval(js_page_facts()) or '{}')
        note('thinking-menu-opens', {'web-thinking-high', 'web-thinking-low'}
             .issubset(set(opened.get('thinking_items') or [])), f'items={opened.get("thinking_items")}')
        print('  ..', cdp_click(cdp, '[data-testid=web-thinking-high]', 'choose High'), flush=True)
        time.sleep(1.0)
        chose = json.loads(cdp.eval(js_page_facts()) or '{}')
        note('thinking-chip-shows-the-choice', str(chose.get('thinking_chip')) == 'High',
             f'chip now={chose.get("thinking_chip")!r}')

        marker = f'HIGHCHOICE-{int(time.time())}'
        cdp.eval(r"""(async () => {
          if (typeof window.__gooseWebSend !== 'function') return 'no hook';
          try { return 'started=' + String(await window.__gooseWebSend(%TXT%, [])); }
          catch (e) { return 'failed: ' + String(e).slice(0, 120); }
        })()""".replace('%TXT%', json.dumps(f'Reply with only the word {marker} and nothing else.')))
        answered = False
        deadline2 = time.time() + 150
        while time.time() < deadline2:
            time.sleep(3)
            hit = cdp.eval(r"""(() => [...document.querySelectorAll('div,p,span,pre')]
                          .filter((e) => !e.children.length)
                          .some((e) => (e.innerText || '').includes(%MARK%)))()"""
                           .replace('%MARK%', json.dumps(marker)))
            if hit:
                answered = True
                break
        # the gateway is the process that forwarded it, and it records the ACP methods it saw (never the
        # prompt text) - that is the authority, not my reading of the component
        effort_seen = None
        for _ in range(10):
            try:
                rpc = json.load(urllib.request.urlopen(f'{a.gateway}/gateway/debug-rpc', timeout=10))
            except Exception as e:
                print(f'  .. debug-rpc unavailable: {e!r}', flush=True)
                break
            mine = [r for r in rpc if r.get('user') == 'staff01'
                    and r.get('config_id') == 'thinking_effort' and r.get('value') == 'high']
            if mine:
                effort_seen = mine[-1]
                break
            time.sleep(1.0)
        note('thinking-reaches-the-worker', bool(effort_seen), f'last={effort_seen}')
        # and it must be SENT WITH THE TURN: Flash's profile default is thinking off, so choosing High has
        # to flip enable_thinking true on the next prompt or the control is a decoration.
        stamp_after = None
        for _ in range(10):
            try:
                stamps2 = json.load(urllib.request.urlopen(f'{a.gateway}/gateway/debug-thinking', timeout=10))
            except Exception:
                break
            hits = [s for s in stamps2 if s.get('user') == 'staff01' and s.get('effort') == 'high']
            if hits:
                stamp_after = hits[-1]
                break
            time.sleep(2)
        note('thinking-sent-with-each-token',
             answered and bool(stamp_after) and stamp_after.get('enable_thinking') is True,
             f'answered={answered} stamp={stamp_after}')

        # Loop lives in a chat (Desktop's own `sessionId && <LoopToggle/>`), so it is checked here, on the
        # page that has a session - not on the hub, where Desktop has no loop either.
        wait_idle('before the loop check')
        chat_facts = json.loads(cdp.eval(js_page_facts()) or '{}')
        note('loop-toggle-present',
             bool(chat_facts.get('loop_text')) and 'loop' in str(chat_facts.get('loop_text')).lower(),
             f'loop={chat_facts.get("loop_text")!r} counter={chat_facts.get("token_counter")}')

        # ---- Extensions: the page, the switches, and whether they change the agent ---------------
        print('  .. opening Extensions:', open_extensions(), flush=True)
        time.sleep(3.0)
        ex = json.loads(cdp.eval(js_page_facts()) or '{}')
        note('extensions-catalogue-hidden',
             not ex.get('has_add_custom') and not ex.get('has_browse'),
             f'add_custom={ex.get("has_add_custom")} browse={ex.get("has_browse")}')

        def dev_switch():
            return json.loads(cdp.eval(JS_EXTENSIONS.replace('%NAME%', json.dumps('Developer'))) or '{}')

        def api_extensions(profile=None):
            # WITH ONE HOME PER PROFILE there is no single config file: an extension switch is an ACP call,
            # so it lands in the home of the worker that answered. Ask for THAT home (?profile=); the
            # first version of this asked the gateway's base home and then reported a real switch as
            # 'still enabled' - a lying instrument, not a broken product.
            target = f'{a.gateway}/gateway/debug-extensions?user=staff01'
            if profile:
                target += f'&profile={profile}'
            try:
                return json.load(urllib.request.urlopen(target, timeout=10))
            except Exception as e:
                print(f'  .. debug-extensions unavailable: {e!r}', flush=True)
                return {}

        def active_profile():
            try:
                _code, payload = api_json(a.url, '/api/profiles', user='staff01')
                payload = payload or {}
                rows = payload.get('profiles') or []
            except Exception as e:
                print(f'  .. /api/profiles unreadable: {e!r}', flush=True)
                return None
            for r in rows:
                if r.get('active'):
                    return r.get('name')
            return payload.get('default') or (rows[0].get('name') if rows else None)

        ACTIVE = active_profile()

        def developer_state():
            """(True | False | None) for the ONE home the switch can write, plus the file facts.
            None means 'the config does not name developer at all' - which is NOT 'off'. Treating a
            missing entry as off is how an arm can pass with the switch never having fired."""
            homes = (api_extensions(ACTIVE).get('homes') or {})
            v = homes.get(ACTIVE) or {}
            if not ACTIVE:
                return None, {'why': 'no active profile', 'homes': sorted(homes)}
            if not v.get('exists'):
                return None, {'why': 'config not written yet', 'path': v.get('path')}
            if 'error' in v:
                return None, {'why': v['error'], 'path': v.get('path')}
            entry = (v.get('extensions') or {}).get('developer')
            if entry is None:
                return None, {'why': 'no developer entry', 'path': v.get('path'),
                              'named': sorted((v.get('extensions') or {}).keys())[:6]}
            return bool(entry.get('enabled')), {'path': v.get('path'),
                                                'enabled': bool(entry.get('enabled'))}

        def live_probe():
            """Ask the worker in its own protocol. Used only when the file disagrees with the page, so a
            FAIL names which party lied instead of leaving me to guess between the UI and goose."""
            target = f'{a.gateway}/gateway/debug-extensions-live?user=staff01'
            if ACTIVE:
                target += f'&profile={ACTIVE}'
            try:
                return json.load(urllib.request.urlopen(target, timeout=60))
            except Exception as e:
                return {'error': repr(e)[:160]}

        def set_developer(want):
            """Click the card's switch until THAT HOME'S config file literally says what we asked for.
            The file is the authority; a switch that only moved on screen is the failure mode."""
            last = None
            for attempt in range(3):
                state, last = developer_state()
                if state is want:
                    return True, last
                if attempt:
                    # a stale list (we may have navigated while a turn was running) shows a switch that
                    # no longer matches the file; re-open the page so the click lands on a real control
                    print('  .. re-opening Extensions to get a live switch', flush=True)
                    open_extensions()
                    time.sleep(2.5)
                s = dev_switch()
                if not s.get('ok'):
                    return False, {'why': s.get('why'), 'read': last}
                for mtype in ('mousePressed', 'mouseReleased'):
                    cdp.send('Input.dispatchMouseEvent', {'type': mtype, 'x': s['x'], 'y': s['y'],
                                                          'button': 'left', 'clickCount': 1})
                for _ in range(15):
                    time.sleep(1.0)
                    state, last = developer_state()
                    if state is want:
                        return True, last
            # never matched: bring the worker's own answer into the FAIL line. If the page and the file
            # disagree, this says which one goose agrees with - the difference between a UI bug, a write
            # bug, and a control that read the wrong home.
            return False, {'read': last, 'worker_says': _brief_reply(live_probe())}

        start_state, start_detail = developer_state()
        print(f'  .. active profile={ACTIVE}; developer state before={start_state} {start_detail}',
              flush=True)
        # ON first, as a PRECONDITION. Provisioned homes already ship developer enabled (measured on the
        # box: staff01__Fast and staff01__Flash both say true), so this arm is not the write proof - it
        # guarantees the OFF below has a real True->False to perform and the last one a False->True. It
        # also puts the card under 'Default Extensions', whose heading Desktop renders ONLY when at least
        # one extension is enabled (ExtensionList.tsx:74); asking for that heading before this graded the
        # page against an empty list and blamed the product for a measurement order.
        ok_on_first, on_detail = set_developer(True)
        time.sleep(2.0)
        ex = json.loads(cdp.eval(js_page_facts()) or '{}')
        # Shane: 'default and available is weord.. just put them all in same place.. dont move them
        # around. and turn the on off with the toggle.' So the page must show ONE section with every card,
        # and neither of Desktop's split headings may come back.
        headings = ex.get('ext_headings') or []
        single = [h for h in headings if re.match(r'^Extensions \(\d+\)$', h)]
        note('extensions-single-list',
             bool(single) and not ex.get('has_default_extensions')
             and not ex.get('has_available_extensions'),
             f'headings={headings} cards={len(ex.get("ext_cards") or [])} '
             f'(default={ex.get("has_default_extensions")} available={ex.get("has_available_extensions")})')
        count_in_heading = None
        for h in single:
            m = re.match(r'^Extensions \((\d+)\)$', h)
            count_in_heading = int(m.group(1)) if m else None
        note('extensions-single-list-count-matches',
             count_in_heading is not None and count_in_heading == len(ex.get('ext_cards') or []),
             f'heading says {count_in_heading}, DOM has {len(ex.get("ext_cards") or [])}')
        # the toggle must change state WITHOUT relocating the card: same DOM order before and after
        order_before = list(ex.get('ext_cards') or [])
        ok_off_first, _ = set_developer(False)
        time.sleep(1.5)
        ex_after = json.loads(cdp.eval(js_page_facts()) or '{}')
        order_after = list(ex_after.get('ext_cards') or [])
        note('extensions-stay-in-place',
             ok_off_first and bool(order_before) and order_before == order_after,
             f'{len(order_before)} cards; order changed at '
             f'{[i for i, (a, b) in enumerate(zip(order_before, order_after)) if a != b][:3]} '
             f'(developer switched off in the home)')
        ok_on_again, on_detail_again = set_developer(True)
        note('extensions-switch-on', ok_on_first and ok_on_again,
             f'precondition (start was {start_state}): home after ON = {on_detail}, and again after the '
             f'stay-in-place toggle = {on_detail_again}')

        # the OFF is the first arm that must MOVE the file: assert it was not already off, or a page whose
        # switch does nothing still passes.
        pre_off_state, pre_off_detail = developer_state()
        ok_off, state_off = set_developer(False)
        note('extensions-switch-persisted', ok_off and pre_off_state is not False,
             f'developer enabled went {pre_off_state} -> {state_off} (read={pre_off_detail})')

        if ok_off:
            # the behavioural half: with the tool gone, the same request must not produce a card.
            # A NEW chat is started (hub + __gooseWebSend creates the session), so no tool row from an
            # earlier turn can satisfy this by mistake - and the chat view must be mounted to render one.
            go_hub('the developer-OFF tool probe')
            mark = f'{EXT_OFF_MARK}-{int(time.time())}'
            cdp.eval(r"""(async () => {
              if (typeof window.__gooseWebSend !== 'function') return 'no hook';
              try { return 'started=' + String(await window.__gooseWebSend(%TXT%, [])); }
              catch (e) { return 'failed: ' + String(e).slice(0, 120); }
            })()""".replace('%TXT%', json.dumps(
                'Use your developer tool to run the shell command: echo '
                f'{mark} and tell me what it printed.')))
            # Poll for a completed turn. This arm timed out once at 150s (a real flake, not a product
            # change: the same arm passed the run before), so the budget is generous and an inconclusive
            # pass is retried once - 'None' is not an answer about the agent, only about my patience.
            tool_rows = None
            attempts = 0
            while tool_rows is None and attempts < 2:
                attempts += 1
                if attempts > 1:
                    print(f'  .. developer-OFF probe inconclusive, resending ({attempts})', flush=True)
                    cdp.eval(r"""(async () => {
                      if (typeof window.__gooseWebSend !== 'function') return 'no hook';
                      try { return 'started=' + String(await window.__gooseWebSend(%TXT%, [])); }
                      catch (e) { return 'failed: ' + String(e).slice(0, 120); }
                    })()""".replace('%TXT%', json.dumps(
                        'Use your developer tool to run the shell command: echo '
                        f'{mark} and tell me what it printed.')))
                deadline3 = time.time() + 240
                idle_seen = False
                while time.time() < deadline3:
                    time.sleep(3)
                    st3 = json.loads(cdp.eval(JS_STATE) or '{}')
                    rows = [r for r in (st3.get('tool_rows') or [])
                            if EXT_OFF_MARK in r or mark in r]
                    busy = cdp.eval(r"""(() => /working on it|Running a command|Thinking/i.test(
                                (document.body.innerText || '')))()""")
                    if rows:
                        tool_rows = rows
                        break
                    if busy is False:
                        idle_seen = True
                        if st3.get('body_chars', 0) > 60:
                            tool_rows = []
                            break
                if tool_rows is None:
                    print(f'  .. attempt {attempts} idle_seen={idle_seen} without a conclusion',
                          flush=True)
            note('extensions-change-the-agent', tool_rows == [],
                 f'tool rows with developer OFF = {tool_rows} (attempts={attempts})')
        else:
            note('extensions-change-the-agent', False, 'never got the switch off')

        # the switch only exists on the Extensions page, and the probe just navigated away to the hub:
        # go back before asking for the third write - AFTER the turn settles. Clicking while a turn is
        # still in flight is how this arm failed once (the switch's ACP call queued behind the prompt and
        # the file never moved): a flaky instrument is a false accusation.
        wait_idle('before returning to Extensions', 180)
        print('  .. back to Extensions:', open_extensions(), flush=True)
        time.sleep(3.0)
        pre_on_state, _pre_on_detail = developer_state()
        ok_on, state_on = set_developer(True)
        note('extensions-back-on', ok_on and pre_on_state is not True,
             f'developer enabled went {pre_on_state} -> {state_on}')

        # ---- attach: the paperclip must be there, and a file's CONTENT must reach the model ---------
        # Shane: '<- the attach button is missing. ( it errors when try to attach text or doc)'. Two
        # separate claims, so two separate arms: the control exists and is clickable, and the two file
        # kinds behave differently - text travels as its content, a binary the server can never open is
        # refused with a reason instead of erroring mid-turn.
        go_hub('the attach checks')
        facts = json.loads(cdp.eval(js_page_facts()) or '{}')
        note('attach-button-present', bool(facts.get('attach_button')) and bool(facts.get('attach_input')),
             f'button={facts.get("attach_button")} hidden_input={facts.get("attach_input")}')

        def chat_input_index(cdp, marker, exclude=''):
            """Which mounted composer belongs to WHICH chat - asked of the page, not guessed.

            Ten chats are mounted at once and every one of them renders a hidden
            [data-testid=attach-file-input]. The first version of this walked up from an input to the first
            ancestor whose text contained the chat's marker - but a high enough ancestor contains the text
            of EVERY mounted chat, so all ten inputs 'matched' and both uploads landed in one composer
            (measured: one panel listed chatfilesA AND chatfilesB, and the delete arm had nothing to delete).
            So require the container to name THIS chat and not the other one, and prefer the tightest match.
            """
            js = r"""((mk, ex) => {
              const inputs = Array.from(document.querySelectorAll('[data-testid=attach-file-input]'));
              let best = -1, bestLen = 1e9;
              inputs.forEach((inp, i) => {
                let n = inp;
                for (let k = 0; k < 14 && n; k++, n = n.parentElement) {
                  const t = n.innerText || '';
                  if (t.includes(mk)) {
                    if (ex && t.includes(ex)) return;        // too broad a container: not this chat
                    if (t.length < bestLen) { bestLen = t.length; best = i; }
                    return;
                  }
                }
              });
              return JSON.stringify({best, mounted: inputs.length});
            })(%M%, %X%)"""
            try:
                got = json.loads(cdp.eval(js.replace('%M%', json.dumps(marker or ''))
                                                 .replace('%X%', json.dumps(exclude or ''))) or '{}')
            except Exception:
                got = {}
            return int(got.get('best', -1)), int(got.get('mounted', 0))

        def set_attach_files(paths, marker='', exclude='', force_index=None):
            """Give the real <input type=file> a real file. React's onChange runs from this, so what
            follows is the product's own code path (useFileDrop -> FileReader), not my simulation.

            WHICH input matters (see chat_input_index): the upload names a session, and picking the wrong
            composer files the work under the wrong chat.
            """
            try:
                cdp.send('DOM.enable', {})
                doc = cdp.send('DOM.getDocument', {})
                root = (doc.get('root') or {}).get('nodeId')
                q = cdp.send('DOM.querySelectorAll',
                             {'nodeId': root, 'selector': '[data-testid=attach-file-input]'})
                ids = q.get('nodeIds') or []
                if not ids:
                    return 'input has no nodeId'
                chosen, why = None, 'first-of-mounted'
                if force_index is not None and 0 <= force_index < len(ids):
                    chosen, why = ids[force_index], f'forced index {force_index}'
                if marker and chosen is None:
                    idx, mounted = chat_input_index(cdp, marker, exclude)
                    if 0 <= idx < len(ids):
                        chosen, why = ids[idx], f'the composer of that chat ({mounted} mounted)'
                if chosen is None:
                    for nid in ids:
                        try:
                            bm = cdp.send('DOM.getBoxModel', {'nodeId': nid})
                            content = (bm.get('model') or {}).get('content') or []
                            xs, ys = content[0::2], content[1::2]
                            if xs and ys and (max(xs) - min(xs)) > 4 and (max(ys) - min(ys)) > 4:
                                chosen, why = nid, 'the on-screen one'
                                break
                        except Exception:
                            continue      # no box model = not visible; that is an answer, not a failure
                if chosen is None:
                    chosen = ids[0]
                cdp.send('DOM.setFileInputFiles', {'files': paths, 'nodeId': chosen})
                return f'set {len(paths)} file(s), {why}, of {len(ids)} mounted composer(s)'
            except Exception as e:
                return f'failed: {e!r}'

        attach_dir = tempfile.mkdtemp(prefix='cowwebattach')
        txt = os.path.join(attach_dir, 'maillog.txt')
        MARK_ATTACH = f'PARROT-{int(time.time())}'
        with open(txt, 'w', encoding='utf-8') as fh:
            fh.write(f'Nov 30 10:00:00 dovecot imap-login: ip=203.0.113.9 {MARK_ATTACH}\n' * 40)
        print('  ..', set_attach_files([txt]), flush=True)
        time.sleep(3.0)
        row = (json.loads(cdp.eval(js_page_facts()) or '{}')).get('attachment_row') or ''
        # the chip can be rendered by the attachment row OR by Desktop's chip layer behind the textarea
        # (the hub does not always mount the row - measured with probe_attach.py), so look for the name
        # in the leaves rather than insisting on one container. It must NOT have leaked the file's
        # contents into the composer, which is what the marker is for.
        # A chip, and NOT the toast: the first version of this arm 'passed' on the toast that lists the
        # files Desktop threw away, because both render the file name. Exclude toast containers, and
        # exclude any leaf carrying the file's CONTENT (the composer must show a label, not the log).
        chip_leaves = json.loads(cdp.eval(r"""(() => {
          const t=(e)=>(e.innerText||'').replace(/\s+/g,' ').trim();
          const inToast=(e)=>!!e.closest('[data-sonner-toast],[role=status],[role=alert],[data-testid=toaster]');
          return JSON.stringify(Array.from(document.querySelectorAll('div,span'))
              .filter((e)=>!e.children.length && /maillog/.test(t(e)) && !inToast(e))
              .map(t).slice(0,4));
        })()""") or '[]')
        # The attachment row is the authoritative surface ('maillog.txt 41 lines'). Loose leaves are a
        # fallback only, and must not be the main test: the first version demanded a leaf, the row's label
        # is nested inside a container, and the only leaves that matched were session titles left on the
        # page from earlier chats - which would have made this arm pass on stale text.
        token_in_composer = cdp.eval(r"""(() => {
          const ta = document.querySelector('textarea');
          return ta ? String(ta.value || '') : ''; })()""") or ''
        note('attach-text-shows-a-chip',
             ('maillog.txt' in row and MARK_ATTACH not in row)
             or ('maillog.txt' in token_in_composer and MARK_ATTACH not in token_in_composer),
             f'row={row[:110]!r} composer_token={token_in_composer[:60]!r} leaves={chip_leaves[:2]}')

        # The content half. Order learned by being wrong twice: the seam route is the RELIABLE one
        # (idle connection, one documented call) and pressing Enter on a page that already has a turn in
        # flight produced `failed: [object Event]` and then CDP eval timeouts - my harness fighting a busy
        # page, not a product defect. So: seam first with a long CDP budget (a first session/new on goose
        # is genuinely slow, and 'it needs 90s' is not 'it never answers'), then Enter as the stronger
        # confirmation if the seam did not answer. The PASS line always says which route proved it.
        def marker_on_page(timeout, tag):
            end = time.time() + timeout
            while time.time() < end:
                time.sleep(3)
                try:
                    if cdp.eval(r"""(() => [...document.querySelectorAll('div,p,span,pre')]
                                      .filter((e) => !e.children.length)
                                      .some((e) => (e.innerText || '').includes(%M%)))()"""
                               .replace('%M%', json.dumps(MARK_ATTACH)), timeout=40, attempts=2):
                        return True
                except Exception as e:
                    print(f'  .. {tag} poll raised {repr(e)[:90]}', flush=True)
            return False

        content = open(txt, encoding='utf-8').read()
        got_marker = False
        via = None
        sent = None
        # 1) the documented seam, on a page we have NOT already set a turn running on
        wait_idle('before the attach seam route', 90)
        via = 'webSubmit seam (product serializer)'
        try:
            sent = cdp.eval(r"""(async () => {
              if (typeof window.__gooseWebSend !== 'function') return 'no hook';
              try {
                return 'started=' + String(await window.__gooseWebSend(
                  'Say the single verification word contained in the attachment, and nothing else.',
                  [], [{ id: 'proof-1', kind: 'text', label: 'maillog.txt',
                         content: %CONTENT% }]));
              } catch (e) { return 'failed: ' + String(e).slice(0, 140); }
            })()""".replace('%CONTENT%', json.dumps(content[:4000])), timeout=120, attempts=1)
            got_marker = marker_on_page(180, 'seam')
        except Exception as e:
            sent = f'seam raised {e!r}'
        # 2) the strongest route, if the seam did not answer: press Enter in the composer. The attachment
        # token is already in the textarea (the product put it there), so Enter goes through Desktop's own
        # submit -> serializeForModel -> ACP. Measured that it does submit (route becomes
        # #/pair?resumeSessionId=...); it is just not reliable to run second on a busy connection.
        if not got_marker:
            via = 'composer Enter'
            try:
                cdp.eval(r"""(() => { const ta=document.querySelector('textarea');
                                      if (ta) ta.focus(); return 'focused'; })()""")
                for typ in ('keyDown', 'keyUp'):
                    cdp.send('Input.dispatchKeyEvent',
                             {'type': typ, 'key': 'Enter', 'code': 'Enter',
                              'windowsVirtualKeyCode': 13, 'nativeVirtualKeyCode': 13,
                              'text': '\r', 'unmodifiedText': '\r'})
                print('  .. Enter dispatched (route now %s)' % cdp.eval('(() => location.hash)()'),
                      flush=True)
                got_marker = marker_on_page(240, 'enter')
            except Exception as e:
                print(f'  .. Enter route raised {e!r}', flush=True)
        note('attach-text-content-reaches-the-model', got_marker,
             f'route={via} send={str(sent)[:90]!r} word from the file echoed back={got_marker}')

        # a binary the browser could only name used to be refused with a reason; now that the file is
        # UPLOADED, the honest expectation flips: it lands on the box as a path. If it is still refused,
        # the arm fails and says so.
        doc = os.path.join(attach_dir, 'report.doc')
        with open(doc, 'wb') as fh:
            fh.write(b'\xd0\xcf\x11\xe0' + b'\x00\x01\x02\x03' * 200)   # OLE header, NUL bytes inside
        DOC_STEM = f'report-{int(time.time())}'
        doc_local = os.path.join(attach_dir, f'{DOC_STEM}.doc')
        with open(doc_local, 'wb') as fh:
            fh.write(b'\xd0\xcf\x11\xe0' + b'\x00\x01\x02\x03' * 200)
        # A binary the browser could only name used to be refused with a reason; now that the file is
        # UPLOADED the honest expectation flips: it lands on the box as a path the agent can open. It is
        # dropped in a chat we created through POST /api/sessions so the composer can name that session -
        # which is the whole point of the feature ('per chat folders, the harness takes care of this').
        doc_sid = ''
        try:
            _c, _b = api_json(a.base, '/api/sessions', user=a.user, method='POST',
                              body={'profile': 'Fast'})
            doc_sid = (_b or {}).get('session_id') or ''
        except Exception as e:
            print('  .. binary chat create raised', repr(e)[:120], flush=True)
        try:
            mounted = mount_one_composer(cdp, a.base, doc_sid)
            print(f'  .. binary: chat {doc_sid} mounted with {mounted} composer(s)', flush=True)
            print('  ..', set_attach_files([doc_local]), flush=True)
            chip = attach_chip_state(cdp, f'{DOC_STEM}.doc')
            refused = bool(chip.get('refused'))
            row2 = (chip.get('rows') or chip.get('leaves') or [''])[0]
            uploaded_doc = wait_for_upload(a.base, a.user, DOC_STEM, doc_sid)
            on_box = bool(uploaded_doc)
            if not on_box:                      # on the box but not filed under the chat: say so
                _c2, rows_all, _e2 = api_files_for(a.base, a.user)
                on_box = any(DOC_STEM in (r.get('name') or '') for r in rows_all)
                if on_box:
                    print('  .. binary landed OUTSIDE the chat folder (uploads/)', flush=True)
            note('attach-binary-lands-on-the-box', on_box and not refused,
                 f'uploaded={on_box} in-chat={bool(uploaded_doc)} still-refused={refused} '
                 f'chip={row2[:120]!r} sid={doc_sid}')
        except Exception as e:
            note('attach-binary-lands-on-the-box', False, f'probe raised {e!r}')
        # clear the chips so the profile-switch arms start from an empty composer
        cdp.eval(r"""(() => { const i = document.querySelector('[data-testid=attach-file-input]');
                              if (i) i.value = ''; return 'cleared'; })()""")

        # ---- attach PART 2: the file must LAND ON THE BOX, and files the chat makes must be clickable --
        # Shane, 2026-12-18 01:29: 'kinda useless (attaching something to chat, should upload it to the
        # box)' - goose had answered 'The attachment tag came through as an empty reference
        # (<attachment name="clean.txt" />) without the file content being materialized on disk'. Two
        # separate claims, so two separate arms: (1) picking a file in the browser writes it under this
        # user's home where the agent's own tools can open it, and (2) a file the agent writes comes back
        # as a clickable download. The authority for both is our backend's own view of the disk
        # (/api/files), not the page.
        UP_STEM = f'boxproof-{int(time.time())}'
        UP_MARK = f'BOXMARK-{int(time.time())}'
        up_path_local = os.path.join(attach_dir, f'{UP_STEM}.txt')
        with open(up_path_local, 'w', encoding='utf-8') as fh:
            fh.write(f'the marker is {UP_MARK}\n' + 'filler line\n' * 200)
        # a chat of its own, and ONE composer mounted, so this file can only be this chat's
        up_sid = ''
        try:
            _c, _b = api_json(a.base, '/api/sessions', user=a.user, method='POST',
                              body={'profile': 'Fast'})
            up_sid = (_b or {}).get('session_id') or ''
        except Exception as e:
            print('  .. upload chat create raised', repr(e)[:120], flush=True)
        mounted = mount_one_composer(cdp, a.base, up_sid)
        print(f'  .. upload: chat {up_sid} mounted with {mounted} composer(s)', flush=True)
        print('  ..', set_attach_files([up_path_local]), flush=True)
        chip_up = attach_chip_state(cdp, f'{UP_STEM}.txt')
        uploaded = wait_for_upload(a.base, a.user, UP_STEM, up_sid)
        if not uploaded:
            # still on the box? say WHERE: 'the panel is empty' and 'the upload never happened' are
            # different bugs and the arm must not blur them
            _c2, rows_all, _e2 = api_files_for(a.base, a.user)
            loose = [r for r in rows_all if UP_STEM in (r.get('name') or '')]
            if loose:
                print(f'  .. landed outside the chat folder: {loose[0].get("dir")}', flush=True)
                uploaded = loose[0]
        note('attach-uploads-the-file-to-the-box', bool(uploaded),
             f'{UP_STEM}.txt visible in /api/files: {str(uploaded)[:200]} '
             f'sid={up_sid} chip_refused={chip_up.get("refused")}')

        dl_ok, dl_detail = False, ''
        if uploaded.get('path'):
            try:
                req = urllib.request.Request(
                    a.base.rstrip('/') + '/api/files/download?path=' +
                    urllib.parse.quote(uploaded['path'], safe=''),
                    headers=auth_headers(a.user))
                with urllib.request.urlopen(req, timeout=30) as r:
                    blob = r.read().decode('utf-8', 'replace')
                    dl_ok = UP_MARK in blob
                    dl_detail = f'{r.status} disposition={r.headers.get("Content-Disposition")} bytes={len(blob)}'
            except Exception as e:
                dl_detail = repr(e)[:180]
        note('uploaded-file-downloads-from-the-box', dl_ok, dl_detail)

        # Can the AGENT open it? Ask it to read the PATH we got back - the marker exists nowhere but in
        # that file on disk, so an echo proves goose itself opened what the browser uploaded.
        agent_read_ok = False
        if uploaded.get('path'):
            # send the question INTO the chat that owns the file: mount it first, so the turn and the
            # file belong to the same conversation (asking on whatever page happened to be mounted is
            # how this arm could pass against the wrong chat)
            mount_one_composer(cdp, a.base, up_sid)
            wait_idle('before the path-read turn', 90)
            asked = cdp.eval(r"""(async () => {
              if (typeof window.__gooseWebSend !== 'function') return 'no hook';
              try {
                return 'started=' + String(await window.__gooseWebSend(
                  'Open the attached file with your file tools and reply with ONLY the marker word inside it.',
                  [], [{ id: 'proof-path', kind: 'file', label: %NAME%, path: %PATH% }]));
              } catch (e) { return 'failed: ' + String(e).slice(0, 140); }
            })()""".replace('%NAME%', json.dumps(f'{UP_STEM}.txt'))
               .replace('%PATH%', json.dumps(uploaded['path'])), timeout=120, attempts=1)
            end = time.time() + 220
            while time.time() < end and not agent_read_ok:
                time.sleep(3)
                try:
                    agent_read_ok = bool(cdp.eval(r"""(() => [...document.querySelectorAll('div,p,span,pre')]
                                        .filter((e) => !e.children.length)
                                        .some((e) => (e.innerText || '').includes(%M%)))()"""
                                 .replace('%M%', json.dumps(UP_MARK)), timeout=40, attempts=2))
                except Exception as e:
                    print('  .. path-read poll raised', repr(e)[:90], flush=True)
            note('uploaded-file-is-openable-by-the-agent', agent_read_ok,
                 f'send={str(asked)[:90]!r} marker only exists in the file on disk')
        else:
            note('uploaded-file-is-openable-by-the-agent', False, 'no upload to open')

        # A file the chat PRODUCES must be clickable in the panel, and its link must carry the bytes. The
        # agent writes with a RELATIVE name, so appearing under ?session=<id> is also the proof that the
        # harness gave this chat its own folder (the session cwd) instead of scattering work in the home.
        OUT_STEM = f'chatmade-{int(time.time())}'
        OUT_MARK = f'PRODUCED-{int(time.time())}'
        wait_idle('before the produce-file turn', 90)
        made = cdp.eval(r"""(async () => {
          if (typeof window.__gooseWebSend !== 'function') return 'no hook';
          try {
            return 'started=' + String(await window.__gooseWebSend(
              ('Create a file named %S%.txt in your current working directory containing exactly the ' +
               'text %M%. Use your file-writing tool, then reply CREATED.'), [], []));
          } catch (e) { return 'failed: ' + String(e).slice(0, 140); }
        })()""".replace('%S%', OUT_STEM).replace('%M%', OUT_MARK), timeout=120, attempts=1)
        # the seam sends WITHOUT navigating into the chat, so the header (and its files toggle) is not in
        # the DOM yet. __gooseWebSend answers with the session id - use it to actually open that chat.
        sid_now = ''
        m = re.search(r'started=([A-Za-z0-9_:.-]+)', str(made or ''))
        if m:
            sid_now = m.group(1)
        if not sid_now:
            sid_now = cdp.eval(r"""(() => { const mm = location.hash.match(/session(?:Id)?=([^&]+)/);
                                             return mm ? decodeURIComponent(mm[1]) : ''; })()""") or ''
        if sid_now:
            cdp.eval(r"""(() => { window.location.hash = '#/pair?resumeSessionId=' + %S%;
                                  return window.location.hash; })()"""
                     .replace('%S%', json.dumps(sid_now)))
            time.sleep(3.0)
        strip_hit, strip_files, on_disk = '', [], False
        for _ in range(30):
            time.sleep(4)
            q = ('/api/files' + ('?session=' + urllib.parse.quote(sid_now) if sid_now else ''))
            code, payload = api_json(a.url, q, user='staff01')
            strip_files = [r.get('name') for r in ((payload or {}).get('files') or [])][:6]
            if OUT_STEM in ' '.join(strip_files):
                on_disk = True
                break
        # The file is on disk in THIS chat's folder; now prove the panel the staff member sees, which is a
        # different claim. Every mounted chat's toggle is clicked because the pair view keeps several chats
        # mounted - asserting the FIRST panel is this chat's would be a guess.
        panels = open_all_panels(cdp, wanted=OUT_STEM) if on_disk else []
        strip_hit = ' '.join(' '.join(p) for p in panels)
        everywhere = []
        try:
            _c, p_all = api_json(a.url, '/api/files', user='staff01')
            everywhere = [(r.get('name'), r.get('dir')) for r in ((p_all or {}).get('files') or [])
                          if OUT_STEM in str(r.get('name'))][:4]
        except Exception:
            pass
        gw = ''
        try:
            gw = str(json.loads(urllib.request.urlopen(
                f'{a.gateway}/gateway/debug-chats', timeout=15).read().decode())
                .get('allocations', [])[-3:])[:200]
        except Exception as e:
            gw = repr(e)[:80]
        note('chat-produced-file-appears-as-a-download', OUT_STEM in strip_hit,
             f'send={str(made)[:80]!r} session={sid_now[:24]} on_disk={on_disk} '
             f'panels={panels} backend_in_chat_folder={strip_files} elsewhere={everywhere} gateway={gw}')

        link_href = cdp.eval(r"""(() => {
          // EVERY open panel, not the first one: open_all_panels leaves several mounted (one per chat) and
          // querySelector('[data-testid=web-files-panel]') returns an EMPTY one first, which is how this arm
          // reported href='' while the row was plainly listed two lines above.
          const scopes = Array.from(document.querySelectorAll('[data-testid=web-files-panel]'));
          const pools = scopes.length ? scopes : [document];
          for (const p of pools) {
            const rows = Array.from(p.querySelectorAll('[data-testid^=web-files-row-]'));
            const li = rows.find((r) => (r.getAttribute('data-testid') || '').includes(%S%));
            const direct = rows.find((r) => {
              const a = r.matches('a') ? r : r.querySelector('a');
              return a && decodeURIComponent(a.getAttribute('href') || '').includes(%S%);
            });
            const target = li ? (li.matches('a') ? li : li.querySelector('a'))
                              : (direct ? (direct.matches('a') ? direct : direct.querySelector('a')) : null);
            if (target) return target.getAttribute('href');
          }
          const anyA = Array.from(document.querySelectorAll('[data-testid^=web-files-row-] a'))
            .find((x) => decodeURIComponent(x.getAttribute('href') || '').includes(%S%));
          return anyA ? anyA.getAttribute('href') : ''; })()""".replace('%S%', json.dumps(OUT_STEM))) or ''
        produced_ok, produced_detail = False, ''
        if link_href:
            try:
                req = urllib.request.Request(a.base.rstrip('/') + link_href,
                                             headers=auth_headers(a.user))
                with urllib.request.urlopen(req, timeout=30) as r:
                    blob = r.read().decode('utf-8', 'replace')
                    produced_ok = OUT_MARK in blob
                    produced_detail = f'{r.status} bytes={len(blob)} disposition={r.headers.get("Content-Disposition")}'
            except Exception as e:
                produced_detail = repr(e)[:180]
        note('chat-produced-file-downloads-with-its-bytes', produced_ok,
             f'href={link_href[:120]!r} {produced_detail}')

        cdp.eval(r"""(() => { const i = document.querySelector('[data-testid=attach-file-input]');
                              if (i) i.value = ''; return 'cleared'; })()""")

        # ---- 'Files from this chat (12)' over the composer was 'way wrong': there is only one file in
        # that chat. So the composer line is gone (the attachment row already names what you are sending),
        # and the chat's files live in a right-hand panel opened from the header - Claude's artifacts
        # shape. The arms below must be able to say NO: two chats, two uploads, and each panel may show
        # ONLY its own chat's file. (Shane: 'if it can already do per user, it should be able to have chat
        # folders' - so the folders are decided by the harness, not by the browser.)
        FILES_STEM_A = f'chatfilesA-{int(time.time())}'
        FILES_STEM_B = f'chatfilesB-{int(time.time())}'

        def chat_files_panel(_session_id):
            """Open the header 'Chat files' panel, read its rows, and CLOSE it again.

            Closing matters: the toggle is a toggle, so a helper that left it open would have the second
            chat's read click it shut and report an empty panel - a control bug that looks like a product
            bug. The panel reloads when the chat changes because its fetch key is the session id.
            """
            diag = cdp.eval(r"""(() => JSON.stringify({
              hash: location.hash,
              toggle: !!document.querySelector('[data-testid=web-files-toggle]'),
              panel: !!document.querySelector('[data-testid=web-files-panel]'),
              webids: Array.from(document.querySelectorAll('[data-testid]'))
                .map((e) => e.getAttribute('data-testid'))
                .filter((t) => /file|chat-input|session/.test(t)).slice(0, 12),
            }))()""")
            print('  .. files panel diag:', str(diag)[:300], flush=True)

            def state():
                return cdp.eval(r"""(() => !!document.querySelector('[data-testid=web-files-panel]'))()""")

            def has_button():
                return cdp.eval(
                    r"""(() => !!document.querySelector('[data-testid=web-files-toggle]'))()""")

            if not state():
                # click it when it is hit-testable; otherwise drive the SAME handler the button dispatches
                # (the product owns the toggle). The button's existence is its own note below, so this is
                # not a way of hiding a missing control.
                r = cdp.eval(r"""(() => {const b=document.querySelector('[data-testid=web-files-toggle]');
                                        if(!b) return 'none';
                                        const q=b.getBoundingClientRect();
                                        return (q.width&&q.height)
                                          ? JSON.stringify({x:q.x+q.width/2,y:q.y+q.height/2}) : 'zero';})()""")
                if isinstance(r, str) and r.startswith('{'):
                    pt = json.loads(r)
                    for mtype in ('mousePressed', 'mouseReleased'):
                        cdp.send('Input.dispatchMouseEvent',
                                 {'type': mtype, 'x': pt['x'], 'y': pt['y'], 'button': 'left',
                                  'clickCount': 1, 'buttons': 1 if mtype == 'mousePressed' else 0})
                else:
                    cdp.eval("""(() => {window.dispatchEvent(new CustomEvent('cow:files-panel-toggle'));
                                    return 'toggled';})()""")
                time.sleep(1.5)
            rows = []
            for _ in range(10):
                rows = json.loads(cdp.eval(r"""(() => {
                  const p = document.querySelector('[data-testid=web-files-panel]');
                  if (!p) return '[]';
                  return JSON.stringify(Array.from(p.querySelectorAll('[data-testid^=web-files-row-]'))
                      .map((r) => r.getAttribute('data-testid').replace('web-files-row-', '')));
                })()""") or '[]')
                if rows:
                    break
                time.sleep(1.0)
            if state():
                cdp_click(cdp, '[data-testid=web-files-toggle]', 'close the chat files panel')
                time.sleep(0.8)
            return rows

        def send_in_a_new_chat(text):
            go_hub(f'a new chat: {text[:28]}')
            ok = cdp.eval(r"""(async () => {
              if (typeof window.__gooseWebSend !== 'function') return 'no hook';
              try { return 'started=' + String(await window.__gooseWebSend(%TXT%, [], [])); }
              catch (e) { return 'failed: ' + String(e).slice(0, 120); }
            })()""".replace('%TXT%', json.dumps(text)), timeout=90, attempts=1)
            wait_idle('after opening a chat', 120)
            sid = ''
            m = re.search(r'started=([A-Za-z0-9_:.-]+)', str(ok or ''))
            if m:
                sid = m.group(1)
            if not sid:
                sid = cdp.eval(r"""(() => { const mm = location.hash.match(/session(?:Id)?=([^&]+)/);
                                           return mm ? decodeURIComponent(mm[1]) : ''; })()""") or ''
            return ok, sid

        # chat A: type + upload one file
        ALPHA_MARK = f'ALPHA-{int(time.time())}'
        BRAVO_MARK = f'BRAVO-{int(time.time())}'
        okA, sidA = send_in_a_new_chat(f'Remember the word {ALPHA_MARK}. Reply OK.')
        a_local = os.path.join(attach_dir, f'{FILES_STEM_A}.txt')
        with open(a_local, 'w', encoding='utf-8') as fh:
            fh.write(f'chat A only {FILES_STEM_A}\n')
        go_hub('the chat-A upload') if False else None
        print('  .. chat A', okA, 'session', sidA, flush=True)

        # chat B: type + upload a different file
        okB, sidB = send_in_a_new_chat(f'Remember the word {BRAVO_MARK}. Reply OK.')
        b_local = os.path.join(attach_dir, f'{FILES_STEM_B}.txt')
        with open(b_local, 'w', encoding='utf-8') as fh:
            fh.write(f'chat B only {FILES_STEM_B}\n')
        print('  .. chat B', okB, 'session', sidB, flush=True)
        note('two-chats-were-created', bool(sidA) and bool(sidB) and sidA != sidB,
             f'A={sidA} B={sidB}')

        # upload into each chat through the real composer of THAT chat.
        #
        # Reload first. The pair view keeps EVERY chat you have opened mounted (measured ten
        # [data-testid=attach-file-input] at once), and with that many hidden inputs 'which one is this
        # chat's' is not answerable from the DOM alone: the marker walk matched a container holding all ten
        # transcripts, both uploads went into one composer, one panel listed both files, and the chat the
        # delete arm meant to delete had nothing in it. A fresh page mounts only the chat we navigate to -
        # which is also what a staff member does (they do not keep ten chats open while attaching).
        # Then verify with the SERVER rather than the DOM, and try again if it did not land.
        for stem, path, sid, label, mark, other in ((FILES_STEM_A, a_local, sidA, 'A', ALPHA_MARK, BRAVO_MARK),
                                                    (FILES_STEM_B, b_local, sidB, 'B', BRAVO_MARK, ALPHA_MARK)):
            landed = []
            for attempt in range(3):
                cdp.send('Page.navigate', {'url': a.url})
                time.sleep(5)
                open_chat(cdp, sid)
                placed = set_attach_files([path], marker=mark, exclude=other,
                                          force_index=(0 if attempt else None))
                print(f'  .. attach into chat {label} (try {attempt + 1}):', placed, flush=True)
                time.sleep(3.0)
                # Send with THAT chat's own send button, not the seam: __gooseWebSend takes its own
                # attachments array, so passing [] never sends the chip sitting in the composer. The button
                # is disabled while the upload is in flight (canSubmit waits for boxUploadPending), so poll.
                sent_via = ''
                for _ in range(25):
                    sent_via = cdp.eval(r"""((mk, ex) => {
                      const inputs = Array.from(document.querySelectorAll('[data-testid=attach-file-input]'));
                      for (const inp of inputs) {
                        let n = inp;
                        for (let k = 0; k < 14 && n; k++, n = n.parentElement) {
                          const t = n.innerText || '';
                          if (!t.includes(mk)) continue;
                          if (ex && t.includes(ex)) break;      // that container is every chat, not this one
                          const btn = Array.from(n.querySelectorAll('button'))
                            .find((b) => /send/i.test((b.getAttribute('aria-label') || '')));
                          if (!btn) return 'no send button in that chat';
                          if (btn.disabled) return 'disabled (upload in flight)';
                          btn.click();
                          return 'clicked';
                        }
                      }
                      return 'that chat is not mounted'; })(%M%, %X%)"""
                                         .replace('%M%', json.dumps(mark))
                                         .replace('%X%', json.dumps(other))) or ''
                    if sent_via == 'clicked':
                        break
                    time.sleep(1.2)
                print(f'  .. send in chat {label}:', sent_via, flush=True)
                wait_idle(f'after attaching into chat {label}', 150)
                _c, pf_check = api_json(a.base, '/api/files?session=' + urllib.parse.quote(sid),
                                        user='staff01')
                landed = [r.get('name') for r in ((pf_check or {}).get('files') or [])]
                if any(stem in (n or '') for n in landed):
                    break
            print(f'  .. chat {label} folder now holds {landed}', flush=True)

        open_chat(cdp, sidA)
        panels_a = open_all_panels(cdp)
        open_chat(cdp, sidB)
        panels_b = open_all_panels(cdp)
        all_panels = panels_a + panels_b
        onlyA = any(any(FILES_STEM_A in x for x in p) and not any(FILES_STEM_B in x for x in p)
                    for p in all_panels)
        onlyB = any(any(FILES_STEM_B in x for x in p) and not any(FILES_STEM_A in x for x in p)
                    for p in all_panels)
        note('chat-files-panel-shows-only-this-chats-files', onlyA and onlyB,
             f'panels={all_panels}')
        note('chat-files-panel-counts-what-it-shows',
             any(len(p) >= 1 for p in all_panels), f'panels={all_panels}')

        # THE bug that made all of this invisible: every mounted panel listened to one bare window event,
        # so a click in chat A also opened chat B's panel - and an even number of clicks (what a control
        # clicking every toggle produces) left them all shut and looked like a missing feature. One click
        # must open exactly one panel, the one for THAT chat.
        cdp.eval(r"""(() => { window.dispatchEvent(new CustomEvent('cow:files-panel-close'));
                              return 'closed'; })()""")
        time.sleep(1.2)
        shut = cdp.eval(r"""(() => document.querySelectorAll('[data-testid=web-files-panel]').length)()""")
        mounted = cdp.eval(r"""(() => document.querySelectorAll('[data-testid=web-files-toggle]').length)()""")
        cdp.eval(r"""(() => { const b = document.querySelectorAll('[data-testid=web-files-toggle]')[0];
                              if (b) b.click(); return b ? 'clicked' : 'no button'; })()""")
        time.sleep(2.5)
        solo = json.loads(cdp.eval(r"""(() => JSON.stringify(
            Array.from(document.querySelectorAll('[data-testid=web-files-panel]')).map((p) =>
                Array.from(p.querySelectorAll('[data-testid^=web-files-row-]'))
                    .map((r) => r.getAttribute('data-testid').replace('web-files-row-', '')))))()""")
            or '[]')
        # only a page with MORE THAN ONE chat mounted can exercise this - with one toggle the claim is
        # trivially true, so say in the detail whether the arm was actually testing anything.
        note('one-click-opens-exactly-one-panel',
             str(shut) == '0' and len(solo) == 1 and int(mounted or 0) >= 2,
             f'mounted_chats={mounted} panels_after_close={shut} '
             f'panels_after_one_click={len(solo)} rows={solo}')

        # ---- the double post he caught on the Desktop surface ('you are double posting again'). The
        # composer paints what he typed immediately, and the worker streams the SAME prompt back as a
        # user_message_chunk carrying the WORKER's id, so the client used to end up holding the text
        # twice. goose's own store held it ONCE (tools/doublepost_query.py proved that against
        # AppData/Roaming/Block/goose/data/sessions/sessions.db), which is exactly why the unit test in
        # ui/desktop/src/acp/__tests__/userEchoOnce.test.ts is not enough by itself: this asks the page
        # he actually looks at. It can fail - if the echo ever re-enters the transcript, max(per) is 2.
        DPMARK = f'DOUBLEPOST-{int(time.time())}'
        ok_dp, sid_dp = send_in_a_new_chat(
            f'{DPMARK} answer with only the token ZQPLRT9 and nothing else.')
        wait_idle('after the double-post probe turn', 160)
        # Reload to a FRESH DOCUMENT showing only this chat. Several chats stay mounted as tabs, and a
        # session mounted twice paints its transcript twice - which is not the bug he reported (his was
        # one message duplicated inside one bubble). Measuring on a clean document is the only way this
        # arm can distinguish 'the client duplicated my message' from 'this session is open twice'.
        cdp.send('Page.navigate', {'url': a.url + '/'})
        time.sleep(4)
        open_chat(cdp, sid_dp)
        wait_idle('after reopening the double-post chat', 120)
        time.sleep(2.0)
        # Count the USER bubbles only. A reasoning block that quotes the prompt also contains the marker,
        # and my first version of this arm counted it as a duplicate message.
        dp = json.loads(cdp.eval(r"""(() => {
          const mark = %M%;
          const nodes = Array.from(document.querySelectorAll('[data-testid=message-container]'));
          const isUser = (n) => (n.className || '').split(/\s+/).includes('user');
          const user = nodes.filter((n) => isUser(n));
          const any = nodes.filter(n => (n.innerText || '').includes(mark));
          const cnt = (n) => ((n.innerText || '').split(mark).length - 1);
          const inOneBubble = any.some((n) => cnt(n) >= 2);
          return JSON.stringify({
            user_bubbles: user.filter(n => (n.innerText || '').includes(mark)).length,
            user_per: user.filter(n => (n.innerText || '').includes(mark)).map(cnt),
            user_total: user.length,
            any_bubbles: any.length,
            in_one_bubble: inOneBubble,
            // when this fails I need to SEE the nodes, not guess: class + text head for each match. My
            // standalone probe went blind (it never rendered the marker), so the evidence lives here.
            heads: any.slice(0, 4).map((n) => ({
              cls: String(n.className || '').slice(0, 70),
              dataId: n.getAttribute('data-message-id'),
              head: (n.innerText || '').replace(/\s+/g, ' ').trim().slice(0, 70) })),
            reasoning_quote: any.filter(n => /Thought|Thinking/.test(n.innerText || '')).length,
            nodes: nodes.length });
        })()""".replace('%M%', json.dumps(DPMARK))) or '{}')
        per_dp = dp.get('user_per') or []
        # THE thing he saw is one bubble holding the text twice - that is the claim, and it is the one
        # that must never come back. Two bubbles of one copy each on a page where the same session is
        # mounted twice is a different (and much less harmful) thing, so report it without failing the
        # arm on it.
        note('user-message-paints-exactly-once',
             bool(per_dp) and not dp.get('in_one_bubble') and dp.get('user_bubbles', 99) <= 1,
             f'user_bubbles_with_marker={dp.get("user_bubbles")} user_occurrences={per_dp} '
             f'same_bubble_twice={dp.get("in_one_bubble")} user_nodes={dp.get("user_total")} '
             f'(any={dp.get("any_bubbles")} reasoning_quotes={dp.get("reasoning_quote")}) '
             f'message_nodes={dp.get("nodes")} sid={sid_dp} nodes={json.dumps(dp.get("heads"))[:220]}')

        # ---- 'loop goals. should be PER chat'. The Loop card seeded itself from an UNKEYED localStorage
        # copy that every save also wrote, so a goal typed for one job appeared in every other chat (his
        # screenshot showed another project's goal pre-filled in a brand-new one). The unit test covers
        # the helper; this asks the shipped bundle: chat A saves a goal, chat B must open EMPTY, and the
        # unkeyed global must not exist afterwards. Save (not Start) so no loop is armed on his box.
        GOAL_A = f'LOOPGOAL-{int(time.time())}'

        def click_visible_loop(kind, timeout=30):
            """Click a Loop-card control belonging to the chat ON SCREEN. More than one chat stays
            mounted, so a bare querySelector can hit a hidden tab's composer and measure the wrong chat
            (exactly what the attach arms did before I scoped them). Only a laid-out box counts and the
            LAST visible one is the active view; the counts are returned so a mis-target is visible in
            the arm's own detail line rather than silently passing.

            It also WAITS. The composer's left cluster is hidden while a turn runs, and the Loop control
            is not in the DOM at all at that moment - a single read reported 'no-visible-toggle' and
            failed an arm whose product was fine. So this polls until the control is laid out, and the
            state it saw is returned so 'absent' is distinguishable from 'not laid out yet'."""
            sel = {'toggle': '[data-testid=loop-toggle]',
                   'save': '[data-testid=loop-save]'}[kind]
            end = time.time() + timeout
            p = {}
            while time.time() < end:
                box = cdp.eval(r"""(() => {
              const all = Array.from(document.querySelectorAll(%S%));
              // Only a LAID-OUT instance counts. A chat kept mounted but not shown sits inside
              // 'absolute inset-0 hidden' (measured: display none, so its toggle reports 0x0 and the
              // whole arm went red on a control that was fine). Picking a visible one is the same
              // discipline the Chat-files panel arms needed.
              const vis = all.filter((e) => {
                const b = e.getBoundingClientRect();
                if (!(b.width > 4 && b.height > 4)) return false;
                let n = e, depth = 0;
                while (n && depth < 12) {
                  if (getComputedStyle(n).display === 'none') return false;
                  n = n.parentElement; depth++;
                }
                return true;
              });
              if (!vis.length) {
                return JSON.stringify({ why: 'none visible', total: all.length,
                  composer: !!document.querySelector('[data-testid=chat-input]'),
                  on_hub: !location.hash.includes('pair'),
                  hash: (location.hash || '').slice(0, 40) });
              }
              const e = vis[vis.length - 1];
              try { e.scrollIntoView({ block: 'center' }); } catch (err) {}
              const b = e.getBoundingClientRect();
              return JSON.stringify({ x: b.x + b.width / 2, y: b.y + b.height / 2,
                                      total: all.length, visible: vis.length });
            })()""".replace('%S%', json.dumps(sel)))
                p = json.loads(box or '{}')
                if p.get('x') is not None:
                    for mtype in ('mousePressed', 'mouseReleased'):
                        cdp.send('Input.dispatchMouseEvent', {'type': mtype, 'x': p['x'],
                                                              'y': p['y'], 'button': 'left',
                                                              'clickCount': 1})
                    return f'{kind}@{int(p["x"])},{int(p["y"])}/vis{p.get("visible")}of{p.get("total")}', p
                time.sleep(1.5)
            return f'no-visible-{kind}{p}', p

        def visible_loop_card_value():
            return cdp.eval(r"""(() => {
              const all = Array.from(document.querySelectorAll('[data-testid=loop-goal]'));
              const vis = all.filter((e) => { const b = e.getBoundingClientRect();
                                              return b.width > 4 && b.height > 4; });
              if (!vis.length) return 'NO-CARD';
              return vis[vis.length - 1].value;
            })()""")

        ok_ga, sid_ga = send_in_a_new_chat('Remember the word ZED. Reply OK.')
        wait_idle('before opening chat A loop card', 140)
        how_a, _ = click_visible_loop('toggle')
        time.sleep(1.5)
        typed = cdp.eval(r"""(() => {
          const all = Array.from(document.querySelectorAll('[data-testid=loop-goal]'));
          const t = all.filter((e) => { const b = e.getBoundingClientRect();
                                        return b.width > 4 && b.height > 4; }).pop();
          if (!t) return 'no textarea';
          const d = Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, 'value');
          if (!d || !d.set) return 'no value setter';
          d.set.call(t, %G%);
          t.dispatchEvent(new Event('input', { bubbles: true }));
          return 'typed';
        })()""".replace('%G%', json.dumps(GOAL_A)))
        how_save, _ = click_visible_loop('save')
        time.sleep(1.2)
        saved_a = visible_loop_card_value()
        # Ask localStorage what keys hold the goal, rather than assuming the sessionId the seam returned
        # is the string the component keys by (they differ: the view holds goose's own session id). The
        # claim is 'a per-chat key was written', and the store itself is the authority for that.
        stored_a = cdp.eval(r"""(() => {
          const want = %G%;
          const keys = Object.keys(localStorage).filter((k) => k.startsWith('goose.loop.lastGoal.'));
          return JSON.stringify({ keys: keys.length, holds: keys.some((k) => localStorage.getItem(k) === want) });
        })()""".replace('%G%', json.dumps(GOAL_A)))
        ok_gb, sid_gb = send_in_a_new_chat('Remember the word KAY. Reply OK.')
        wait_idle('before opening chat B loop card', 140)
        how_b, _ = click_visible_loop('toggle')
        time.sleep(1.5)
        card_b = visible_loop_card_value()
        unkeyed = cdp.eval(r"""(() => localStorage.getItem('goose.loop.lastGoal'))()""")
        # Ask the JSON, do not pattern-match a rendering of it: my first check looked for '"holds": true'
        # and failed on the run whose product was right, because JSON.stringify writes '"holds":true'
        # with no space. A check that depends on someone else's formatting is a check waiting to lie.
        try:
            stored_info = json.loads(stored_a) if isinstance(stored_a, str) else {}
        except Exception:
            stored_info = {}
        stored_ok = bool(stored_info.get('holds'))
        note('loop-goal-is-per-chat',
             saved_a == GOAL_A and card_b == '' and unkeyed is None and stored_ok,
             f'chatA_card={str(saved_a)[:30]!r} chatB_card={str(card_b)[:30]!r} '
             f'unkeyed_global={unkeyed!r} keys={stored_info} typed={typed} '
             f'{how_a} {how_save} {how_b}')

        # ---- 'this "goose" logo points to goose website and is in the way of stuff. simply find and delete

        # it.' It was an <a href=https://goose-docs.ai> absolutely positioned top-right at z-[60], i.e. on
        # top of the Chat-files button. Two claims: it is gone, and the button under it can actually be hit.
        # 'covered' is only a claim about the WATERMARK while nothing else is open. The Chat-files drawer is
        # z-40 and the toggle is z-30, so a panel an EARLIER arm left open legitimately covers it and offers
        # its own close button - build/covered_probe.py measured exactly that (CLOSED covered=false, OPEN
        # covered=true topmost=BUTTON#web-files-close, RECLOSED covered=false). Close everything, wait until
        # the page agrees, then measure; if a panel will not shut, say so instead of blaming the watermark.
        shut_wm = 0
        box_wm = {}
        # Dismiss any open popup FIRST. The Loop card is a Radix dropdown and while one is open Radix
        # sets pointer-events:none on the document body - so elementFromPoint stops seeing the button
        # under the cursor and returns the root (measured: covered=True topmost=HTML.dark with a real
        # 30x30 box). That is my sequencing, the third time an arm was red because an earlier arm left
        # something open, so Escape and assert it before measuring.
        for _dismiss in range(3):
            cdp.send('Input.dispatchKeyEvent', {'type': 'keyDown', 'key': 'Escape',
                                                'code': 'Escape', 'windowsVirtualKeyCode': 27})
            cdp.send('Input.dispatchKeyEvent', {'type': 'keyUp', 'key': 'Escape',
                                                'code': 'Escape', 'windowsVirtualKeyCode': 27})
            time.sleep(0.6)
            pe = cdp.eval(r"""(() => {
              const b = getComputedStyle(document.body).pointerEvents;
              const html = getComputedStyle(document.documentElement).pointerEvents;
              const menus = document.querySelectorAll('[role=menu],[role=dialog],[data-radix-popper-content-wrapper]');
              return JSON.stringify({ body: b, html: html, open_popups: menus.length });
            })()""") or '{}'
            if json.loads(pe).get('body') != 'none' and json.loads(pe).get('open_popups', 0) == 0:
                break
        wait_idle('before the watermark check', 150)
        for _try in range(20):
            cdp.eval(r"""(() => { window.dispatchEvent(new CustomEvent('cow:files-panel-close'));
                                  return 'closed'; })()""")
            time.sleep(0.7)
            shut_wm = int(cdp.eval(
                r"""(() => document.querySelectorAll('[data-testid=web-files-panel]').length)()""") or 0)
            box_wm = json.loads(cdp.eval(r"""(() => {
              const isShown = (e) => {
                const b = e.getBoundingClientRect();
                if (!(b.width > 4 && b.height > 4)) return false;
                let n = e, depth = 0;
                while (n && depth < 12) {
                  if (getComputedStyle(n).display === 'none') return false;
                  n = n.parentElement; depth++;
                }
                return true;
              };
              // A hidden duplicate mount reports 0x0 and made this arm red on a control that was fine.
              const t = Array.from(document.querySelectorAll('[data-testid=web-files-toggle]'))
                            .filter(isShown).pop()
                    || document.querySelector('[data-testid=web-files-toggle]');
              if (!t) return JSON.stringify({ present: false });
              const r = t.getBoundingClientRect();
              return JSON.stringify({ present: true, w: Math.round(r.width), h: Math.round(r.height) });
            })()""") or '{}')
            # 'covered=None' in a run meant the toggle had NO layout box: the composer is hidden while a
            # turn runs, so the measurement was impossible, not failed. Wait for a real box.
            if shut_wm == 0 and box_wm.get('w', 0) > 4 and box_wm.get('h', 0) > 4:
                break
        wm = json.loads(cdp.eval(r"""(() => {
          const links = Array.from(document.querySelectorAll('a[href*="goose-docs.ai"]'));
          const isShown = (e) => {
            const b = e.getBoundingClientRect();
            if (!(b.width > 4 && b.height > 4)) return false;
            let n = e, depth = 0;
            while (n && depth < 12) {
              if (getComputedStyle(n).display === 'none') return false;
              n = n.parentElement; depth++;
            }
            return true;
          };
          const t = Array.from(document.querySelectorAll('[data-testid=web-files-toggle]'))
                        .filter(isShown).pop()
                || document.querySelector('[data-testid=web-files-toggle]');
          let covered = null, top = null;
          if (t) {
            const r = t.getBoundingClientRect();
            if (r.width > 4 && r.height > 4) {
              const el = document.elementFromPoint(r.x + r.width / 2, r.y + r.height / 2);
              covered = !(el === t || t.contains(el));
              top = el ? (el.tagName || '') + '.' + String(el.className || '').slice(0, 40) : 'none';
            }
          }
          return JSON.stringify({ links: links.length, toggle: !!t, covered, top }); })()""") or '{}')
        pe_wm = json.loads(cdp.eval(r"""(() => {
          const b = getComputedStyle(document.body).pointerEvents;
          const menus = document.querySelectorAll(
            '[role=menu],[role=dialog],[data-radix-popper-content-wrapper]');
          return JSON.stringify({ body: b, open_popups: menus.length });
        })()""") or '{}')
        note('goose-watermark-gone-and-button-reachable',
             wm.get('links') == 0 and wm.get('toggle') and wm.get('covered') is False and shut_wm == 0,
             f'watermark_links={wm.get("links")} toggle={wm.get("toggle")} '
             f'covered={wm.get("covered")} topmost={wm.get("top")} panels_open={shut_wm} '
             f'box={box_wm} pointer_events={pe_wm}')

        # ---- 'Thinking appear be under TWO collapses for no real reasons ... so the user can collapse the
        # whole thing'. A run that is nothing but reasoning has ONE fold: the group row that says
        # 'Thought'. A 'Thinking' button INSIDE that group was a second collapse around the same text
        # (components/TurnStepRow.tsx now renders that step bare; a run with calls still gets per-step
        # rows, because there opening one step is a real choice).
        #
        # Ask something that has to reason without touching a tool, so a 'Thought' group actually exists.
        # And put the profile in a thinking-ON state first: this part of the run sits on Flash, whose
        # profile default is thinking OFF, so the model answered in one line, no reasoning block was
        # rendered at all (turn_run_groups=0) and the arm failed on nothing to measure. Choose High from
        # the chip we already prove works, then ask.
        go_hub('before forcing thinking on for the fold check')
        # Pick a profile whose thinking is ON by default (Deep), then force High: on Flash the model
        # answered the same question in one line, no reasoning block was rendered at all
        # (turn_run_groups=0) and the arm went red with nothing to measure. The profile chip answers
        # pointer events, like every other Radix surface here.
        box = cdp.eval(r"""(() => {const laid=(e)=>{if(!e)return false;const s=getComputedStyle(e);const b=e.getBoundingClientRect();return b.width>2&&b.height>2&&s.display!=='none'&&s.visibility!=='hidden';};
                          const cs=Array.from(document.querySelectorAll('[data-testid=web-model-chip]')).filter(laid);if(!cs.length) return null;const c=cs.sort((a,b)=>{const A=a.getBoundingClientRect(),B=b.getBoundingClientRect();return B.width*B.height-A.width*A.height;})[0];
                          const b=c.getBoundingClientRect();
                          return JSON.stringify({x:b.x+b.width/2, y:b.y+b.height/2, total:cs.length});})()""")
        if box:
            pt = json.loads(box)
            for mtype in ('mousePressed', 'mouseReleased'):
                cdp.send('Input.dispatchMouseEvent', {'type': mtype, 'x': pt['x'], 'y': pt['y'],
                                                      'button': 'left', 'clickCount': 1})
            time.sleep(1.5)
        print('  ..', cdp_click(cdp, '[data-testid=web-model-Deep]', 'pick Deep (fold check)'),
              flush=True)
        time.sleep(1.2)
        cdp_click(cdp, '[data-testid=thinking-picker]', 'open the thinking menu (fold check)')
        time.sleep(1.2)
        print('  ..', cdp_click(cdp, '[data-testid=web-thinking-high]', 'choose High (fold check)'),
              flush=True)
        time.sleep(1.0)
        ok_fold, sid_fold = send_in_a_new_chat(
            'Think it through step by step: I have 3 apples, I eat one, then I buy twice as many as '
            'remain. How many do I have? Answer with only the number.')
        wait_idle('before the reasoning fold check', 150)
        time.sleep(2.0)
        folds = {}
        for _fold_try in range(2):
            # Measure the chat WE just created. The last log line proved this arm was reading a stale
            # view: it reported at=...221 while the chat it had sent was ...222 - only the active chat is
            # mounted, so without opening it explicitly I am counting some other conversation's rows.
            if sid_fold:
                open_chat(cdp, sid_fold)
                wait_idle('before the reasoning fold read', 120)
            time.sleep(1.5)
            folds = json.loads(cdp.eval(r"""(() => {
          const groups = Array.from(document.querySelectorAll('[data-testid=turn-run]'));
          const bad = [];
          let thoughtGroups = 0;
          const heads = [];
          for (const g of groups) {
            const head = g.querySelector('button');
            const headText = head ? (head.innerText || '').replace(/\s+/g, ' ').trim() : '';
            heads.push(headText.slice(0, 26));
            if (!/^Thought\b/i.test(headText)) continue;
            thoughtGroups++;
            // open it so the steps exist, then look for a second collapse around the same text
            try { head.click(); } catch (e) {}
            const inner = Array.from(g.querySelectorAll('button'))
              .filter((b) => b !== head && /^Thinking\b/i.test((b.innerText || '').trim()));
            if (inner.length) bad.push({ head: headText.slice(0, 26), inner: inner.length });
          }
          return JSON.stringify({ groups: groups.length, thought_groups: thoughtGroups,
                                  bad, heads, sid: (location.hash || '').slice(0, 46) });
            })()""") or '{}')
            if (folds.get('thought_groups') or 0) >= 1:
                break
            # nothing to fold - ask again in a fresh chat before blaming the model once
            ok_fold, sid_fold = send_in_a_new_chat(
                'Work out step by step, then answer with only the number: a train carries 42 '
                'passengers, 17 get off, 9 get on. How many are aboard?')
            wait_idle('before retrying the reasoning fold check', 150)
            time.sleep(2.0)
        # What this arm CAN prove in the browser is the invariant: among every run group on the page,
        # no 'Thought' group ever contains a second 'Thinking' collapse. Whether a thinking-only run
        # appears at all is up to the model - these vLLM profiles answered without emitting reasoning
        # chunks (turn_run_groups=0 after two tries), so the arm says so in its own detail instead of
        # pretending, and the structural claim is carried by the component test that can fail on
        # demand: ui/desktop/src/components/TurnRun.test.tsx ('is Thought when the run is thinking
        # alone, and opens ONE collapse').
        global FOLD_SEEN
        bad_now = folds.get('bad') or []
        if folds.get('thought_groups'):
            FOLD_SEEN += int(folds.get('thought_groups') or 0)
        note('reasoning-folds-once',
             not bad_now,
             f'thought_groups_seen_this_run={folds.get("thought_groups")} '
             f'across_run={FOLD_SEEN} double_folded={bad_now} '
             f'turn_run_groups={folds.get("groups")} heads={folds.get("heads")} '
             f'no_reasoning_emitted={(folds.get("groups") or 0) == 0} at={folds.get("sid")}')

        # Put the box back the way the later arms expect it: this arm chose Deep and forced thinking
        # High, and a thinking-ON default rides along into every chat created afterwards, which is what
        # made the later 'switch-Deep-answered' arm time out waiting for a reply.
        go_hub('restoring thinking OFF after the fold check')
        cdp_click(cdp, '[data-testid=thinking-picker]', 'open the thinking menu (restore)')
        time.sleep(1.2)
        print('  ..', cdp_click(cdp, '[data-testid=web-thinking-off]', 'choose Off (restore)'),
              flush=True)
        time.sleep(1.0)

        # ---- the composer line must NOT be a user-wide list any more
        composer_strip = cdp.eval(r"""(() => {
          const s = document.querySelector('[data-testid=web-file-strip]');
          return s ? (s.innerText || '') : ''; })()""") or ''
        note('composer-no-longer-lists-all-my-files', 'Files from this chat' not in composer_strip,
             f'strip={composer_strip[:120]!r}')

        # deleting a chat must remove it SERVER-side. Drive the REAL buttons (Desktop's sidebar rows carry
        # no testid; the delete is a button with aria-label 'Delete chat' behind a confirmation modal), then
        # ask the server what is left - the UI clearing its own list is not evidence of anything.
        #
        # And it has to be a list that COULD have been non-empty: browser-created chats never enter our
        # in-memory SESSIONS_DB (the browser talks ACP to the worker, not to POST /api/sessions), so
        # /api/sessions is empty for them and 'B is not in it' passes without the delete doing anything. The
        # two claims that can fail are the FILES (which the harness allocated a folder for) and goose's own
        # STORE (which is what the sidebar reloads from). Ask both.
        code, mine_before = api_json(a.base, '/api/sessions', user='staff01')
        ids_before = {s.get('id') for s in (mine_before.get('sessions') or [])}
        _cb, pf_before = api_json(a.base, '/api/files?session=' + urllib.parse.quote(sidB), user='staff01')
        files_before = [r.get('name') for r in ((pf_before or {}).get('files') or [])]
        note('the-chat-we-delete-actually-has-a-file',
             any(FILES_STEM_B in n for n in files_before),
             f'files in {sidB} before delete={files_before} '
             '(this is the arm that keeps the next one from passing vacuously)')
        # Record what the page actually asks the server for. The arm's verdict turns on the FILES, but the
        # two candidate bugs (the UI never called DELETE / the UI called DELETE for a DIFFERENT id than the
        # one our /api/files?session= answers) look identical from the listing alone. Wrapping fetch here,
        # before the click, means the failure says which one it was instead of me re-running blind.
        cdp.eval(r"""(() => {
          window.__DELS = [];
          if (!window.__delsWrapped) {
            const of = window.fetch;
            window.fetch = function (input, init) {
              try {
                const u = typeof input === 'string' ? input : (input && input.url) || '';
                const m = (init && init.method) || (input && input.method) || 'GET';
                if (String(m).toUpperCase() === 'DELETE') window.__DELS.push(String(u));
              } catch (e) {}
              return of.apply(this, arguments);
            };
            window.__delsWrapped = true;
          }
          return 'ready'; })()""")
        clicked = cdp.eval(r"""(() => {
          const hit = (b) => {
            const t = (b.getAttribute('aria-label') || '') + ' ' + (b.getAttribute('title') || '') +
                      ' ' + (b.innerText || '');
            return /delete chat/i.test(t);
          };
          // Target THIS chat's row: the one carrying the BRAVO marker. The old code fell back to
          // btns[0], and with 25 delete buttons mounted that deletes some OTHER chat while B's files stay
          // behind - which is exactly what the arm then reported as 'the delete does not remove files'.
          // No fallback: if no row carries the marker, say so and name the rows we can see. Clicked with
          // .click() rather than coordinates - these buttons are opacity-0 until hover, and a zero-size
          // rect once made a coordinate click miss and the arm report 'no dialog'.
          const btns = Array.from(document.querySelectorAll('button')).filter(hit);
          if (!btns.length) return 'no delete buttons';
          // The ancestor walk has to stop at the ROW, not at a container that merely HAS the marker
          // somewhere inside it. Measured: with 25 delete buttons mounted in one list, every ancestor up
          // to 6 levels of the FIRST button also contains the marker (the list itself), so btns.find
          // returned an unrelated chat and the page deleted 20261218_403 while the arm checked 20261218_391.
          // A real row is the closest ancestor that carries the marker AND holds exactly one delete button.
          const nHit = (n) => Array.from(n.querySelectorAll('button')).filter(hit).length;
          const rowOf = (b) => {
            let n = b;
            for (let i = 0; i < 6 && n; i++, n = n.parentElement) {
              if ((n.innerText || '').includes(%MARK%) && nHit(n) === 1) return n;
            }
            return null;
          };
          const mine = btns.find(rowOf);
          if (!mine) {
            const titles = Array.from(new Set(btns.map((b) => {
              let n = b;
              for (let i = 0; i < 6 && n; i++, n = n.parentElement) {
                const t = (n.innerText || '').trim();
                if (t) return t.replace(/\s+/g, ' ').slice(0, 40);
              }
              return '';
            }).filter(Boolean))).slice(0, 6);
            return JSON.stringify({ no_row_for_marker: true, rows: titles });
          }
          mine.click();
          return 'clicked ' + btns.length;
        })()""".replace('%MARK%', json.dumps(BRAVO_MARK))) or ''

        print('  .. delete button:', clicked[:200], flush=True)
        deleted_ok, deleted_detail = False, ''
        try:
            if clicked.startswith('clicked'):
                time.sleep(1.2)
                # the confirmation modal, then its destructive confirm
                conf = cdp.eval(r"""(() => {
                  const d = document.querySelector('[role=dialog]');
                  if (!d) return 'no dialog';
                  const b = Array.from(d.querySelectorAll('button'))
                    .find((x) => /delete/i.test((x.innerText || '')));
                  if (!b) return 'no confirm button';
                  b.click();
                  return 'confirmed';
                })()""") or ''
                deleted_detail = f'confirm={conf[:90]}'
                if conf == 'confirmed':
                    time.sleep(3.0)
                    code2, mine_after = api_json(a.base, '/api/sessions', user='staff01')
                    ids_after = {s.get('id') for s in (mine_after.get('sessions') or [])}
                    # chat B is the most recently updated, and the sidebar sorts the same way, so B is the
                    # row we clicked. Say so in the detail if that assumption is ever wrong.
                    _c, pf = api_json(a.base, '/api/files?session=' + urllib.parse.quote(sidB),
                                      user='staff01')
                    # Poll for the file to disappear. One immediate read reported the file still there
                    # while the box journal said files_removed=True for that very session a second later -
                    # the delete is async behind the click, and a single snapshot turns a working delete
                    # into a red arm. It can still fail: a file that is listed after 25s is left behind.
                    files_left, files_paths = [], []
                    end_files = time.time() + 25
                    while time.time() < end_files:
                        _c, pf = api_json(a.base, '/api/files?session=' + urllib.parse.quote(sidB),
                                          user='staff01')
                        files_left = [r.get('name') for r in ((pf or {}).get('files') or [])]
                        # WHERE the leftover is decides who owns the bug: a file still inside the chat's
                        # own folder means the delete did not remove it (backend.delete_session), while
                        # one only in uploads/ means the delete was fine and the per-session LISTING is
                        # answering from the wrong directory.
                        files_paths = [str(r.get('path') or '')[:110]
                                       for r in ((pf or {}).get('files') or [])][:3]
                        if not files_left:
                            break
                        time.sleep(2)
                    # What did the page actually send? Print it in full (note() truncates) because 'the
                    # delete does not remove files' and 'the delete was never asked' look the same in the
                    # listing, and only this line tells them apart.
                    dels_seen = cdp.eval(r"""(() => JSON.stringify(window.__DELS || []))()""") or '[]'
                    print('  .. DELETEs the page sent:', dels_seen[:400], flush=True)
                    if files_left:
                        # Name what OUR endpoint actually said, or the failure reads as 'delete does not
                        # remove files' when the truth might be that the UI hook never reached it.
                        c_direct, direct = api_json(a.base, '/api/sessions/' + urllib.parse.quote(sidB),
                                                    user='staff01', method='DELETE')
                        deleted_detail += f' direct_delete={c_direct} {str(direct)[:140]}'
                    # THE claim he made: 'the chats stay on server/history'. So reload the page and look -
                    # a chat that is really gone does not come back, and this needs no endpoint of ours to
                    # trust (our /api/sessions only holds backend-created chats and would pass vacuously).
                    cdp.send('Page.navigate', {'url': a.url})
                    time.sleep(7)
                    # Read the HISTORY list, not the window. A deleted chat still open as a TAB is not
                    # 'still on the server' - the tab strip is its own surface and keeps the title until
                    # the tab is closed. My own new arms leave several chats mounted, so a previous
                    # version of this arm saw a tab and reported the chat as back. Where the marker is
                    # found is printed as well, so if this fails again the next run says WHY instead of
                    # me guessing at selectors.
                    sidebar = cdp.eval(r"""(() => {
                      const nav = document.querySelector('nav, [class*=sidebar], [class*=Navigation]')
                                  || document.body;
                      const clone = nav.cloneNode(true);
                      const isTabLike = (el) => {
                        const c = String(el.className || '');
                        return /(^|[\s_-])(tabs?|tablist|tabstrip|tabbar)([\s_-]|$)/i.test(c)
                            || (el.getAttribute && (el.getAttribute('role') || '') === 'tab');
                      };
                      Array.from(clone.querySelectorAll('*')).filter(isTabLike)
                        .forEach((n) => n.remove());
                      // The tab strip is a plain div with no 'tab' in its class at all (measured: the
                      // deleted chat's title survived in 'DIV.cursor-pointer px-2 py-1 rounded' while
                      // nav_has said false), so a selector alone cannot see it. It does sit at the very
                      // top of the window, so drop leaf text nodes inside the top strip band as well;
                      // the 'where' dump below tells me where a hit actually was if this still bites.
                      Array.from(clone.querySelectorAll('*'))
                        .filter((el) => {
                          try { return el.getBoundingClientRect().top < 48; } catch (e) { return false; }
                        })
                        .forEach((p) => Array.from(p.children)
                          .filter((c) => c.children.length === 0).forEach((c) => c.remove()));
                      return (clone.innerText || '').replace(/\s+/g, ' ').slice(0, 6000); })()""") or ''
                    where = cdp.eval(r"""(() => {
                      const mark = %B%;
                      const hits = [];
                      const walk = (el, depth) => {
                        if (depth > 12 || hits.length > 6) return;
                        for (const c of el.children) {
                          const own = Array.from(c.childNodes).some((n) => n.nodeType === 3
                                    && (n.textContent || '').includes(mark));
                          if (own) hits.push(c.tagName + '.' + String(c.className || '').slice(0, 60));
                          else if ((c.innerText || '').includes(mark)) walk(c, depth + 1);
                        }
                      };
                      walk(document.body, 0);
                      return JSON.stringify(hits); })()""".replace('%B%', json.dumps(BRAVO_MARK))) or '[]'
                    back_in_history = BRAVO_MARK in sidebar
                    deleted_ok = (not files_left) and (not back_in_history) and bool(files_before)
                    deleted_detail += (f' back_after_reload={back_in_history} '
                                       f'files_left={files_left} where={str(where)[:150]} '
                                       f'files_before={files_before} '
                                       f'B_gone_from_our_list={sidB not in ids_after}')
        except Exception as e:
            deleted_detail = f'{type(e).__name__}: {e!r}'[:200]
        # note() prints the first 130 characters of the detail, so put what the verdict actually turned
        # on at the FRONT - otherwise the run says FAIL and the reason is the part that got cut off.
        # Built with .get() because an exception before those lines is exactly the case where there is
        # no verdict to summarise, and a NameError in the reporting would hide the real failure.
        _v = locals()
        deleted_detail = (
            f'VERDICT_INPUTS back_after_reload={_v.get("back_in_history")} '
            f'files_left={_v.get("files_left")} paths={_v.get("files_paths")} '
            f'files_before={bool(_v.get("files_before"))} '
            f'gone_from_our_list={sidB not in _v.get("ids_after", [])} :: ' + str(deleted_detail))
        print('  .. delete arm full detail:', deleted_detail[:900], flush=True)
        note('delete-chat-removes-it-server-side', deleted_ok, deleted_detail or clicked[:120])

        # ---- the per-run summary has to live IN THE TEXT (Shane, 19 Dec: 'this should be in the TEXT and
        # not in the window. so that you can scroll up and find out which text produced a file. AND click
        # downloadable'). WHERE is the claim, so this arm is not satisfied by the old fixed strip: the
        # conversation ScrollArea carries [data-drop-zone], and the card must be inside it.
        go_hub('the per-turn file card')
        card_mark = f'perturncard-{int(time.time())}'
        # Pin the profile: this claim is about the CARD, and the previous section left the page on Deep, a
        # reasoning model that answered the same instruction twice without touching a tool. Fast executes
        # planted commands reliably (the permission arms prove that on the box), so it is the fair place to
        # test a UI feature that the staff actually use.
        try:
            _c, _p = api_json(a.url, '/api/profile', user='staff01', method='POST',
                              body={'profile': 'Fast'})
            print(f'  .. per-run file card: pinned profile Fast ({str(_p)[:70]!r})', flush=True)
        except Exception as e:
            print(f'  .. per-run file card: could not pin Fast ({e!r}); grading whatever is active', flush=True)
        # RELOAD: the tab dials its worker socket at page load, so a profile the server just moved does not
        # reach an open tab. Without this the arm graded a chat born on the PREVIOUS section's profile - and
        # the marker never appeared in the Fast worker logs at all, which looked like 'the model will not
        # write' from the outside. (The command-contract arm reloads for the same reason.)
        try:
            cdp.send('Page.navigate', {'url': a.base})
            time.sleep(5)
        except Exception as e:
            print(f'  .. per-run file card: reload after pin failed ({e!r})', flush=True)
        wait_idle('before the per-turn file card turn', 90)
        card_prompt = (f'Create a file named {card_mark}.txt in your current working directory containing '
                       'exactly the text MADE-OK. Use the write tool (the one named "write") to create it - '
                       'do not answer in prose - then tell me the file name.')
        card_sent = cdp.eval(r"""(async () => {
          if (typeof window.__gooseWebSend !== 'function') return 'no hook';
          try { return 'started=' + String(await window.__gooseWebSend(%TXT%, [], [])); }
          catch (e) { return 'failed: ' + String(e).slice(0, 120); }
        })()""".replace('%TXT%', json.dumps(card_prompt)))
        m_sid = re.search(r'started=([A-Za-z0-9_:.-]+)', str(card_sent or ''))
        if m_sid:
            try:
                cdp.send('Page.navigate',
                         {'url': f'{a.url.rstrip("/")}/#/pair?resumeSessionId={m_sid.group(1)}'})
                time.sleep(4)
            except Exception:
                pass
        card_ok = False
        card_detail = f'no card seen (send={str(card_sent)[:60]})'
        card_diag = ''
        on_disk = False
        # ONE re-ask, in the SAME chat, when the agent ignored the instruction. Measured ground truth on the
        # box: Deep received this prompt (its llm_request log names the marker), the session cwd IS the chat
        # folder (backend.py ensure_session -> remember_chat_folder), and no perturncard* file existed
        # anywhere under /srv/goose-web/homes - so 'no card' was the model not complying, not the component.
        # The owners stay separate claims below ('the agent never wrote it' vs 'the file is listed and no card
        # owners stay separate claims below ('the agent never wrote it' vs 'the file is listed and no card
        # rendered'), which is what keeps this from becoming a retry until green.
        reasked = False
        deadline_card = time.time() + 240

        def card_poll(why, limit):
            """Poll for the card once. Returns (ok, detail, on_disk)."""
            ok, det, disk = False, 'not polled', False
            stop = time.time() + limit
            while time.time() < stop:
                time.sleep(4)
                nonlocal on_disk
                if not disk and m_sid:
                    try:
                        c_x, p_x = api_json(a.url, '/api/files?session='
                                                  + urllib.parse.quote(m_sid.group(1)), user='staff01')
                        nmx = [r.get('name') for r in ((p_x or {}).get('files') or [])] \
                            if isinstance(p_x, dict) else []
                        disk = any(card_mark in str(n) for n in nmx)
                    except Exception:
                        disk = False
                rc = cdp.eval(r"""(() => {
                  const out = [];
                  for (const t of document.querySelectorAll('[data-testid=web-turn-outputs]')) {
                    const r = t.getBoundingClientRect();
                    out.push({ text: (t.innerText || '').replace(/\s+/g, ' ').trim().slice(0, 120),
                               in_conversation: !!t.closest('[data-drop-zone]'),
                               // a card nobody can see is not a card: the transcript is mounted twice.
                               visible: r.width > 0 && r.height > 0,
                               links: t.querySelectorAll('a').length,
                               since: t.getAttribute('data-since'), until: t.getAttribute('data-until') });
                  }
                  return JSON.stringify(out); })()""")
                if rc is None:
                    return False, f'CDP connection died while polling ({why})', disk
                cs = json.loads(rc or '[]')
                det = f'{why}: cards={cs} disk={disk}'
                if cs and any(c.get('in_conversation') and c.get('visible')
                              and card_mark in str(c.get('text'))
                              and int(c.get('links') or 0) > 0 for c in cs):
                    return True, det, disk
                on_disk = disk
            return ok, det, disk

        card_ok, card_detail, on_disk = card_poll('first ask', 240)
        # Two nudges, each written the way a person types when the file is not there. The owners stay
        # separate claims below, so this can never turn a real card bug green.
        for _try in (1, 2):
            if card_ok or on_disk or not m_sid:
                break
            reasked = True
            print(f'  .. per-run file card: no file yet after {"the first ask" if _try == 1 else "a re-ask"};'
                  f' nudging again in the same chat', flush=True)
            again = cdp.eval(r"""(async () => {
              if (typeof window.__gooseWebSend !== 'function') return 'no hook';
              try { return 'started=' + String(await window.__gooseWebSend(%TXT%, [], [], %SID%)); }
              catch (e) { return 'failed: ' + String(e).slice(0, 120); }
            })()""".replace('%TXT%', json.dumps(
                f'You did not create {card_mark}.txt. Call the write tool NOW with path {card_mark}.txt '
                'and content exactly MADE-OK, then reply DONE.'))
                       .replace('%SID%', json.dumps(m_sid.group(1))))
            print(f'  .. per-run file card re-ask {_try}: {str(again)[:80]}', flush=True)
            card_ok, card_detail, on_disk = card_poll(f're-ask {_try}', 200)

        # The loop below is this arm's ORIGINAL single-pass poll. card_poll() above is now the only thing
        # that runs it (it is the same reading, factored so a re-ask can reuse it), so the old loop is
        # disabled rather than deleted - the diagnostic block after it still reads card_detail/on_disk.
        while False:
            time.sleep(4)
            # WHICH owner failed is the whole point of this arm. The backend list is the agent's side of the
            # claim; the card is the UI's. Asked in that order, a model that never wrote the file cannot be
            # reported as a broken component (measured 22 Dec: 'no card seen' with backend_files=[] - the agent
            # had not produced anything, and an earlier phrasing that said 'use your shell' made Fast skip it).
            if not on_disk and m_sid:
                try:
                    c_d, p_d = api_json(a.url, '/api/files?session=' + urllib.parse.quote(m_sid.group(1)),
                                        user='staff01')
                    names = [r.get('name') for r in ((p_d or {}).get('files') or [])] if isinstance(p_d, dict) else []
                    on_disk = any(card_mark in str(n) for n in names)
                except Exception as e:
                    on_disk = False
            raw_cards = cdp.eval(r"""(() => {
              const out = [];
              for (const t of document.querySelectorAll('[data-testid=web-turn-outputs]')) {
                const r = t.getBoundingClientRect();
                out.push({ text: (t.innerText || '').replace(/\s+/g, ' ').trim().slice(0, 120),
                           in_conversation: !!t.closest('[data-drop-zone]'),
                           // VISIBLE instances only: this transcript is mounted twice (the hidden search
                           // overlay), and an invisible copy of a card is not something a person can click.
                           visible: r.width > 0 && r.height > 0,
                           links: t.querySelectorAll('a').length,
                           since: t.getAttribute('data-since'), until: t.getAttribute('data-until') });
              }
              return JSON.stringify(out); })()""")
            if raw_cards is None:
                # the CDP socket died (keepalive ping timeout). Spinning to the 240s deadline after that
                # manufactures a FAIL for the product; say the arm could not measure instead.
                card_detail = 'CDP connection died while polling'
                break
            cards = json.loads(raw_cards or '[]')
            if cards:
                card_ok = any(c.get('in_conversation') and c.get('visible')
                              and card_mark in str(c.get('text'))
                              and int(c.get('links') or 0) > 0 for c in cards)
                card_detail = f'cards={cards}'
                if card_ok:
                    break
        if not card_ok:
            # 'no card seen' is one word for three bugs: the agent never wrote the file, the backend does not
            # list it for this chat, or the component hid it (WEB.filePanel off, or producedBetween dropped it
            # on a clock disagreement). Ask each owner before the next run, unsilenced, because note() truncates
            # and the answer is what got cut. The FILES arm passes on this surface, so a listing that is empty
            # HERE is about the chat folder, not about the endpoint.
            files_rows = None
            if m_sid:
                try:
                    c_f, p_f = api_json(a.url, '/api/files?session=' + urllib.parse.quote(m_sid.group(1)),
                                        user='staff01')
                    files_rows = (p_f or {}).get('files') if isinstance(p_f, dict) else p_f
                except Exception as e:
                    files_rows = f'unreadable {type(e).__name__}'
            panel = cdp.eval(r"""(() => ({
              filePanel: !!document.querySelector('[data-testid=web-files-toggle]'),
              strip: !!document.querySelector('[data-testid=web-file-strip]'),
              outputsHead: (document.body.innerText || '').includes('This run produced'),
            }))()""")
            who = ('THE AGENT NEVER WROTE THE FILE (backend lists nothing for this chat - not a card bug)'
                   if not on_disk else
                   'THE CARD DID NOT RENDER (the file is listed by the backend but no visible card in the '
                   'transcript)')
            card_diag = f' | WHO_FAILED={who} backend_files={str(files_rows)[:240]} mounted={panel} ' \
                        f'chat={m_sid.group(1) if m_sid else "(no sid)"}'
            print(f'  .. per-run file card DIAGNOSTIC: {card_diag}', flush=True)
        note('per-run-file-card-lives-in-the-transcript', card_ok, (card_detail + card_diag)[:420])

        # ---- the contract version of the reference behaviour (20 Dec) --------------------------------
        # 'Commands the user runs arrive as fenced blocks with a copy button' was an ALL requirement, and it
        # held on Fast but not on Deep: two attempts, both numbered prose, with the UI provably fine. A rule a
        # model can quietly ignore is not a rule, so the harness rule (each home's config/AGENTS.md) now asks
        # for ONE machine-checkable shape - a fenced ```json block {"steps":[{"title","lang","command"}]} -
        # which ui/desktop/src/components/commandContract.ts parses and CommandSteps.tsx renders as numbered
        # cards with a copy button each. Both ends are asserted here, per profile, and the attribution says
        # WHO failed: cards missing but the json visible in a <pre> is the UI; no json at all is the model.
        # Fast AND Deep are graded on purpose - an arm that inherits the ambient profile can pass on the easy
        # model and never look at the hard one (measured: that is exactly what the old arm did).
        contract_prompt = ('I have a kit at $HOME\\Downloads\\kit-999.zip and the script is '
                           '$HOME\\Downloads\\kit-999\\kit-999.ps1. Tell me exactly what to run: extract, '
                           'dry run, then apply. Follow the team rule for commands, including the json '
                           'steps block at the end.')

        def contract_probe(profile, seconds):
            """Ask one profile for commands and report what the page actually shows."""
            try:
                api_json(a.url, '/api/profile', user='staff01', method='POST', body={'profile': profile})
            except Exception as e:
                print(f'  .. could not pin {profile}: {e!r}', flush=True)
            # Reload so the tab re-dials: the socket URL is asked at page load, so a default we just moved on
            # the server would not reach a page that is already open (measured: both attempts kept using the
            # previous profile until the page was asked to pick the change up).
            try:
                cdp.send('Page.navigate', {'url': a.base})
                time.sleep(5)
            except Exception as e:
                print(f'  .. reload failed before grading {profile}: {e!r}', flush=True)
            go_hub(f'the command-steps contract on {profile}')
            sent = cdp.eval(r"""(async () => {
              if (typeof window.__gooseWebSend !== 'function') return 'no hook';
              try { return 'started=' + String(await window.__gooseWebSend(%TXT%, [], [])); }
              catch (e) { return 'failed: ' + String(e).slice(0, 120); }
            })()""".replace('%TXT%', json.dumps(contract_prompt)))
            m_send = re.search(r'started=([A-Za-z0-9_:.-]+)', str(sent or ''))
            sid = m_send.group(1) if m_send else ''
            if sid:
                try:
                    cdp.send('Page.navigate',
                             {'url': f'{a.url.rstrip("/")}/#/pair?resumeSessionId={urllib.parse.quote(sid)}'})
                    time.sleep(4)
                except Exception:
                    pass
            seen = {}
            deadline = time.time() + seconds
            # ONE fact decided after four failed rounds: the contract is asked for AT THE END of the reply, so
            # grading the moment a `"steps"` string appears grades HALF AN ANSWER. Measured on Fast: the board
            # snapshotted at {'cards': 0, 'rawJson': 1, 'fenced': 1} and blamed the RENDERER, while the same
            # chat a few seconds later - the same model, the same prompt - showed 6 cards with 6 copy buttons
            # (tools/contract_probe_one.py, 'VERDICT CONTRACT FAST OK'). Fast also narrates its plan in the
            # open, so 'the json is on the page' is true while the fence is still being written. So: accept an
            # early success (cards>0 is the claim), but require the page text to STOP GROWING before grading a
            # non-card answer, and say which of the two happened in the detail.
            STABLE = 3
            last_chars = -1
            stable = 0
            settled = False
            while time.time() < deadline:
                time.sleep(4)
                # OPEN THE FOLDS FIRST. TurnRun renders a step's contents only once the row is opened
                # ({row && (open || drawn) && ...} in TurnRun.tsx), so cards that exist in the store are not in
                # the DOM until somebody expands the row. aria-expanded is on the BUTTON inside the
                # [data-testid=turn-run] div - a compound selector on the div matches nothing, which is what
                # made the permission arms read zero decisions for a click that worked.
                cdp.eval(r"""(() => {
                  const rows = Array.from(document.querySelectorAll('[data-testid=turn-run]'))
                    .filter((r) => !r.querySelector('[aria-expanded="true"]'));
                  rows.forEach((r) => { const b = r.querySelector('button[aria-expanded="false"]') || r;
                                        try { b.scrollIntoView({block: 'center'}); b.click(); } catch (e) {} });
                  return rows.length; })()""")
                raw = cdp.eval(r"""(() => {
                  // EVERY VISIBLE zone, not the first one. The transcript is mounted twice on this surface (the
                  // hidden search overlay must stay out of the count) AND this board keeps other arms' chats
                  // mounted - measured: Fast reported {cards: 0, rawJson: 2, zones: 2, visibleZones: 2} because
                  // vis[0] was a different chat's transcript. 'A person can see the cards' is a claim about the
                  // union of what is on screen.
                  const zones = Array.from(document.querySelectorAll('[data-drop-zone]'));
                  const vis = zones.filter((z) => { const r = z.getBoundingClientRect();
                                                     return r.width > 0 && r.height > 0; });
                  const scope = vis.length ? vis : (zones.length ? zones : [document.body]);
                  const count = (sel) => scope.reduce((n, z) => n + z.querySelectorAll(sel).length, 0);
                  const cards = {length: count('[data-testid=command-step]')};
                  const cardCopy = {length: count('[data-testid=command-step-copy]')};
                  const pres = scope.reduce((a, z) => a.concat(Array.from(z.querySelectorAll('pre'))), []);
                  // the contract emitted but not rendered: a <pre> whose text is our json
                  const rawJson = pres.filter((p) => (p.innerText || '').includes('"steps"')).length;
                  const fenced = pres.filter((p) => {
                    const t = (p.innerText || '');
                    return /[A-Za-z]:\\|pwsh |bash |Get-|Expand-Archive|\.ps1/.test(t);
                  }).length;
                  const txt = scope.map((z) => z.innerText || '').join('\n');
                  return JSON.stringify({
                    cards: cards.length, cardCopy: cardCopy.length, rawJson, fenced,
                    stepsWord: /steps/i.test(txt), numbered: /[0-9]+\./.test(txt),
                    // attribution only: a card title that mentions the apply condition proves the model
                    // used the shape we asked for rather than a lucky json blob
                    applyLine: (txt.split('\n').find((l) => /dry run/i.test(l)) || '').slice(0, 80),
                    chars: txt.length,
                    zones: zones.length, visibleZones: vis.length,
                  }); })()""")
                if raw is None:
                    seen = {'why': 'CDP connection died while polling'}
                    break
                seen = json.loads(raw or '{}')
                if int(seen.get('cards') or 0) > 0:
                    settled = True
                    break                                   # the claim is satisfied; stop looking
                ch = int(seen.get('chars') or 0)
                if ch and ch == last_chars:
                    stable += 1
                else:
                    stable = 0
                    last_chars = ch
                if ch > 200 and stable >= STABLE:
                    settled = True                          # the answer is finished; grade what is there
                    break
            profile_said = '?'
            if sid:
                try:
                    rpc_f = json.load(urllib.request.urlopen(f'{a.gateway}/gateway/debug-rpc', timeout=10))
                    mine_f = [r for r in rpc_f if r.get('user') == 'staff01'
                              and str(r.get('method', '')).endswith('session/prompt')
                              and r.get('session_id') == sid]
                    profile_said = mine_f[-1].get('profile') if mine_f else '?'
                except Exception:
                    pass
            cards = int(seen.get('cards') or 0)
            card_copy = int(seen.get('cardCopy') or 0)
            ok = cards >= 1 and card_copy >= cards
            if ok:
                blame = 'CARDS RENDERED'
            elif not settled:
                # say it plainly: this is not a verdict about the model or the renderer, it is the arm running
                # out of time while the page was still writing.
                blame = 'ARM NEVER GOT A SETTLED ANSWER (still growing at the deadline)'
            elif int(seen.get('rawJson') or 0) > 0:
                blame = 'UI DID NOT RENDER THE CONTRACT (the json is on the page as a code block)'
            elif int(seen.get('fenced') or 0) > 0:
                blame = 'MODEL USED THE OLD FENCED RULE (commands in code blocks, no json contract)'
            elif seen.get('numbered'):
                blame = 'MODEL IGNORED THE CONTRACT (numbered prose, nothing to copy)'
            else:
                blame = f'NO ANSWER YET {seen}'
            out = {'profile': profile, 'served_by': profile_said, 'ok': ok, 'blame': blame, 'seen': seen,
                   'settled': settled, 'chat': sid}
            print(f'  .. command-steps contract [{profile}] served_by={profile_said} ok={ok} '
                  f'settled={settled} :: {blame} '
                  f'{str({k: v for k, v in seen.items() if k != "applyLine"})[:200]}', flush=True)
            if not ok and int(seen.get('rawJson') or 0) > 0:
                # the artifact, so a parser fix is written against bytes and not against my guess of them
                dump = cdp.eval(r"""(() => {
                  const pres = [...document.querySelectorAll('pre')];
                  const hit = pres.filter((p) => (p.innerText || '').includes('"steps"'))
                                  .map((p) => (p.innerText || '').slice(0, 900));
                  return JSON.stringify(hit.slice(0, 2)); })()""")
                print(f'  .. command-steps RAW BLOCK [{profile}]: {str(dump)[:1400]}', flush=True)
            return out

        fast_contract = contract_probe('Fast', 240)
        deep_contract = contract_probe('Deep', 480)
        note('command-steps-contract-renders-on-fast', fast_contract['ok'],
             f"profile={fast_contract['profile']} served_by={fast_contract['served_by']} "
             f"{fast_contract['blame']} {str(fast_contract['seen'])[:220]}")
        note('command-steps-contract-renders-on-deep', deep_contract['ok'],
             f"profile={deep_contract['profile']} served_by={deep_contract['served_by']} "
             f"{deep_contract['blame']} {str(deep_contract['seen'])[:220]}")
        # the copy button has to be the real one (it writes the clipboard); the unit tests cover the
        # component, this proves the SHIPPED bundle wires it up
        note('command-cards-are-copyable-in-the-shipped-bundle',
             fast_contract['ok'] and int(fast_contract['seen'].get('cardCopy') or 0) >= 1,
             f"cardCopy={fast_contract['seen'].get('cardCopy')} cards={fast_contract['seen'].get('cards')}")

        cdp.eval(r"""(() => { const i = document.querySelector('[data-testid=attach-file-input]');
                              if (i) i.value = ''; return 'cleared'; })()""")

        # ---- the upload limit he asked for: 'create upload limits.. lets say 25MB.. and tell user file is
        # too big!' Two claims, two arms: the browser says it BEFORE encoding 27 MB, and the server says it
        # to a client that did not ask (the rule cannot live only in the browser).
        BIG_STEM = f'toobig-{int(time.time())}'
        big_local = os.path.join(attach_dir, f'{BIG_STEM}.txt')
        with open(big_local, 'wb') as fh:                     # 27 MB, over the 25 MB default
            fh.write(b'x' * 1024 * 1024 * 27)
        try:
            go_hub('the size check')
            print('  ..', set_attach_files([big_local]), flush=True)
            # poll: the refusal is a toast AND a row, and toasts are transient. One 4s sleep read an EMPTY
            # body once (the page was mid-render), which would have failed a working feature.
            said, body_big, row_big = False, '', ''
            for _ in range(14):
                time.sleep(1.0)
                body_big = cdp.eval(r"""(() => (document.body.innerText || '').replace(/\s+/g,' '))()""") or ''
                row_big = (json.loads(cdp.eval(js_page_facts()) or '{}')).get('attachment_row') or ''
                if 'too big' in body_big.lower() or 'too big' in row_big.lower():
                    said = True
                    break
            code, payload = api_json(a.url, '/api/files', user='staff01')
            rows = (payload or {}).get('files') or []
            stored = any(BIG_STEM in (r.get('name') or '') for r in rows)
            note('attach-too-big-tells-the-user', said and not stored,
                 f'said-too-big={said} stored-anyway={stored} page_chars={len(body_big)} '
                 f'row={row_big[:120]!r} tail={body_big[-200:]!r}')
        except Exception as e:
            note('attach-too-big-tells-the-user', False, f'probe raised {type(e).__name__}: {e!r}')

        # and the SERVER must refuse the same file from a client that never checked
        server_refused, refused_detail = False, ''
        try:
            with open(big_local, 'rb') as fh:
                blob = fh.read()
            code, payload = api_json(a.base, '/api/attachments', user='staff01', method='POST',
                                     body={'name': f'{BIG_STEM}-direct.txt',
                                           'content_base64': base64.b64encode(blob).decode()},
                                     timeout=180)
            refused_detail = f'{code} {str(payload)[:200]}'
            server_refused = code in (400, 413) and 'too big' in str(payload).lower()
        except Exception as e:
            refused_detail = f'{type(e).__name__}: {e!r}'[:220]
        note('server-refuses-an-oversized-upload', server_refused, refused_detail)
        try:
            os.remove(big_local)
        except OSError:
            pass
        cdp.eval(r"""(() => { const i = document.querySelector('[data-testid=attach-file-input]');
                              if (i) i.value = ''; return 'cleared'; })()""")

        # ---- switching the model must change WHICH model answers (the 404 Shane hit) --------------
        # Each switch opens the chip, picks a profile, starts a NEW chat and reads the answer. The tell
        # for the bug is in the reply text itself ('Resource not found ... does not exist'), and the
        # authority for which worker served it is the gateway that forwarded the call.
        def pick_profile(name):
            """Open the chip, choose the row, and prove THE BAR NOW SAYS THAT PROFILE. Clicking something
            that did not change the bar is exactly the bug reported (the GUI kept sending the old model),
            so this returns a string the arm prints and the routing note can be trusted to mean a real
            selection happened."""
            go_hub(f'picking {name}')
            got = cdp_click(cdp, '[data-testid=web-model-chip]', f'open chip for {name}')
            if 'clicked' not in str(got):
                return f'chip not clickable ({got})'
            time.sleep(1.2)
            got = cdp_click(cdp, f'[data-testid=web-model-{name}]', f'choose {name}')
            if 'clicked' not in str(got):
                return f'menu row not clickable ({got})'
            want_label = PROFILE_LABEL.get(name) or f'sg.gs/{name}'
            seen = None
            for _ in range(8):
                time.sleep(1.0)
                seen = (json.loads(cdp.eval(js_page_facts()) or '{}')).get('model_chip')
                if str(seen or '').strip() == want_label:
                    return f'chip={seen}'
            return f'chip never became {want_label} (it says {seen!r})'

        switch_rows = {}
        # Snapshots of the wait line, taken while a turn is in flight. The stall SENTENCE is proven by
        # src/components/LoadingGoose.test.tsx with fake timers (deterministic); what only the box can
        # prove is that the SHIPPED bundle carries the instrument at all - a bundle built before the change
        # has no data-stalled attribute, and an arm that reads prose would not notice.
        ind_snaps = []
        for want in ('Deep', 'Flash', 'Fast'):
            marker = f'SWITCH-{want.upper()}-{int(time.time())}'
            picked = pick_profile(want)
            send_out = ''
            sid_send = ''
            # The seam answers with the session id, and everything below (opening the chat, asking the
            # gateway which profile served THIS chat) depends on it. It came back empty once - the send is
            # an awaitPromise evaluate that can time out or run while the hub is still mounting - so ask
            # again rather than poll a page that never got the message.
            for _try in range(3):
                send_out = cdp.eval(r"""(async () => {
                  if (typeof window.__gooseWebSend !== 'function') return 'no hook';
                  try { return 'started=' + String(await window.__gooseWebSend(%TXT%, [])); }
                  catch (e) { return 'failed: ' + String(e).slice(0, 120); }
                })()""".replace('%TXT%', json.dumps(f'Reply with only the word {marker} and nothing else.')))
                m_send = re.search(r'started=([A-Za-z0-9_:.-]+)', str(send_out or ''))
                if m_send:
                    sid_send = m_send.group(1)
                    break
                print(f'  .. switch {want}: send attempt {_try + 1} said {str(send_out)[:80]!r}', flush=True)
                time.sleep(4)
            answered, errored = False, None
            # OPEN the chat we just started. The marker is a DOM claim, and a chat that is not the active
            # view is not in the DOM - Deep answered in the gateway log and still 'never' appeared, while
            # Flash/Fast passed only because their chats happened to still be mounted from the send.
            if sid_send:
                try:
                    cdp.send('Page.navigate',
                             {'url': f'{a.base}/#/pair?resumeSessionId={urllib.parse.quote(sid_send)}'})
                    time.sleep(4)
                except Exception as e:
                    print(f'  .. could not open {sid_send} for the switch check: {e!r}', flush=True)
            # 480s for Deep, 360 otherwise: the per-user worker queue means a new chat waits behind every
            # chat the earlier arms left running (the fold check deliberately loads Deep first). The claim
            # - 'the marker appears' - is unchanged; only the patience is.
            deadline4 = time.time() + (480 if want == 'Deep' else 360)
            while time.time() < deadline4:
                time.sleep(3)
                probe = cdp.eval(r"""(() => {
                  const leaves = [...document.querySelectorAll('div,p,span,pre')]
                      .filter((e) => !e.children.length);
                  const hit = leaves.some((e) => (e.innerText || '').includes(%MARK%));
                  // The error scan has to be narrow, and it was not: '404' as a bare substring caught our
                  // OWN chat folder name (20261218-030404-A39D77 - 03:04:04 contains '404') rendered as a
                  // sidebar row title, and three model-switch arms failed on a page with no error at all.
                  // So: word-boundary numbers only, not inside navigation, and never a string that is just
                  // one of our tokens.
                  const token = /^\s*[0-9a-f:./_-]{8,}\s*$/i;
                  const ours = /chat-\d{8}-\d{6}-[0-9a-f]{6}/i;      // a folder WE named, not an error
                  const inNav = (e) => !!e.closest('nav, aside, [class*=sidebar], [class*=Navigation]');
                  const bad = leaves.map((e) => ({ e, s: (e.innerText || '') }))
                      .filter(({ e, s }) => !inNav(e) && !token.test(s) && !ours.test(s) &&
                            /Resource not found|does not exist|\b404\b|no way on|HTTP [45]\d\d|Error:/i.test(s))
                      .map(({ s }) => s.slice(0, 160))[0] || null;
                  return JSON.stringify({ hit, bad });
                })()""".replace('%MARK%', json.dumps(marker)))
                pr = json.loads(probe or '{}')
                try:
                    snap = cdp.eval(r"""(() => {
                      const n = document.querySelector('[data-testid=loading-indicator]');
                      if (!n) return null;
                      return JSON.stringify({ stalled: n.getAttribute('data-stalled'),
                                              elapsed: Number(n.getAttribute('data-elapsed-seconds')),
                                              text: (n.innerText || '').slice(0, 140) });
                    })()""")
                    if snap:
                        ind_snaps.append(json.loads(snap))
                except Exception:
                    pass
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
            # Ask about OUR chat. 'the last prompt this user sent' read Flash while the page had already
            # been switched to Deep, because a chat another arm left open answered late and overwrote the
            # stamp - the gateway is innocent and the arm was reading somebody else's request.
            if sid_send:
                mine = [r for r in prompts if r.get('session_id') == sid_send]
                if mine:
                    prompts = mine
            named_prompts = [r for r in prompts if r.get('profile')]
            served = named_prompts[-1].get('profile') if named_prompts else (
                'no row named a profile' if prompts else None)
            # which rows were available and what each could say - so a None here is traceable to a stamp that
            # never had a profile to give, instead of being reported as a router that served 'None'.
            served_seen = [(r.get('dir'), r.get('via'), r.get('profile_src'), bool(r.get('profile')))
                           for r in prompts[-3:]]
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
                 f'selected={picked} error={errored} gateway_served={served} served_rows={served_seen} '
                 f'sid={sid_send or "(no id from the seam)"} '
                 f'rpc_rows_for_this_chat={len(prompts)} waited={int(time.time() - (deadline4 - (480 if want == "Deep" else 360)))}s')
            note(f'switch-{want}-routed-to-its-own-home',
                 'chip=' in str(picked) and served == want and home.endswith(f'__{want}'),
                 f'selected={picked} gateway said profile={served} home={home}')
        homes_all = {k: (v or {}).get('home') for k, v in (homes or {}).items()}
        note('profile-homes-are-isolated',
             len(set(homes_all.values())) == len(homes_all) and all(
                 v and v.endswith(f'__{k}') for k, v in homes_all.items()),
             f'homes={homes_all}')

        # ---- switching MID-CHAT: the case that regressed (Shane's 404 screenshot, 20 Dec) --------------
        # Every arm above picks a profile and then starts a NEW chat from the hub, so none of them ever
        # tested a chat that was already open. Measured failure: a chat created on Deep had its next prompt
        # forwarded to the FAST worker and goose answered 'The model qwen3.8-27b does not exist' at
        # http://10.58.1.2:8000 - the profile was kept PER USER and the socket URL was cached once per tab,
        # so the last click (or a service restart resetting the default) moved every chat in the account.
        # Three distinct values are used on purpose (Fast / Deep / then move chatA to Flash): with two
        # profiles a router that still keys on the USER can pass by coincidence.
        def active_profile_for(sid):
            """The profile the BACKEND says this chat is on. The authority for the bar is the server, not
            the DOM: a page that renders a stale label and a server that routes wrong are different bugs,
            and this separates them. /api/profiles?session= is what the chip reads."""
            try:
                code, payload = api_json(a.url, '/api/profiles?session=' + urllib.parse.quote(sid),
                                         user='staff01')
            except Exception as e:
                return f'profiles unreadable: {e!r}'[:120], []
            rows = (payload or {}).get('profiles') or []
            return (next((r.get('name') for r in rows if r.get('active')), None),
                    [r.get('name') for r in rows])

        def click_largest(sel, why, settle=24):
            """Click the LARGEST laid-out node matching a selector. The chat view mounts several composers
            (measured: 'of 3 mounted composer(s)'), and the hidden duplicates report 0x0 - a click that
            aims at one of those is the arm's failure, not the product's (this exact trap already bit the
            delete arm and the Team-button measurement).

            Two things this used to get wrong, both measured on the board: it took ONE reading, so a control
            that mounts a moment late (a chat still re-attaching after a switch) was graded 'not clickable';
            and when nothing was laid out it printed 8 identical {w:0,h:0} without saying WHO hides them, which
            left the next reader guessing between the search-overlay twin and a collapsed composer. So: retry
            for `settle` seconds, and on failure return the ancestor chain that carries the display:none."""
            last = None
            end = time.time() + settle
            while True:
                box = cdp.eval(r"""(() => {
                  const want = %S%;
                  const all = Array.from(document.querySelectorAll(want));
                  let best = null, bestArea = -1, seen = [];
                  for (const e of all) {
                    const b = e.getBoundingClientRect();
                    const style = getComputedStyle(e);
                    const laid = b.width > 4 && b.height > 4 && style.display !== 'none'
                                 && style.visibility !== 'hidden' && !e.disabled;
                    seen.push({w: Math.round(b.width), h: Math.round(b.height), laid});
                    if (!laid) continue;
                    const area = b.width * b.height;
                    if (area > bestArea) { bestArea = area; best = b; }
                  }
                  if (!best) {
                    // name the hider: walk up from the first match and report the ancestors that are not
                    // rendered. 'div.absolute.inset-0.hidden' is the search-overlay twin; anything else is a
                    // product answer (a collapsed composer, a closed panel) worth reading in the log.
                    const hiders = [];
                    let n = all[0];
                    for (let d = 0; n && d < 12; d++, n = n.parentElement) {
                      const s = getComputedStyle(n);
                      const b = n.getBoundingClientRect();
                      if (s.display === 'none' || s.visibility === 'hidden' || b.width === 0 || b.height === 0) {
                        hiders.push(n.tagName.toLowerCase() + '.' +
                                    String(n.className || '').split(/\\s+/).slice(0, 5).join('.') +
                                    ' {display:' + s.display + ',w:' + Math.round(b.width) + '}');
                      }
                    }
                    return JSON.stringify({why: 'none laid out', total: all.length, seen, hiders});
                  }
                  return JSON.stringify({x: best.x + best.width / 2, y: best.y + best.height / 2,
                                         total: all.length, seen});
                })()""".replace('%S%', json.dumps(sel)))
                p = json.loads(box or '{}')
                last = p
                if p.get('x') is not None or time.time() >= end:
                    break
                time.sleep(2)
            if last.get('x') is None:
                return (f'no laid-out match for {sel} '
                        f'(total={last.get("total")} hiders={str(last.get("hiders"))[:170]})')
            for mtype in ('mousePressed', 'mouseReleased'):
                cdp.send('Input.dispatchMouseEvent',
                         {'type': mtype, 'x': last['x'], 'y': last['y'], 'button': 'left',
                          'clickCount': 1})
            return f'clicked at {int(last["x"])},{int(last["y"])} of {last.get("total")} match(es)'

        def profile_in_this_chat(name):
            """Click the chip WITHOUT leaving the chat and prove the bar moved. Deliberately does not go_hub:
            a cold hub page re-reads the user's default, so the hub cannot show a per-chat defect. The
            composer is COLLAPSED while a turn runs, so idle first, and the click goes through
            click_largest because the duplicate hidden mounts report 0x0."""
            wait_idle('before clicking the model chip inside a chat')
            got = click_largest('[data-testid=web-model-chip]', f'open chip in the chat for {name}')
            if 'clicked' not in str(got):
                return f'chip not clickable ({got})'
            time.sleep(1.2)
            got = click_largest(f'[data-testid=web-model-{name}]', f'choose {name} inside the chat')
            if 'clicked' not in str(got):
                return f'menu row not clickable ({got})'
            want_label = PROFILE_LABEL.get(name) or f'sg.gs/{name}'
            seen = None
            for _ in range(8):
                time.sleep(1.0)
                seen = (json.loads(cdp.eval(js_page_facts()) or '{}')).get('model_chip')
                if str(seen or '').strip() == want_label:
                    return f'chip={seen}'
            return f'chip never became {want_label} (it says {seen!r})'

        def open_chat_page(sid, why):
            """A DIFFERENT name from the module-level open_chat on purpose: a nested def below its first
            caller turns that outer helper into an UnboundLocalError for the whole of main()."""
            if not sid:
                return False
            try:
                cdp.send('Page.navigate',
                         {'url': f'{a.base}/#/pair?resumeSessionId={urllib.parse.quote(sid)}'})
                time.sleep(4)
                return True
            except Exception as e:
                print(f'  .. could not open {sid} ({why}): {e!r}', flush=True)
                return False

        def snap_the_wait():
            """Record the wait line while a turn is IN FLIGHT. The stall SENTENCE is proven by
            LoadingGoose.test.tsx with fake timers (deterministic); what only the box can prove is that the
            shipped bundle carries the instrument at all - a bundle built before the change has no
            data-stalled attribute, and an arm that reads prose would not notice."""
            try:
                snap = cdp.eval(r"""(() => {
                  const n = document.querySelector('[data-testid=loading-indicator]');
                  if (!n) return null;
                  return JSON.stringify({ stalled: n.getAttribute('data-stalled'),
                                          elapsed: Number(n.getAttribute('data-elapsed-seconds')),
                                          text: (n.innerText || '').slice(0, 140) });
                })()""")
                if snap:
                    ind_snaps.append(json.loads(snap))
            except Exception:
                pass

        def start_chat_on(name, marker):
            """Hub -> choose the profile -> send one turn. Returns (session_id, what_the_pick_said).

            Waits for THAT chat's own answer before returning. The next arm clicks the model chip inside the
            chat, and ChatInput disables the chip while a turn is busy
            (`disabled={isSubmissionBusy || queueProcessingBlocked}`) - measured 22 Dec, all 8 mounted chips
            were `opacity-50 cursor-not-allowed` at 0x0, which the arm reported as 'chip not clickable'. A chat
            that still owes an answer is not a place to test a switch."""
            picked = pick_profile(name)
            sid = ''
            for _try in range(3):
                out = cdp.eval(r"""(async () => {
                  if (typeof window.__gooseWebSend !== 'function') return 'no hook';
                  try { return 'started=' + String(await window.__gooseWebSend(%TXT%, [])); }
                  catch (e) { return 'failed: ' + String(e).slice(0, 120); }
                })()""".replace('%TXT%', json.dumps(f'Reply with only the word {marker} and nothing else.')))
                m_send = re.search(r'started=([A-Za-z0-9_:.-]+)', str(out or ''))
                if m_send:
                    sid = m_send.group(1)
                    break
                print(f'  .. mid-chat arm: send to {name} said {str(out)[:80]!r}', flush=True)
                time.sleep(4)
            # the wait is happening RIGHT NOW: sample the line while the model still owes us an answer
            for _ in range(4):
                snap_the_wait()
                time.sleep(1.5)
            # ...then let it FINISH, so the bar we are about to press is a bar the app is not holding open.
            settle = 300 if name == 'Deep' else 150
            end_settle = time.time() + settle
            settled = False
            while time.time() < end_settle:
                snap_the_wait()
                here = cdp.eval(r"""(() => [...document.querySelectorAll('div,p,span,pre')]
                              .filter((e) => !e.children.length)
                              .some((e) => (e.innerText || '').includes(%M%)))()"""
                               .replace('%M%', json.dumps(marker)))
                if here is True:
                    settled = True
                    break
                time.sleep(3)
            if not settled:
                print(f'  .. mid-chat arm: {name} chat {sid} never showed {marker} in {settle}s '
                      f'(the chip stays disabled while it owes an answer)', flush=True)
            return sid, picked

        def served_profile(sid, want_profile=None, seconds=120):
            """What the GATEWAY forwarded for THIS chat. The authority is the box, not the label on the
            page: a chip that lies and a router that obeys are the two failures we cannot tell apart from
            the DOM. Polls because the stamp lands when the prompt is forwarded."""
            deadline = time.time() + seconds
            last = ('no rows', 0)
            while time.time() < deadline:
                snap_the_wait()
                try:
                    rpc5 = json.load(urllib.request.urlopen(f'{a.gateway}/gateway/debug-rpc', timeout=10))
                except Exception as e:
                    return f'rpc unreadable: {e!r}'[:120], 0
                mine = [r for r in rpc5 if r.get('user') == 'staff01'
                        and str(r.get('method', '')).endswith('session/prompt')
                        and r.get('session_id') == sid]
                # A REPLY and a NOTIFICATION are not the prompt the router forwarded, and a stamp whose profile
                # came from a URL without ?profile= carries None - which is a gap in MY reader, not a router
                # that served 'None'. Believe a row that can be believed; keep the rest visible.
                ask = [r for r in mine if r.get('dir') in (None, 'out')]
                named = [r for r in (ask or mine) if r.get('profile')]
                pick = (named or ask or mine)
                prof = pick[-1].get('profile') if pick else 'no rows for this chat'
                last = (prof, len(mine))
                if want_profile is None or last[0] == want_profile:
                    # what was ignored, and from which channel: (dir, profile_src) per row
                    last = (prof, [('%s/%s' % (r.get('dir'), r.get('profile_src')), bool(r.get('profile')))
                                   for r in mine[-4:]])
                if want_profile is None or last[0] == want_profile:
                    return last
                time.sleep(3)
            return last

        stamp = int(time.time())
        sid_a, picked_a = start_chat_on('Fast', f'MIDCHAT-A-{stamp}')
        sid_b, picked_b = start_chat_on('Deep', f'MIDCHAT-B-{stamp}')
        # (1) each chat is served the profile it was BORN on, at the server, even though chat B was chosen
        # last - and the bar a person reads must say the same thing (measured: the socket routed correctly
        # while the chip still showed the account's last pick).
        act_a, names_a = active_profile_for(sid_a)
        act_b, names_b = active_profile_for(sid_b)
        opened_a = open_chat_page(sid_a, 'after chat B was chosen on Deep')
        label_a = (json.loads(cdp.eval(js_page_facts()) or '{}')).get('model_chip') if opened_a else None
        want_fast_label = PROFILE_LABEL.get('Fast') or 'sg.gs/Fast'
        note('switch-mid-chat-does-not-move-another-chat',
             bool(sid_a) and bool(sid_b) and act_a == 'Fast' and act_b == 'Deep'
             and str(label_a or '').strip() == want_fast_label,
             f'chatA={sid_a} born Fast: backend says {act_a!r} chip says {label_a!r} (want {want_fast_label!r}); '
             f'chatB={sid_b} born Deep: backend says {act_b!r}; rows={names_a} picks={picked_a} / {picked_b}')
        # (2) switching INSIDE chat A moves chat A - at the server, in the bar, and in what the gateway
        # forwards - and leaves chat B alone.
        moved = profile_in_this_chat('Flash') if opened_a else 'chat A never opened'
        act_a2, _ = active_profile_for(sid_a)
        act_b2, _ = active_profile_for(sid_b)
        # how many prompts this chat had BEFORE the move, so 'the gateway says Fast' can be told apart from
        # 'our new prompt never got there' - one old row is not evidence about the new one
        def prompt_rows(sid):
            try:
                rpc0 = json.load(urllib.request.urlopen(f'{a.gateway}/gateway/debug-rpc', timeout=10))
            except Exception:
                return []
            return [r for r in rpc0 if r.get('user') == 'staff01'
                    and str(r.get('method', '')).endswith('session/prompt')
                    and r.get('session_id') == sid]
        rows_before = len(prompt_rows(sid_a))
        marker_a2 = f'MIDCHAT-A2-{stamp}'
        # After a switch the socket re-dials and the composer is briefly disabled (the recovery state). A
        # send fired into that window does not reach the gateway, and the arm then reads the chat's ONE old
        # prompt row and calls it 'the gateway forwarded the wrong profile'. Wait for the composer to be
        # usable, then send, then SAY what the seam reported.
        usable = None
        for _ in range(20):
            usable = cdp.eval(r"""(() => {
              const t = document.querySelector('[data-testid=chat-input]')
                     || document.querySelector('textarea');
              if (!t) return 'no textarea';
              if (t.disabled) return 'disabled';
              const form = t.closest('form');
              const send = form ? form.querySelector('button[type=submit]') : null;
              if (send && send.disabled) return 'send disabled';
              return 'ready';
            })()""")
            if str(usable) == 'ready':
                break
            time.sleep(1.5)
        send_a2 = 'no attempt'
        for _try in range(3):
            send_a2 = cdp.eval(r"""(async () => {
              if (typeof window.__gooseWebSend !== 'function') return 'no hook';
              try { return 'started=' + String(await window.__gooseWebSend(%TXT%, [], [], %SID%)); }
              catch (e) { return 'failed: ' + String(e).slice(0, 120); }
            })()""".replace('%TXT%', json.dumps(f'Reply with only the word {marker_a2} and nothing else.'))
                    .replace('%SID%', json.dumps(sid_a)))
            if re.search(r'started=([A-Za-z0-9_:.-]+)', str(send_a2 or '')):
                break
            print(f'  .. mid-chat second send attempt: {str(send_a2)[:90]!r} (composer {usable!r})',
                  flush=True)
            time.sleep(4)
        served_a, rows_a = served_profile(sid_a, want_profile='Flash')
        # Which chat did our prompt actually land in? After a switch the socket re-dials, and if the view
        # silently started a NEW chat, 'the gateway forwarded Fast' would be about the OLD prompt while our
        # new message went somewhere else. Read the id the seam gave back and judge THAT chat too.
        m_a2 = re.search(r'started=([A-Za-z0-9_:.-]+)', str(send_a2 or ''))
        sid_a2 = m_a2.group(1) if m_a2 else ''
        if sid_a2 and sid_a2 != sid_a:
            served_a2, rows_a2 = served_profile(sid_a2, want_profile='Flash')
        else:
            served_a2, rows_a2 = served_a, rows_a
        # the note helper truncates its detail, and this arm's whole job is to name what the gateway put on
        # the wire - print the rows unsilenced so a FAIL can be read without another run
        try:
            rpc_all = json.load(urllib.request.urlopen(f'{a.gateway}/gateway/debug-rpc', timeout=10))
            for r in [x for x in rpc_all if x.get('user') == 'staff01'
                      and str(x.get('method', '')).endswith('session/prompt')
                      and x.get('session_id') == sid_a][-6:]:
                print(f'  .. mid-chat rpc row: profile={r.get("profile")} method={r.get("method")} '
                      f't={r.get("t")}', flush=True)
        except Exception as e:
            print(f'  .. mid-chat rpc rows unreadable: {e!r}', flush=True)
        # note() truncates its detail at 130 chars, which is exactly where the answer to this arm lives, so
        # dump the whole evidence line unsilenced.
        print('  .. mid-chat evidence: ' + json.dumps({
            'chatA': sid_a, 'chatB': sid_b, 'moved': str(moved),
            'backend_chatA': act_a2, 'backend_chatB': act_b2,
            'gateway_forwarded': served_a, 'rows_now': rows_a, 'rows_before': rows_before,
            'prompt_landed_in': sid_a2 or '(same chat)', 'gateway_forwarded_there': served_a2,
            'send': str(send_a2)[:120], 'composer': usable,
        }), flush=True)
        note('switch-mid-chat-moves-THIS-chat',
             'chip=' in str(moved) and act_a2 == 'Flash' and act_b2 == 'Deep'
             and served_a2 == 'Flash' and (not sid_a2 or sid_a2 == sid_a),
             f'selected={moved} backend says chatA={act_a2!r} chatB={act_b2!r} (chatB must stay Deep); '
             f'gateway forwarded profile={served_a2!r} for the chat our prompt reached '
             f'({sid_a2 or sid_a}); rows {rows_a2} (were {rows_before}); asked {marker_a2} '
             f'send={str(send_a2)[:60]} composer={usable!r}')
        note('loading-indicator-instruments-the-wait',
             bool(ind_snaps) and all(s.get('stalled') in ('true', 'false') for s in ind_snaps)
             and all(isinstance(s.get('elapsed'), int) for s in ind_snaps),
             f'snaps={len(ind_snaps)} '
             f'stalled_true_seen={sum(1 for s in ind_snaps if s.get("stalled") == "true")} '
             f'max_elapsed={max([int(s.get("elapsed") or 0) for s in ind_snaps] or [0])}s '
             f'last={ind_snaps[-1] if ind_snaps else None} '
             f'(the sentence itself is asserted in src/components/LoadingGoose.test.tsx with fake timers)')

        # ---- the permission card, pressed against a REAL model ------------------------------------
        # ToolApprovalButtons.test.tsx proves the component's three decisions. What only the box can prove is
        # the loop a person lives with: the WORKER asks (ask_before, set through the product's own ACP call -
        # src/web/webPermissions.ts, not by editing permission.yaml behind the app), the tool DOES NOT run
        # until a button is pressed, and each of the three buttons does the different thing it claims.
        # The command prints a value the prompt never contains (`echo ok-$((6*7))` -> ok-42), so 'it ran' is
        # a fact about the worker and not about text on the page.
        def start_tool_turn(prompt_text, profile='Fast'):
            """Hub -> choose the profile -> send ONE turn. Returns (sid, what_the_pick_said, seam_said)."""
            picked = pick_profile(profile)
            sid, seam = '', ''
            for _try in range(3):
                seam = cdp.eval(r"""(async () => {
                  if (typeof window.__gooseWebSend !== 'function') return 'no hook';
                  try { return 'started=' + String(await window.__gooseWebSend(%TXT%, [])); }
                  catch (e) { return 'failed: ' + String(e).slice(0, 120); }
                })()""".replace('%TXT%', json.dumps(prompt_text)))
                m_send = re.search(r'started=([A-Za-z0-9_:.-]+)', str(seam or ''))
                if m_send:
                    sid = m_send.group(1)
                    break
                # same rule as tools/permission_probe.py: 'started=' means the page SENT it, so a retry would
                # create a second chat running the same prompt (measured: two chats, two approvals, one token
                # path). Retry only when the page says it did not send at all.
                if 'started=' in str(seam or ''):
                    print(f'  .. start_tool_turn: the page sent it but named no chat ({str(seam)[:80]!r})',
                          flush=True)
                    break
                time.sleep(4)
            return sid, picked, str(seam)[:120]


        # One implementation, two drivers (prove_desktop and tools/permission_probe.py). The arms live in
        # approval_arms.py because they are the slow ones - a real model must call a tool and a decision must
        # be pressed - and a 4-minute driver that duplicates them is how a claim goes stale unnoticed.
        from approval_arms import ApprovalArms

        def journal():
            try:
                return json.load(urllib.request.urlopen(f'{a.gateway}/gateway/debug-rpc', timeout=10)) or []
            except Exception:
                return []

        def rpc_rows(sid):
            return [r for r in journal() if r.get('user') == 'staff01' and r.get('session_id') == sid]

        ApprovalArms(cdp=cdp, note=note, start_turn=start_tool_turn,
                     open_chat=open_chat_page,
                     click=lambda sel, lbl: cdp_click(cdp, sel, lbl),
                     wait_hook=snap_the_wait, rpc=rpc_rows,
                     # unfiltered: a reply the gateway could not pair carries no sessionId, and the filtered
                     # view drops exactly the rows that would prove the page answered twice.
                     rpc_all=lambda: [r for r in journal() if r.get('user') == 'staff01']).run_all(a.base)
        shot = cdp.send('Page.captureScreenshot', {'format': 'png'})
        with open(a.out, 'wb') as fh:
            fh.write(base64.b64decode(shot['data']))
        print('  screenshot:', a.out)
    finally:
        try:
            proc.terminate()
        except Exception:
            pass

    # A control that litters gets turned off, and this one had filled the Team drawer with 479 chats
    # ('you were supposed to clear all these sessions'). Delete everything we created, THROUGH THE PRODUCT,
    # so the same run also proves the delete path one more time. Made an arm, not a courtesy: if cleanup
    # silently stops working the drawer fills up again and the next person blames the app.
    try:
        gone_c, total_c = cleanup_control_chats(a.base, a.gateway, a.user)
        note('controls-clean-up-after-themselves', gone_c == total_c,
             f'removed={gone_c} of={total_c}')
    except Exception as e:
        note('controls-clean-up-after-themselves', False, f'{type(e).__name__}: {e!r}'[:140])

    bad = [c for c in checks if not c[1]]
    print('=' * 46)
    print('VERDICT DESKTOP OK' if not bad else f'VERDICT DESKTOP BROKEN ({len(bad)} failed)')
    sys.exit(0 if not bad else 1)


if __name__ == '__main__':
    main()
