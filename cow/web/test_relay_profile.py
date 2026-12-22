"""Offline control: a relayed frame must know which PROFILE it belongs to, even on a bare socket.

WHY THIS EXISTS (measured on the board, prove_desktop 21 Dec): the arm
'switch-Fast-routed-to-its-own-home' printed `gateway said profile=None` for Fast while Deep and Flash printed
their names. Nothing was mis-routed - the home was staff01__Fast and the chip was right - but the gateway's
STAMP took its profile from `profile_of(self.path)` at the websocket upgrade, and profile_of returns None for
an empty ?profile=. So the one profile that is most often reached by a socket that never named it (the
default) was also the one the control could not see, and the same None feeds the thinking precedence
(STATE['thinking'].get(profile, True)), so a chat bound to Flash could be stamped as if it thought.

Arms (all offline, no model, no browser):
  1 a URL profile is believed, and labelled 'url';
  2 a bare socket takes the CHAT's own binding, labelled 'chat';
  3 with no binding it reports the configured default labelled 'default', and says 'none' when even that is
    missing - it never invents a name it does not have;
  4 the end-to-end claim: a session/prompt frame on a BARE socket is stamped with the chat's profile;
  5 the thinking default follows the CHAT profile, not the socket (Flash's 'thinking off' survives a bare
    connection);
  6 a failing chat_profile read does not take the relay down (it still forwards the bytes).

Run: python test_relay_profile.py
"""
import json
import os
import shutil
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding='utf-8', errors='replace')
    except Exception:
        pass

import gateway as G  # noqa: E402

PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'gateway.py')

checks = []


def note(label, ok, detail=''):
    checks.append((label, bool(ok), str(detail)[:160]))
    print(f"  {'PASS' if ok else 'FAIL':4s} {label:56s} {str(detail)[:110]}", flush=True)


def prompt_frame(session_id, text='hello'):
    """One masked client->server frame carrying session/prompt - exactly what the pump hands
    ws_stamp_stream from recv()."""
    return G._ws_encode(json.dumps({'jsonrpc': '2.0', 'id': 7, 'method': 'session/prompt',
                                    'params': {'sessionId': session_id,
                                               'prompt': [{'type': 'text', 'text': text}]}}).encode(), 0x1)


def decode(payload_bytes):
    """The bytes ws_stamp_stream hands back are a masked CLIENT frame (it re-masks what it rewrites), so read
    it with the client parser, not the server one."""
    got = G._ws_take_frame(payload_bytes)
    if not got:
        return None
    return json.loads(got[2].decode('utf-8')) if got[2] else None


