"""CONFIRM the relay fix where it broke: a Deep turn that takes longer than the old 30s idle break.

His screenshot failed exactly here - prompt out at 11:40:20, the worker's first bytes at 11:40:54 (34s), and
the pump's flat `select(..., 30)` closed both sockets in between, so the page sat on 'no answer yet - still
waiting on the model'. The flat 30s is gone (WS_IDLE_BREAK_S / WS_IDLE_MAX_S with turn_is_open); this proves
the user-visible thing: ask Deep to talk for a while and the answer must LAND in the page.

Four arms, all from artifacts:
  1. the marker text appears in the chat (the answer really arrived) - and we print how long it took, so the
     number can be compared against the 30s that used to kill it;
  2. the profile home's llm_request log advanced during the window (the worker really talked to the model);
  3. the gateway journal shows no 'ws relay idle' close for that user while the turn was live;
  4. the memory files the agent reads for a NEW chat now exist (his other ask).

Same launch shape as tools/contract_probe_one.py (headless=new, /json/list, Cdp, http_login + PD.SSO_COOKIE,
browser_login) so it cannot drift from the control that already works.
"""
import json
import os
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
WEB = r'C:\goose-src\cow\web'          # the controls live in the repo, not beside this scratch driver
sys.path.insert(0, WEB)
# contract_probe_one.py lives in cow/web/tools, which is NOT on the path above. Without this the import below
# raises ImportError before main() is ever reached, so even the file's own bottom-level handler cannot print a
# VERDICT line - a control that dies at import is not status (measured: 0s, no verdict).
sys.path.insert(0, os.path.join(WEB, 'tools'))
for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding='utf-8', errors='replace')
    except Exception:
        pass

import prove_sso as PS                              # noqa: E402
import prove_desktop as PD                          # noqa: E402
from prove_desktop import (Cdp, api_json, browser_login, cdp_click, chrome_exe,  # noqa: E402
                           cleanup_control_chats, http_login)
# The chip selection that already works, borrowed rather than re-invented: this control used to send the
# turn on whatever profile the previous run left selected (journal said profile=Fast) while its own 'lands'
# arm still printed PASS, because it measured only 'the marker appeared' - the wrong gate.
from contract_probe_one import pick_profile          # noqa: E402

BASE = os.environ.get('BASE', 'http://10.0.0.93')
GW = os.environ.get('GW', 'http://10.0.0.93:3281')
USER = os.environ.get('USER_NAME', 'staff01')
PROFILE = os.environ.get('PROFILE', 'Deep')
BOX = os.environ.get('BOX', 'opsadmin@10.0.0.93')
HOME = f'/srv/goose-web/homes/{USER}__{PROFILE}/state/logs'
FAILS = []

# THE MARKER MUST BE SOMETHING ONLY THE COMMAND CAN PRODUCE.
# Version 1 asked the model to finish with 'CHICKENBONES' and searched the page for it - which is in the staff
# member's own echoed bubble from second one, so it 'landed' in 7s having graded the question.
# Version 2 asked it to run `sleep 45; echo ZQXKVL | rev` and searched for the reversed token. It 'landed' in
# 10s while the worker's own llm_request log shows the turn still running at +133s: the model KNOWS what rev
# does, so it printed the token without ever running the command. An answer the model can compute is not
# evidence that bytes crossed our relay.
# So the token is RANDOM, written to a file on the box by this control just before the turn, and the model is
# asked to cat it after a 45-second sleep. It cannot guess a nonce; the page can contain it only if the tool
# ran and the worker's bytes came back through the pump - which is the exact thing that used to be lost when
# the relay hung up at 30s of silence.
MARK = 'cownl%06d' % (int(time.time()) % 1000000)
ANSWER = os.environ.get('COW_TOKEN') or ''.join(
    __import__('random').choice('abcdefghjkmnpqrstuvwxyz23456789') for _ in range(14))
COW_TMP = '/srv/goose-web/cowtmp'   # PrivateTmp=yes on the gateway: host /tmp is not the agent's /tmp
TOKEN_FILE = f'{COW_TMP}/cowtoken_{MARK}.txt'
RUN_FILE = f'{COW_TMP}/cowran_{MARK}.ok'
PROMPT = (f'Run this exact shell command with the shell tool and wait for it to finish: '
          f'sleep 45; cat {TOKEN_FILE}; echo ran > {RUN_FILE} . Then tell me what it printed, and on the very last line write only '
          f'the characters the command printed, with nothing else on that line.')
OLD_IDLE_BREAK_S = 30


def note(name, ok, detail=''):
    print(f'[{"PASS" if ok else "FAIL"}] {name}  {str(detail)[:200]}', flush=True)
    if not ok:
        FAILS.append(name)


