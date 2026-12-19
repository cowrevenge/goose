"""Match the Claude reference: after a turn that CREATES a file, what does the page show?

He sent a screenshot of the target (Claude): an 'Outputs' rail docked on the right listing the file the
run produced ('Testymctest / TXT'), plus an inline 'Created a file' card under the answer. His two asks in
one line: the bottom summary of files produced in that run, and a right-side collapse of all files in the
chat - and 'do not cover the admin button... so put admin left of it slightly'.

Before changing anything I need the state of OUR page in the same situation, because my last probe was
measured on a chat that had not loaded (it reported `files: 0 mounted`, which is why I nearly 'fixed' a
button that is actually at x=1288 and hit-testable). So this drives a real turn that writes a file into the
chat's folder - the same prompt he used - and then reports, with rects:

  - the Team button (web-admin-toggle) and the Chat-files toggle (web-files-toggle): where each is, whether
    each is the topmost element at its own centre (the swallowing-band failure mode we have been bitten by),
  - any per-turn file card in the answer ('Created a file' / an Outputs rail / a row naming the file),
  - and what the chat-files endpoint says for that session, so 'the summary is missing' can be separated
    from 'the backend has no files to show'.

Run: python admin_button_where.py            # against http://10.0.0.93/
"""
import json
import os
import sys
import time
import urllib.parse
import urllib.request

sys.path.insert(0, r'C:\goose-src\cow\web')
for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding='utf-8', errors='replace')
    except Exception:
        pass
import prove_sso as PS  # noqa: E402

BASE = os.environ.get('BASE', 'http://10.0.0.93')
GATEWAY = os.environ.get('GW', 'http://10.0.0.93:3281')
FILE_NAME = 'testymctest.txt'
PROMPT = (f'Use your shell to run exactly: seq 1 100 > {FILE_NAME} && wc -l {FILE_NAME}. '
          f'Then tell me what it printed.')

# He, 19 Dec: 'attachments are showing up in the list of files the chat made.. which is wrong'. The composer
# writes an attachment into the SAME folder the agent works in, so this posts one through the real upload
# route after the turn and requires BOTH output surfaces to ignore it while still listing what the agent
# wrote. Without this arm the probe would keep saying MATCHES THE REFERENCE with attachments leaking in.
ATTACH_NAME = f'attached-{int(time.time())}.txt'
ATTACH_BODY = 'a file the human attached, not something this run produced\n'


def post_attachment(base, cookie, sid, name, text):
    """POST /api/attachments the way webUpload.ts does, so the file lands in this chat's folder."""
    import base64
    body = json.dumps({'name': name,
                       'content_base64': base64.b64encode(ATTACH_BODY.encode()).decode(),
                       'session': sid}).encode()
    rq = urllib.request.Request(base + '/api/attachments', data=body, method='POST',
                                headers={'Content-Type': 'application/json',
                                         'Cookie': f'cowweb_session={cookie}'})
    try:
        with urllib.request.urlopen(rq, timeout=25) as r:
            return r.status, r.read().decode()[:200]
    except Exception as e:
        return None, repr(e)[:160]


def files_for(base, cookie, sid):
    """What the backend says this chat has, so 'the rail hid it' can be separated from 'it was never there'."""
    rq = urllib.request.Request(BASE + '/api/files?session=' + urllib.parse.quote(sid),
                               headers={'Cookie': f'cowweb_session={cookie}'})
    try:
        j = json.loads(urllib.request.urlopen(rq, timeout=25).read().decode() or '{}')
    except Exception as e:
        return {'error': repr(e)[:120], 'files': []}
    return {'files': [{'name': f.get('name'), 'uploaded': f.get('uploaded')}
                      for f in (j.get('files') or [])]}


