"""gateway.py: the harness allocates one folder per chat, on EVERY path.

WHY THIS FILE IS THE PLACE.  The per-chat folder first lived in backend.ensure_session, which only runs
for POST /api/sessions.  The browser does not use that route: /api/acp-info hands it the GATEWAY's
socket (backend.py:1421 -> ws://<box>:3281/acp) and Desktop creates a chat with
`acpNewSession(cwd, ...)` (ui/desktop/src/acp/sessions.ts:254-276), which sends `session/new` with a cwd
THE BROWSER CHOSE, straight through this relay to the worker.  So chats opened from the UI never got a
folder, and 'files from this chat' was only true for the ones the control created over HTTP.  Shane's
rule was that the harness owns the layout, so the layout is now decided here, where both creation paths
actually pass:

  * the websocket request direction (ws_stamp_stream already parses browser->worker frames),
  * the HTTP POST /acp direction (stamp_thinking already parses it),
  * and the worker->browser direction, just long enough to read the `sessionId` our allocated folder
    belongs to, so the mapping is persisted at creation time - not guessed later.

Every one of those parses is fail-safe in the same style the relay already uses: a frame we cannot
understand turns the parsing OFF for that connection and the bytes resume flowing untouched, because a
relay that corrupts a conversation to save itself the trouble is worse than no folders at all.

The folder is recorded twice on purpose (the shared index AND a marker inside the folder): the index is a
single file two processes write, and losing one mapping would silently hide a chat's files.  A marker
beside the files cannot disagree with them.

Run:  python patch_gw_chats.py            apply (writes .bakgwc, py_compile gate)
      python patch_gw_chats.py --revert   restore
"""
import os
import py_compile
import shutil
import sys

TARGET = r'C:\goose-src\cow\web\gateway.py'
BAK = TARGET + '.bakgwc'
MARKERS = ['def chat_new_session(', 'def chat_bind_reply(', 'chat_stamp_http(',
           "STATE.get('chat_folders'", '/gateway/debug-chats']

