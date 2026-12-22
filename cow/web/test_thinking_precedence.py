r"""Offline control: the thinking precedence must be ONE order, and it must never park a turn.

Why this file exists (measured, 22 Dec): gateway.LOCK is threading.Lock() - not reentrant - and the
stamping paths call gateway.effective_effort() from inside `with LOCK:`. When the helper took the lock too,
the thread that forwards a prompt parked forever: the first chat of a board run painted its own message and
the agent never answered, so two long-green arms (agent-replies, tools-ran) went red while later sections, on
their own threads, stayed green. No unit test could see it, because it is a lock, not a value.

Every claim here is asked of the SHIPPING module, and the deadlock claim is asked with a watchdog: the call is
made from a thread that already holds the lock, and a reply must arrive.

Run: python test_thinking_precedence.py    (offline; no box, no browser)
Prints one VERDICT line.
"""
import sys
import threading

import gateway as G

FAILS = []


def check(name, ok, detail=''):
    print(f'  {"PASS" if ok else "FAIL"} {name:52s} {detail[:120]}')
    if not ok:
        FAILS.append(name)


def reset():
    with G.LOCK:
        G.SESSION_EFFORT.clear()
        G.USER_EFFORT.clear()
        G.STATE_EFFORT.clear()


print('== the thinking precedence, asked of the shipping function ==')
reset()
check('no memory answers None, not a made-up off',
      G.effective_effort('u1', 'Flash', 's1') is None)

G.STATE_EFFORT['Flash'] = 'off'
check('the profiles.yaml level is used next',
      G.effective_effort('u1', 'Flash', 's1') == 'off')

G.USER_EFFORT[('u1', 'Flash')] = 'high'
check('the persons last pick for the profile beats the default',
      G.effective_effort('u1', 'Flash', 's1') == 'high')

G.SESSION_EFFORT[('u1', 's1')] = 'low'
check('THIS chats own pick beats both',
      G.effective_effort('u1', 'Flash', 's1') == 'low')

check('without a chat there is no chat pick to honour',
      G.effective_effort('u1', 'Flash', None) == 'high')

check('an unknown profile says nothing rather than guessing',
      G.effective_effort('u1', 'Nobody', None) is None)

print('== it must be ONE order, not three copies ==')
src = open('gateway.py', encoding='utf-8').read()
check('USER_EFFORT.get appears exactly once', src.count('USER_EFFORT.get') == 1,
      f'count={src.count("USER_EFFORT.get")}')
check('the helper does not take the lock its callers hold',
      'NO LOCK HERE' in src[src.index('def effective_effort'):src.index('def effective_effort') + 2600])

print('== the deadlock claim, with a watchdog (this is the arm that would have caught it) ==')
# the stamping paths hold LOCK while calling the helper; a re-entrant acquisition would never return
done = {}


def caller_that_holds_the_lock():
    with G.LOCK:
        done['value'] = G.effective_effort('u1', 'Flash', 's1')


t = threading.Thread(target=caller_that_holds_the_lock, daemon=True)
t.start()
t.join(5)
check('answers while the caller already holds LOCK (no deadlock)',
      (not t.is_alive()) and done.get('value') == 'low',
      f'still_running={t.is_alive()} got={done.get("value")!r}')

done.clear()


def caller_of_the_wrapper():
    done['value'] = G.with_lock_for(lambda: G.effective_effort('u1', 'Flash', 's1'))


t2 = threading.Thread(target=caller_of_the_wrapper, daemon=True)
t2.start()
t2.join(5)
check('with_lock_for wraps for a caller that holds nothing',
      (not t2.is_alive()) and done.get('value') == 'low',
      f'still_running={t2.is_alive()} got={done.get("value")!r}')

print('== the chip and the stamp must read the SAME function ==')
bsrc = open('backend.py', encoding='utf-8').read()
check('/api/profiles gets its effort from that function',
      'gateway.effective_effort' in bsrc and 'normalised_effort(p)' in bsrc)

reset()
print('==============================================')
print('VERDICT THINKING PRECEDENCE ' + ('OK' if not FAILS else f'BROKEN ({len(FAILS)}: {FAILS[:3]})'))
sys.exit(0 if not FAILS else 1)
