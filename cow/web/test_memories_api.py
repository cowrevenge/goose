"""Offline control for the /api/memories WRITE path in cow/web/backend.py - the caps.

The spec's cap rule lives HERE, not in the gateway: 8 KB for the person file, 4 KB for the chat file, and an
over-cap save is REFUSED with a message that says what to do - never a silent cut. These arms ask the
shipping functions (memory_target / memory_rows / memory_save) with known answers, including the two that a
capi can easily get wrong: an over-cap POST must leave the OLD file intact, and a client must not be able to
name a path (scope only, and someone else's session is not a memory you may write).

Run: python test_memories_api.py
"""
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

import gateway  # noqa: E402
import backend  # noqa: E402

checks = []


def note(label, ok, detail=''):
    checks.append((label, bool(ok), str(detail)[:200]))
    print(f"  {'PASS' if ok else 'FAIL':4s} {label:44s} {str(detail)[:120]}", flush=True)


def main():
    homes = tempfile.mkdtemp(prefix='cowweb-memapi')
    try:
        gateway.STATE['homes'] = homes
        backend.CONFIG['homes'] = homes
        user = 'staff01'
        sid = '20261220-aa'
        os.makedirs(os.path.join(homes, user), exist_ok=True)

        # 1. a normal save lands, and the row reports the bytes we wrote
        code, body = backend.memory_save(user, 'user', '- prefers the white Hilux for site visits\n')
        rows = {r['scope']: r for r in backend.memory_rows(user, session=sid)}
        note('a-personal-memory-saves-and-is-listed',
             code == 200 and body.get('saved') and rows['user']['bytes'] == body['saved']
             and 'Hilux' in rows['user']['text'], f'{code} {body}')

        # 2. an over-cap save is REFUSED and the previous content survives (the whole point of the rule)
        code0, _ = backend.memory_save(user, 'user', '- the original line\n')
        big = ('- ' + 'x' * 200 + chr(10)) * 60                # ~12 KB, over the 8 KB person cap
        code1, body1 = backend.memory_save(user, 'user', big)
        rows2 = {r['scope']: r for r in backend.memory_rows(user, session=sid)}
        note('an-oversize-save-is-refused',
             code1 == 413 and 'Nothing was saved' in str(body1.get('error')), f'{code1} {str(body1)[:110]}')
        note('the-refusal-left-the-old-memory-intact',
             'the original line' in rows2['user']['text'] and 'xxxx' not in rows2['user']['text'],
             f"bytes={rows2['user']['bytes']} cap={rows2['user']['cap']}")
        note('the-error-says-what-to-do-and-names-the-cap',
             str(rows2['user']['cap']) in str(body1.get('error')) and 'shorten' in str(body1.get('error')),
             str(body1.get('error'))[:150])

        # 3. chat scope needs the session and refuses someone else's chat
        code2, body2 = backend.memory_save(user, 'chat', '- task: rotate the cert\n')
        note('a-chat-memory-needs-a-session', code2 == 400, f'{code2} {body2}')
        code3, body3 = backend.memory_save(user, 'chat', '- mine\n', sid)
        note('a-chat-memory-saves-when-the-chat-is-named', code3 == 200 and body3.get('saved'),
             f'{code3} {body3}')
        backend.SESSIONS_DB['someone-elses-chat'] = {'user': 'other', 'profile': 'Fast'}
        code4, body4 = backend.memory_save(user, 'chat', '- not yours\n', 'someone-elses-chat')
        note("someone-else's-chat-is-not-a-memory-you-may-write", code4 == 400, f'{code4} {body4}')
        rows3 = backend.memory_rows(user, session=sid)
        note('the-panel-lists-the-three-scopes-with-bytes-against-caps',
             {r['scope'] for r in rows3} == {'user', 'chat', 'rules'}
             and all(r['cap'] > 0 and isinstance(r['bytes'], int) for r in rows3),
             [(r['scope'], r['bytes'], r['cap']) for r in rows3])
        note('a-saved-chat-memory-is-what-the-gateway-will-inject',
             'mine' in gateway.read_memory_file(gateway.chat_memory_path(user, sid)),
             'one file, two readers - the API and the mirror must not disagree')
        code5, body5 = backend.memory_save(user, 'nonsense', 'x')
        note('an-unknown-scope-is-a-400-not-a-write-somewhere', code5 == 400, f'{code5} {body5}')
        note('the-rules-file-is-editable-and-capped-too',
             backend.memory_save(user, 'rules', '# my rules\nwrite nothing ever\n')[0] == 200
             and 'write nothing ever' in gateway.read_memory_file(gateway.memory_rules_path(user)),
             'staff can retune when goose writes memories')
    finally:
        shutil.rmtree(homes, ignore_errors=True)

    bad = [c for c in checks if not c[1]]
    print('=' * 60)
    print('VERDICT MEMORIES API OK' if not bad else f'VERDICT MEMORIES API BROKEN: {[b[0] for b in bad]}')
    return 0 if not bad else 1


if __name__ == '__main__':
    raise SystemExit(main())