HELPERS = '''
# ------------------------------------------------- one folder per chat (the harness owns the layout)
#
# backend.ensure_session already gives a POST /api/sessions chat its own folder, but the browser never
# calls that route - it dials the gateway (backend.py:1421) and Desktop sends `session/new` with its own
# cwd (ui/desktop/src/acp/sessions.ts:275). So the allocation has to happen HERE, in the one place both
# creation paths cross, or 'files from this chat' is a claim that is only true for scripted chats.

CHAT_SUBDIR = 'chats'
CHAT_INDEX = '.goose-web-chats.json'
PENDING_CHATS = {}          # user -> {jsonrpc id: folder we allocated for that request}
CHAT_LOG = []               # the last allocations - see /gateway/debug-chats
CHAT_PENDING_MAX = 50       # per user; an id that never got a reply must not leak forever
CHAT_BIND_AFTER_SECS = 900  # a fallback bind (below) may only adopt a folder this fresh


def chat_folders_on():
    return bool(STATE.get('chat_folders', True))


def _chat_root(user):
    return os.path.join(STATE['homes'], user, CHAT_SUBDIR)


def _chat_index_path(user):
    return os.path.join(_chat_root(user), CHAT_INDEX)


def _chat_index_read(user):
    try:
        with open(_chat_index_path(user), encoding='utf-8') as fh:
            data = json.load(fh)
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _chat_index_write(user, mapping):
    """Written whole, not appended: a half-written index would make one chat's files invisible."""
    path = _chat_index_path(user)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = f'{path}.tmp.{os.getpid()}'
    with open(tmp, 'w', encoding='utf-8') as fh:
        json.dump(mapping, fh, indent=0, sort_keys=True)
    os.replace(tmp, path)


def _safe_sid(sid):
    return ''.join(c for c in str(sid or '') if c.isalnum() or c in '.-_')[:80]


def new_chat_folder(user):
    """homes/<user>/chats/<stamp>-<hex>: unique, inside THIS user's tree, and created before the worker
    is asked to use it (goose refuses a cwd that does not exist, which would kill the chat outright)."""
    folder = os.path.join(_chat_root(user),
                          f"{time.strftime('%Y%m%d-%H%M%S')}-{secrets.token_hex(3)}")
    try:
        os.makedirs(folder, exist_ok=True)
        return folder
    except OSError as e:
        log(f'chat folder {folder}: {e}')
        return None


def chat_remember(user, sid, folder, source):
    """Record sid -> folder, twice. The index is what list/delete read today; the marker beside the files
    survives an index write lost to the other process (backend.py also writes this file)."""
    sid = _safe_sid(sid)
    if not sid or not folder or not os.path.isdir(folder):
        return False
    try:
        idx = _chat_index_read(user)
        idx[sid] = os.path.relpath(folder, _chat_root(user))
        _chat_index_write(user, idx)
    except Exception as e:
        log(f'chat index write {user}/{sid}: {e!r}')
    try:
        with open(os.path.join(folder, '.goose-web-chat.json'), 'w', encoding='utf-8') as fh:
            json.dump({'session': sid, 'folder': folder, 'bound_by': source,
                       't': time.time()}, fh)
    except OSError as e:
        log(f'chat marker write {folder}: {e}')
    with LOCK:
        CHAT_LOG.append({'t': time.time(), 'user': user, 'session': sid,
                         'folder': folder, 'via': source})
        del CHAT_LOG[:-60]
    log(f'chat folder bound user={user} session={sid} via={source} folder={folder}')
    return True


def _pending_put(user, rid, folder):
    with LOCK:
        mine = PENDING_CHATS.setdefault(user, {})
        mine[rid] = (folder, time.time())
        while len(mine) > CHAT_PENDING_MAX:
            mine.pop(next(iter(mine)))


def _pending_take(user, rid):
    with LOCK:
        return (PENDING_CHATS.get(user) or {}).pop(rid, None)


def _pending_oldest(user):
    """Adopt the OLDEST folder this user is still owed - the browser creates a chat and then prompts it,
    so the oldest unbound allocation is the one that session was born with."""
    with LOCK:
        mine = PENDING_CHATS.get(user) or {}
        ready = [(t, f) for (f, t) in mine.values() if time.time() - t <= CHAT_BIND_AFTER_SECS]
        if not ready:
            return None
        ready.sort()
        rid = next((k for k, (f, _t) in mine.items() if f == ready[0][1]), None)
        if rid is None:
            return None
        return mine.pop(rid)[0]


def chat_new_session(user, profile, msg, params):
    """One browser-initiated chat: take the cwd away from the browser and give it the folder we made."""
    if not chat_folders_on():
        return False
    folder = new_chat_folder(user)
    if not folder:
        return False
    params['cwd'] = folder
    rid = msg.get('id')
    if rid is not None:
        _pending_put(user, rid, folder)
    with LOCK:
        CHAT_LOG.append({'t': time.time(), 'user': user, 'profile': profile,
                         'id': rid, 'folder': folder, 'via': 'session/new'})
        del CHAT_LOG[:-60]
    log(f'chat folder allocated user={user} profile={profile} folder={folder}')
    return True


def chat_bind_reply(user, obj):
    """A JSON-RPC reply that carries the sessionId for a request we rewrote. Returns True if it bound."""
    if not isinstance(obj, dict) or 'result' not in obj:
        return False
    result = obj.get('result')
    if not isinstance(result, dict) or not result.get('sessionId'):
        return False
    held = _pending_take(user, obj.get('id'))
    if not held:
        return False
    return chat_remember(user, result.get('sessionId'), held[0], 'reply')


def chat_note_prompt(user, params):
    """Fallback binding for a transport we could not read the reply on (POST /acp answers 202 and the
    result arrives later on the SSE stream). If a prompt arrives naming a session the index has never
    seen and we still owe that user a folder, bind the oldest one. Bounded by age, so a lost reply can
    never move a chat onto a much older chat's folder."""
    if not chat_folders_on():
        return False
    sid = _safe_sid(params.get('sessionId'))
    if not sid:
        return False
    if sid in _chat_index_read(user):
        return False
    folder = _pending_oldest(user)
    if not folder:
        return False
    return chat_remember(user, sid, folder, 'prompt')


def chat_stamp_http(user, method, path, body):
    """The HTTP /acp direction (the web client may use POST + the SSE stream instead of a websocket)."""
    if method != 'POST' or not body or not chat_folders_on():
        return body
    try:
        msg = json.loads(body)
    except Exception:
        return body
    if not isinstance(msg, dict):
        return body
    m = str(msg.get('method', ''))
    params = msg.get('params')
    if not isinstance(params, dict):
        return body
    changed = False
    if m.endswith('session/new'):
        changed = chat_new_session(user, profile_of(path), msg, params)
    elif m.endswith('session/prompt'):
        chat_note_prompt(user, params)
    return json.dumps(msg).encode() if changed else body


def _ws_take_server_frame(buf):
    """One complete worker->client frame (UNMASKED - a server must not mask). Same stay-a-pipe contract
    as _ws_take_frame: anything unusual returns None and the caller forwards the bytes untouched."""
    if len(buf) < 2:
        return None
    b0, b1 = buf[0], buf[1]
    if not (b0 & 0x80):
        return None
    opcode = b0 & 0x0F
    if opcode not in (0x1, 0x2):
        return None
    if b1 & 0x80:
        return None
    ln = b1 & 0x7F
    i = 2
    if ln == 126:
        if len(buf) < i + 2:
            return None
        ln = int.from_bytes(buf[i:i + 2], 'big')
        i += 2
    elif ln == 127:
        if len(buf) < i + 8:
            return None
        ln = int.from_bytes(buf[i:i + 8], 'big')
        i += 8
    if ln > (1 << 20):
        return None
    if len(buf) < i + ln:
        return None
    return i + ln, opcode, bytes(buf[i:i + ln])


def chat_bind_stream(user, buf):
    """Parse worker->browser frames ONLY to catch a session/new reply. Returns (bytes, leftover)."""
    out = bytearray()
    while buf:
        got = _ws_take_server_frame(buf)
        if not got:
            break
        consumed, _opcode, payload = got
        try:
            obj = json.loads(payload)
            chat_bind_reply(user, obj)
        except Exception:
            # Not JSON, or a shape we did not expect: keep relaying, decide nothing.
            pass
        out += bytes(buf[:consumed])
        buf = buf[consumed:]
    return bytes(out), bytes(buf)


def chat_scan_sse(user, chunk, tail):
    """Best-effort binding on the GET /acp stream: scan completed lines for the reply we are owed. The
    caller keeps forwarding every byte no matter what happens here, so a parse miss costs a binding, not
    the conversation."""
    data = tail + chunk
    if len(data) > 262144:
        data = data[-262144:]
    lines = data.split(b'\\n')
    keep = lines.pop()                       # an incomplete tail line: resume when the rest arrives
    for ln in lines:
        ln = ln.strip()
        if not ln.startswith(b'data:'):
            continue
        try:
            chat_bind_reply(user, json.loads(ln[5:].strip()))
        except Exception:
            continue
    return keep


'''


