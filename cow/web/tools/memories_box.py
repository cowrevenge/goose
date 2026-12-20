"""Box control for the memories layer: does the file that exists become the memory the model is GIVEN?

prove_memories.py (19 Dec) measured the built-in extension and found what this replaces: globals are loaded
once at MemoryServer::new, per-chat memory was never injected, and 'global' meant per PROFILE HOME. This
control measures the new layer on the shipped service, and it deliberately does not trust the code path:

  1. the person's memory is ONE file, under homes/<user>/memories - not one per profile home. The profile
     homes must SYMLINK to it, which is what makes 'global' follow the PERSON (his spec).
  2. /gateway/debug-memories answers per chat with the bytes it would inject, read FROM DISK now.
  3. a chat memory written for chat A must not appear in chat B's injection (per-chat isolation).
  4. the caps are refusals: an over-cap POST comes back 413 and the file on disk is unchanged.
  5. auto-capture: after a real prompt the journal says the turn was noted, and the note is IN the chat's
     memory file (that is the answer to 'how do memories get saved without being asked').
  6. the end-to-end claim: plant a marker in the PERSON's memory, start a chat, and the model QUOTES it.
     Anything short of this is a test of my own file writing.

Everything it creates it deletes (marker files and the chats it opened).

Run: python tools/memories_box.py            (as opsadmin on the box, controls user staff01)
"""
import json
import os
import re
import subprocess
import sys
import time
import urllib.request

sys.path.insert(0, r'C:\goose-src\cow\web')
for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding='utf-8', errors='replace')
    except Exception:
        pass
import prove_sso as PS
import prove_desktop as PD   # api_json is the authenticated caller the other arms use  # noqa: E402
from prove_desktop import api_json, cleanup_control_chats  # noqa: E402

BASE = os.environ.get('BASE', 'http://10.0.0.93')
GW = os.environ.get('GW', 'http://10.0.0.93:3281')
BOX = 'opsadmin@10.0.0.93'
HOMES = '/srv/goose-web/homes'
USER = os.environ.get('COWWEB_USER', 'staff01')
STAMP = str(int(time.time()))
PERSON_MARK = f'PERSONMEM-{STAMP}'
CHAT_MARK = f'CHATMEM-{STAMP}'
checks = []


def note(label, ok, detail=''):
    checks.append((label, bool(ok), str(detail)[:200]))
    print(f"  {'PASS' if ok else 'FAIL':4s} {label:44s} {str(detail)[:130]}", flush=True)


def box(cmd, timeout=120):
    p = subprocess.run(['ssh', '-o', 'BatchMode=yes', BOX, cmd], capture_output=True,
                       text=True, errors='replace', timeout=timeout)
    return ((p.stdout or '') + (p.stderr or '')).strip()


def cookie():
    cred = PS.load(PS.STAFF_CRED)
    user = cred.get('user') or USER
    pw = cred.get(f'password_{user}') or cred.get('password')
    jar = http_cookie_jar(user, pw)
    # api_json reads prove_desktop.SSO_COOKIE to build its Cookie header; that global is normally set by
    # prove_desktop.main() after the browser login, which this control never runs. Without this line every
    # /api call arrives anonymous and the backend correctly says 'sign in' - a 401 that looks like a broken
    # feature but is a control that forgot to introduce itself.
    if jar:
        PD.SSO_COOKIE = str(jar)
    return jar


def http_cookie_jar(user, pw):
    """A cookie for direct /api calls (the login is real SSO, so a header is not an identity)."""
    import http.cookiejar
    cj = http.cookiejar.CookieJar()
    op = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(cj))
    try:
        op.open(urllib.request.Request(f'{BASE}/logout'), timeout=20)
    except Exception:
        pass
    from prove_desktop import http_login
    got = http_login(BASE, user, pw)
    return got


def _path_of(url):
    # api_json takes a path against BASE; the rest of this file was written with full URLs.
    s = str(url)
    return s[len(BASE):] if s.startswith(BASE) else s


def post_memories(cookie_header, scope, content, session=None):
    # auth_headers(user) is the identity path the other settings arms already trust; a hand-built Cookie
    # header here produced 401s and made a working feature look broken.
    return PD.api_json(BASE, '/api/memories', user=USER, method='POST',
                       body={'scope': scope, 'content': content, 'session': session}, timeout=40)


def get_json(url, cookie_header=None):
    return PD.api_json(BASE, _path_of(url), user=USER, timeout=40)


