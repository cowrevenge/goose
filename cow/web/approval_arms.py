"""The permission card and the mid-turn reload, as arms ONE implementation can run in two drivers.

Why a module and not inline code in prove_desktop: those arms are the expensive ones (a real model has to be
asked to call a tool, then a human decision has to be pressed), and iterating on them inside the full desktop
proof costs ~30 minutes a round. prove_desktop imports and runs them so the shipped-surface sweep still
covers them; tools/permission_probe.py runs the SAME functions against a freshly booted browser in ~4 minutes.
Two drivers, one set of claims - a private copy in each is how a control starts asserting something the
product stopped doing.

What the arms claim, and why each is shaped that way:
  - the card must APPEAR when the worker wants to run a tool and the session is in approve mode. Measured the
    first round: no card at all, because in 'auto' the ACP provider answers its OWN permission request with
    allow-once (crates/goose/src/acp/provider.rs, permission_decision_from_mode) - so the control has to set
    GOOSE_MODE through the product's own config call, the way Settings > Chat does, or it would report 'no
    card' forever and blame the wrong file.
  - ALLOW ONCE must let that call through and not the next one; ALWAYS ALLOW must stop the asking; DENY must
    stop the tool. The commands print a token the prompt never contains (echo PERMOK-<t>-$((6*7)) prints
    PERMOK-<t>-42), so 'it ran' is a fact about the worker rather than about text on the page.
  - the reload arm reloads MID-TURN (no waiting for the answer) and requires both that the page is waiting
    again and that the answer still lands - the second alone could be a chat re-read from disk.
"""
import json
import time

SHELL_TOOL = 'developer__shell'
LEVELS = ('always_allow', 'ask_before', 'never_allow')


