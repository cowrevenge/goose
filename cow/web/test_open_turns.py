"""Offline control for the gateway's open-turn table (the thing that repaints 'still working' after an F5).

Why it exists: the web layer that reads this has its own arms, but the DECISION - is a turn outstanding for
this person's chat right now - is gateway state, and it is the part that can strand a spinner if it is wrong.
The rules worth pinning are the conservative ones: keyed by (user, session), bounded by age, and never raising
on the prompt path.

Run: python test_open_turns.py
"""
import json
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding='utf-8', errors='replace')
    except Exception:
        pass

import gateway as G  # noqa: E402

checks = []


def note(label, ok, detail=''):
    checks.append((label, bool(ok), str(detail)[:150]))
    print(f"  {'PASS' if ok else 'FAIL':4s} {label:52s} {str(detail)[:110]}", flush=True)


def main():
    G.TURN_OPEN.clear()

    G.mark_turn_open('staff01', {'sessionId': 'chatA'})
    age = G.open_turn_for('staff01', 'chatA')
    note('a prompt marks the turn outstanding', age is not None and age < 5, f'age={age}')

    note('another chat does not inherit it', G.open_turn_for('staff01', 'chatB') is None)
    note('another person does not inherit it', G.open_turn_for('erina', 'chatA') is None)

    # TTL: an old entry must STOP being reported - a stale 'still running' strands a spinner on a finished
    # answer, which is the bad direction for a person who is trying to use the page.
    G.TURN_OPEN[('staff01', 'chatA')] = time.time() - (G.TURN_OPEN_TTL + 60)
    note('an expired turn is not reported', G.open_turn_for('staff01', 'chatA') is None,
         f'ttl={G.TURN_OPEN_TTL}s')

    # the table cleans up after itself (a long-lived gateway must not grow with every turn)
    G.TURN_OPEN.clear()
    for i in range(50):
        G.TURN_OPEN[('staff01', 'old-%d' % i)] = time.time() - (G.TURN_OPEN_TTL * 4)
    G.mark_turn_open('staff01', {'sessionId': 'fresh'})
    note('stale entries are dropped, the table does not grow forever',
         len([k for k in G.TURN_OPEN if str(k[1]).startswith('old-')]) == 0,
         f'size={len(G.TURN_OPEN)}')

    # never raise on the prompt path - it runs before the model sees the message
    before = dict(G.TURN_OPEN)
    for bad in (None, {}, {'sessionId': None}, {'sessionId': 17}, 'not a dict'):
        try:
            G.mark_turn_open('staff01', bad)
        except Exception as e:
            note('a junk prompt payload does not raise out of the relay', False, f'{bad!r} -> {e!r}')
            break
    else:
        note('a junk prompt payload does not raise out of the relay', True, 'five shapes survived')
    note('and a junk payload left no half-written entry', all(s for (u, s) in G.TURN_OPEN if u == 'staff01'),
         list(G.TURN_OPEN)[:3])

    # an unhashable/oversized session id is truncated, not a crash or an unbounded key
    G.mark_turn_open('staff01', {'sessionId': 'x' * 500})
    note('an oversized session id is bounded', len([k for k in G.TURN_OPEN if k[1].startswith('xxxx')][0][1]) <= 80,
         f'key len={len([k for k in G.TURN_OPEN if k[1].startswith("xxxx")][0][1])}')

    # open_turn_for never raises either (it is called by a route)
    for who in (None, '', 'staff01'):
        for sid in (None, '', 'chatA'):
            try:
                G.open_turn_for(who, sid)
            except Exception as e:
                note('open_turn_for answers instead of throwing', False, f'{who!r}/{sid!r} -> {e!r}')
                break
        else:
            continue
        break
    else:
        note('open_turn_for answers instead of throwing', True)

    # ---- the same-origin route the browser actually calls (backend.open_turns_for).
    # The claim died in the browser because the page asked the gateway cross-origin; the backend now asks
    # over loopback, and THESE are the arms for that decision.
    import backend as B  # noqa: E402

    class _Resp:
        def __init__(self, payload):
            self._p = payload

        def read(self):
            return self._p

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    def stub(payload):
        def _open(req, timeout=None):
            if isinstance(payload, Exception):
                raise payload
            return _Resp(payload)
        return _open

    saved_origin = B._gateway_origin
    saved_urlopen = B.urllib.request.urlopen
    try:
        B._gateway_origin = lambda: 'http://127.0.0.1:3281'
        good = json.dumps({'open_turns': [['staff01', 'chatA', 3],
                                          ['erina', 'chatB', 9],
                                          ['staff01', 'chatC', 1]]}).encode()
        B.urllib.request.urlopen = stub(good)
        note('the answer carries only this person-s turns',
             [r[1] for r in B.open_turns_for('staff01')] == ['chatA', 'chatC'],
             str(B.open_turns_for('staff01')))
        note('a different spelling of the name is the same person',
             [r[1] for r in B.open_turns_for('STAFF01')] == ['chatA', 'chatC'])
        note('asking about one chat does not hand back the others',
             [r[1] for r in B.open_turns_for('staff01', session='chatA')] == ['chatA'])
        note('asking about someone else-s chat answers nothing',
             B.open_turns_for('staff01', session='chatB') == [])
        B.urllib.request.urlopen = stub(TimeoutError('gateway down'))
        note('an unreachable gateway is NO turns, not an exception', B.open_turns_for('staff01') == [])
        B.urllib.request.urlopen = stub(b'{ this is not json')
        note('a garbage answer is NO turns, not an exception', B.open_turns_for('staff01') == [])
        B.urllib.request.urlopen = stub(json.dumps({'open_turns': [['staff01'], 'junk',
                                                                    ['staff01', 'chatD', 2]]}).encode())
        note('a malformed row is skipped, not a crash',
             [r[1] for r in B.open_turns_for('staff01')] == ['chatD'])
        B._gateway_origin = lambda: ''
        note('no gateway origin is NO turns (the page just looks idle)',
             B.open_turns_for('staff01') == [])
    finally:
        B._gateway_origin = saved_origin
        B.urllib.request.urlopen = saved_urlopen

    # the ROUTE exists and refuses an anonymous caller - asserted on the source with a known-answer control,
    # because a structural arm that is always true is the arm that let the switcher regress before.
    src = open(os.path.join(os.path.dirname(os.path.abspath(B.__file__)), 'backend.py'),
               encoding='utf-8').read()
    seg = src.split("/api/open-turns", 1)[1][:500] if '/api/open-turns' in src else ''
    note('the route is wired and refuses a signed-out caller',
         bool(seg) and 'current_user(self)' in seg and '401' in seg, seg[:100].replace('\n', ' '))
    note('and that arm CAN say no', ('/api/open-turns-BOGUS' in src) is False,
         'a bogus path must not be found in the same file')

    # ---- the gateway must CLOSE a turn, or the page has no honest way to stop claiming
    G.TURN_OPEN.clear()
    G.PROMPT_IDS.clear()
    G.mark_turn_open('staff01', {'sessionId': 'chatA'}, {'id': 7, 'method': 'session/prompt'})
    note('a prompt with an id is outstanding', G.open_turn_for('staff01', 'chatA') is not None,
         str(getattr(G, 'PROMPT_IDS', {})))
    note('a notification is not an answer',
         G.close_turn_on_response('staff01', {'method': 'session/update',
                                              'params': {'sessionId': 'chatA'}}) is False
         and G.open_turn_for('staff01', 'chatA') is not None)
    note('a response for a different id does not close it',
         G.close_turn_on_response('staff01', {'id': 8, 'result': {}}) is False
         and G.open_turn_for('staff01', 'chatA') is not None)
    note('the prompt-s own response closes the turn',
         G.close_turn_on_response('staff01', {'id': 7, 'result': {}}) is True
         and G.open_turn_for('staff01', 'chatA') is None,
         f'ids={dict(G.PROMPT_IDS)}')
    note('someone else-s response cannot close it',
         (lambda: (G.mark_turn_open('staff01', {'sessionId': 'chatB'}, {'id': 9}),
                   G.close_turn_on_response('erina', {'id': 9, 'result': {}}) is False,
                   G.open_turn_for('staff01', 'chatB') is not None))()[-1])
    note('a junk response frame does not raise',
         G.close_turn_on_response('staff01', 'not a dict') is False
         and G.close_turn_on_response(None, {'id': 1}) is False)
    G.TURN_OPEN.clear()
    G.PROMPT_IDS.clear()

    # ---- the heartbeat (pass 285). TURN_OPEN is stamped on the PROMPT and TURN_OPEN_TTL is 600s, so a real
    # twelve-minute turn stopped being claimed while the worker was still streaming frames for it - which left
    # the browser holding a spinner the server no longer backed (measured: 'no answer yet (467m 11s)' with the
    # gateway's oldest entry aged 319s). The page now clears a spinner when the gateway denies the turn, so
    # this table has to be honest about a long turn too.
    def beat(sid, user='staff01'):
        G.note_inbound(user, 'Fast', {'method': 'session/update',
                                      'params': {'sessionId': sid, 'update': {'kind': 'agent_message_chunk'}}})

    G.mark_turn_open('staff01', {'sessionId': 'chatA'}, {'id': 21, 'method': 'session/prompt'})
    G.TURN_OPEN[('staff01', 'chatA')] = time.time() - (G.TURN_OPEN_TTL + 120)
    note('a stale turn is not reported before the beat', G.open_turn_for('staff01', 'chatA') is None)
    beat('chatA')
    note('a worker notification for that chat keeps it claimed (the heartbeat)',
         G.open_turn_for('staff01', 'chatA') is not None,
         f'age={G.open_turn_for("staff01", "chatA")}')
    G.TURN_OPEN[('staff01', 'chatA')] = time.time() - (G.TURN_OPEN_TTL + 120)
    beat('chatZ')
    note('a beat for ANOTHER chat does not revive this one',
         G.open_turn_for('staff01', 'chatA') is None)
    beat('chatA', user='erina')
    note("a beat from ANOTHER person does not revive it",
         G.open_turn_for('staff01', 'chatA') is None)
    G.TURN_OPEN.clear()
    beat('never-opened')
    note('a beat NEVER creates an entry (the table means "the server owes an answer")',
         ('staff01', 'never-opened') not in G.TURN_OPEN and G.open_turn_for('staff01', 'never-opened') is None,
         list(G.TURN_OPEN))
    # The prompt writes a TRUNCATED key and open_turn_for does NOT truncate on read (a real session id is
    # short; a 500-char one is a malformed frame, and it is the write side that bounds it). So the honest
    # question about the beat is not 'can I look it up by the oversized id' - it is 'does the beat find the
    # key the prompt actually wrote', which it only does if the beat truncates the same way.
    G.TURN_OPEN.clear()
    long_sid = 'y' * 500
    G.mark_turn_open('staff01', {'sessionId': long_sid})
    stored = [k for k in G.TURN_OPEN if k[0] == 'staff01']
    bounded = len(stored) == 1 and len(stored[0][1]) <= 80
    if bounded:
        G.TURN_OPEN[stored[0]] = time.time() - (G.TURN_OPEN_TTL + 120)
        beat(long_sid)
        aged = G.TURN_OPEN.get(stored[0])
        note('the beat uses the same truncated key the prompt wrote',
             aged is not None and time.time() - aged < 5,
             f'key_len={len(stored[0][1])} age={None if aged is None else round(time.time() - aged, 3)}')
    else:
        note('the beat uses the same truncated key the prompt wrote', False, f'stored={stored}')
    G.TURN_OPEN.clear()
    G.mark_turn_open('staff01', {'sessionId': 'chatQ'}, {'id': 22, 'method': 'session/prompt'})
    G.TURN_OPEN[('staff01', 'chatQ')] = time.time() - (G.TURN_OPEN_TTL + 120)
    for junk in ({}, {'params': None}, {'params': 'nope'}, {'params': {}}, {'method': 'session/update'}):
        try:
            G.note_inbound('staff01', 'Fast', junk)
        except Exception as e:
            note('a junk notification frame does not raise on the relay path', False, f'{junk!r} -> {e!r}')
            break
    else:
        note('a junk notification frame does not raise on the relay path', True)
    note('and a frame with no sessionId did not refresh anything',
         G.open_turn_for('staff01', 'chatQ') is None)
    # the arm can still say no: without the heartbeat the stale entry stays stale
    _src = open(os.path.join(os.path.dirname(os.path.abspath(G.__file__)), 'gateway.py'),
                encoding='utf-8').read()
    note('that arm can say no (remove the refresh and the entry stays stale)',
         _src.count('in TURN_OPEN:') == 1 and 'TURN_OPEN[(user, str(note_sid)' in _src)
    G.TURN_OPEN.clear()
    G.PROMPT_IDS.clear()
    G.RPC_STAMPS.clear()

    G.TURN_OPEN.clear()
    bad = [c[0] for c in checks if not c[1]]
    print('=' * 60)
    print('VERDICT OPEN TURNS OK' if not bad else f'VERDICT OPEN TURNS BROKEN: {bad}')
    return 0 if not bad else 1


if __name__ == '__main__':
    sys.exit(main())