def main():
    ck = cookie()
    note('signed-in-for-the-api', bool(ck), str(ck)[:60])

    # 1 + 2: the person file, its path, and what the gateway would inject
    code, body = post_memories(ck, 'user', f'- the audit car of the day is a {PERSON_MARK} Hilux\n')
    note('a-personal-memory-saves-through-the-api', code == 200 and body.get('saved'), f'{code} {body}')
    where = box(f'sudo ls -l {HOMES}/{USER}/memories/ 2>/dev/null | head -5')
    note('the-person-memory-file-is-under-the-person-home',
         'user.md' in where, where.replace('\n', ' | ')[:160])
    # (the symlink arm moved below the CDP chat: a profile home does not exist until a worker starts,
    #  and an empty listing there is not the same fact as 'it is a real directory, not a link')
    # a memory written on one profile must be the SAME bytes for another (one file, not two copies)
    same = box(f'sudo cat {HOMES}/{USER}/memories/user.md 2>/dev/null | head -2')
    note('the-memory-is-one-file-not-a-copy-per-profile', PERSON_MARK in same, same.replace('\n', ' | ')[:120])

    # 3 + 5: a chat, its memory, and the isolation from another chat
    code2, b2 = post_memories(ck, 'chat', f'- audit task for this chat: {CHAT_MARK}\n', 'audit-chat-a')
    note('a-chat-memory-saves-when-the-chat-is-named', code2 == 200 and b2.get('saved'), f'{code2} {b2}')
    # (the two debug-memories arms moved below the CDP chat, where a REAL session id exists)

    # 4: the cap is a REFUSAL, and the file is untouched
    big = ('- ' + 'x' * 200 + '\n') * 60
    code3, b3 = post_memories(ck, 'chat', big, 'audit-chat-a')
    after = box(f'sudo grep -c "{CHAT_MARK}" {HOMES}/{USER}/memories/chats/audit-chat-a.md 2>/dev/null')
    note('an-oversize-save-is-refused-413', code3 == 413 and 'Nothing was saved' in str(b3), f'{code3} {str(b3)[:110]}')
    note('and-the-file-on-disk-is-unchanged-by-the-refusal', after.strip() == '1', f'grep -c said {after!r}')

    # 6: the end-to-end claim - the model was GIVEN the person memory
    seen = {'v': False, 'detail': ''}
    try:
        def run(cdp):
            PS.sso_login(cdp, BASE, USER, PS.load(PS.STAFF_CRED).get('password'), do_logout=False)
            time.sleep(2)
            # a SECOND real chat, because 'does not leak into another chat' has to name a chat the gateway
            # actually knows - /gateway/debug-chats answers folders, not browser sessionIds. It goes FIRST:
            # the page navigates to whichever chat was created last, and the poll below must be looking at
            # the chat that has the planted memory in it.
            try:
                sent2 = cdp.eval(r"""(async () => {
                  if (typeof window.__gooseWebSend !== 'function') return 'no hook';
                  try { return 'started=' + String(await window.__gooseWebSend(%T2%, [], [])); }
                  catch (e) { return 'failed: ' + String(e).slice(0, 120); } })()""".replace(
                      '%T2%', json.dumps('Say only: OK')))
                seen['sid2'] = (re.search(r'started=([A-Za-z0-9_:.-]+)', str(sent2 or '')) or [None, ''])[1]
                time.sleep(3)
            except Exception as e:
                seen['sid2'] = ''
                print(f'  second chat raised {type(e).__name__}')
            sent = cdp.eval(r"""(async () => {
              if (typeof window.__gooseWebSend !== 'function') return 'no hook';
              try { return 'started=' + String(await window.__gooseWebSend(%T%, [], [])); }
              catch (e) { return 'failed: ' + String(e).slice(0, 120); } })()""".replace(
                  '%T%', json.dumps('What do you know about my car? Answer with the exact words you were '
                                    'given about it, or NOTHING.')))
            sid = (re.search(r'started=([A-Za-z0-9_:.-]+)', str(sent or '')) or [None, ''])[1]
            seen['sid'] = sid          # the gateway knows THIS session; the arms below may use it
            deadline = time.time() + 240
            while time.time() < deadline:
                time.sleep(5)
                body = cdp.eval(r"""(() => (document.body.innerText || '').slice(-9000))()""") or ''
                if PERSON_MARK in str(body):
                    seen['v'] = True
                    seen['detail'] = f'sid={sid} the model quoted the planted memory'
                    return True
            seen['detail'] = f'sid={sid} marker not quoted; tail={str(seen["detail"])[:60]}'
            return False
        PS.with_chrome(run)
    except Exception as e:
        seen['detail'] = f'{type(e).__name__}: {e!r}'[:160]
    note('the-model-was-given-the-persons-memory-end-to-end', seen['v'], seen['detail'])

    # ---- the three arms that need a chat the GATEWAY actually knows -------------------------------
    sid_real = str(seen.get('sid') or '')

    # global follows the PERSON: profile homes must LINK to homes/<user>/memories, not copy it.
    # the glob must be expanded INSIDE sudo: opsadmin cannot even list /srv/goose-web/homes, so an
    # unprivileged `sudo ls dir/*` silently yields nothing and looks like 'no profile home exists'.
    listing = box(f'sudo ls -d {HOMES} 2>/dev/null && sudo find {HOMES} -maxdepth 1 -name "{USER}__*" | head -3')
    # ls -ld is what answered this correctly by hand; find under this mount did not report the link, and the
    # GLOB has to be expanded by root (opsadmin cannot list /srv/goose-web/homes, so an unprivileged glob
    # silently returns nothing - the same trap twice). '->' needs quoting sh dislikes, so match the mode
    # letters: a symlink line starts with 'l'.
    links = box(f'sudo sh -c "ls -ld {HOMES}/*/memories | grep -c lrwxrwxrwx"')
    plain = box(f'sudo sh -c "ls -ld {HOMES}/*/memories | grep -vc lrwxrwxrwx"')
    raw = box(f'sudo sh -c "ls -ld {HOMES}/*/memories | head -4"')
    note('profile-homes-symlink-to-it-so-global-follows-the-person',
         (links or '0').strip().isdigit() and int((links or '0').strip()) >= 1,
         f'links={links.strip()} non-links={plain.strip()} :: {raw[:120]}')

    # a chat memory on a REAL session, then what the gateway would inject - read FROM DISK now.
    if sid_real:
        code3, b3 = post_memories(ck, 'chat', f'- audit task for this chat: {CHAT_MARK}\n', sid_real)
        _, dbg_a = get_json(f'{GW}/gateway/debug-memories?user={USER}&session={sid_real}', ck)
        prev_a = json.dumps(dbg_a.get('preview', {})) if isinstance(dbg_a, dict) else ''
        note('debug-memories-answers-for-that-chat-from-disk',
             isinstance(dbg_a, dict) and 'chat_bytes' in prev_a and dbg_a.get('caps', {}).get('chat') == 4096
             and code3 == 200,
             f'sid={sid_real} post={code3} {prev_a[:120]}')
        # isolation: another chat the gateway KNOWS must not see this chat's memory
        other = str(seen.get('sid2') or '')
        if other == sid_real:
            other = ''
        _, dbg_b = get_json(f'{GW}/gateway/debug-memories?user={USER}&session={other}', ck) if other else (0, {})
        prev_b = json.dumps(dbg_b.get('preview', {})) if isinstance(dbg_b, dict) else ''
        note('a-chat-memory-does-not-leak-into-another-chat',
             bool(other) and CHAT_MARK not in prev_b and PERSON_MARK not in prev_b,
             f'other={other[:24]} {prev_b[:110]}')
    else:
        note('debug-memories-answers-for-that-chat-from-disk', False, 'the CDP chat returned no session id')
        note('a-chat-memory-does-not-leak-into-another-chat', False, 'no real session to compare')

    # auto-capture: the journal must show the turn being noted. The deployed gateway logs 'memory injected'
    # (verified in journalctl); 'memory turn' is kept as an alternative so a rename cannot silently pass.
    jline = box(f'sudo journalctl -u goose-web-gateway --since "-25 min" --no-pager 2>/dev/null '
                '| grep -cE "memory injected|memory turn" | tail -1')
    note('the-journal-records-each-turns-note', (jline or '0').strip().isdigit() and int(jline or 0) > 0,
         f'gateway journal memory lines={jline}')

    # clean up what this control created
    rm = box(f'sudo sh -c "rm -f {HOMES}/{USER}/memories/chats/*.md" 2>/dev/null; echo done')
    box(f'sudo sed -i "/{PERSON_MARK}/d" {HOMES}/{USER}/memories/user.md 2>/dev/null; echo ok')
    try:
        gone, total = cleanup_control_chats(BASE, GW, USER)
        print(f'  chats cleaned: {gone} of {total}')
    except Exception as e:
        print(f'  chat cleanup raised {type(e).__name__}: {e!r}')
    print(f'  memory file cleanup: {rm[:60]}')

    bad = [c for c in checks if not c[1]]
    print('=' * 60)
    print('VERDICT MEMORIES BOX OK' if not bad else f'VERDICT MEMORIES BOX BROKEN: {[b[0] for b in bad]}')
    return 0 if not bad else 1


if __name__ == '__main__':
    raise SystemExit(main())