def geom(cdp):
    return json.loads(cdp.eval(r"""(() => {
      const info = (sel) => Array.from(document.querySelectorAll(sel)).map((e) => {
        const b = e.getBoundingClientRect();
        const cs = getComputedStyle(e);
        const cx = b.left + b.width / 2, cy = b.top + b.height / 2;
        const top = (b.width > 0 && b.height > 0) ? document.elementFromPoint(cx, cy) : null;
        return { rect: { x: Math.round(b.left), y: Math.round(b.top),
                         w: Math.round(b.width), h: Math.round(b.height) },
                 display: cs.display, visibility: cs.visibility, opacity: cs.opacity,
                 z: cs.zIndex, position: cs.position,
                 topmost_at_own_centre: top ? (top.tagName + '.' + String(top.className || '').slice(0, 46)) : null,
                 is_self_or_child: !!(top && (top === e || e.contains(top))) };
      });
      const body = document.body.innerText || '';
      // What a per-turn file summary would look like. Named patterns, so an absence means something.
      const cards = Array.from(document.querySelectorAll('div,button,a'))
        .filter((e) => !e.children.length && new RegExp(%N%, 'i').test(e.innerText || ''))
        .slice(0, 6)
        .map((e) => ({ tag: e.tagName, text: (e.innerText || '').replace(/\s+/g, ' ').slice(0, 70),
                       rect: (() => { const b = e.getBoundingClientRect();
                                      return { x: Math.round(b.left), y: Math.round(b.top),
                                               w: Math.round(b.width), h: Math.round(b.height) }; })() }));
      const headers = Array.from(document.querySelectorAll('h1,h2,h3,h4,div,span'))
        .filter((e) => !e.children.length && /^(outputs|files|artifacts|produced)/i.test((e.innerText || '').trim()))
        .slice(0, 6)
        .map((e) => ({ tag: e.tagName, text: (e.innerText || '').trim().slice(0, 30),
                       x: Math.round(e.getBoundingClientRect().left),
                       y: Math.round(e.getBoundingClientRect().top) }));
      // The LARGEST laid-out match, not the first. Hidden duplicate mounts (the 'absolute inset-0 hidden'
      // tab-strip copies) report 0x0, and comparing those made the overlap test unable to fire - the
      // instrument said 'no overlap' about rectangles that were not the buttons at all.
      const rectOf = (sel) => {
        let best = null;
        for (const e of document.querySelectorAll(sel)) {
          const b = e.getBoundingClientRect();
          if (!(b.width > 2 && b.height > 2)) continue;
          if (!best || b.width * b.height > best.w * best.h) {
            best = { x: Math.round(b.left), y: Math.round(b.top),
                     w: Math.round(b.width), h: Math.round(b.height) };
          }
        }
        return best;
      };
      const hit = (sel) => {
        // same rule as rectOf: the largest laid-out match. There is one BaseChat mounted PER open chat, so
        // every one of these selectors has several hits and only one is on screen.
        let best = null;
        for (const e of document.querySelectorAll(sel)) {
          const b = e.getBoundingClientRect();
          if (!(b.width > 2 && b.height > 2)) continue;
          if (!best || b.width * b.height > best.el.getBoundingClientRect().width
                                       * best.el.getBoundingClientRect().height) best = { el: e };
        }
        if (!best) {
          return { present: document.querySelectorAll(sel).length > 0, laid_out: false,
                   clickable: false, note: 'mounted but 0x0 (a hidden duplicate)' };
        }
        const e = best.el;
        const b = e.getBoundingClientRect();
        const top = document.elementFromPoint(b.left + b.width / 2, b.top + b.height / 2);
        return { present: true, laid_out: true,
                 rect: { x: Math.round(b.left), y: Math.round(b.top),
                         w: Math.round(b.width), h: Math.round(b.height) },
                 clickable: !!(top && (top === e || e.contains(top))),
                 topmost: top ? (top.tagName + '.' + String(top.className || '').slice(0, 40)) : null };
      };
      // Non-overlap is the claim he made ('do not cover the admin button'), so compute it rather than
      // eyeball a screenshot. Two rects count as colliding only if they share real area.
      const R = { rail: rectOf('[data-testid=web-outputs-rail]'),
                  admin: rectOf('[data-testid=web-admin-toggle]'),
                  files: rectOf('[data-testid=web-files-toggle]') };
      const hits = (a, b) => (!a || !b) ? false :
        !(a.x + a.w <= b.x || b.x + b.w <= a.x || a.y + a.h <= b.y || b.y + b.h <= a.y);
      return JSON.stringify({
        viewport: { w: innerWidth, h: innerHeight }, hash: (location.hash || '').slice(0, 70),
        admin: info('[data-testid=web-admin-toggle]'),
        files: info('[data-testid=web-files-toggle]'),
        panel: info('[data-testid=web-files-panel]'),
        rail: R.rail, rects: R,
        overlap: { admin_over_files: hits(R.admin, R.files),
                   admin_over_rail: hits(R.admin, R.rail),
                   files_over_rail: hits(R.files, R.rail) },
        hit_test: { admin: hit('[data-testid=web-admin-toggle]'),
                    files: hit('[data-testid=web-files-toggle]'),
                    rail: hit('[data-testid=web-outputs-rail]') },
        file_mentions: cards, rail_headers: headers,
        rail_rows: Array.from(document.querySelectorAll('[data-testid^="web-outputs-row-"]'))
                        .map((e) => (e.innerText || '').replace(/\s+/g, ' ').trim().slice(0, 60)),
        // The bottom 'this run produced' strip, and where it sits relative to the composer. It renders
        // NOTHING when the turn produced no files, so 'absent' is a legitimate answer - what would be a bug
        // is a file existing in the chat folder after this turn and the strip not naming it.
        turn_strip: (() => {
          const t = document.querySelector('[data-testid=web-turn-outputs]');
          if (!t) return null;
          const b = t.getBoundingClientRect();
          return { text: (t.innerText || '').replace(/\s+/g, ' ').trim().slice(0, 120),
                   rect: { x: Math.round(b.left), y: Math.round(b.top),
                           w: Math.round(b.width), h: Math.round(b.height) },
                   above_composer: (() => {
                     const c = document.querySelector('textarea,[contenteditable=true]');
                     if (!c) return null;
                     return Math.round(c.getBoundingClientRect().top) >= Math.round(b.bottom);
                   })() };
        })(),
        rail_session: (() => { const r = document.querySelector('[data-testid=web-outputs-rail]');
                               return r ? (r.getAttribute('data-session') || '') : null; })(),
        // The per-turn cards. The claim is WHERE they live: inside the scrollable conversation, so a person
        // scrolling up sees the files under the answer that made them - not in a fixed window above the
        // composer. The ScrollArea carries data-drop-zone, and the old strip sat OUTSIDE it, so that
        // attribute is the difference between 'in the text' and 'in the window'.
        turn_cards: (() => {
          const out = [];
          for (const t of document.querySelectorAll('[data-testid=web-turn-outputs]')) {
            const b = t.getBoundingClientRect();
            out.push({ text: (t.innerText || '').replace(/\s+/g, ' ').trim().slice(0, 120),
                       in_conversation: !!t.closest('[data-drop-zone]'),
                       y: Math.round(b.top), h: Math.round(b.height),
                       links: Array.from(t.querySelectorAll('a')).map(
                         (a) => ({ name: (a.innerText || '').trim(),
                                   href: a.getAttribute('href') || '' })) });
          }
          return out;
        })(),
        // The rail's two halves, so 'Produced' and 'Attached' can be told apart by measurement.
        rail_sections: (() => {
          const g = (which) => {
            const s = document.querySelector(`[data-testid=web-outputs-section-${which}]`);
            return s ? (s.innerText || '').replace(/\s+/g, ' ').trim().slice(0, 200) : null;
          };
          return { produced: g('produced'), attached: g('attached') };
        })(),
        rail_telemetry: (() => { const r = document.querySelector('[data-testid=web-outputs-rail]');
                                 return r ? { count: r.getAttribute('data-file-count'),
                                              status: r.getAttribute('data-last-status'),
                                              error: r.getAttribute('data-last-error') } : null; })(),
        says_created: /created a file|shared a file/i.test(body),
      }); })()""".replace('%N%', json.dumps(FILE_NAME))) or '{}')


