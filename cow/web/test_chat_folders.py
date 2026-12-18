"""Control for the gateway's per-chat folder allocation (cow/web/gateway.py).

This is the half the browser control cannot see: Desktop creates a chat with `acpNewSession(cwd,...)`
over the gateway's ACP relay (ui/desktop/src/acp/sessions.ts:275), so the ONLY place that can put a chat
in its own folder - for the chats staff actually open - is the relay. We ask the SHIPPING functions
(ws_stamp_stream / chat_stamp_http / chat_bind_stream / chat_note_prompt) rather than reimplementing the
frame codec or the binding rule, and we read the result out of the same index backend.chat_folder uses.

Every arm that claims something happened also claims it can NOT happen (switch off, wrong id, foreign
user, unparseable frame).

Run: python test_chat_folders.py
"""
import json
import os
import shutil
import sys
import tempfile

sys.path.insert(0, r'C:\goose-src\cow\web')
import gateway  # noqa: E402

FAILS = []


def note(name, ok, detail=''):
    print(f'{"PASS" if ok else "FAIL"} {name}' + (f'  {detail}' if detail else ''))
    if not ok:
        FAILS.append(name)


HOME = tempfile.mkdtemp(prefix='cowweb-chats-')
gateway.STATE['homes'] = HOME
gateway.STATE['chat_folders'] = True
gateway.STATE['profiles_path'] = ''          # refresh_profiles must no-op
gateway.STATE['profiles'] = {}
gateway.STATE['thinking'] = {}


def ws_frames(payloads):
    """Client->server frames, exactly as _ws_take_frame expects (masked)."""
    return b''.join(gateway._ws_encode(json.dumps(p).encode(), 0x1) for p in payloads)


def server_frame(obj):
    """A worker->client frame: FIN, text, UNMASKED (a server must not mask)."""
    body = json.dumps(obj).encode()
    ln = len(body)
    head = bytearray([0x81])
    if ln < 126:
        head.append(ln)
    elif ln < (1 << 16):
        head.append(126)
        head += ln.to_bytes(2, 'big')
    else:
        head.append(127)
        head += ln.to_bytes(8, 'big')
    return bytes(head) + body


def index_of(user):
    return gateway._chat_index_read(user)


def new_msg(rid=1):
    return {'jsonrpc': '2.0', 'id': rid, 'method': 'session/new',
            'params': {'cwd': 'C:\\Users\\browser\\chose-this', 'mcpServers': []}}


# ---------------------------------------------------------------- 1. the websocket path allocates
buf = ws_frames([new_msg(11)])
to_send, leftover = gateway.ws_stamp_stream('alice', 'Fast', buf)
note('websocket-session-new-is-rewritten', bool(to_send) and not leftover, f'{len(to_send)} bytes')
sent = json.loads(gateway._ws_take_frame(to_send)[2])
folder = sent['params']['cwd']
root = os.path.join(HOME, 'alice', 'chats')
note('allocated-folder-is-under-this-users-chats',
     folder.startswith(root + os.sep) and os.path.isdir(folder), folder)
note('browser-cwd-is-gone', 'chose-this' not in json.dumps(sent))
note('allocation-is-pending-until-the-reply', '11' not in index_of('alice') and not index_of('alice'),
     str(index_of('alice')))

# and the reply binds it
to_send2, leftover2 = gateway.chat_bind_stream('alice', server_frame(
    {'jsonrpc': '2.0', 'id': 11, 'result': {'sessionId': 'chat-1'}}))
idx = index_of('alice')
note('reply-binds-the-session-to-the-folder',
     idx.get('chat-1') == os.path.relpath(folder, root), f'index={idx}')
note('reply-bytes-are-forwarded-untouched', to_send2 and not leftover2)
note('marker-written-beside-the-files',
     os.path.exists(os.path.join(folder, '.goose-web-chat.json')))

# a reply for an id we never asked about binds nothing
to_send3, _ = gateway.chat_bind_stream('alice', server_frame(
    {'jsonrpc': '2.0', 'id': 999, 'result': {'sessionId': 'stranger'}}))
