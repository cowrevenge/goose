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
import secrets
import subprocess
import time

SHELL_TOOL = 'developer__shell'
LEVELS = ('always_allow', 'ask_before', 'never_allow')

# The token has to be something ONLY the tool can produce. Measured 22 Dec on the board: the arms asked the
# model to run `echo PERMOK-<t>-$((6*7))` and treated 'PERMOK-<t>-42' in the page as proof the tool ran - but
# Fast is a language model that can multiply by hand, so it answered 'it printed PERMOK-...-42' having never
# called the shell, and the arm reported 'RAN UNASKED' about a chat where nothing ran at all. The gateway
# journal agreed (no inbound session/request_permission). So the control plants a random nonce on the box and
# asks the agent to cat the file: the value is not computable, not in the prompt, and appears in the transcript
# only if the shell actually executed. (Same design decision tools/deep_long_turn.py already had to make.)
BOX = 'opsadmin@10.0.0.93'
COWTMP = '/srv/goose-web/cowtmp'          # the gateway unit has PrivateTmp=yes; /tmp is not the agent's /tmp
_WORKER_USER = None


def worker_user():
    """The uid the WORKER runs as - who has to be able to read the token.

    Asked from the unit file rather than hard-coded, because this is the kind of fact that silently rots when
    somebody edits the service. /srv/goose-web is 750 goose-web:goose-web on this box, so checking as opsadmin
    (or with sudo) proves nothing about whether the agent can see the file: measured, `sudo cat` succeeded and
    the worker still could not read it.
    """
    global _WORKER_USER
    if _WORKER_USER:
        return _WORKER_USER
    try:
        p = subprocess.run(['ssh', '-o', 'StrictHostKeyChecking=no', BOX,
                            'systemctl show goose-web-gateway -p User --value'],
                           capture_output=True, text=True, timeout=60)
        got = (p.stdout or '').strip()
        _WORKER_USER = got or 'goose-web'
    except Exception:
        _WORKER_USER = 'goose-web'
    return _WORKER_USER


def plant_token(tag):
    """Write a random nonce at <cowtmp>/cowtoken_<tag>.txt and return (path, nonce). None on failure so the
    arms say 'the control could not plant' instead of silently grading a chat that could never answer."""
    nonce = 'COWOK-' + secrets.token_hex(6).upper()
    path = f'{COWTMP}/cowtoken_{tag}.txt'
    who = worker_user()
    # mkdir/chmod the DIRECTORY and chmod the FILE: sudo tee creates it with root's umask (0077 on this box)
    # and an unreadable token reads to the arm as 'the model never ran the tool'. The read-back is done AS THE
    # WORKER, which is the only identity that can make this claim mean anything.
    script = (f'sudo mkdir -p {COWTMP} && sudo chmod 771 {COWTMP} && '
              f'printf %s {nonce} | sudo tee {path} > /dev/null && sudo chown {who} {path} && '
              f'sudo chmod 644 {path} && sudo -u {who} cat {path}')
    try:
        p = subprocess.run(['ssh', '-o', 'StrictHostKeyChecking=no', BOX, script],
                           capture_output=True, text=True, timeout=90)
    except Exception as e:
        return None, f'plant raised {type(e).__name__}: {e!r}'[:120]
    if p.returncode != 0 or nonce not in (p.stdout or ''):
        return None, f'plant failed rc={p.returncode} {(p.stderr or p.stdout or "")[:110]}'
    return path, nonce


def sweep_token(path):
    """Controls delete what they create."""
    try:
        subprocess.run(['ssh', '-o', 'StrictHostKeyChecking=no', BOX,
                        f'sudo rm -f {path}'], capture_output=True, text=True, timeout=60)
    except Exception:
        pass