def main():
    admin = PS.load(PS.ADMIN_CRED)

    def run(cdp):
        PS.sso_login(cdp, BASE, admin.get('user'), admin.get('password'), do_logout=False)
        time.sleep(3)
        cdp.eval(r"""(() => { const b = Array.from(document.querySelectorAll('button,[role=button]'))
            .find((x) => /new chat/i.test((x.innerText||'') + (x.getAttribute('aria-label')||'')));
            if (b) { b.click(); return true; } return false; })()""")
        time.sleep(4)
        before = geom(cdp)
        made = cdp.eval(r"""(async () => {
          if (typeof window.__gooseWebSend !== 'function') return 'no hook';
          try { return 'started=' + String(await window.__gooseWebSend(%T%, [], [])); }
          catch (e) { return 'failed: ' + String(e).slice(0, 120); } })()""".replace('%T%', json.dumps(PROMPT)))
        sid = ''
        try:
            import re
            m = re.search(r'started=([A-Za-z0-9_:.-]+)', str(made or ''))
            sid = m.group(1) if m else ''
        except Exception:
            sid = ''
        print(f'  .. turn started: {str(made)[:80]} session={sid}', flush=True)
        # OPEN the chat we just created. Measuring the wrong chat is how this probe once reported
        # 'files: NOT MOUNTED' and 'rail_rows=[]' for a chat whose file the backend happily listed: the
        # page was showing a different session than the one the turn ran in.
        if sid:
            try:
                cdp.send('Page.navigate',
                         {'url': f'{BASE}/#/pair?resumeSessionId={urllib.parse.quote(sid)}'})
                time.sleep(5)
            except Exception as e:
                print(f'  .. could not open {sid}: {e!r}', flush=True)
        after = before
        end = time.time() + 240
        first = time.time()
        while time.time() < end:
            time.sleep(6)
            after = geom(cdp)
            rows = ' '.join(after.get('rail_rows') or []).lower()
            # Wait for the RAIL to list the file, not just for the tool row to mention it. The rail mounts
            # before the turn writes anything and refreshes on an interval, so breaking on 'the answer text
            # mentions the file' ended this loop seconds too early and I read the empty rail as a product
            # bug. Give it at least 40s of polling before believing an empty rail.
            if FILE_NAME.split('.')[0] in rows:
                break
            if time.time() - first > 40 and (after.get('rail_rows') or after.get('file_mentions')):
                break
        after = geom(cdp)
        # Attach a file the way the composer does, then look again. An attachment is an INPUT: it must not
        # appear in the Outputs rail or in 'THIS RUN PRODUCED', even though it sits in the same folder.
        attach = {}
        if sid:
            try:
                cookie = PS.login_cookie(BASE, admin.get('user'), admin.get('password'))
                attach['posted'] = post_attachment(BASE, cookie, sid, ATTACH_NAME, ATTACH_BODY)
                attach['backend'] = files_for(BASE, cookie, sid)
            except Exception as e:
                attach['error'] = repr(e)[:160]
            time.sleep(12)          # the rail and the strip poll every 8s
            after = geom(cdp)
        # The X on a rail row. It is a two-step confirm (ask, then delete), so the arm clicks once, requires
        # the confirm to be visible AND that nothing was deleted yet, then clicks again and requires the box
        # to stop listing the file. A native dialog would be invisible to this control, which is why the
        # confirm lives in the row.
        post = {}
        if sid:
            try:
                del_btn = json.dumps(f'[data-testid="web-outputs-delete-{FILE_NAME}"]')
                cancel_btn = json.dumps(f'[data-testid="web-outputs-cancel-{FILE_NAME}"]')
                post['first_click'] = cdp.eval(
                    f'(() => {{ const b = document.querySelector({del_btn}); '
                    f'if (!b) return "no-button"; b.click(); return "asked"; }})()')
                time.sleep(0.8)
                post['confirm_shown'] = cdp.eval(
                    f'(() => {{ const c = document.querySelector({cancel_btn}); '
                    f'return c ? "yes" : "no"; }})()')
                post['second_click'] = cdp.eval(
                    f'(() => {{ const b = document.querySelector({del_btn}); '
                    f'if (!b) return "no-button"; b.click(); return "confirmed"; }})()')
                time.sleep(4)
                cookie2 = PS.login_cookie(BASE, admin.get('user'), admin.get('password'))
                post['backend'] = files_for(BASE, cookie2, sid)
                post['rail_rows'] = (geom(cdp).get('rail_rows') or [])
            except Exception as e:
                post['error'] = repr(e)[:160]
        return {'before': before, 'after': after, 'sid': sid, 'attach': attach, 'post': post}

    d = PS.with_chrome(run)
    for phase in ('before', 'after'):
        g = d.get(phase) or {}
        print(f'=== {phase}: viewport={g.get("viewport")} hash={g.get("hash")}')
        for k in ('admin', 'files', 'panel'):
            for i, e in enumerate(g.get(k) or []):
                print(f'  {k}[{i}] rect={e["rect"]} display={e["display"]} z={e.get("z")} '
                      f'topmost={e["topmost_at_own_centre"]} clickable={e["is_self_or_child"]}')
            if not (g.get(k) or []):
                print(f'  {k}: NOT MOUNTED')
        print(f'  says_created={g.get("says_created")} rail={g.get("rail")} '
              f'rail_rows={g.get("rail_rows")} rail_session={g.get("rail_session")!r} '
              f'telemetry={g.get("rail_telemetry")}')
        print(f'  bottom strip={g.get("turn_strip")}')
        print(f'  overlap={g.get("overlap")} hit_test={json.dumps(g.get("hit_test"))[:260]}')
        for c in (g.get('file_mentions') or [])[:4]:
            print(f'  file card: {c["tag"]} {c["text"]!r} at {c["rect"]}')
    # what the BACKEND says for that chat, so a missing summary can be separated from a missing file list
    sid = d.get('sid') or ''
    if sid:
        try:
            ck = PS.login_cookie(BASE, admin.get('user'), admin.get('password'))
            rq = urllib.request.Request(BASE + '/api/files?session=' + urllib.parse.quote(sid),
                                        headers={'Cookie': f'cowweb_session={ck}'})
            j = json.loads(urllib.request.urlopen(rq, timeout=25).read().decode() or '{}')
            print(f'\nbackend /api/files?session={sid} -> '
                  f'{[f.get("name") for f in (j.get("files") or [])]}')
        except Exception as e:
            print(f'\nbackend files query failed: {e!r}')
    # Controls delete what they create (his rule, after my runs littered staff01 with 479 chats). This probe
    # starts a real chat under the admin identity, so it removes it here - before the verdict prints, so the
    # verdict still describes the page we measured, not the page after deletion.
    try:
        from prove_desktop import cleanup_control_chats
        cleanup_control_chats(BASE, GATEWAY, admin.get('user'))
    except Exception as e:
        print(f'  cleanup of the control chat failed: {e!r}')
    a = d.get('after') or {}
    ov = a.get('overlap') or {}
    ht = a.get('hit_test') or {}
    rows = ' '.join(a.get('rail_rows') or []).lower()
    strip = a.get('turn_strip') or {}
    # With one card per turn there are several [data-testid=web-turn-outputs] nodes, and querySelector would
    # hand us the FIRST (an older turn), so the evidence is the union of every card's text.
    strip_rows = ' '.join([str(strip.get('text') or '')] +
                          [str(c.get('text') or '') for c in (a.get('turn_cards') or [])]).lower()
    strip_lists_file = FILE_NAME.split('.')[0] in strip_rows
    admin_hit = bool(ht.get('admin', {}).get('present')) and ht.get('admin', {}).get('clickable')
    files_hit = bool(ht.get('files', {}).get('present')) and ht.get('files', {}).get('clickable')
    rail_shows_file = FILE_NAME.split('.')[0] in rows
    # the per-turn card must be IN the conversation (scrollable, under the answer) and downloadable
    cards = a.get('turn_cards') or []
    card_in_text = any(c.get('in_conversation')
                       and FILE_NAME.split('.')[0] in str(c.get('text') or '').lower() for c in cards)
    card_download = any(FILE_NAME.split('.')[0] in str(l.get('href') or '')
                        for c in cards for l in (c.get('links') or []))
    # the rail split: the attachment belongs to the Attached half, the agent file to Produced
    secs = a.get('rail_sections') or {}
    produced_sec = str(secs.get('produced') or '').lower()
    attached_sec = str(secs.get('attached') or '').lower()
    split_ok = (FILE_NAME.split('.')[0] in produced_sec
                and ATTACH_NAME.split('.')[0] in attached_sec
                and ATTACH_NAME.split('.')[0] not in produced_sec)
    # the X: confirm appeared, and afterwards the box no longer lists the file
    post = d.get('post') or {}
    post_rows = (post.get('backend') or {}).get('files') or []
    confirm_ok = str(post.get('confirm_shown')) == 'yes'
    deleted_gone = (all(FILE_NAME not in str(r.get('name')) for r in post_rows)
                    and not any(FILE_NAME.split('.')[0] in str(x).lower() for x in (post.get('rail_rows') or [])))
    # the attachment claim: the backend must label it an upload, and neither output surface may name it
    attach = d.get('attach') or {}
    back_rows = (attach.get('backend') or {}).get('files') or []
    marked = [r for r in back_rows if r.get('name') == ATTACH_NAME]
    attach_marked_upload = bool(marked) and all(bool(r.get('uploaded')) for r in marked)
    rail_has_attach = ATTACH_NAME.lower() in rows
    strip_has_attach = ATTACH_NAME.lower() in strip_rows
    # NOTE the contract changed with his 'split the right side panel Produced / Attached': the rail is a
    # folder view, so the attachment IS in the rail - in the Attached half. What must stay false is the
    # attachment appearing as something the run PRODUCED, which split_ok and in_the_produced_card assert.
    ok = (admin_hit and files_hit and rail_shows_file and strip_lists_file
          and attach_marked_upload
          and card_in_text and card_download and split_ok and confirm_ok and deleted_gone
          and not strip_has_attach
          and not ov.get('admin_over_files') and not ov.get('admin_over_rail'))
    print()
    print(f'  attachment posted={str(attach.get("posted"))[:70]} '
          f'backend_rows={back_rows}')
    print(f'  per-turn cards={json.dumps(cards)[:400]}')
    print(f'  rail_sections produced={str(secs.get("produced"))[:90]!r} attached={str(secs.get("attached"))[:90]!r}')
    print(f'  delete first={post.get("first_click")} confirm={post.get("confirm_shown")} '
          f'second={post.get("second_click")} backend_after={post_rows} rail_after={post.get("rail_rows")}')
    print(f'  admin clickable={admin_hit} files clickable={files_hit} '
          f'rail_lists_the_file={rail_shows_file} card_lists_it={strip_lists_file} '
          f'card_in_conversation={card_in_text} card_downloadable={card_download} '
          f'rail_split_ok={split_ok} delete_confirmed={confirm_ok} deleted_gone={deleted_gone} '
          f'overlaps={ov}')
    print(f'  ATTACHMENT {ATTACH_NAME}: labelled_upload={attach_marked_upload} '
          f'in_rail={rail_has_attach} in_the_produced_card={strip_has_attach}')
    print(f'  bottom strip: {strip.get("text")!r} at {strip.get("rect")}')
    print('VERDICT MATCHES THE REFERENCE' if ok else 'VERDICT NOT MATCHING THE REFERENCE')
    return 0 if ok else 1


if __name__ == '__main__':
    raise SystemExit(main())