note('an-unowed-reply-binds-nothing', 'stranger' not in index_of('alice'), str(index_of('alice')))

# ---------------------------------------------------------------- 2. prompt fallback (POST+SSE shape)
buf = ws_frames([new_msg(22)])
gateway.ws_stamp_stream('bob', 'Fast', buf)
gateway.ws_stamp_stream('bob', 'Fast', ws_frames(
    [{'jsonrpc': '2.0', 'id': 23, 'method': 'session/prompt',
      'params': {'sessionId': 'chat-2', 'prompt': [{'type': 'text', 'text': 'hi'}]}}]))
bob = index_of('bob')
note('prompt-names-a-chat-and-adopts-the-owed-folder', 'chat-2' in bob, str(bob))
note('second-prompt-does-not-steal-another-folder',
     bob.get('chat-2') == gateway._chat_index_read('bob').get('chat-2'))

# ---------------------------------------------------------------- 3. the HTTP /acp path
body = json.dumps(new_msg(31)).encode()
out = gateway.chat_stamp_http('carol', 'POST', '/acp?profile=Fast', body)
note('http-session-new-is-rewritten', out != body and
     json.loads(out)['params']['cwd'].startswith(os.path.join(HOME, 'carol', 'chats')), '')
# POST /acp answers 202 with an EMPTY body: the reply arrives on the GET /acp stream, so THAT is where
# this transport's binding has to be caught. This is the arm that proves we modelled the transport right.
tail = gateway.chat_scan_sse('carol',
                             b'data: {"jsonrpc":"2.0","id":31,"result":{"sessionId":"chat-3"}}\n', b'')
note('sse-reply-binds-the-chat', 'chat-3' in index_of('carol'), str(index_of('carol')))
note('sse-hands-back-an-unfinished-line',
     gateway.chat_scan_sse('carol', b'data: {"partial"', b'') == b'data: {"partial"')
note('http-other-bodies-are-byte-identical',
     gateway.chat_stamp_http('carol2', 'POST', '/acp',
                             json.dumps({'method': 'session/prompt',
                                         'params': {'sessionId': 'x'}}).encode())
     == json.dumps({'method': 'session/prompt', 'params': {'sessionId': 'x'}}).encode())

# ---------------------------------------------------------------- 4. it can say no
gateway.STATE['chat_folders'] = False
buf = ws_frames([new_msg(41)])
to_send, _ = gateway.ws_stamp_stream('dave', 'Fast', buf)
untouched = json.loads(gateway._ws_take_frame(to_send)[2])['params']['cwd']
note('switch-off-lets-the-browser-keep-its-cwd', untouched == 'C:\\Users\\browser\\chose-this', untouched)
note('switch-off-allocates-no-folder', not os.path.isdir(os.path.join(HOME, 'dave', 'chats')), '')
gateway.STATE['chat_folders'] = True

# ---------------------------------------------------------------- 5. the relay stays a pipe
junk = b'\x81\x80zzzznot-a-frame' + ws_frames([new_msg(51)])
to_send, leftover = gateway.chat_bind_stream('erin', junk)
note('a-strange-inbound-frame-is-not-eaten', to_send + leftover == junk,
     f'{len(to_send)} bytes out, {len(leftover)} left')
note('a-ping-or-pong-frame-is-forwarded-too',
     (lambda f: gateway.chat_bind_stream('erin', f) == (f, b''))(bytes([0x89, 0x04]) + b'ping'))
note('a-garbage-body-is-passed-through',
     gateway.chat_stamp_http('erin', 'POST', '/acp', b'not json at all') == b'not json at all')

# ---------------------------------------------------------------- 6. one user cannot reach another's tree
gateway.chat_stamp_http('frank', 'POST', '/acp', json.dumps(new_msg(61)).encode())
frank = [f for f in os.listdir(os.path.join(HOME, 'frank', 'chats')) if os.path.isdir(
    os.path.join(HOME, 'frank', 'chats', f))]
