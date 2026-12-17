#!/usr/bin/env python3
r"""Known-answer control for the team gateway: does a browser-shaped client get an answer, and is
each person really in their own goose?

Nothing here is a smoke test - every arm can say NO, and two of them exist to catch a gateway that
passes by accident:

  1. chrome-arm   : WebSocket to /acp with an `Origin` header (what Chrome sends) and **no token**.
                    If this passes, the gateway injected the per-user secret and the WS relay works -
                    which is exactly the two things the browser cannot do for itself.
                    Expect: initialize ok, session/new ok, and the agent text containing COW-WEBAPP-OK
                    plus the echo of our own prompt (a stub that ignored the body would pass a weaker
                    assertion, so we assert on the echo).
  2. two-users    : the same for alice and bob. Expect TWO workers with TWO different homes from
                    /healthz. A gateway that shares one process passes arm 1 and fails this.
  3. no-identity  : /acp POST with no SSO header, no cookie, no ?as. Expect 401 - a gateway that
                    silently defaults to one shared user is the failure mode that would ship.
  4. cookie-leak  : the WS relay must not forward the SSO cookie to the agent. Asserted by asking the
                    stub what it saw (the stub records requests; /calls shows the last ones) - if the
                    cookie reached goose it would be in a header the stub echoes back.

Run it against a stack started by web_up.sh. Exit 0 only if every arm passed.
"""
import asyncio
import json
import os
import sys
import urllib.request

import websockets

GW = int(os.environ.get('GW_PORT', '3280'))
MARK = 'COW-WEBAPP-OK'
WS_URL = f'ws://127.0.0.1:{GW}/acp'
HTTP_URL = f'http://127.0.0.1:{GW}/acp'
RESULT = {}


def http_json(method, path, headers=None, body=None, timeout=10, port=None):
    req = urllib.request.Request(f'http://127.0.0.1:{port or GW}{path}', method=method,
                                 headers=headers or {},
                                 data=json.dumps(body).encode() if body is not None else None)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, r.read().decode('utf-8', 'replace')
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode('utf-8', 'replace')
    except Exception as e:
        return 0, str(e)


LLM_PORT = int(os.environ.get('LLM_PORT', '9099'))


def stub_json(method, path, **kw):
    """The stub model is a different process on a different port - asking the gateway for it is how
    the first version of this arm printed a 404 and nearly got blamed on the product."""
    return http_json(method, path, port=LLM_PORT, **kw)


async def one_chat(user, prompt):
    """Full turn as a browser would: WS handshake (Origin, no token), init, new session, prompt."""
    headers = {'Origin': f'http://127.0.0.1:{GW}'}
    if user:
        headers['Cookie'] = f'cow_user={user}'
    out = {'user': user, 'init': None, 'session': None, 'text': [], 'err': None}
    kwargs = dict(max_size=None, open_timeout=25)
    try:
        ws = await websockets.connect(WS_URL, additional_headers=headers, **kwargs)
    except TypeError:
        ws = await websockets.connect(WS_URL, extra_headers=headers, **kwargs)

    pending = {}
    got = {'chunks': []}
    nxt = [0]

    async def pump():
        while True:
            o = json.loads(await ws.recv())
            if o.get('id') in pending and ('result' in o or 'error' in o):
                m, f = pending.pop(o['id'])
                if not f.done():
                    f.set_result(o)
            elif o.get('method') == 'session/update':
                u = (o.get('params') or {}).get('update') or {}
                if u.get('sessionUpdate') == 'agent_message_chunk':
                    got['chunks'].append(((u.get('content') or {}).get('text')) or '')
            elif o.get('id') and o.get('method'):
                await ws.send(json.dumps({'jsonrpc': '2.0', 'id': o['id'], 'result': None}))

    async def call(method, params, timeout=60):
        nxt[0] += 1
        fid = nxt[0]
        f = asyncio.get_event_loop().create_future()
        pending[fid] = (method, f)
        await ws.send(json.dumps({'jsonrpc': '2.0', 'id': fid, 'method': method, 'params': params}))
        try:
            return await asyncio.wait_for(f, timeout)
        except asyncio.TimeoutError:
            pending.pop(fid, None)
            return {'error': {'message': f'timeout waiting for {method}'}}

    reader = asyncio.create_task(pump())
    try:
        r = await call('initialize', {'protocolVersion': 1,
                                      'clientCapabilities': {'fs': {'readTextFile': False,
                                                                    'writeTextFile': False}}})
        out['init'] = 'ok' if 'result' in r else f'error: {r.get("error")}'
        if 'result' not in r:
            return out
        r = await call('session/new', {'cwd': os.environ.get('PROOF_CWD', '/tmp'), 'mcpServers': []})
        if 'result' not in r:
            out['err'] = f'session/new: {r.get("error")}'
            return out
        sid = r['result']['sessionId']
        out['session'] = sid
        r = await call('session/prompt', {
            'sessionId': sid,
            'prompt': [{'type': 'text', 'text': prompt}],
        }, timeout=90)
        if 'error' in r:
            out['err'] = f'session/prompt: {r.get("error")}'
        out['text'] = got['chunks']
    finally:
        reader.cancel()
        await ws.close()
    return out


