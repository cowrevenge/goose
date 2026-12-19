"""Box probe: the profile that serves a CHAT is the chat's own, on the live backend.

Why this exists next to prove_desktop: the switcher regressed twice and both times the arms passed, because
a browser arm that starts a new chat cannot see a chat that is already open, and a restart resets nothing
that is stored in memory. This asks the SERVER the two questions that matter, with no page involved:

  1. with the user's default on one profile, does /api/acp-info?session=<chat> answer the profile THAT CHAT
     is on? Two chats, two profiles, two different answers - the bug was one answer for everything.
  2. does a click on the chip move THAT chat and leave the others alone? (POST /api/profile with a session,
     then read both chats back.)
  3. with --restart: does the user's own choice survive a service restart? It used to live in a dict, so
     every deploy moved the whole staff back to the default profile. That is what the 404 was.

The journal lines are the attribution: 'acp-info session=... served profile=X (user default is Y)' and
'chat profile moved user=... profile=...'. A PASS here without those lines is a PASS that read a cache.

Cleans up after itself: restores the user's previous default and deletes the chat folders it bound.
"""
import json
import os
import re
import subprocess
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

BASE = os.environ.get('COWWEB_BASE', 'http://10.0.0.93')
USER = os.environ.get('COWWEB_USER', 'staff01')
HOST = 'opsadmin@10.0.0.93'
HOMES = '/srv/goose-web/homes'          # the box's real homes root (see tools/prove_memories.py)
FAILS = []


def note(name, ok, detail=''):
    print(f'[{"PASS" if ok else "FAIL"}] {name}  {str(detail)[:200]}', flush=True)
    if not ok:
        FAILS.append(name)


def cookie():
    import prove_sso as PS
    pw = ''
    for path in (getattr(PS, 'ADMIN_CRED', ''), getattr(PS, 'STAFF_CRED', '')):
        if not path:
            continue
        try:
            cred = PS.load(path) or {}
        except Exception:
            continue
        pw = cred.get(f'password_{USER}') or (cred.get('password') if cred.get('user') == USER else '')
        if pw:
            break
    if not pw:
        raise SystemExit(f'no credentials for {USER}')
    ck = PS.login_cookie(BASE, USER, pw) or ''
    if not ck:
        raise SystemExit('login returned no cookie')
    return ck


def call(ck, path, method='GET', body=None):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(BASE + path, data=data, method=method)
    req.add_header('Cookie', f'cowweb_session={ck}')
    if data:
        req.add_header('Content-Type', 'application/json')
    try:
        with urllib.request.urlopen(req, timeout=25) as r:
            return r.status, json.loads(r.read().decode() or '{}')
    except urllib.error.HTTPError as e:
        raw = e.read().decode(errors='replace')[:200]
        try:
            return e.code, json.loads(raw)
        except Exception:
            return e.code, {'raw': raw}
    except Exception as e:
        return 0, {'error': repr(e)[:180]}


def profile_of(payload):
    """The profile the server is offering: its own field, or the one baked into the socket URL."""
    p = (payload or {}).get('profile')
    if p:
        return p
    url = str((payload or {}).get('acpUrl') or '')
    m = re.search(r'[?&]profile=([^&]+)', url)
    return urllib.parse.unquote(m.group(1)) if m else None


def journal(grep):
    try:
        out = subprocess.run(
            ['ssh', '-o', 'BatchMode=yes', HOST,
             f"sudo journalctl -u goose-web --no-pager -n 600 | grep -F '{grep}' | tail -6"],
            capture_output=True, text=True, timeout=90).stdout
    except Exception as e:
        return f'journal unreachable: {e!r}'
    return out.strip()


def restart_backend():
    try:
        return subprocess.run(
            ['ssh', '-o', 'BatchMode=yes', HOST, 'sudo systemctl restart goose-web'],
            capture_output=True, text=True, timeout=120).returncode
    except Exception as e:
        return f'restart failed: {e!r}'


