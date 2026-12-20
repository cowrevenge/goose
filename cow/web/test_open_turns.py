"""Offline control for the gateway's open-turn table (the thing that repaints 'still working' after an F5).

Why it exists: the web layer that reads this has its own arms, but the DECISION - is a turn outstanding for
this person's chat right now - is gateway state, and it is the part that can strand a spinner if it is wrong.
The rules worth pinning are the conservative ones: keyed by (user, session), bounded by age, and never raising
on the prompt path.

Run: python test_open_turns.py
"""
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

    G.TURN_OPEN.clear()
    bad = [c[0] for c in checks if not c[1]]
    print('=' * 60)
    print('VERDICT OPEN TURNS OK' if not bad else f'VERDICT OPEN TURNS BROKEN: {bad}')
    return 0 if not bad else 1


if __name__ == '__main__':
    sys.exit(main())