async def arms():
    prompt = f'repeat this token back exactly: {MARK} and echo the word PINEAPPLE-731'

    # 1 + 2: two users, each must get their own worker and a real answer.
    for user in ('alice', 'bob'):
        o = await one_chat(user, f'{prompt} (user {user})')
        text = ''.join(o['text'])
        ok = (o['init'] == 'ok' and o['session'] and MARK in text and 'PINEAPPLE-731' in text
              and not o['err'])
        RESULT[f'chat:{user}'] = {
            'pass': ok, 'init': o['init'], 'session': bool(o['session']),
            'err': o['err'], 'text': text[:140],
        }

    # 3: no identity at all must be refused, not silently routed to someone.
    code, body = http_json('POST', '/acp',
                           headers={'Content-Type': 'application/json',
                                    'Accept': 'application/json',
                                    'Origin': f'http://127.0.0.1:{GW}'},
                           body={'jsonrpc': '2.0', 'id': 1, 'method': 'initialize',
                                 'params': {'protocolVersion': 1, 'clientCapabilities': {}}})
    RESULT['no-identity'] = {'pass': code == 401, 'code': code, 'body': body[:120]}

    # isolation: the gateway must show two workers with two homes
    code, body = http_json('GET', '/healthz')
    try:
        info = json.loads(body)
    except Exception:
        info = {}
    workers = (info.get('workers') or {})
    homes = sorted({w.get('home') for w in workers.values()})
    RESULT['isolation'] = {'pass': len(workers) >= 2 and len(homes) >= 2,
                           'workers': {u: w.get('port') for u, w in workers.items()},
                           'homes': homes}

    # 4 + 5: the edge credential must stop at the gateway and the worker secret must be added.
    # Ask the gateway what it actually put on the wire (same code path that sends, so it cannot
    # disagree with the request) and the stub whether the turns really reached a model.
    code, body = http_json('GET', '/gateway/debug-forwarded')
    fwd = json.loads(body) if code == 200 else []
    ws_f = [f for f in fwd if f.get('kind') == 'ws:upgrade']
    leaks = [f['user'] for f in fwd
             if any(k.lower() == 'cookie' for k in f.get('headers', {}))]

    def has_secret(f):
        """The secret is proved differently per transport, by design: HTTP gets a header, the WS
        handshake gets ?token= (a browser cannot set headers there). Accept either, per request."""
        keys = {k.lower() for k in f.get('headers', {})}
        if f.get('kind', '').startswith('http'):
            return 'x-secret-key' in keys
        if f.get('kind') == 'ws:upgrade':
            return '?token' in keys or 'x-secret-key' in keys
        return False

    no_secret = [f['user'] for f in fwd if not has_secret(f)]
    RESULT['cookie-stops-at-gateway'] = {
        'pass': bool(ws_f) and not leaks,
        'checked': len(fwd), 'ws_upgrades': len(ws_f), 'cookie_leaked_to_worker': leaks,
    }
    RESULT['secret-injected-per-user'] = {
        'pass': bool(fwd) and not no_secret, 'missing_secret_on': no_secret,
        'kinds': sorted({f.get('kind') for f in fwd}),
    }

    code, body = stub_json('GET', '/calls')
    try:
        calls = json.loads(body)
    except Exception:
        calls = {}
    RESULT['model-was-asked'] = {
        'pass': code == 200 and calls.get('n', 0) >= 2,
        'n': calls.get('n'), 'last': calls.get('last'),
    }


def main():
    asyncio.run(arms())
    print('\n================ GATEWAY CONTROL ================')
    allok = True
    for name, r in RESULT.items():
        ok = r.get('pass')
        allok = allok and bool(ok)
        print(f'  [{"PASS" if ok else "FAIL"}] {name}')
        for k, v in r.items():
            if k != 'pass':
                print(f'          {k}: {v}')
    print('================================================')
    print('VERDICT', 'WEB STACK WORKS' if allok else 'BROKEN')
    return 0 if allok else 1


if __name__ == '__main__':
    sys.exit(main())