def main():
    do_restart = '--restart' in sys.argv
    stamp = int(time.time())
    sid_a = f'switcherbox-{stamp}-a'
    sid_b = f'switcherbox-{stamp}-b'
    bound = []
    ck = cookie()
    # what the account was on BEFORE us, so we can leave it exactly as we found it
    code, before = call(ck, '/api/acp-info')
    original = profile_of(before)
    print(f'  .. signed in as {USER}; default profile before this probe = {original!r}', flush=True)
    code, prof = call(ck, '/api/profiles')
    names = [r.get('name') for r in (prof or {}).get('profiles') or []]
    note('box-offers-three-profiles', len(names) >= 3, f'names={names}')
    want_a, want_b = 'Deep', 'Flash'
    if want_a not in names or want_b not in names:
        raise SystemExit(f'box does not offer {want_a}/{want_b}: {names}')

    # the person's default sits on a third profile so a per-chat answer cannot be confused with it
    code, ok = call(ck, '/api/profile', 'POST', {'profile': 'Fast'})
    note('setting-the-user-default-answers-ok', code == 200, f'{code} {ok}')

    # ---- 1. two chats, two profiles, two answers ------------------------------------------------------
    for sid, want in ((sid_a, want_a), (sid_b, want_b)):
        code, res = call(ck, '/api/profile', 'POST', {'profile': want, 'session': sid})
        note(f'binding-chat-{want}-accepted', code == 200, f'{code} {res}')
        if code == 200:
            bound.append(sid)
    pa = profile_of(call(ck, f'/api/acp-info?session={urllib.parse.quote(sid_a)}')[1])
    pb = profile_of(call(ck, f'/api/acp-info?session={urllib.parse.quote(sid_b)}')[1])
    note('each-chat-is-served-its-own-profile', pa == want_a and pb == want_b,
         f'chatA said {pa!r} want {want_a!r}; chatB said {pb!r} want {want_b!r}')
    note('a-chat-binding-is-not-the-user-default', pa != 'Fast' and pb != 'Fast',
         f'the user default is Fast; the chats must not inherit it once they are bound (got {pa!r}, {pb!r})')

    # ---- 2. moving ONE chat must not move the other ---------------------------------------------------
    # Move chatA onto the DEFAULT (Fast). If routing were still per user - the bug - the last click would
    # decide every chat, so chatB would answer Fast too. It must stay on Flash.
    code, res = call(ck, '/api/profile', 'POST', {'profile': 'Fast', 'session': sid_a})
    note('moving-one-chat-accepted', code == 200, f'{code} {res}')
    pa2 = profile_of(call(ck, f'/api/acp-info?session={urllib.parse.quote(sid_a)}')[1])
    pb2 = profile_of(call(ck, f'/api/acp-info?session={urllib.parse.quote(sid_b)}')[1])
    note('the-moved-chat-follows-and-the-other-does-not', pa2 == 'Fast' and pb2 == want_b,
         f'chatA now {pa2!r} (asked Fast); chatB still {pb2!r} (must stay {want_b!r}; a per-user router '
         f'would answer Fast for both because Fast was the last click)')

    # ---- 3. an unbound chat follows the user's choice, and moving it must not touch bound chats ---------
    # Name the default immediately before asking, because POST /api/profile above moved it too (that is
    # the point of the endpoint): an expectation of 'whatever it was at the start of this file' is a
    # reading error, not a product bug - measured here as 'said Flash want Fast'.
    code, _ = call(ck, '/api/profile', 'POST', {'profile': want_a})     # default -> Deep
    note('setting-the-default-to-a-second-value', code == 200, f'{code}')
    pun = profile_of(call(ck, '/api/acp-info?session=never-bound-chat')[1])
    note('an-unbound-chat-falls-back-to-the-users-choice', pun == want_a, f'said {pun!r} want {want_a!r}')
    pa3 = profile_of(call(ck, f'/api/acp-info?session={urllib.parse.quote(sid_a)}')[1])
    pb3 = profile_of(call(ck, f'/api/acp-info?session={urllib.parse.quote(sid_b)}')[1])
    note('moving-the-default-leaves-bound-chats-alone', pa3 == 'Fast' and pb3 == want_b,
         f'default is now {want_a!r}; chatA still {pa3!r} (Fast), chatB still {pb3!r} ({want_b!r})')

    # ---- the chip's OWN source must answer per chat too (the label lies if it does not) ----------------
    def active_flag(sid):
        path = '/api/profiles' + (f'?session={urllib.parse.quote(sid)}' if sid else '')
        _c, payload = call(ck, path)
        rows = (payload or {}).get('profiles') or []
        return next((r.get('name') for r in rows if r.get('active')), None), [r.get('name') for r in rows]

    bar_a, rows_a = active_flag(sid_a)
    bar_b, _ = active_flag(sid_b)
    bar_none, _ = active_flag('')
    note('the-bars-source-answers-per-chat',
         bar_a == 'Fast' and bar_b == want_b and bar_none == want_a,
         f'chatA bar says {bar_a!r} (chat is Fast), chatB bar says {bar_b!r} (chat is {want_b!r}), '
         f'no-chat bar says {bar_none!r} (the default is {want_a!r}); rows={rows_a}. This is the arm that '
         f'caught the chip still reading the account last pick.')

    # ---- attribution: the server has to SAY it served per chat, or the read above proves nothing -------
    j1 = journal(f'acp-info session={sid_a}')
    note('journal-records-the-per-chat-answer', 'served profile' in j1, j1[-260:] or 'no such line')
    # Binding a chat the gateway has never seen goes through chat_remember ('chat folder bound'), and only
    # a MOVE prints 'chat profile moved'. Asserting both words on one grep is how a correct product fails
    # a probe that invented its own log vocabulary.
    j_move = journal('chat profile moved')
    note('journal-records-the-move', f'session={sid_a} profile=Fast' in j_move,
         j_move[-260:] or 'no such line')
    j_bind = journal('chat folder bound')
    note('journal-records-the-original-binding', f'session={sid_a} via=' in j_bind and 'profile=Deep' in j_bind,
         j_bind[-300:] or 'no such line')

    if do_restart:
        # the defect that moved the WHOLE staff: the choice lived in a dict, so a deploy reset it.
        code, _ = call(ck, '/api/profile', 'POST', {'profile': want_b})
        rc = restart_backend()
        note('backend-restarted', rc in (0, None), f'rc={rc}')
        time.sleep(6)
        for _ in range(10):
            c2, _p = call(ck, '/api/acp-info')
            if c2 in (200, 401):
                break
            time.sleep(3)
        ck = cookie()          # the session may not survive a restart; earn a fresh one
        pa3 = profile_of(call(ck, f'/api/acp-info?session={urllib.parse.quote(sid_b)}')[1])
        pd3 = profile_of(call(ck, '/api/acp-info')[1])
        note('a-restart-keeps-the-persons-choice', pd3 == want_b, f'after restart default={pd3!r}')
        note('a-restart-keeps-each-chats-model', pa3 == want_b, f'chatB after restart={pa3!r}')

    # ---- leave the box as we found it -----------------------------------------------------------------
    for sid in bound:
        folder = f"/opt/goose-web/homes/{USER}/chats/{re.sub(r'[^A-Za-z0-9_.-]', '', sid)}"
        subprocess.run(['ssh', '-o', 'BatchMode=yes', HOST,
                        f'sudo rm -rf {folder} 2>/dev/null; true'], capture_output=True, timeout=90)
    if original:
        call(ck, '/api/profile', 'POST', {'profile': original})
        print(f'  .. restored {USER} default to {original!r}', flush=True)

    print()
    print('VERDICT', 'SWITCHER OK ON BOX' if not FAILS else f'SWITCHER BROKEN ON BOX: {FAILS}')
    return 0 if not FAILS else 1


if __name__ == '__main__':
    raise SystemExit(main())