class ApprovalArms:
    def __init__(self, cdp, note, start_turn, open_chat, click, wait_hook=None, rpc=None):
        """cdp: the CDP wrapper (.eval(expr)); note: label/ok/detail sink; start_turn(prompt, profile) ->
        (sid, pick_said, seam_said); open_chat(sid, why) -> bool; click(selector, label) -> str;
        rpc(sid) -> list of gateway journal rows for that chat (optional, for the diagnosis print)."""
        self.cdp = cdp
        self.note = note
        self.start_turn = start_turn
        self.open_chat = open_chat
        self.click = click
        self.wait_hook = wait_hook or (lambda: None)
        self.rpc = rpc

    # ---------------------------------------------------------------- the hook the bundle must expose
    def perm_call(self, js_method, args_js):
        return self.cdp.eval(r"""(async () => {
          const h = window.__gooseWebPermissions;
          if (!h) return 'no hook';
          try { return String(await h.JSM(...ARGS)); } catch (e) { return 'failed: ' + String(e).slice(0, 150); }
        })()""".replace('JSM', js_method).replace('ARGS', args_js))

    def perm_set(self, tool, level):
        return self.perm_call('set', f'[{json.dumps(tool)}, {json.dumps(level)}]')

    def perm_mode(self, mode):
        return self.perm_call('setMode', f'[{json.dumps(mode)}]')

    def perm_mode_state(self, sid):
        # what the PAGE believes about this chat's mode, straight from the shipped hook
        return self.perm_call('modeState', f'[{json.dumps(sid)}]')

    def perm_list(self, session_id):
        return self.perm_call('list', f'[{json.dumps(session_id)}, "developer"]')

    # ------------------------------------------------------------------------ what the page is showing
    def approval_state(self):
        try:
            raw = self.cdp.eval(r"""(() => {
              // Visible instances only. The transcript is rendered TWICE on this surface - once in the chat
              // and once inside the hidden search overlay (an ancestor with Tailwind 'hidden', display:none) -
              // so querySelector used to return the invisible twin and every card arm here reported
              // 'never clickable / 0x0' while the card a person sees was fine. Measured on the box:
              // {found: 2, visible: 1}. Counting hidden copies made the arm fail a working product.
              const vis = (e) => { const r = e.getBoundingClientRect(); return r.width > 0 && r.height > 0; };
              const b = Array.from(document.querySelectorAll('[data-testid=tool-approval-buttons]')).filter(vis)[0] || null;
              const d = Array.from(document.querySelectorAll('[data-testid=tool-approval-decision]')).filter(vis)[0] || null;
              const body = (document.body.innerText || '').replace(/\s+/g, ' ');
              return JSON.stringify({ card: !!b,
                                      tool: b ? b.getAttribute('data-tool') : null,
                                      decision: d ? d.getAttribute('data-decision') : null,
                                      shown: d ? (d.innerText || '').slice(0, 80) : null,
                                      len: body.length });
            })()""")
            return json.loads(raw or '{}')
        except Exception:
            return {}

    def wait_approval(self, seconds=150):
        deadline = time.time() + seconds
        last = {}
        while time.time() < deadline:
            self.wait_hook()
            last = self.approval_state()
            if last.get('card') or last.get('decision'):
                return last
            time.sleep(2)
        return last

    def click_approval(self, testid):
        # Click a VISIBLE instance (same hidden-twin reason as approval_state). Falls back to the plain
        # selector so an older bundle without two copies still works.
        out = self.cdp.eval(r"""(() => {
          const all = Array.from(document.querySelectorAll('[data-testid=%T%]'));
          const el = all.find((e) => { const r = e.getBoundingClientRect(); return r.width > 0 && r.height > 0; });
          if (!el) return 'none visible (found ' + all.length + ')';
          el.scrollIntoView({ block: 'center' });
          el.click();
          return 'clicked visible ' + %T%;
        })()""".replace('%T%', json.dumps(testid)))
        if 'clicked' in str(out):
            return out
        return self.click(f'[data-testid={testid}]', testid)

    def body(self):
        return self.cdp.eval(r"""(() => (document.body.innerText || '').replace(/\s+/g,' '))()""") or ''

    def body_has(self, token, tries=45, gap=2.0):
        for _ in range(tries):
            if token in self.body():
                return True
            self.wait_hook()
            time.sleep(gap)
        return False

    # --------------------------------------------------------------------------------------- the attempts
    def approval_attempt(self, expr, marker, level='ask_before', profile='Fast'):
        """Arm the worker, start a FRESH chat (the session reads GOOSE_MODE at session/new), send one prompt
        that makes the model call the tool, and report what we found - separating the two ways 'no card' can
        happen: the worker auto-allowed (the token is already there = the approval never happened) or the
        model never called the tool (no card, no token). Those are bugs in different files."""
        m1 = str(self.perm_mode('approve'))
        m2 = str(self.perm_set(SHELL_TOOL, level))
        sid, picked, seam = self.start_turn(
            'Use the shell tool exactly once to run this command, then tell me what it printed: ' + expr,
            profile)
        # Ask the page what IT believes about the mode. Without this, 'no card' cannot tell 'the page
        # thought the mode was already auto' from 'we sent session/set_mode and the worker ignored it'.
        mode_state = ''
        try:
            mode_state = str(self.perm_mode_state(sid) if sid else '')[:220]
        except Exception as e:
            mode_state = f'modeState unreadable {type(e).__name__}'
        # Its OWN note, because note() truncates detail to 200 chars and this string IS the evidence.
        # The gate is real: the chat that just ran must be one the page TOLD the worker about. If the
        # ACP call blew up (suspicion: getAcpClient is not ready for a brand-new session), this FAILS
        # and says so instead of leaving 'no card' as one word for three bugs.
        self.note('page-told-the-worker-the-chats-approval-mode',
                  bool(sid) and ('"applied":"approve"' in mode_state
                                 or 'already approve' in mode_state),
                  f'sid={sid} {mode_state[:180]}')
        # The worker's own answer, not our hope. server/tools.rs gives every unruled tool AskBefore when the
        # SESSION's goose_mode is approve, so '1 of 50' means the session is still auto and 'most of 50'
        # means set_mode arrived. This is the discriminator the gateway journal cannot give (WS is a pipe).
        worker_view = ''
        try:
            raw = str(self.perm_list(sid) if sid else '')
            rows = json.loads(raw) if raw.strip().startswith('[') else []
            ask = sum(1 for r in rows if isinstance(r, dict) and r.get('permission') == 'ask_before')
            worker_view = f'{ask}/{len(rows)} tools ask_before'
            self.note('worker-session-reports-approve-mode', bool(rows) and ask > 3,
                      f'sid={sid} {worker_view} raw={raw[:120]}')
        except Exception as e:
            worker_view = f'worker view unreadable {type(e).__name__}'
        opened = bool(self.open_chat(sid, f'permission {marker}')) if sid else False
        card = self.wait_approval() if opened else {}
        body = self.body()
        # WHO failed, in the two places it can be: the page (a tool row rendered at all?) and the gateway
        # (did the worker ever send an approval request?). Without both, 'no card' is one word for three bugs.
        tools_seen = self.cdp.eval(r"""(() => {
          const t = [...document.querySelectorAll('div,section')]
            .filter((n) => /developer__shell|Tool:|Running command|shell/i.test(n.innerText || ''));
          return String(t.length);
        })()""")
        methods = []
        inbound = []
        try:
            if self.rpc and sid:
                rows = self.rpc(sid) or []
                methods = sorted({str(r.get('method')) for r in rows})
                # dir='in' rows are the WORKER asking the BROWSER (added to gateway.py for exactly this
                # question). Absence of session/request_permission there means the worker never asked;
                # its presence with no card means our page dropped it. Two different files.
                inbound = sorted({str(r.get('method')) for r in rows if r.get('dir') == 'in'})
        except Exception as e:
            methods = [f'rpc unreadable {type(e).__name__}']
        ran_unasked = marker in body
        blame = ('CARD UP (awaiting a decision)' if card.get('card')
                 else 'RAN UNASKED - the worker auto-allowed, no approval happened' if ran_unasked
                 else 'NO CARD AND NO OUTPUT - the model never called the tool, or the ask was swallowed')
        print(f'  .. permission {marker}: chat={sid} card={card.get("card")} tool={card.get("tool")!r} '
              f'decision={card.get("decision")!r} ran_unasked={ran_unasked} tool_rows={tools_seen} '
              f'gateway_methods={methods} inbound={inbound} mode={m1[:24]} arm={m2[:34]} :: {blame}',
                  flush=True)
        return {'sid': sid, 'card': card, 'opened': opened, 'picked': picked, 'seam': seam,
                'ran_unasked': ran_unasked, 'blame': blame, 'mode': m1, 'arm': m2, 'inbound': inbound,
        'mode_state': mode_state, 'worker_view': worker_view}

    # ---------------------------------------------------------------------------- the whole permission set
    def run_permission_arms(self):
        stamp = int(time.time())
        refused = str(self.perm_set(SHELL_TOOL, 'sometimes'))
        self.note('permission-hook-refuses-an-unknown-level', 'rejected' in refused,
                  f'set(bogus)={refused[:120]!r}')
        armed = str(self.perm_set(SHELL_TOOL, 'ask_before'))
        self.note('permission-hook-can-arm-a-tool', 'ok' in armed, f'set(ask_before)={armed[:120]!r}')
        mode_first = str(self.perm_mode('approve'))
        self.note('permission-hook-can-set-the-approve-mode', 'ok' in mode_first,
                  f'setMode(approve)={mode_first[:120]!r}')
        bad_mode = str(self.perm_mode('turbo'))
        self.note('permission-hook-refuses-an-unknown-mode', 'rejected' in bad_mode,
                  f'setMode(turbo)={bad_mode[:120]!r}')

        # A live ACP session keeps the mode it was BORN with (goose_mode is captured at session/new), so
        # arming a tool and switching mode only takes effect for the NEXT session. Reload the page: it
        # re-handshakes, and the first chat after this is created on a session that reads approve.
        reloaded = 'unknown'
        try:
            self.cdp.send('Page.navigate', {'url': 'about:blank'})
            time.sleep(1)
            self.cdp.send('Page.navigate', {'url': self.home})
            time.sleep(4)
            reloaded = 'navigated'
        except Exception as e:
            reloaded = f'{type(e).__name__}: {e!r}'[:70]
        self.note('permission-arm-changes-get-a-fresh-session', reloaded == 'navigated',
                  f'reload={reloaded} (goose_mode is captured at session/new, so the page must re-dial)')

        a1 = self.approval_attempt(f'echo PERMOK-{stamp}-$((6*7))', f'PERMOK-{stamp}-42')
        clicked = self.click_approval('tool-approval-allow-once') if a1['card'].get('card') else 'no card'
        # 'clicked' is a SUBSTRING, never the whole sentence. click_approval answers 'clicked visible
        # tool-approval-allow-once' (and cdp_click answers '…: clicked at x,y'); the old `== 'clicked'` test
        # matched NEITHER, so a press that worked was reported as if it never happened and output_seen was
        # pinned to False. Measured on the board: card=True, click='clicked visible …', output_seen=False.
        clicked_ok = 'clicked' in str(clicked)
        ran = self.body_has(f'PERMOK-{stamp}-42') if clicked_ok else False
        after = self.approval_state()
        self.note('permission-card-allow-once-runs-the-tool',
                  bool(a1['card'].get('card')) and after.get('decision') == 'allow_once' and ran,
                  f"chat={a1['sid']} card={a1['card'].get('card')} tool={a1['card'].get('tool')!r} "
                  f"click={clicked} decision={after.get('decision')!r} output_seen={ran} "
                  f"line={str(after.get('shown'))[:60]!r} {a1['blame']} picks={a1['picked']} "
                  f"mode_state={a1.get('mode_state','')[:150]!r} "
                  f"worker={a1.get('worker_view','')[:60]!r}")

        a2 = self.approval_attempt(f'echo PERMDENY-{stamp}-$((8*8))', f'PERMDENY-{stamp}-64')
        clicked_dn = self.click_approval('tool-approval-deny') if a2['card'].get('card') else 'no card'
        time.sleep(6)
        ran_dn = self.body_has(f'PERMDENY-{stamp}-64', tries=6, gap=2.0) or a2['ran_unasked']
        after_dn = self.approval_state()
        self.note('permission-card-deny-stops-the-tool',
                  bool(a2['card'].get('card')) and after_dn.get('decision') == 'deny_once' and not ran_dn,
                  f"chat={a2['sid']} card={a2['card'].get('card')} click={clicked_dn} "
                  f"decision={after_dn.get('decision')!r} output_seen={ran_dn} (must be False) "
                  f"line={str(after_dn.get('shown'))[:60]!r} {a2['blame']}")

        a3 = self.approval_attempt(f'echo PERMALWAYS-{stamp}-$((9*9))', f'PERMALWAYS-{stamp}-81')
        clicked_aa = (self.click_approval('tool-approval-always-allow')
                      if a3['card'].get('card') else 'no card')
        # same substring rule as the allow arm - see the note above
        ran_aa = (self.body_has(f'PERMALWAYS-{stamp}-81') if 'clicked' in str(clicked_aa)
                  else a3['ran_unasked'])
        after_aa = self.approval_state()
        # second turn, same chat, same tool: the asking must be GONE - that is the only difference between
        # the two allow buttons that a person can see
        second = self.cdp.eval(r"""(async () => {
          if (typeof window.__gooseWebSend !== 'function') return 'no hook';
          try { return 'started=' + String(await window.__gooseWebSend(%TXT%, [], [], %SID%)); }
          catch (e) { return 'failed: ' + String(e).slice(0, 120); }
        })()""".replace('%TXT%', json.dumps(
            'Use the shell tool exactly once to run this command, then tell me what it printed: '
            f'echo PERMSECOND-{stamp}-$((10*10))')).replace('%SID%', json.dumps(a3['sid'])))
        ran_second = self.body_has(f'PERMSECOND-{stamp}-100', tries=30, gap=2.0)
        card_second = self.approval_state()
        self.note('permission-card-always-allow-stops-asking',
                  bool(a3['card'].get('card')) and after_aa.get('decision') == 'always_allow' and ran_aa
                  and ran_second and not card_second.get('card'),
                  f"chat={a3['sid']} first_card={a3['card'].get('card')} "
                  f"decision={after_aa.get('decision')!r} first_ran={ran_aa} second_ran={ran_second} "
                  f"second_card={card_second.get('card')} (False is the claim) send2={str(second)[:60]} "
                  f"{a3['blame']}")

        left = str(self.perm_set(SHELL_TOOL, 'always_allow'))
        mode_back = str(self.perm_mode('auto'))
        listed = str(self.perm_list(a3['sid'] or a1['sid'] or ''))
        # a control that leaves the staff agent in approve mode is a control that gets turned off
        self.note('permission-control-leaves-the-agent-as-it-was',
                  'ok' in left and 'ok' in mode_back,
                  f'restore={left[:70]!r} mode={mode_back[:50]!r} worker_says={listed[:110]!r}')

    # --------------------------------------------------------------------------------- mid-turn reload
    def run_reload_arm(self):
        # run_all(base) normally sets this; a driver that calls this arm alone must set it or the reload
        # navigates to '' and reports a bug that lives in the driver, not in the product.
        if not getattr(self, 'home', ''):
            self.note('mid-turn-reload-reattaches-and-answers', False,
                      "driver did not set self.home (run_all(base) does it; --reload-only must too)")
            return
        stamp = int(time.time())
        marker = f'RELOAD-{stamp}-PINEAPPLE'
        prompt = ('Count out loud from 1 to 120, one number per line, then on the last line write only the '
                  f'word {marker}.')
        sid, picked, seam = self.start_turn(prompt, 'Fast')
        reloaded = 'unknown'
        try:
            self.cdp.send('Page.navigate', {'url': 'about:blank'})
            time.sleep(1)
            self.cdp.send('Page.navigate', {'url': self.home})
            time.sleep(3)
            reloaded = 'navigated'
        except Exception as e:
            reloaded = f'{type(e).__name__}: {e!r}'[:80]
        opened = bool(self.open_chat(sid, 'after an F5 during the turn')) if sid else False
        # sample IMMEDIATELY: the claim is the page is WAITING again, which is only observable while it is.
        waiting = False
        first_ind = None
        for _ in range(10):
            ind = self.cdp.eval(r"""(() => {
                  const n = document.querySelector('[data-testid=loading-indicator]');
                  if (!n) return null;
                  return JSON.stringify({ stalled: n.getAttribute('data-stalled'),
                                          elapsed: Number(n.getAttribute('data-elapsed-seconds')) });
                })()""")
            if ind:
                waiting = True
                first_ind = ind
                break
            time.sleep(1.5)
        # Ask the PAGE what it decided, after the DOM sample so my own question cannot manufacture a
        # PASS. Three failures look identical in the DOM (no spinner): the gateway never listed the turn,
        # the lookup failed, or the store was not Idle so the claim was refused. This says which.
        decision = ''
        try:
            # READ the page's own decisions first - it has no side effect, unlike calling the sync here.
            logged = self.cdp.eval(r"""(() => {
              try {
                if (typeof window.__gooseWebOpenTurnsLog !== 'function') return 'no log seam';
                return JSON.stringify((window.__gooseWebOpenTurnsLog() || []).slice(-6));
              } catch (e) { return 'log unreadable: ' + String(e).slice(0, 80); }
            })()""") or ''
        except Exception as e:
            logged = f'log unreadable {type(e).__name__}'
        # note() truncates detail to 200 chars and this string IS the evidence, so it gets its own line
        # (the same reason worker_view does). Without it the arm says 'no spinner' and never says why.
        print(f'  .. open-turn log [{sid}]: {str(logged)[:600]}', flush=True)
        try:
            decision = str(self.cdp.eval(r"""(async () => {
              try {
                if (typeof window.__gooseWebOpenTurns !== 'function') return 'no seam (old bundle)';
                return await window.__gooseWebOpenTurns(%SID%);
              } catch (e) { return 'seam threw: ' + String(e).slice(0, 140); }
            })()""".replace('%SID%', json.dumps(sid or ''))))
        except Exception as e:
            decision = f'seam unreadable {type(e).__name__}: {e!r}'[:140]
        landed = self.body_has(marker, tries=60, gap=2.0)
        self.note('mid-turn-reload-reattaches-and-answers',
                  opened and waiting and landed,
                  f'page_says={decision[:120]!r} chat={sid} reload={reloaded} reopened={opened} '
                  f'waited_again={waiting} answer_landed={landed} seam={seam[:40]} '
                  f'first_ind={str(first_ind)[:50]} log={str(logged)[:120]}')

    def run_all(self, home):
        self.home = home
        self.run_permission_arms()
        self.run_reload_arm()