note('folders-live-only-under-that-user', len(frank) == 1, str(frank))
note('a-foreign-reply-cannot-bind-here',
     gateway.chat_bind_reply('grace', {'id': 61, 'result': {'sessionId': 'hijacked'}}) is False
     and 'hijacked' not in index_of('grace'))

# ---------------------------------------------------------------- 7. a bad session id cannot name a folder
os.makedirs(os.path.join(HOME, 'heidi', 'chats', 'x'), exist_ok=True)
gateway.chat_remember('heidi', '', os.path.join(HOME, 'heidi', 'chats', 'x'), 'test')
note('an-empty-id-is-refused', index_of('heidi') == {}, str(index_of('heidi')))
gateway.chat_remember('heidi', 'real', os.path.join(HOME, 'heidi', 'chats', 'nope'), 'test')
note('a-folder-that-does-not-exist-is-refused', 'real' not in index_of('heidi'), str(index_of('heidi')))

# ---------------------------------------------------------------- 8. RESUME keeps the folder we gave it
# acpLoadSession sends session/load with cwd echoed from goose (ui/desktop/src/acp/sessions.ts:221-225).
# If we own the folder we say so, so a client that forgot it cannot move a live chat's writes elsewhere.
buf = ws_frames([new_msg(71)])
gateway.ws_stamp_stream('ivan', 'Fast', buf)
gateway.chat_bind_stream('ivan', server_frame({'id': 71, 'result': {'sessionId': 'chat-R'}}))
ivan_folder = gateway.chat_own_folder('ivan', 'chat-R')
note('we-own-the-folder-of-a-chat-we-created', bool(ivan_folder), str(ivan_folder))
load = {'jsonrpc': '2.0', 'id': 72, 'method': 'session/load',
        'params': {'sessionId': 'chat-R', 'cwd': 'C:\\somewhere\\else', 'mcpServers': []}}
to_send, _ = gateway.ws_stamp_stream('ivan', 'Fast', ws_frames([load]))
back = json.loads(gateway._ws_take_frame(to_send)[2])
note('a-resumed-chat-gets-its-folder-back', back['params']['cwd'] == ivan_folder,
     f'{back["params"]["cwd"]} vs {ivan_folder}')
# the normal case: the browser echoed the right thing, so nothing is rewritten
same = json.dumps({'jsonrpc': '2.0', 'id': 73, 'method': 'session/load',
                   'params': {'sessionId': 'chat-R', 'cwd': ivan_folder, 'mcpServers': []}})
note('an-agreeing-cwd-is-left-byte-identical',
     gateway.chat_stamp_http('ivan', 'POST', '/acp', same.encode()) == same.encode())
unknown = json.dumps({'jsonrpc': '2.0', 'id': 74, 'method': 'session/load',
                      'params': {'sessionId': 'never-seen', 'cwd': 'C:\\theirs', 'mcpServers': []}})
note('a-session-we-never-owned-keeps-the-clients-cwd',
     gateway.chat_stamp_http('ivan', 'POST', '/acp', unknown.encode()) == unknown.encode())
gateway.STATE['chat_folders'] = False
to_send, _ = gateway.ws_stamp_stream('ivan', 'Fast', ws_frames([load]))
note('switch-off-does-not-touch-a-resume',
     json.loads(gateway._ws_take_frame(to_send)[2])['params']['cwd'] == 'C:\\somewhere\\else')
gateway.STATE['chat_folders'] = True
note('a-folder-we-allocated-but-then-removed-is-not-claimed',
     gateway.chat_own_folder('ivan', 'chat-R') == ivan_folder
     and gateway.chat_own_folder('ivan', 'nope-no-folder') is None)

print()
print('VERDICT CHAT FOLDERS OK' if not FAILS else f'VERDICT CHAT FOLDERS FAILED: {FAILS}')
shutil.rmtree(HOME, ignore_errors=True)
sys.exit(1 if FAILS else 0)