class ApprovalArms:
    def __init__(self, cdp, note, start_turn, open_chat, click, wait_hook=None, rpc=None, rpc_all=None):
        """cdp: the CDP wrapper (.eval(expr)); note: label/ok/detail sink; start_turn(prompt, profile) ->
        (sid, pick_said, seam_said); open_chat(sid, why) -> bool; click(selector, label) -> str;
        rpc(sid) -> list of gateway journal rows for that chat (optional, for the diagnosis print);
        rpc_all() -> every journal row for this user (optional). rpc_all exists because a REPLY the gateway
        could not pair to a request carries no sessionId, and a filter on sessionId silently drops exactly
        those rows - which is how 'we made two decisions and one reply crossed' got reported."""
        self.cdp = cdp
        self.note = note
        self.start_turn = start_turn
        self.open_chat = open_chat
        self.click = click
        self.wait_hook = wait_hook or (lambda: None)
        self.rpc = rpc
        self.rpc_all = rpc_all
        self.profile = 'Fast'             # approval_attempt sets it to the profile it actually used
        self.user = 'staff01'             # the person whose HOME holds the worker logs the arms read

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
    def arm_shell(self, level):
        """Arm the shell tool for approval, under the name the WORKER reports.

        Measured 22 Dec: the worker's own listTool response names its tools BARE - {"name":"edit"},
        {"name":"read"}, {"name":"shell"} - while the arms had been setting 'developer__shell'. The rule for a
        name nobody has is inert, so the real 'shell' row kept whatever it had (always_allow, left behind by a
        previous run's restore) and the tool ran unasked while every arm said the session was armed. Setting
        both spellings costs one call and removes the guess.
        """
        said = {}
        for name in (SHELL_TOOL, 'shell'):
            said[name] = str(self.perm_set(name, level))[:70]
        return ' ; '.join(f'{k}={v}' for k, v in said.items())

    def shell_row(self, rows):
        """The row the worker reports for the shell tool, whichever spelling it used."""
        for r in rows or []:
            n = str((r or {}).get('name') or '').lower()
            if n == 'shell' or n.endswith('__shell'):
                return r
        return None

    def approval_state(self, needle=None):
        needle = needle if needle is not None else getattr(self, 'needle', '')
        try:
            raw = self.cdp.eval(r"""(() => {
              const NEEDLE = %N%;
              // BUTTONS must be VISIBLE: the transcript is rendered twice on this surface (once in the chat,
              // once inside the hidden search overlay), and clicking the invisible twin is how every card arm
              // here once reported 'never clickable / 0x0' about a button a person can press. Measured
              // {found: 2, visible: 1}.
              //
              // And there can be MORE THAN ONE card waiting: the agent may be asking to write its own memory
              // file in the same turn (edit · .../memories/chats/<sid>.md) while we are waiting for the shell
              // call we asked for. Reading 'the first card' graded somebody else's approval, so match the card
              // whose data-tool is OUR command.
              //
              // The DECISION LINE is a different kind of node. Once the person answers, the turn is live again
              // and the card moves inside the collapsed step fold (0x0 by design - TurnRun only pulls a call
              // out of the fold while it is asking). The record is still in the DOM and it is still what the
              // person needs to see when they expand it, so requiring visibility there fails an arm whose click
              // worked. Read a visible one if it exists, otherwise any - and SAY which, so the log cannot be
              // read as 'the person could see it'.
              const vis = (e) => { const r = e.getBoundingClientRect(); return r.width > 0 && r.height > 0; };
              const btns = Array.from(document.querySelectorAll('[data-testid=tool-approval-buttons]'));
              const decs = Array.from(document.querySelectorAll('[data-testid=tool-approval-decision]'));
              const mine = btns.filter((e) => !NEEDLE || (e.getAttribute('data-tool') || '').includes(NEEDLE));
              const mineVis = mine.filter(vis);
              const b = mineVis[0] || mine[0] || null;
              const self_card_visible = mineVis.length > 0;
              let d = null;
              if (b) {
                const scope = b.parentElement || b;
                d = scope.querySelector('[data-testid=tool-approval-decision]');
              }
              if (!d) { const dd = decs.filter(vis); d = dd[0] || decs[0] || null; }
              const body = (document.body.innerText || '').replace(/\s+/g, ' ');
              // the whole point of printing this: after a click the card and its decision record have to be
              // SOMEWHERE the person can see them. If they are nowhere, that is a product answer (the component
              // unmounts when answered), not a selector problem - so dump what is actually left.
              const toolNodes = Array.from(document.querySelectorAll('[data-testid=goose-message-tool], .goose-message-tool'));
              const snippet = toolNodes.length
                  ? String(toolNodes[toolNodes.length - 1].outerHTML || '').slice(0, 600) : '';
              const said = ['Allowed once', 'Always allowed', 'Denied once', 'Cancelled',
                            'no longer active'].
                  // textContent, not innerText: the answered card is collapsed, so innerText reports nothing
                  // and a decision that IS in the DOM would read as 'said nothing'.
                  filter((w) => (document.body.textContent || '').includes(w));
              return JSON.stringify({ card: !!b,
                                      // the card must be BINDABLE to the seam's rows, which key on the tool
                                      // call id. Without this an arm cannot tell 'the agent asked twice and we
                                      // answered once' from 'the second ask never got a card' - two different
                                      // owners, and the box showed exactly that ambiguity.
                                      ids: btns.map((e) => e.getAttribute('data-tool-call-id')),
                                      my_ids: mine.map((e) => e.getAttribute('data-tool-call-id')),
                                      card_visible: self_card_visible,
                                      tool: b ? b.getAttribute('data-tool') : null,
                                      decision: d ? d.getAttribute('data-decision') : null,
                                      shown: d ? (d.innerText || '').slice(0, 80) : null,
                                      decision_from: d ? (vis(d) ? 'visible' : 'folded') : null,
                                      buttons_found: btns.length, buttons_visible: btns.filter(vis).length,
                                      buttons_mine: mine.length,
                                      decisions_found: decs.length,
                                      tool_nodes: toolNodes.length, said: said,
                                      hash: String(location.hash || '').slice(0, 80),
                                      snippet: snippet,
                                      len: body.length });
            })()""".replace('%N%', json.dumps(needle or None)))
            return json.loads(raw or '{}')
        except Exception:
            return {}

    def open_turn_rows(self):
        """Open every collapsed 'turn run' row, the way a person would.

        TurnRun draws a step's contents ONLY once the row has been opened (`{row && (open || drawn) && ...}`),
        so the decision line a click produced is not in the DOM until somebody expands it. Reading it without
        opening is how the arm reported `decision=None` for a click that worked - and it is also the reason the
        person cannot see what they just decided. Both are fixed by clicking the row."""
        out = self.cdp.eval(r"""(() => {
          // aria-expanded lives on the BUTTON inside the [data-testid=turn-run] div (TurnRun.tsx:212 vs 216),
          // so a compound selector on the div matches nothing and the fold never opens - which is what made
          // this arm read decisions_found:0 and conclude the click did nothing.
          const rows = Array.from(document.querySelectorAll('[data-testid=turn-run]'))
            .filter((r) => !r.querySelector('[aria-expanded="true"]'))
            .map((r) => r.querySelector('button[aria-expanded="false"]') || r);
          rows.forEach((r) => { try { r.scrollIntoView({ block: 'center' }); r.click(); } catch (e) {} });
          return 'opened ' + rows.length;
        })()""")
        time.sleep(1.0)
        return out

    def answered_the_worker(self, sid):
        """Did our decision actually LEAVE the browser and go to the worker?

        A permission decision is a JSON-RPC REPLY: an id and a result, and no method - so the gateway journal
        had no shape to put it in until pass 284 stamped 'out-reply' against the request it pairs with. This is
        the edge that separates 'our page kept the decision' from 'the worker got it and did nothing', and on
        the box those two look identical from the browser.
        """
        try:
            rows = self.rpc(sid) or []
        except Exception as e:
            return f'rpc unreadable {type(e).__name__}'
        # Count the replies from the UNFILTERED journal: a reply the gateway could not pair to a request has
        # no sessionId, and the session-filtered view (rows above) drops exactly those. Without this, a page
        # that made two decisions reported one reply crossing and I blamed the wire.
        try:
            wide = (self.rpc_all() if self.rpc_all else rows) or []
        except Exception as e:
            wide = rows
            print(f'  .. permission arms: unfiltered journal unreadable {type(e).__name__}', flush=True)
        out = [r for r in wide if r.get('dir') == 'out-reply']
        ours = [r for r in out if r.get('session_id') in (sid, None)]
        asked = [r for r in wide
                 if r.get('dir') == 'in' and 'request_permission' in str(r.get('method'))]
        last = ours[-1] if ours else None
        # The frame the worker was actually handed. goose parses our reply's option id string into a decision,
        # so a well-formed JSON-RPC response with the wrong inner shape is silently 'no decision' - the one
        # remaining explanation for 'the page answered twice, two replies crossed, the agent never resumed'.
        bodies = [str(r.get('body'))[:300] for r in ours if r.get('body')][-2:]
        # The timeline is the decisive part: if the worker resumed after our answer, its own notifications
        # (dir='in'/'in-note', usually session/update) come back AFTER the reply. A reply that crossed with
        # nothing following it is a reply the agent did not accept - a different claim, and a different file.
        base = min([r.get('t') or 0 for r in (asked + ours)] or [0])
        # Only the PERMISSION frames belong in this view: a streaming turn floods the journal with
        # session/update notifications, and twelve rows of those hid the one reply that mattered.
        interesting = [r for r in wide
                       if r.get('dir') in ('in', 'out-reply')
                       or 'request_permission' in str(r.get('method'))]
        timeline = [{'d': r.get('dir'), 'm': str(r.get('method'))[-22:],
                     'v': r.get('via'),
                     's': str(r.get('session_id'))[-6:] if r.get('session_id') else None,
                     'i': str(r.get('id'))[:8] if r.get('id') else None,
                     'dt': round((r.get('t') or 0) - base, 1)}
                    for r in sorted(interesting, key=lambda r: r.get('t') or 0)][-8:]
        mine_asked = [r for r in rows
                      if r.get('dir') == 'in' and 'request_permission' in str(r.get('method'))]
        # The UNFILTERED asks, with the session each one names. The page keeps chats mounted, so a request
        # for a different chat can produce a card that matches my needle and an answer that pairs to nothing
        # in this session - which reads as 'we answered twice and the worker ignored us' unless the session
        # ids are printed side by side.
        wide_asked = [(r.get('session_id'), r.get('id')) for r in wide
                      if r.get('dir') == 'in' and 'request_permission' in str(r.get('method'))][-4:]
        paired = [(r.get('session_id'), r.get('id')) for r in ours][-4:]
        return (f'asked={len(mine_asked)} out_reply={len(out)} ours_or_unpaired={len(ours)} '
                f'ASK_VIA={[r.get("via") for r in mine_asked][-3:]} '
                f'REPLY_VIA={[r.get("via") for r in ours][-3:]} '
                f'my_asked_ids={[r.get("id") for r in mine_asked][-4:]} '
                f'wide_asked={wide_asked} paired={paired} '
                f'reply_ids={[r.get("id") for r in out][-4:]} '
                f'methods={sorted({str(r.get("method")) for r in ours})} last={last} '
                f'bodies={bodies} '
                f'timeline={timeline}')

    def our_decisions(self, sid):
        """The option ids the WORKER was handed for this chat, read off the frames the gateway recorded.

        This is the receipt of record. The DOM receipt node (tool-approval-decision) only exists while the
        card is mounted, and answering resolves the store, which can unmount the card in the same tick - so a
        correct decision in the app shows decision=None to a control a second later. The journal body is the
        literal JSON-RPC reply, and goose parses THAT string to decide
        (crates/goose/src/acp/common.rs: from_str(&selected.option_id.0).unwrap_or(Cancel)), so if the option
        id is right here, the agent really was told.
        """
        try:
            wide = (self.rpc_all() if self.rpc_all else (self.rpc(sid) or [])) or []
        except Exception as e:
            return [f'journal unreadable {type(e).__name__}']
        opts = []
        for r in wide:
            if r.get('dir') != 'out-reply' or not r.get('body'):
                continue
            # STRICT on the chat. An unpaired reply (no session_id) would otherwise count as this chat's
            # receipt for every chat in the world, and 'we answered' would become unfalsifiable.
            if r.get('session_id') != sid:
                continue
            body = str(r.get('body'))
            for name in ('allow_once', 'allow_always', 'reject_once', 'reject_always'):
                if name in body:
                    opts.append(name)
        return opts

    def worker_ran(self, sid, nonce):
        """Ask the BOX whether the planted token ever reached the worker - the ground truth under the page.

        The homes tree is 700 goose-web, so EVERY step is sudoed (`sudo cd` is not a thing; a plain `cd` in the
        remote line fails with Permission denied and looks identical to 'the log does not exist'). llm_request
        holds what was sent to and returned from the model, so a token in it means the tool output came back.
        """
        if not sid or not nonce:
            return {'ran': False, 'why': 'no sid or no nonce'}
        who = worker_user()
        home = f'/srv/goose-web/homes/{self.user or "staff01"}__{self.profile or "Fast"}'
        # TWO things this line has to get right, and both were wrong when I first wrote it.
        # (a) llm_request is a TEN-FILE ROTATING set (llm_request.0 .. .9). Reading only .0 reported 'the token
        #     is not there' for a command whose output was sitting in .9; the measured case is the allow-once
        #     arm, whose nonce is in llm_request.9.jsonl while .0 said 0.
        # (b) NO SHELL GLOB. The home is 700 goose-web, so a wildcard typed as opsadmin expands to nothing and
        #     grep never sees the files - which the control reads as 'the agent did not run it'. --include is
        #     matched by grep itself, and the directory is traversed by root under sudo.
        # Values are double-quoted so the REMOTE bash expands them ($N would otherwise reach grep as the three
        # characters $ N - which is exactly what single quotes did the first time I wrote this and it returned
        # 'ran=False' for a token I had just seen by hand). Single quotes (chr(39), because nesting them in
        # this literal is a SyntaxError) are used only where the token must NOT expand: the --include patterns,
        # whose * belongs to grep, and the sed script.
        Q = chr(39)
        script = (
            f'H={home}; SID={sid}; N={nonce}; '
            f'echo "all=$(sudo grep -rh -F -- \"$N\" $H/state/logs 2>/dev/null | wc -l)"; '
            f'echo "llm=$(sudo grep -rh -F --include={Q}llm_request.*.jsonl{Q} -- \"$N\" '
            f'$H/state/logs 2>/dev/null | wc -l)"; '
            f'echo "cli=$(sudo grep -rh -F --include={Q}*.log{Q} -- \"$N\" '
            f'$H/state/logs 2>/dev/null | wc -l)"; '
            f'echo "where=$(sudo grep -rl -F -- \"$N\" $H/state/logs 2>/dev/null '
            f'| head -2 | sed {Q}s#.*/logs/##{Q})"; '
            f'echo "sid_log=$(sudo find $H/state/logs/cli -name \"$SID.log\" 2>/dev/null | wc -l)"')
        try:
            p = subprocess.run(['ssh', '-o', 'StrictHostKeyChecking=no', BOX, script],
                               capture_output=True, text=True, timeout=150)
        except Exception as e:
            return {'ran': False, 'why': f'{type(e).__name__}: {e!r}'[:110]}
        got = {}
        for line in (p.stdout or '').splitlines():
            if '=' in line:
                k, v = line.split('=', 1)
                got[k.strip()] = v.strip()
        if p.returncode != 0 and not got:
            return {'ran': False, 'why': f'rc={p.returncode} {(p.stderr or "")[:90]}'}
        counts = {k: (got.get(k) or '0') for k in ('all', 'llm', 'cli', 'sid_log')}
        ran = any(v not in ('0', '') for k, v in counts.items() if k in ('all', 'llm', 'cli'))
        got['ran'] = ran
        got['who'] = who
        return got

    def install_error_collector(self):
        """Catch what the page throws, on EVERY later document.

        Clicking Deny emptied the transcript: after the click the document had no tool node, no card and a
        body of ~2,000 characters - a person would say 'the chat disappeared when I answered'. That is a JS
        exception, and an exception the control cannot see is a defect it can only describe. Install the
        collector before the reload so it runs on the new document (addScriptToEvaluateOnNewDocument is the
        only way to be in front of React, not after it has already torn the tree down).
        """
        js = r"""(() => {
          window.__cowErrors = [];
          const push = (s) => { try { if (window.__cowErrors.length < 60) window.__cowErrors.push(String(s).slice(0, 320)); } catch (e) {} };
          window.addEventListener('error', (e) => {
            push('error: ' + String(e.message || '').slice(0, 220)
              + ' @' + String(e.filename || '').slice(-70) + ':' + e.lineno);
          });
          window.addEventListener('unhandledrejection', (e) => {
            const r = e.reason;
            push('reject: ' + String((r && (r.stack || r.message)) || r).slice(0, 320));
          });
          // React does NOT let a render error reach window.onerror when an error boundary catches it - it
          // logs via console.error and renders the fallback, which is how 'the transcript disappeared when I
          // answered' showed up with an empty error list. Wrap console.error so the crash is visible even
          // when the boundary swallows it.
          const ce = console.error;
          console.error = function () {
            push('console.error: ' + Array.prototype.slice.call(arguments)
              .map((x) => (x && x.stack) ? x.stack : String(x)).join(' ').slice(0, 300));
            return ce.apply(console, arguments);
          };
        })()"""
        try:
            self.cdp.send('Page.addScriptToEvaluateOnNewDocument', {'source': js})
            return 'installed'
        except Exception as e:
            return f'collector failed {type(e).__name__}'

    def page_errors(self, limit=4):
        try:
            raw = self.cdp.eval(r"""(() => {
              const rows = Array.isArray(window.__cowErrors) ? window.__cowErrors : [];
              return JSON.stringify(rows.slice(-%L%));
            })()""".replace('%L%', str(int(limit))))
            rows = json.loads(raw or '[]')
            return ' || '.join(str(r)[:260] for r in rows)
        except Exception as e:
            return f'unreadable {type(e).__name__}'

    def session_state(self, sid, needle=None):
        """Ask the WORKER, through the product's own same-origin API, what it holds for this chat.

        Everything else in this file reads the page. When the page has demonstrably done its job - the seam
        shows the decision, the journal shows the reply with the id and optionId the worker asked for - the
        only way to tell 'the frame never reached the agent' from 'the agent got it and answered its own
        question' is the agent's own transcript. The page is same-origin with /api, so a fetch in the tab
        carries the SSO cookie without the control having to own one.
        """
        if not sid:
            return 'no sid'
        # TWO probes, because one home per profile is exactly what makes this easy to get wrong: the chat was
        # born in the Fast worker's home, and the backend's sessions index lives in the person home. Asking
        # without ?profile= is how a real transcript comes back 'no such session' and a control starts
        # believing the agent forgot the chat.
        raw = self.cdp.eval(r"""(async () => {
          const tries = ['/api/sessions/' + encodeURIComponent(%S%) + '/messages?profile=%P%',
                         '/api/sessions/' + encodeURIComponent(%S%) + '/messages',
                         '/api/sessions/' + encodeURIComponent(%S%) + '?profile=%P%'];
          const NEEDLE = %N%;
          const seen = [];
          for (const u of tries) {
            try {
              const r = await fetch(u, {credentials: 'same-origin'});
              const t = await r.text();
              seen.push(u.split('?')[0].slice(-24) + '?' + (u.includes('?profile') ? 'p' : '') + ' -> ' + r.status + '/' + t.length);
              if (r.status === 200 && t.length > 40 && !/^\s*</.test(t)) {
                return JSON.stringify({status: r.status, len: t.length, url: u,
                                       needle: NEEDLE ? t.includes(NEEDLE) : null,
                                       body: t.slice(0, 6000)});
              }
            } catch (e) { seen.push(u.slice(-30) + ' failed ' + String(e).slice(0, 60)); }
          }
          return JSON.stringify({status: 0, len: 0, tried: seen, body: ''});
        })()""".replace('%S%', json.dumps(sid)).replace('%P%', json.dumps(self.profile or 'Fast'))
                .replace('%N%', json.dumps(needle or None)))
        try:
            d = json.loads(raw or '{}')
        except Exception:
            return f'unparseable {str(raw)[:120]}'
        body = str(d.get('body') or '')
        low = body.lower()
        return (f'status={d.get("status")} len={d.get("len")} needle_in_transcript={d.get("needle")} '
                f'tool_request={"toolrequest" in low or "tool_request" in low} '
                f'tool_response={"toolresponse" in low or "tool_response" in low} '
                f'action_required={"actionrequired" in low} '
                f'awaiting={"await" in low} tail={body[-260:]!r}')

    def click_all_approvals(self, testid, needle=None, rounds=6, gap=2.0):
        """Answer EVERY approval our chat raises, the way a person does - one after another.

        Measured on the box: one prompt produced TWO pending asks for the same command (two toolCallIds,
        the same title), and the arm answered one. The agent then sat waiting on the unanswered one, so the
        token never printed and the arm blamed the card. A card can also mount after the first answer (the
        transcript fold renders more rows), so this re-reads the DOM each round instead of trusting one
        snapshot. Returns the per-round answers; the arm prints them, because 'the agent asked twice and we
        answered twice' is a different claim from 'we pressed once and nothing happened'.
        """
        answers = []
        for _round in range(rounds):
            # Open the folds FIRST. TurnRun renders a step's contents only once its row is opened, so a second
            # approval the agent raised can exist in the store and be entirely absent from the DOM until
            # somebody expands it - which is exactly what left one request unanswered, the agent blocked on
            # it, and the arm blaming the card. A person would open the row; so does the control.
            self.open_turn_rows()
            state = self.approval_state()
            if not state.get('card'):
                # A second approval can arrive LATE: the model asks for the next call only after the previous
                # one is answered, so 'no card right now' is not 'no more cards'. Give it a grace window
                # before declaring the queue empty, or the agent sits waiting on a card we walked away from.
                late = False
                for _grace in range(6):
                    time.sleep(gap)
                    if self.approval_state().get('card'):
                        late = True
                        break
                if not late:
                    break
                continue
            out = self.click_approval(testid, needle)
            answers.append(str(out))
            if 'clicked' not in str(out):
                break
            time.sleep(gap)
        return answers

    def permission_log(self, tool_call_id=None):
        """What the page's OWN permission module says it did with our click.

        resolveAcpPermissionRequest has four `return false` paths with three different owners (the store,
        the card, the agent), and on the box every one of them printed the same sentence: pressed, nothing
        ran, no receipt. ui/desktop/src/acp/permissionRequests.ts now records the ask and each refusal in
        the process that decides it, so the arm names WHICH gate held it instead of guessing at one.

        No needle here on purpose: the log keys on the tool CALL id, not on the command path our card is
        matched by, and filtering by a string that is not in the rows would report 'nothing happened' for a
        page that logged six lines.
        """
        out = self.cdp.eval(r"""(() => {
          const f = window.__goosePermissionLog;
          if (typeof f !== 'function') return 'SEAM NOT IN THE DEPLOYED BUNDLE';
          const WANT = %W%;
          const rows = (WANT ? f(WANT) : f()) || [];
          return JSON.stringify({count: rows.length,
                                 tail: rows.slice(-6).map((r) => String(r.why).slice(0, 150))});
        })()""".replace('%W%', json.dumps(tool_call_id or None)))
        return str(out)

    def wait_approval(self, seconds=150):
        deadline = time.time() + seconds
        last = {}
        while time.time() < deadline:
            self.wait_hook()
            # same reason as click_all_approvals: a card inside a collapsed turn row is not in the DOM until
            # the row is opened, and 'no card' would then be an artefact of the fold, not of the product.
            self.open_turn_rows()
            last = self.approval_state()
            if last.get('card') or last.get('decision'):
                return last
            time.sleep(2)
        return last

    def click_approval(self, testid, needle=None):
        # Click a VISIBLE instance OF OUR CARD (same two reasons as approval_state: the hidden transcript twin,
        # and a second card the agent raised for something else - e.g. writing its own memory file - whose
        # buttons are also on screen). Falls back to the plain selector so an older bundle without the
        # data-tool attribute still works.
        needle = needle if needle is not None else getattr(self, 'needle', '')
        out = self.cdp.eval(r"""(() => {
          const NEEDLE = %N%;
          const vis = (e) => { const r = e.getBoundingClientRect(); return r.width > 0 && r.height > 0; };
          const all = Array.from(document.querySelectorAll('[data-testid=%T%]'));
          // The three buttons live INSIDE the [data-testid=tool-approval-buttons] node, which is the one that
          // carries data-tool - so 'scope.querySelector(...)' could never find it (querySelector searches
          // descendants, not the scope itself) and every card looked like somebody else's. Walk UP instead.
          const cardOf = (e) => {
            let n = e;
            for (let i = 0; n && i < 6; i++, n = n.parentElement) {
              if (n.hasAttribute && n.hasAttribute('data-tool')) return n;
            }
            return null;
          };
          const belongs = (e) => {
            if (!NEEDLE) return true;
            const c = cardOf(e);
            return !!c && (c.getAttribute('data-tool') || '').includes(NEEDLE);
          };
          // Prefer a VISIBLE instance of our card (that is what a person presses). If ours is mounted but the
          // pair view is showing a different chat, still press OURS and SAY it was hidden: 'allow runs the tool'
          // is a claim about the decision reaching the agent, and 'a person can see the card' is a separate
          // claim the arms carry in card_visible (and tools/deep_long_turn.py asserts on its own).
          const el = all.find((e) => vis(e) && belongs(e))
                     || all.find((e) => belongs(e))
                     || (NEEDLE ? null : (all.find((e) => vis(e)) || null));
          if (!el) return 'none visible (found ' + all.length + ', needle ' + String(NEEDLE).slice(0, 24) + ')';
          const was_visible = vis(el);
          el.scrollIntoView({ block: 'center' });
          el.click();
          return 'clicked ' + %T% + ' on our card (' + (was_visible ? 'visible' : 'HIDDEN twin') + ')';
        })()""".replace('%T%', json.dumps(testid)).replace('%N%', json.dumps(needle or None)))
        if 'clicked' in str(out):
            return out
        if needle:
            return out                      # no blind click on somebody else's card; the arm says 'none visible'
        return self.click(f'[data-testid={testid}]', testid)

    def open_own_chat(self, sid, why):
        """Open OUR chat and PROVE the page is on it before anything is pressed or read.

        Measured: the arm graded chat 20261222_5 while location.hash was still #/pair?resumeSessionId=20261222_6
        - the pair view keeps chats mounted, so 'the card on screen' and 'the transcript I am searching' were
        somebody else's. A click pressed on the wrong chat can only ever produce a wrong verdict.
        """
        if not sid:
            return False
        for _try in range(4):
            ok = self.open_chat(sid, why)
            time.sleep(2.5)
            here = self.cdp.eval(r"""(() => String(location.hash || ''))()""") or ''
            if sid in str(here):
                return True
            print(f'  .. permission arm: page is at {str(here)[:70]!r}, not our chat {sid} (try {_try + 1})',
                  flush=True)
            time.sleep(2)
        return False

    def page_structure(self):
        """What is actually mounted after the click, by the product's own testids.

        'The transcript disappeared when I answered' has three very different causes and every one of them
        looks like decision=None in the fields above: the messages were dropped from the store, the chat
        view unmounted while the data is intact, or the pair view silently switched to an empty chat. This
        names which, by counting the containers the product itself puts in the DOM.
        """
        raw = self.cdp.eval(r"""(() => {
          const q = (s) => { try { return document.querySelectorAll(s).length; } catch (e) { return -1; } };
          const vis = (e) => { const r = e.getBoundingClientRect(); return r.width > 4 && r.height > 4; };
          const anyVis = (s) => { try { return Array.from(document.querySelectorAll(s)).filter(vis).length; } catch (e) { return -1; } };
          const text = (document.body.innerText || '').replace(/\s+/g, ' ');
          return JSON.stringify({
            goose_message: q('[data-testid=goose-message]'),
            goose_message_tool: q('[data-testid=goose-message-tool]'),
            human_message: q('[data-testid=human-message], .human-message-content'),
            turn_run: q('[data-testid=turn-run]'),
            loading: q('[data-testid=loading-indicator]'),
            chat_input: q('[data-testid=chat-input], textarea'),
            message_lists: q('[data-testid=message-list], .message-list, [data-testid=chat-messages]'),
            root_children: (document.getElementById('root') || { childElementCount: -1 }).childElementCount,
            body_children: document.body.childElementCount,
            empty_state: /What should we work on|Start a new chat|No messages yet/i.test(text),
            text_head: text.slice(0, 300),
            hash: String(location.hash || '').slice(0, 90),
          });
        })()""")
        return str(raw)

    def body(self):
        # textContent, not innerText: the pair view mounts chats it is not showing, and innerText hides their
        # text - so a transcript that exists could not be found, which is how 'the tool never ran' got asserted
        # about a chat the page was not even looking at.
        return self.cdp.eval(r"""(() => (document.body.textContent || '').replace(/\s+/g,' '))()""") or ''

    def body_visible(self):
        """What a PERSON can see. body() answers 'does the app hold this', this answers 'could staff read
        it' - the two claims the transcript arms keep confusing. Measured: after a denial the whole transcript
        had vanished from the rendered page while body() still found my prompt text in a mounted copy."""
        return self.cdp.eval(r"""(() => (document.body.innerText || '').replace(/\s+/g,' '))()""") or ''

    def body_head(self, limit=340):
        v = self.body_visible()
        return (v[:limit] if v else '') or '(nothing rendered)'

    def body_has(self, token, tries=45, gap=2.0):
        for _ in range(tries):
            if token in self.body():
                return True
            self.wait_hook()
            time.sleep(gap)
        return False

    # --------------------------------------------------------------------------------------- the attempts
    def token_turn(self, tag, stamp):
        """Plant a nonce the model cannot compute and build the (command, marker) pair for one attempt.

        Returns (expr, marker) for approval_attempt, or (None, reason) when the box refused to plant - which the
        arms print, because 'no card and no token' means something completely different if the token was never
        there to be printed.
        """
        path, nonce = plant_token(f'{tag}-{stamp}')
        if not path:
            self._planted_fail = f'{tag}: {nonce}'
            return None, nonce                       # nonce carries the reason in the failure case
        self._planted = getattr(self, '_planted', [])
        self._planted.append(path)
        return f'cat {path}', nonce

    def sweep(self):
        for p in getattr(self, '_planted', []):
            sweep_token(p)
        self._planted = []

    def approval_attempt(self, expr, marker, level='ask_before', profile='Fast'):
        """Arm the worker, start a FRESH chat (the session reads GOOSE_MODE at session/new), send one prompt
        that makes the model call the tool, and report what we found - separating the two ways 'no card' can
        happen: the worker auto-allowed (the token is already there = the approval never happened) or the
        model never called the tool (no card, no token). Those are bugs in different files.

        `marker` is a planted nonce, not arithmetic (see plant_token): with `$((6*7))` the model answered '42'
        without ever calling the shell and the arm believed it."""
        if not expr:
            self.note(f'permission-attempt-can-ask-for-a-tool ({marker[:24]})', False,
                      f'the control could not plant its token on the box: {marker}')
            return {'sid': '', 'card': {}, 'opened': False, 'picked': '', 'seam': '',
                    'ran_unasked': False, 'blame': f'TOKEN NOT PLANTED: {marker}', 'mode': '', 'arm': '',
                    'inbound': [], 'mode_state': '', 'worker_view': ''}
        m1 = str(self.perm_mode('approve'))
        m2 = str(self.arm_shell(level))
        # every read and click below is scoped to OUR card: the agent can raise a second approval in the same
        # turn (writing its memory file), and 'the first card on screen' would grade that one.
        self.needle = expr
        self.nonce = marker              # the token the FILE holds; only the tool can put it anywhere
        self.profile = profile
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
            row = self.shell_row(rows)
            worker_view = (f'{ask}/{len(rows)} tools ask_before; shell row={row and row.get("permission")!r}')
            # The claim is about the tool the agent is about to call, not about the majority. '6 of 7' passed
            # while the shell row itself was always_allow, which is exactly how a card that never appeared was
            # reported as 'armed'.
            self.note('worker-session-reports-approve-mode',
                      bool(rows) and row is not None and row.get('permission') == level,
                      f'sid={sid} {worker_view} raw={raw[:120]}')
        except Exception as e:
            worker_view = f'worker view unreadable {type(e).__name__}'
        opened = self.open_own_chat(sid, f'permission {marker}') if sid else False
        # Baseline BEFORE anything is pressed: without it, 'the transcript is gone after I clicked' cannot be
        # separated from 'the transcript was never on this view'. Three of the same arm's failures were only
        # interpretable once I could see the mounted containers on both sides of the click.
        print(f'  .. permission {marker} PRE-click mounted: {self.page_structure()}', flush=True)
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
        print(f'  .. permission {marker}: chat={sid} card={card.get("card")} card_visible={card.get("card_visible")} '
              f'tool={card.get("tool")!r} '
              f'decision={card.get("decision")!r} ran_unasked={ran_unasked} tool_rows={tools_seen} '
              f'gateway_methods={methods} inbound={inbound} mode={m1[:24]} arm={m2[:34]} :: {blame}',
                  flush=True)
        return {'sid': sid, 'nonce': marker, 'card': card, 'opened': opened, 'picked': picked, 'seam': seam,
                'ran_unasked': ran_unasked, 'blame': blame, 'mode': m1, 'arm': m2, 'inbound': inbound,
        'mode_state': mode_state, 'worker_view': worker_view}

    # ---------------------------------------------------------------------------- the whole permission set
    def run_permission_arms(self):
        stamp = int(time.time())
        # Install before the reload below, so it runs on the document the arms actually click in - and note
        # the answer in a line, because 'no card' caused by a crashed page is a different defect from
        # 'no card' caused by the worker never asking.
        collected = self.install_error_collector()
        print(f'  .. permission arms: page error collector {collected}', flush=True)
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
        # self.home is set by run_all(base); a driver that calls THIS method directly (tools/permission_probe.py
        # --permission-only) used to crash here with AttributeError and the arm then told me the product was
        # broken. Ask the page where it is instead - it is the same URL either way, and a control that cannot
        # navigate says so rather than inventing a defect.
        if not getattr(self, 'home', ''):
            try:
                self.home = str(self.cdp.eval('(() => location.origin + location.pathname)()') or '')
            except Exception:
                self.home = ''
        try:
            if not self.home:
                raise RuntimeError('no home to navigate to')
            self.cdp.send('Page.navigate', {'url': 'about:blank'})
            time.sleep(1)
            self.cdp.send('Page.navigate', {'url': self.home})
            time.sleep(4)
            reloaded = 'navigated'
        except Exception as e:
            reloaded = f'{type(e).__name__}: {e!r}'[:70]
        self.note('permission-arm-changes-get-a-fresh-session', reloaded == 'navigated',
                  f'reload={reloaded} (goose_mode is captured at session/new, so the page must re-dial)')

        a1 = self.approval_attempt(*self.token_turn('permok', stamp))
        clicked = self.click_all_approvals('tool-approval-allow-once') if a1['card'].get('card') else ['no card']        # 'clicked' is a SUBSTRING, never the whole sentence. click_approval answers 'clicked visible
        # tool-approval-allow-once' (and cdp_click answers '…: clicked at x,y'); the old `== 'clicked'` test
        # matched NEITHER, so a press that worked was reported as if it never happened and output_seen was
        # pinned to False. Measured on the board: card=True, click='clicked visible …', output_seen=False.
        clicked_ok = any('clicked' in str(a) for a in clicked)
        ran = self.body_has(a1.get('nonce') or f'PERMOK-{stamp}-42') if clicked_ok else False
        opened_rows = self.open_turn_rows()          # the record lives inside the collapsed fold
        after = self.approval_state()
        seam1 = self.permission_log()
        relay1 = self.answered_the_worker(a1['sid'])
        # The receipt of record is the frame the worker was handed, not the node the store unmounts.
        opts1 = self.our_decisions(a1['sid'])
        truth1 = self.worker_ran(a1['sid'], a1.get('nonce') or '')
        print(f'  ..   box says for {a1["sid"]}: {truth1}', flush=True)
        worker1 = self.session_state(a1['sid'], getattr(self, 'nonce', '') or None)
        errs1 = self.page_errors()
        struct1 = self.page_structure()
        # note() truncates and this is the evidence, so print the whole thing (the reason the arm said FAIL with
        # 'decis...' cut off at the interesting field twice now).
        print(f'  .. permission ALLOW-ONCE after-click DOM: {json.dumps(after)} '
              f'opened_rows={opened_rows!r} token_in_body={ran}\n'
              f'  ..   permission seam says: {seam1}\n'
              f'  ..   relay says: {relay1}\n'
              f'  ..   page errors: {errs1}\n'
              f'  ..   page mounted: {struct1}\n'
              f'  ..   WORKER transcript says: {worker1}', flush=True)
        # A person must not lose the chat for having answered. This is its own claim because the failure is
        # invisible in every other field: the card is gone (answered) and the transcript is gone with it. The
        # marker is our own prompt text, which survives in the chat as long as the transcript is on screen.
        still = 'Use the shell tool exactly once' in self.body_visible()
        # Separate claim, separate owner: the page said Allow once, and the AGENT's own transcript says the
        # approved command actually ran. The first is ours to fix; the second stops 'the card works' from ever
        # meaning 'we believe the page'. This is the line to read when the card arms disagree with themselves.
        self.note('permission-approved-command-ran-in-the-agent',
                  ('needle_in_transcript=True' in str(worker1)) or bool(truth1.get('ran')),
                  f'chat={a1["sid"]} {str(worker1)[:220]!r} relay={str(relay1)[:140]!r} box={str(truth1)[:220]!r}')
        self.note('answering-an-approval-keeps-the-chat-on-screen',
                  still and 'error:' not in errs1 and 'reject:' not in errs1,
                  f'chat={a1["sid"]} transcript_visible={still} rendered_head={self.body_head()[:200]!r} '
                  f'body_len={after.get("len")} tool_nodes={after.get("tool_nodes")} '
                  f'errors={errs1[:220]!r}')
        self.note('permission-card-allow-once-runs-the-tool',
                  bool(a1['card'].get('card'))
                  and (after.get('decision') == 'allow_once' or 'allow_once' in opts1) and ran,
                  f"chat={a1['sid']} reply_options={opts1} box_ran={truth1.get('ran')} "
                  f"card={a1['card'].get('card')} tool={a1['card'].get('tool')!r} "
                  f"clicks={clicked} decision={after.get('decision')!r}"
                  f"({after.get('decision_from')}) output_seen={ran} "
                  f"line={str(after.get('shown'))[:60]!r} {a1['blame']} picks={a1['picked']} "
                  f"mode_state={a1.get('mode_state','')[:150]!r} "
                  f"worker={a1.get('worker_view','')[:60]!r} seam={seam1[:240]!r}")

        a2 = self.approval_attempt(*self.token_turn('permdeny', stamp))
        clicked_dn = self.click_all_approvals('tool-approval-deny') if a2['card'].get('card') else ['no card']
        time.sleep(6)
        ran_dn = self.body_has(a2.get('nonce') or f'PERMDENY-{stamp}-64', tries=6, gap=2.0) or a2['ran_unasked']
        opts2 = self.our_decisions(a2['sid'])
        truth2 = self.worker_ran(a2['sid'], a2.get('nonce') or '')
        print(f'  ..   box says for {a2["sid"]}: {truth2}', flush=True)
        self.open_turn_rows()
        after_dn = self.approval_state()
        seam2 = self.permission_log()
        relay2 = self.answered_the_worker(a2['sid'])
        errs2 = self.page_errors()
        struct2 = self.page_structure()
        print(f'  .. permission DENY after-click DOM: {json.dumps(after_dn)} token_in_body={ran_dn}\n'
              f'  ..   permission seam says: {seam2}\n'
              f'  ..   relay says: {relay2}\n'
              f'  ..   page errors: {errs2}\n'
              f'  ..   page mounted: {struct2}', flush=True)
        self.note('permission-card-deny-stops-the-tool',
                  bool(a2['card'].get('card'))
                  and (after_dn.get('decision') == 'deny_once' or 'reject_once' in opts2)
                  and not ran_dn and not truth2.get('ran'),
                  f"chat={a2['sid']} reply_options={opts2} box_ran={truth2.get('ran')} "
                  f"card={a2['card'].get('card')} clicks={clicked_dn} "
                  f"decision={after_dn.get('decision')!r}({after_dn.get('decision_from')}) "
                  f"output_seen={ran_dn} (must be False) "
                  f"line={str(after_dn.get('shown'))[:60]!r} {a2['blame']}")
        # measured HERE, on the deny path: after the second denial the document had no card, no tool node and
        # ~2k characters of text. The transcript vanished because the person said no.
        still_dn = 'Use the shell tool exactly once' in self.body_visible()
        self.note('answering-a-denial-keeps-the-chat-on-screen',
                  still_dn and 'error:' not in errs2 and 'reject:' not in errs2,
                  f'chat={a2["sid"]} transcript_visible={still_dn} '
                  f'rendered_head={self.body_head()[:200]!r} '
                  f'body_len={after_dn.get("len")} tool_nodes={after_dn.get("tool_nodes")} '
                  f'errors={errs2[:220]!r}')

        a3 = self.approval_attempt(*self.token_turn('permalways', stamp))
        clicked_aa = (self.click_all_approvals('tool-approval-always-allow')
                      if a3['card'].get('card') else ['no card'])
        # same substring rule as the allow arm - see the note above
        ran_aa = (self.body_has(a3.get('nonce') or f'PERMALWAYS-{stamp}-81')
                  if any('clicked' in str(a) for a in clicked_aa)
                  else a3['ran_unasked'])
        opts3 = self.our_decisions(a3['sid'])
        truth3 = self.worker_ran(a3['sid'], a3.get('nonce') or '')
        print(f'  ..   box says for {a3["sid"]}: {truth3}', flush=True)
        self.open_turn_rows()
        after_aa = self.approval_state()
        seam3 = self.permission_log()
        relay3 = self.answered_the_worker(a3['sid'])
        errs3 = self.page_errors()
        print(f'  .. permission ALWAYS-ALLOW after-click DOM: {json.dumps(after_aa)} '
              f'token_in_body={ran_aa}\n'
              f'  ..   permission seam says: {seam3}\n'
              f'  ..   relay says: {relay3}\n'
              f'  ..   page errors: {errs3}', flush=True)
        # second turn, same chat, same tool: the asking must be GONE - that is the only difference between
        # the two allow buttons that a person can see. Its own planted token, for the same reason: a token the
        # model can compute is a token the model will produce without the tool.
        second_expr, second_marker = self.token_turn(f'permsecond-{stamp}', stamp)
        second = 'no token planted'
        if second_expr:
            second = self.cdp.eval(r"""(async () => {
              if (typeof window.__gooseWebSend !== 'function') return 'no hook';
              try { return 'started=' + String(await window.__gooseWebSend(%TXT%, [], [], %SID%)); }
              catch (e) { return 'failed: ' + String(e).slice(0, 120); }
            })()""".replace('%TXT%', json.dumps(
                'Use the shell tool exactly once to run this command, then tell me what it printed: '
                + second_expr)).replace('%SID%', json.dumps(a3['sid'])))
            ran_second = self.body_has(second_marker, tries=30, gap=2.0)
        else:
            ran_second = False
        self.open_turn_rows()
        card_second = self.approval_state()
        self.note('permission-card-always-allow-stops-asking',
                  bool(a3['card'].get('card'))
                  and (after_aa.get('decision') == 'always_allow' or 'allow_always' in opts3)
                  and ran_aa
                  and ran_second and not card_second.get('card'),
                  f"chat={a3['sid']} first_card={a3['card'].get('card')} "
                  f"decision={after_aa.get('decision')!r}({after_aa.get('decision_from')}) "
                  f"first_ran={ran_aa} second_ran={ran_second} "
                  f"second_card={card_second.get('card')} (False is the claim) send2={str(second)[:60]} "
                  f"{a3['blame']}")

        # a separate claim, kept separate: the decision works even when the pair view is showing another chat,
        # but a PERSON can only press a card they can see. Do not fold the two into one PASS.
        seen_visible = any((a.get('card') or {}).get('card_visible') for a in (a1, a2, a3))
        self.note('permission-card-was-visible-to-a-person', seen_visible,
                  'at least one of the three approvals was rendered in the chat the page was actually showing '
                  f'(a1={bool((a1.get("card") or {}).get("card_visible"))} '
                  f'a2={bool((a2.get("card") or {}).get("card_visible"))} '
                  f'a3={bool((a3.get("card") or {}).get("card_visible"))})')

        left = str(self.arm_shell('ask_before'))      # both spellings: leaving 'shell' armed always_allow is
        mode_back = str(self.perm_mode('auto'))       # how the next run reports 'RAN UNASKED'
        listed = str(self.perm_list(a3['sid'] or a1['sid'] or ''))
        # a control that leaves the staff agent in approve mode is a control that gets turned off. The claim is
        # about the SHELL row specifically: another tool may legitimately sit at always_allow, and an arm that
        # fails for somebody else's rule gets switched off rather than trusted.
        shell_left_ok = True
        try:
            rows_l = json.loads(listed) if listed.strip().startswith('[') else []
            row_l = self.shell_row(rows_l)
            shell_left_ok = row_l is None or row_l.get('permission') != 'always_allow'
        except Exception:
            shell_left_ok = True                      # unreadable list is not evidence the control left it bad
        self.note('permission-control-leaves-the-agent-as-it-was',
                  'ok' in left and 'ok' in mode_back and shell_left_ok,
                  f'restore={left[:110]!r} mode={mode_back[:50]!r} worker_says={listed[:110]!r}')
        self.sweep()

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
                  // Presence IS the claim ('the page says it is waiting'); the text is what a person reads.
                  // The old read also asked for data-stalled / data-elapsed-seconds, which were MY addition to
                  // goose desktop and have been taken back out - a null printed beside a PASS is a lie that
                  // outlives the feature.
                  return JSON.stringify({ text: (n.innerText || '').slice(0, 140) });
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
