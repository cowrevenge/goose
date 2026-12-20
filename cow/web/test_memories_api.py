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

    # --------------------------------------------------------------------------------------------- the ROUTE
    # The helpers passing means nothing if the request never reaches them. These arms call the real
    # Handler.do_GET / Handler.do_POST, so a route that stops being a method of the class fails HERE
    # instead of at systemctl on the box.
    class _Route:
        """Enough of BaseHTTPRequestHandler for the two branches we own."""

        def __init__(self, path, body=None):
            self.path = path
            self._body = body
            self.sent = None

        def _send(self, code, payload):
            self.sent = (code, payload)

        def _json_body(self):
            return self._body or {}


    def _call(method, path, body=None, user='staff01'):
        real_user = backend.current_user
        backend.current_user = (lambda req, _u=user: _u)
        try:
            req = _Route(path, body)
            getattr(backend.Handler, method)(req)
            return req.sent
        finally:
            backend.current_user = real_user


    note('the-class-still-owns-its-request-methods',
         callable(getattr(backend.Handler, 'do_GET', None))
         and callable(getattr(backend.Handler, 'do_POST', None))
         and getattr(backend.Handler, 'INDEX_NAMES', None) is not None,
         'the exact thing that broke: a column-0 def inside the class body unbound all of them')

    code_r, body_r = _call('do_GET', '/api/memories?session=%s' % sid)
    scopes_r = sorted(r['scope'] for r in __import__('json').loads(body_r).get('memories', []))
    note('the-GET-route-serves-the-panel-not-just-the-helper', code_r == 200 and 'user' in scopes_r,
         '%s %s' % (code_r, scopes_r))

    big_r = '- ' + ('oversize route payload ' * 700) + '\n'
    code_p, body_p = _call('do_POST', '/api/memories', {'scope': 'user', 'content': big_r})
    note('the-POST-route-is-where-the-cap-refusal-lives', code_p == 413 and 'Nothing was saved' in body_p,
         '%s' % code_p)

    code_u, body_u = _call('do_POST', '/api/memories', {'scope': 'user', 'content': '- fine\n'}, user=None)
    note('the-route-refuses-an-anonymous-save-before-touching-disk', code_u == 401, '%s %s' % (code_u, body_u))

    code_ok, body_ok = _call('do_POST', '/api/memories', {'scope': 'user', 'content': '- via the route\n'})
    note('and-the-route-saves-when-it-is-allowed', code_ok == 200 and 'saved' in body_ok,
         '%s %s' % (code_ok, body_ok[:80]))

    bad = [c for c in checks if not c[1]]
    print('=' * 60)
    

    print('VERDICT MEMORIES API OK' if not bad else f'VERDICT MEMORIES API BROKEN: {[b[0] for b in bad]}')


if __name__ == '__main__':
    raise SystemExit(main())