def _read():
    with open(TARGET, encoding='utf-8', newline='') as fh:
        return fh.read()


def _write(text):
    with open(TARGET, 'w', encoding='utf-8', newline='') as fh:
        fh.write(text)


def apply():
    text = _read()
    for m in MARKERS:
        if m in text:
            sys.exit(f'already applied ({m!r}) - revert first')

    # 1. STATE gains the switch, so a running service can be told to stop rewriting cwd.
    before = """STATE = {'goose': '', 'homes': '', 'public_origin': '', 'static': '', 'extra_env': {},
         'profiles': {}, 'thinking': {}, 'pids': [],"""
    after = """STATE = {'goose': '', 'homes': '', 'public_origin': '', 'static': '', 'extra_env': {},
         'profiles': {}, 'thinking': {}, 'pids': [], 'chat_folders': True,"""
    assert text.count(before) == 1, 'STATE anchor'
    text = text.replace(before, after)

    # 2. the helpers, above the websocket stamper that uses them
    before = 'def ws_stamp_stream(user, profile, buf):'
    assert text.count(before) == 1, 'ws_stamp_stream anchor'
    text = text.replace(before, HELPERS.lstrip('\n') + '\n' + before)

    # 3. websocket, browser->worker: allocate on session/new, and let the stamp show it
    before = """                interesting = (method.endswith('session/set_config_option')
                               or method.endswith('session/prompt')
                               or 'xtension' in method or 'grind' in method.lower())"""
    after = """                interesting = (method.endswith('session/set_config_option')
                               or method.endswith('session/prompt')
                               or method.endswith('session/new')
                               or 'xtension' in method or 'grind' in method.lower())
                if method.endswith('session/new') and chat_new_session(user, profile, msg, params):
                    new = json.dumps(msg).encode()"""
    assert text.count(before) == 1, 'ws interesting anchor'
    text = text.replace(before, after)

    # 3b. websocket, browser->worker: bind the folder to the sid on the first prompt we see for it
    before = """                if method.endswith('session/set_config_option') and params.get('configId') == 'thinking_effort':"""
    after = """                if method.endswith('session/prompt'):
                    chat_note_prompt(user, params)
                if method.endswith('session/set_config_option') and params.get('configId') == 'thinking_effort':"""
    assert text.count(before) == 1, 'ws prompt anchor'
    text = text.replace(before, after)

    # 4. HTTP /acp: same two decisions on the POST body
    before = """        body, _stamped = stamp_thinking(user, method, self.path, body)"""
    after = """        body, _stamped = stamp_thinking(user, method, self.path, body)
        body = chat_stamp_http(user, method, self.path, body)"""
    assert text.count(before) == 1, 'proxy stamp anchor'
    text = text.replace(before, after)

    # 5. HTTP GET /acp is the SSE stream: watch it for the reply we owe a binding to
    before = """            try:
                while True:
                    chunk = resp.read(4096)
                    if not chunk:
                        break
                    self.wfile.write(chunk)
                    self.wfile.flush()
            except Exception:
                pass
            finally:
                conn.close()
            return"""
    after = """            sse_tail = b''
            try:
                while True:
                    chunk = resp.read(4096)
                    if not chunk:
                        break
                    if chat_folders_on():
                        try:
                            sse_tail = chat_scan_sse(user, chunk, sse_tail)
                        except Exception:
                            sse_tail = b''     # bytes still flow; we only lose a binding attempt
                    self.wfile.write(chunk)
                    self.wfile.flush()
            except Exception:
                pass
            finally:
                conn.close()
            return"""
    assert text.count(before) == 1, 'sse relay anchor'
    text = text.replace(before, after)

    # 6. the websocket pump: parse the worker->browser direction, fail-safe like the other one
    before = """        profile = profile_of(self.path)
        pending = b''
        rewrite = STATE.get('ws_stamp', True)"""
    after = """        profile = profile_of(self.path)
        pending = b''
        pending_up = b''
        rewrite = STATE.get('ws_stamp', True)
        bind = chat_folders_on()"""
    assert text.count(before) == 1, 'pump init anchor'
    text = text.replace(before, after)

    before = """                    else:
                        (up if s is self.connection else self.connection).sendall(data)"""
    after = """                    elif s is up and bind:
                        try:
                            to_browser, pending_up = chat_bind_stream(user, pending_up + data)
                        except Exception as e:
                            log(f'chat binding off for this connection: {e!r}')
                            bind, to_browser, pending_up = False, (pending_up + data), b''
                        if to_browser:
                            self.connection.sendall(to_browser)
                    else:
                        (up if s is self.connection else self.connection).sendall(data)"""
    assert text.count(before) == 1, 'pump branch anchor'
    text = text.replace(before, after)

    # 7. a debug route so a control can see what was allocated and bound, not infer it
    before = """        if path == '/gateway/debug-extensions':"""
    after = """        if path == '/gateway/debug-chats':
            # What the harness gave each chat, and which of those bindings it could prove.
            return self._send(200, json.dumps({'on': chat_folders_on(),
                                               'allocations': CHAT_LOG[-40:],
                                               'pending': {u: sorted((k, v[0]) for k, v in d.items())
                                                           for u, d in PENDING_CHATS.items()}},
                                              indent=2))
        if path == '/gateway/debug-extensions':"""
    assert text.count(before) == 1, 'debug route anchor'
    text = text.replace(before, after)

    # 8. the CLI switch
    before = """    ap.add_argument('--profiles', default='', help='cow/web/profiles.yaml, to honour ?profile=<name>')"""
    after = """    ap.add_argument('--profiles', default='', help='cow/web/profiles.yaml, to honour ?profile=<name>')
    ap.add_argument('--no-chat-folders', action='store_true',
                    help='let the browser keep its own cwd (turns the per-chat folder off)')"""
    assert text.count(before) == 1, 'cli anchor'
    text = text.replace(before, after)

    before = """    STATE['homes'] = a.homes"""
    after = """    STATE['homes'] = a.homes
    STATE['chat_folders'] = not a.no_chat_folders"""
    assert text.count(before) == 1, 'homes anchor'
    text = text.replace(before, after)

    shutil.copy2(TARGET, BAK)
    _write(text)
    try:
        py_compile.compile(TARGET, doraise=True)
    except py_compile.PyCompileError as e:
        shutil.copy2(BAK, TARGET)
        sys.exit(f'py_compile failed, reverted:\n{e}')
    print(f'applied {len(text)} chars; markers present:',
          all(m in _read() for m in MARKERS))


def revert():
    if not os.path.exists(BAK):
        sys.exit('no backup to revert')
    shutil.copy2(BAK, TARGET)
    py_compile.compile(TARGET, doraise=True)
    print('reverted')


if __name__ == '__main__':
    revert() if '--revert' in sys.argv else apply()