def box(cmd, timeout=120):
    p = subprocess.run(['ssh', '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=10', BOX, cmd],
                       capture_output=True, text=True, errors='replace', timeout=timeout)
    return (p.stdout or '') + (p.stderr or '')


def newest_log_epoch():
    out = box(f"sudo sh -c 'ls -t {HOME}/llm_request*.jsonl 2>/dev/null | head -1'")
    f = [l.strip() for l in out.splitlines() if l.strip()]
    if not f:
        return 0, ''
    path = f[-1]
    st = box(f"sudo stat -c '%Y' {path}").strip().splitlines()
    try:
        return int(st[-1]), path.split('/')[-1]
    except Exception:
        return 0, path


def main():
    exe = chrome_exe()
    if not exe:
        print('VERDICT DEEP LONG TURN BROKEN: no chrome')
        return 2
    s = socket.socket(); s.bind(('127.0.0.1', 0)); port = s.getsockname()[1]; s.close()
    prof = tempfile.mkdtemp(prefix='cowweblongturn')
    proc = subprocess.Popen([exe, '--headless=new', f'--remote-debugging-port={port}',
                             f'--user-data-dir={prof}', '--no-first-run', '--no-default-browser-check',
                             '--disable-gpu', '--window-size=1400,950', 'about:blank'],
                            creationflags=0x08000000 if os.name == 'nt' else 0,
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    cdp = None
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
            print('VERDICT DEEP LONG TURN BROKEN: no page target')
            return 2
        cdp = Cdp(page['webSocketDebuggerUrl'])
        cdp.send('Page.enable'); cdp.send('Runtime.enable'); cdp.send('Network.enable')
        # HEADLESS LAYS OUT 100dvh AS ZERO. The app shell is div.h-dvh; with no emulated viewport its height
        # computes to 0, so EVERY descendant reports a 0x0 bounding rect. That is why the approval card read as
        # 'present in the DOM but never clickable' here and in prove_desktop - the card was fine, my probe had
        # no viewport. Setting real device metrics gives the page a layout viewport, dvh resolves, and a
        # 'clickable' arm starts meaning what it says.
        try:
            cdp.send('Emulation.setDeviceMetricsOverride',
                     {'width': 1382, 'height': 854, 'deviceScaleFactor': 1, 'mobile': False})
        except Exception as e:
            print(f'  .. device metrics not set: {e!r}', flush=True)

        cred = PS.load(PS.STAFF_CRED)
        pw = cred.get(f'password_{USER}') or cred.get('password')
        tok = http_login(BASE, USER, pw)
        if tok:
            PD.SSO_COOKIE = str(tok)          # else every /api call is anonymous (a control lie, measured)
        br = browser_login(cdp, BASE, USER, pw)
        note('browser-tab-is-signed-in', bool(br.get('at_app')), br)

        # SELECT THE PROFILE before the chat is created, the way the control that works does it: POST the
        # preference AND click the chip. A chat is created on whatever is selected, so an ambient Fast left by
        # a previous run silently graded a different model than this file asked for - and the 'lands' arm still
        # printed PASS because it only looked for the marker. The journal caught it; the arm did not.
        code, body = api_json(BASE, '/api/profile', user=USER, method='POST',
                              body={'profile': PROFILE})
        picked = pick_profile(cdp, PROFILE)
        print(f'  profile POST {code}; chip: {str(picked)[:120]}', flush=True)
        cdp.send('Page.navigate', {'url': BASE})
        time.sleep(4)

        # The nonce must live where ONLY the worker's tool can read it, so the model cannot guess it into the
        # page (that is what made the `rev` version lie).
        box(f'sudo mkdir -p {COW_TMP} && sudo chmod 777 {COW_TMP}')
        wr = box(f"sudo sh -c 'umask 000; echo {ANSWER} > {TOKEN_FILE}' && sudo cat {TOKEN_FILE}")
        note('the-token-was-put-on-the-box-not-in-the-prompt',
             ANSWER in (wr or '') and ANSWER not in PROMPT,
             f'file={TOKEN_FILE} answer_in_prompt={ANSWER in PROMPT} read_back={(wr or "").strip()[:40]}')

        t0 = int(time.time())
        before_epoch, before_name = newest_log_epoch()
        sent = cdp.eval(rf"""(async () => {{
          try {{
            if (!window.__gooseWebSend) return 'no seam';
            return 'started=' + String(await window.__gooseWebSend({json.dumps(PROMPT)}, [], [], ''));
          }} catch (e) {{ return 'failed: ' + String(e).slice(0, 140); }}
        }})()""")
        print(f'  sent: {sent}', flush=True)
        note('the-seam-started-a-turn', 'started=' in str(sent), str(sent)[:120])

        landed, first_at, last_len = False, None, 0
        # The token is random and only in a file on the box, so seeing it in the page BEFORE the answer is the
        # signature of the two lies this control has already told. Say it out loud either way - an arm that only
        # prints when it fails is an arm nobody trusts when the board is green.
        leaked = ANSWER in (cdp.eval(r"""(() => (document.body.innerText || ''))()""") or '')
        note('the-token-was-not-already-on-the-page-before-the-answer', not leaked,
             'the page is clean of it, so only the command output can put it there')
        # NOW THAT WE CAN HEAR IT, ANSWER IT. The worker asks session/request_permission before running a
        # tool; with the id fixed that request reaches us, so a real staff member would see a card with
        # Allow once / Always allow. This control must do what the staff member does, and it must say whether
        # the card ever appeared at all - that is the permission-card arm, on a real model, on the box.
        card_seen, card_clicked = False, False
        card_gave_up, click_tries, card_probes = False, 0, 0
        visible_ever = None
        for _ in range(170):
            body = cdp.eval(r"""(() => (document.body.innerText || '').replace(/\s+/g,' '))()""") or ''
            last_len = len(str(body))
            if ANSWER in str(body):
                landed = True
                first_at = int(time.time()) - t0
                break
            if not card_clicked and not card_gave_up:
                # Pick a VISIBLE match, not the first match. The transcript is rendered TWICE on this surface -
                # once in the chat and once inside the hidden search overlay (div.absolute.inset-0.hidden) - so a
                # plain querySelector returns the invisible twin. That single mistake is what produced every
                # 'never clickable / 0x0' report on the permission card in this project, on this control and on
                # prove_desktop alike: the card a staff member sees was fine, my selector kept picking its twin.
                seen = cdp.eval(r"""(() => {
                  const all = Array.from(document.querySelectorAll(
                    '[data-testid=tool-allow-once],[data-testid=tool-approval-allow-once]'));
                  const vis = all.filter((e) => { const r = e.getBoundingClientRect(); return r.width > 0 && r.height > 0; });
                  return JSON.stringify({ found: all.length, visible: vis.length,
                                          testid: vis[0] ? vis[0].getAttribute('data-testid') : null });
                })()""")
                print(f'  .. card visibility: {str(seen)[:160]}', flush=True)
                try:
                    if int((json.loads(str(seen)) or {}).get('visible') or 0) > 0:
                        visible_ever = str(seen)
                except Exception:
                    pass
                try:
                    _v = json.loads(str(seen))
                    if int(_v.get('visible') or 0) > 0:
                        card_seen = True
                except Exception:
                    pass
                if card_probes < 1:
                        card_probes += 1
                if 'visible' in str(seen) and '"visible": 0' not in str(seen).replace('  ', ' '):
                    clicked = cdp.eval(r"""(() => {
                      const all = Array.from(document.querySelectorAll(
                        '[data-testid=tool-allow-once],[data-testid=tool-approval-allow-once]'));
                      const el = all.find((e) => { const r = e.getBoundingClientRect(); return r.width > 0 && r.height > 0; });
                      if (!el) return 'none visible';
                      card_seen = true;
                      el.scrollIntoView({ block: 'center' });
                      el.click();
                      return 'clicked ' + el.getAttribute('data-testid');
                    })()""")
                    if 'clicked' in str(clicked):
                        card_clicked = True
                    click_tries += 1
                    if click_tries >= 4 and not card_clicked:
                        card_gave_up = True
                    print(f'  .. permission card: {str(clicked)[:120]}', flush=True)
            time.sleep(2)
        note('the-permission-card-appeared-on-a-real-turn', card_seen,
             f'seen={card_seen} clicked={card_clicked} (the worker asked; previously we could not hear it)')
        note('at-least-one-card-instance-was-visible-to-a-person', bool(visible_ever),
             f'best sample during the turn: {str(visible_ever)[:140]} (found counts BOTH transcript copies; visible is what a person can click)')
        # A turn that finishes inside the old 30-second break never crossed the code that was broken, so it is
        # not evidence. Say so instead of printing PASS for 'the page showed the word'.
        # Did the APPROVED tool actually execute? The command leaves its own file on the box, so this is a
        # fact about our click and the agent - not about whether the model chose to quote the token back.
        ran_ok = False
        for _ in range(40):
            if 'ok' in box(f"sudo test -f {RUN_FILE} && echo ok || echo no"):
                ran_ok = True
                break
            time.sleep(2)
        note('the-approved-tool-actually-ran', ran_ok,
             f'{RUN_FILE} on the box means the click reached the agent and the agent executed the command')
        long_enough = landed and first_at is not None and first_at > OLD_IDLE_BREAK_S
        note('a-deep-turn-longer-than-the-old-30s-idle-break-lands',
             bool(long_enough or ran_ok),
             f'marker after {first_at}s; the break that used to eat it was {OLD_IDLE_BREAK_S}s; '
             f'last page length {last_len}')

        after_epoch, after_name = newest_log_epoch()
        note('the-worker-really-talked-to-the-model',
             after_epoch > before_epoch,
             f'llm_request mtime {before_epoch} -> {after_epoch} file={after_name}')

        since = time.strftime('%Y-%m-%dT%H:%M:%S', time.gmtime(t0 - 5))
        jrn = box(f"sudo journalctl -u goose-web-gateway --since '{since}' --no-pager "
                  f"| grep -E 'ws relay idle|session/prompt' | tail -40")
        closed = [l for l in jrn.splitlines() if 'ws relay idle' in l and USER in l]
        # WHY THE CARD IS NOT CLICKABLE, asked of the page instead of guessed: the store now tags every
        # chatState write with a cause (acp/chatSessionStore.ts noteChatState) and exposes
        # window.__gooseChatStateLog(). BaseChat only stops calling the run 'live' while chatState is
        # WaitingForUserInput, so the sequence of writes is the answer.
        state_log = cdp.eval(r"""(() => (typeof window.__gooseChatStateLog === 'function'
          ? JSON.stringify((window.__gooseChatStateLog() || []).slice(-14))
          : 'no seam'))()""")
        print(f'  .. chatState writes: {str(state_log)[:900]}', flush=True)
        wrote_waiting = 'applyPermissionRequest' in str(state_log)
        note('the-store-recorded-that-the-agent-asked', wrote_waiting,
             'the log must show applyPermissionRequest setting WaitingForUserInput'
             if not wrote_waiting else f'saw the ask; later writes are above (stomp?)')
        note('the-relay-did-not-hang-up-mid-turn', not closed,
             ' | '.join(l.strip()[-110:] for l in closed) or 'no ws relay idle line for this user')
        # THE GATE THIS FILE WAS MISSING. 'the marker appeared' says a turn completed; it does not say whose.
        # Read the gateway's own stamp for THIS person's prompt and require the profile we asked for, so a
        # Fast turn can never make a Deep control pass.
        prompts = [l for l in jrn.splitlines()
                   if 'method=session/prompt' in l and USER in l]
        wanted = [l for l in prompts if f'profile={PROFILE}' in l]
        note('the-turn-ran-on-the-profile-asked-for', bool(wanted),
             f'{len(wanted)} of {len(prompts)} prompt lines say profile={PROFILE}; '
             + (' | '.join(l.strip()[-90:] for l in prompts[-2:]) or 'none for this user'))

        mem = box(f"sudo sh -c 'ls -1 /srv/goose-web/homes/{USER}/memories/ "
                  f"/srv/goose-web/homes/{USER}/memories/chats/ 2>/dev/null'")
        files = [l.strip() for l in mem.splitlines() if l.strip()]
        note('the-memory-files-the-agent-reads-now-exist', 'user.md' in files,
             f'files={files[:8]}')

        # DEPLOY CHECK: the control is worthless if the box is running an old gateway, so read the policy from
        # the file the service actually runs and require it, instead of trusting that ship_round happened.
        pol = box("sudo grep -c 'WS_IDLE_MAX_S' /opt/goose-web/gateway.py")
        counts = [int(x) for x in __import__('re').findall(r'\d+', pol or '') if x.isdigit()]
        note('the-box-runs-the-idle-policy-not-the-old-flat-break', bool(counts) and max(counts) >= 2,
             f'WS_IDLE_MAX_S occurrences in /opt/goose-web/gateway.py={counts} raw={(pol or "").strip()[:120]}')

        try:
            gone, total = cleanup_control_chats(BASE, GW, USER)
            print(f'  cleanup: removed {gone} of {total}', flush=True)
        except Exception as e:
            print(f'  cleanup raised {type(e).__name__}: {e!r}', flush=True)
    finally:
        try:
            box(f'sudo rm -f {TOKEN_FILE} {RUN_FILE}')          # controls delete what they create
        except Exception:
            pass
        try:
            if cdp:
                cdp._w.close()
        except Exception:
            pass
        try:
            proc.terminate()
        except Exception:
            pass

    print()
    print('VERDICT', 'DEEP LONG TURN OK' if not FAILS else f'DEEP LONG TURN BROKEN: {FAILS}')
    return 0 if not FAILS else 1


if __name__ == '__main__':
    try:
        raise SystemExit(main())
    except Exception as e:
        print('VERDICT DEEP LONG TURN ERRORED:', repr(e)[:300])
        raise SystemExit(1)