def main():
    base = tempfile.mkdtemp(prefix='cowweb-relay-')
    saved = {'homes': G.STATE.get('homes'), 'profiles_path': G.STATE.get('profiles_path'),
             'profiles_default': G.STATE.get('profiles_default'), 'thinking': G.STATE.get('thinking')}
    try:
        G.STATE['homes'] = base
        G.STATE['profiles_path'] = None            # keep refresh_profiles() out of the way: no file, no stat
        user = 'staff01'

        # a chat bound to Deep, on disk, the way a real turn leaves it
        folder = os.path.join(G._chat_root(user), 'chat-deep-1')
        os.makedirs(folder, exist_ok=True)
        G.chat_remember(user, 'chatDeep', folder, 'test', 'Deep')

        # ---- 1-3: the resolver itself, asked directly
        note('a url profile is believed and labelled url',
             G.relay_profile(user, 'Fast', 'chatDeep') == ('Fast', 'url'),
             G.relay_profile(user, 'Fast', 'chatDeep'))
        note('a bare socket takes the CHAT binding, labelled chat',
             G.relay_profile(user, None, 'chatDeep') == ('Deep', 'chat'),
             G.relay_profile(user, None, 'chatDeep'))
        G.STATE['profiles_default'] = 'Fast'
        note('an unbound chat on a bare socket reports the DEFAULT, labelled default',
             G.relay_profile(user, '', 'no-such-chat') == ('Fast', 'default'),
             G.relay_profile(user, '', 'no-such-chat'))
        G.STATE['profiles_default'] = None
        note('with no binding and no default it says none (we do not invent a model)',
             G.relay_profile(user, None, 'no-such-chat') == (None, 'none'),
             G.relay_profile(user, None, 'no-such-chat'))

        # ---- 4: the stamp, end to end, on a socket that never named a profile
        G.STATE['profiles_default'] = 'Fast'
        with G.LOCK:
            G.RPC_STAMPS.clear()
        out, leftover = G.ws_stamp_stream(user, None, prompt_frame('chatDeep'))
        rows = [r for r in list(G.RPC_STAMPS) if r.get('method', '').endswith('session/prompt')]
        note('a prompt on a BARE socket is stamped with the chat profile, not None',
             rows and rows[-1].get('profile') == 'Deep' and rows[-1].get('profile_src') == 'chat',
             rows[-1] if rows else 'no prompt row')
        note('the relay still forwards the bytes', bool(out) and not leftover,
             f'{len(out or b"")} bytes, leftover={len(leftover or b"")}')

        # ---- 5: the thinking precedence must read the CHAT's profile (Deep: off), not the socket's (none)
        G.STATE['thinking'] = {'Fast': True, 'Deep': False}
        for k in [k for k in list(G.SESSION_EFFORT) if k[0] == user]:
            G.SESSION_EFFORT.pop(k, None)
        for k in [k for k in list(G.USER_EFFORT) if k[0] == user]:
            G.USER_EFFORT.pop(k, None)
        with G.LOCK:
            G.THINK_STAMPS.clear()
        out2, _ = G.ws_stamp_stream(user, None, prompt_frame('chatDeep', 'think about it'))
        msg = decode(out2) or {}
        kwargs = (((msg.get('params') or {}).get('_meta') or {}).get('chat_template_kwargs') or {})
        stamps = [r for r in list(G.THINK_STAMPS) if r.get('session_id') == 'chatDeep']
        note('the thinking default follows the CHAT profile (Deep off), not the bare socket',
             kwargs.get('enable_thinking') is False,
             f'kwargs={kwargs} stamp={stamps[-1] if stamps else None}')
        note('and the thinking stamp names the profile it used',
             stamps and stamps[-1].get('profile') == 'Deep',
             stamps[-1] if stamps else 'no thinking stamp')

        # ---- 6: a broken binding read must cost a stamp, never the conversation
        saved_cp = G.chat_profile
        try:
            def boom(u, s):
                raise RuntimeError('disk gone')
            G.chat_profile = boom
            err = None
            try:
                out3, _left3 = G.ws_stamp_stream(user, None, prompt_frame('chatDeep', 'still there'))
            except Exception as e:
                out3, err = b'', e
            note('a failing chat_profile read does not take the relay down',
                 err is None and bool(out3), f'err={err!r} bytes={len(out3)}')
        finally:
            G.chat_profile = saved_cp

        # ---- 6b: session/new on a bare socket must BIND the chat to the profile that actually served it.
        # This is why the stamp could not do its job: if the marker is written with profile=None, then
        # chat_profile() returns None for the life of that chat and every later prompt can only be inferred.
        binds = []
        saved_new = G.chat_new_session
        try:
            def spy(u, p, m, pa):
                binds.append((u, p))
                return False                       # let the rest of the frame path run unchanged
            G.chat_new_session = spy
            new_frame = G._ws_encode(json.dumps(
                {'jsonrpc': '2.0', 'id': 8, 'method': 'session/new',
                 'params': {'cwd': '/tmp', '_meta': {}}}).encode(), 0x1)
            G.ws_stamp_stream(user, None, new_frame)
            note('session/new on a bare socket BINDS the resolved profile (not None)',
                 binds and binds[-1][1] == 'Fast', f'bound={binds[-1] if binds else None}')
        finally:
            G.chat_new_session = saved_new

        # ---- 7: the journal must still hold a row a control asks for a minute later. It used to keep 80 and
        # SERVE 40, and the staff tab's own extension polling appends a row per request - so 'the page never
        # asked' was sometimes 'the gateway forgot' (measured: thinking-reaches-the-worker last=None while
        # journald had the line). The two windows were also different constants, which is how a fix to one
        # leaves the other blind.
        filler = G._ws_encode(json.dumps(
            {'jsonrpc': '2.0', 'id': 2, 'method': '_goose/unstable/config/extensions/list',
             'params': {}}).encode(), 0x1)
        marker_frame = G._ws_encode(json.dumps(
            {'jsonrpc': '2.0', 'id': 1, 'method': 'session/new', 'params': {'cwd': '/tmp'}}).encode(), 0x1)

        def journal_holds_the_click(minutes_of_housekeeping=90):
            with G.LOCK:
                G.RPC_STAMPS.clear()
            G.ws_stamp_stream(user, 'Flash', marker_frame)      # the row an arm must find again
            for _ in range(minutes_of_housekeeping):            # a poll every ~2s for three minutes
                G.ws_stamp_stream(user, 'Flash', filler)
            with G.LOCK:
                return list(G.RPC_STAMPS)

        kept = journal_holds_the_click()
        note('the journal is bounded (no unbounded growth in a process that rarely restarts)',
             0 < len(kept) <= G.RPC_STAMPS_KEEP, f'kept={len(kept)} cap={G.RPC_STAMPS_KEEP}')
        note('a click survives minutes of the tabs own housekeeping',
             any(str(r.get('method', '')).endswith('session/new') for r in kept),
             f'rows={len(kept)}')
        # The endpoint must serve the window the gateway KEEPS. Asserted on the LINES that mention the list,
        # not on the whole file: CHAT_LOG has its own deliberate 40 and a blanket 'no [-40:] anywhere' is an arm
        # that fails for a reason it does not understand.
        rpc_lines = [ln.strip() for ln in open(PATH, encoding='utf-8').read().splitlines()
                     if 'RPC_STAMPS[' in ln]
        note('the endpoint serves the window the gateway KEEPS (one constant, not two)',
             bool(rpc_lines) and all('RPC_STAMPS_KEEP' in ln for ln in rpc_lines),
             f'lines={rpc_lines}')
        saved_keep = G.RPC_STAMPS_KEEP
        try:
            G.RPC_STAMPS_KEEP = 40                              # HEAD's served window
            evicted = journal_holds_the_click()
            note('SABOTAGE: at the old 40-row window the click is already gone (this arm can fail)',
                 not any(str(r.get('method', '')).endswith('session/new') for r in evicted),
                 f'rows={len(evicted)}')
        finally:
            G.RPC_STAMPS_KEEP = saved_keep

        # ---- the two-sided half: put the OLD behaviour back and prove the arms above turn RED. Without this
        # an arm that passes because it never looked is indistinguishable from an arm that passes because the
        # product is right (this exact class of lie cost me two rounds on the permission card).
        saved_resolver = G.relay_profile
        try:
            G.relay_profile = lambda u, p, s: (p, 'url')      # HEAD's behaviour: the URL, or nothing
            with G.LOCK:
                G.RPC_STAMPS.clear()
            G.STATE['thinking'] = {'Fast': True, 'Deep': False}
            for k in [k for k in list(G.SESSION_EFFORT) if k[0] == user]:
                G.SESSION_EFFORT.pop(k, None)
            for k in [k for k in list(G.USER_EFFORT) if k[0] == user]:
                G.USER_EFFORT.pop(k, None)
            with G.LOCK:
                G.THINK_STAMPS.clear()
            out4, _ = G.ws_stamp_stream(user, None, prompt_frame('chatDeep', 'sabotage'))
            rows4 = [r for r in list(G.RPC_STAMPS) if r.get('method', '').endswith('session/prompt')]
            msg4 = decode(out4) or {}
            kw4 = (((msg4.get('params') or {}).get('_meta') or {}).get('chat_template_kwargs') or {})
            note('SABOTAGE: without the resolver the stamp is None again (arms above can fail)',
                 (not rows4) or rows4[-1].get('profile') != 'Deep',
                 rows4[-1] if rows4 else 'no row')
            note('SABOTAGE: and the thinking default goes back to the bare-socket guess',
                 kw4.get('enable_thinking') is True,
                 f'kwargs={kw4} (True = Fast default, the bug)')
            binds2 = []
            saved_new2 = G.chat_new_session
            try:
                G.chat_new_session = lambda u, p, m, pa: (binds2.append(p), False)[1]
                G.ws_stamp_stream(user, None, new_frame)
            finally:
                G.chat_new_session = saved_new2
            note('SABOTAGE: and the chat is bound to None again (arm 6b can fail)',
                 bool(binds2) and binds2[-1] is None, f'bound={binds2}')
        finally:
            G.relay_profile = saved_resolver
    finally:
        for k, v in saved.items():
            G.STATE[k] = v
        with G.LOCK:
            G.RPC_STAMPS.clear()
            G.THINK_STAMPS.clear()
        G.TURN_OPEN.clear()
        shutil.rmtree(base, ignore_errors=True)

    bad = [c[0] for c in checks if not c[1]]
    print()
    print('VERDICT', 'RELAY PROFILE OK' if not bad else f'RELAY PROFILE BROKEN: {bad}')
    return 0 if not bad else 1


if __name__ == '__main__':
    raise SystemExit(main())
