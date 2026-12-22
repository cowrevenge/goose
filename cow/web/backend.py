#!/usr/bin/env python3
"""goose-web backend: the browser talks ONLY to this file, and this file owns the ACP socket.

Built to the rev-2 brief's architecture rule - "The browser NEVER talks to goose or vLLM directly. Only
the backend does. The ACP socket and vLLM URLs must not be reachable from a browser." - which is why the
/acp route is deliberately absent here (prove_backend.py asserts it 404s) while gateway.py keeps it as
the dev harness for raw ACP inspection.

Measured transport facts this rests on (probe against our own 1.63.0 worker, 2026-12-17):
  * POST /acp initialize -> 200 and the server returns `acp-connection-id`
  * POST /acp <request> -> 202 Accepted, EMPTY body; the JSON-RPC reply arrives on the GET /acp SSE
    stream (`data: {...}`), so a client that waits on the POST response hangs. First session/new on a
    cold home can take tens of seconds (goose fetches its model catalog), hence generous timeouts and a
    visible "waiting" state instead of a spinner that looks frozen.
  * Agent->client requests (session/request_permission) also arrive on that stream, and are answered by
    POSTing a JSON-RPC response with the same id.

Everything the brief asked for that a proxy could not do lives here:
  - a job buffer with per-event sequence numbers, so a refresh or dropped connection re-attaches with
    ?from=N and replays instead of killing the response (single process, in-memory, no Redis)
  - stop = a real ACP session/cancel
  - permission prompts as data the UI renders as approve/deny cards (no auto-approve)
  - reasoning kept separate from content, and empty content tolerated (a thinking model can spend all
    its tokens on reasoning)
  - profiles from profiles.yaml: endpoints never leave this process, a dead profile greys out, and
    there is no silent fallback to another model
  - per-user and per-profile concurrency caps with a queued state
  - SSO: OIDC discovery + a required group claim, or --dev-user which only works on a LAN bind
"""
import argparse
import base64
import http.client
import json
import mimetypes
import os
import queue
import re
import secrets
import shutil
import tempfile
import threading
import time
import urllib.parse
import urllib.request
from collections import defaultdict
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import gateway  # reuse the worker pool: per-user GOOSE_PATH_ROOT + secret injection, already proven
import oidc     # the SSO login: /login, /oidc/callback, /logout (see cow/web/oidc.py)

CONFIG = {'profiles': [], 'default': None, 'worker_env': {}, 'limits': {},
          'ui': '', 'homes': '', 'issuer': '', 'oidc': '', 'client_id': '',
          'dev_user': '', 'trusted_lb': set(), 'bind': '127.0.0.1',
          'profiles_path': '', 'admin_models': True}
JOBS = {}                    # job_id -> job dict (seq events, done, error)
PENDING_PERM = {}            # (session_id, rpc_id) -> queue for the UI's answer
USER_JOBS = defaultdict(list)
LOCK = threading.RLock()   # reentrant: helpers take it while their caller already holds it
COOKIE_NAME = 'cowweb_session'
SESSIONS = {}                # signed cookie value -> {'user':..,'exp':..}
# The login. None until --oidc + a client id are configured; everything below then refuses to
# identify anyone from a header alone (measured: the SSO headers used to be believed from ANY peer,
# so one curl with 'X-Auth-Request-User: boss' was the whole authentication).
OIDC_CLIENT = None
TRUSTED = set()              # peers allowed to assert an identity in a header (nginx lives here)
_PROFILES_MTIME = 0.0        # profiles.yaml is the truth the Settings > Models panel writes
_PROFILES_DOC = None         # the last document we parsed, so callers get something even when it moved


def log(*a):
    print('[backend]', *a, flush=True)


# ---------------------------------------------------------------- profiles

def load_profiles(path):
    """Tiny YAML reader for profiles.yaml (stdlib only). It understands exactly the shape we ship:
    mappings, lists of mappings, and scalars - and it refuses anything else loudly rather than
    half-parsing a config that decides which model a user gets."""
    if not os.path.exists(path):
        raise SystemExit(f'FATAL: no profiles file at {path}')
    import yaml  # pyyaml: the ONE third-party import here, and the box already needs it for nothing else
    data = yaml.safe_load(open(path, encoding='utf-8'))
    if not isinstance(data, dict) or 'profiles' not in data:
        raise SystemExit(f'FATAL: {path} has no top-level profiles:')
    for p in data['profiles']:
        for k in ('name', 'host', 'model'):
            if k not in p:
                raise SystemExit(f'FATAL: profile {p!r} missing {k} in {path}')
    return data


def profile_by_name(name):
    for p in CONFIG['profiles']:
        if p['name'] == name:
            return p
    return None


def probe_health(p, timeout=4):
    """GET <host>/v1/models. Returns (ok, detail). A dead profile greys out; we never fall back."""
    url = p['host'].rstrip('/') + (p.get('health') or {}).get('path', '/v1/models')
    try:
        with urllib.request.urlopen(url, timeout=timeout) as r:
            body = r.read(400).decode('utf-8', 'replace')
        return r.status == 200, f'{r.status} {body[:60]}'
    except Exception as e:
        return False, repr(e)[:120]


# ------------------------------------------------- our model catalogue (Settings > Models, web build)
#
# The web build's Models panel edits THIS file through the two /api/admin/profiles routes below. That
# is the only place a host or a model id is ever handed to a browser, and it is an admin surface: the
# staff surface is /api/profiles (names + hints + a server-made label), which prove_backend.py asserts
# leaks nothing.
#
# TODO(shane): when the sggs Keycloak realm is the login, gate this on a group (e.g. 'goose-admins')
# instead of a server-wide switch. Until then the whole app is LAN-only and GOOSE_WEB_ADMIN_MODELS=1 is
# the box default; the POST also requires a signed-in user, so an anonymous browser cannot write it.

PANEL_FIELDS = ('hint', 'host', 'model', 'context', 'thinking', 'effort', 'max_concurrency')
NAME_RE = re.compile(r'^[A-Za-z0-9_-]{1,32}$')
EFFORTS = ('off', 'low', 'medium', 'high')


def normalised_effort(p):
    """The level the composer's Thinking chip starts on for this profile. profiles.yaml may say it
    outright; otherwise it follows the thinking flag, which is the same rule the gateway uses to stamp
    enable_thinking, so the chip and what the model receives cannot disagree."""
    e = str(p.get('effort', '') or '').strip().lower()
    if e in EFFORTS:
        return e
    on = str(p.get('thinking', 'on')).lower() not in ('off', 'false', 'no', '0')
    return 'high' if on else 'off'


def validate_profiles(payload, original):
    """(rows, errors), fail closed. This file decides which model a user's next message hits, so a
    half-accepted edit is worse than a refusal: if ANY row is bad nothing is written and every reason
    comes back for the panel to show.

    Keys the panel does not show (health:, worker_env:, anything an operator added by hand) are kept
    from the ORIGINAL row of the same name - the panel must not be able to lose configuration it never
    rendered. Renaming a profile therefore drops its hidden keys; the file keeps a .bak."""
    errors, rows = [], []
    src = {p.get('name'): p for p in (original or []) if isinstance(p, dict) and p.get('name')}
    seen = set()
    for i, p in enumerate(payload.get('profiles') or []):
        if not isinstance(p, dict):
            errors.append(f'row {i}: not a mapping')
            continue
        bad = []
        name = str(p.get('name') or '').strip()
        if not NAME_RE.match(name):
            errors.append(f'row {i}: name {name!r} must match [A-Za-z0-9_-]{{1,32}}')
            continue
        if name in seen:
            errors.append(f'row {i}: duplicate name {name!r}')
            continue
        host = str(p.get('host') or '').strip().rstrip('/')
        if not host.startswith(('http://', 'https://')):
            bad.append(f'{name}: host {host!r} must start with http:// or https://')
        model = str(p.get('model') or '').strip()
        if not model:
            bad.append(f'{name}: model id is empty')
        row = dict(src.get(name) or {})
        row['name'] = name
        for k in PANEL_FIELDS:
            if k in ('context', 'max_concurrency'):
                v = p.get(k)
                if v in (None, ''):
                    row.pop(k, None)
                    continue
                try:
                    iv = int(v)
                except (TypeError, ValueError):
                    bad.append(f'{name}: {k}={v!r} is not an integer')
                    continue
                if iv <= 0:
                    bad.append(f'{name}: {k} must be greater than 0')
                    continue
                row[k] = iv
            elif k == 'thinking':
                row[k] = 'off' if str(p.get(k, 'on')).lower() in ('off', 'false', 'no', '0') else 'on'
            elif k == 'effort':
                e = str(p.get(k, '') or '').strip().lower()
                if e in EFFORTS:
                    row[k] = e
                else:
                    row.pop(k, None)      # blank or unrecognised: follow the thinking flag instead
            else:
                row[k] = str(p.get(k) or '')
        if bad:
            errors.extend(bad)
            continue
        seen.add(name)
        rows.append(row)
    if not rows:
        errors.append('no valid models - nothing was written')
    default = str(payload.get('default') or '').strip()
    if default and default not in {r['name'] for r in rows}:
        errors.append(f'default {default!r} is not one of the models listed')
    return rows, errors


def reload_profiles(force=False):
    """Re-read profiles.yaml into CONFIG and return the raw document (or None on a bad file).

    load_profiles() was written for startup and raises SystemExit; called from a request thread that
    would kill the connection with no explanation, so the failure is logged and the old CONFIG stands.
    Cheap by mtime, so /api/profiles may call it on every request: the file is the truth the Settings
    panel writes, and an operator with a shell can edit it too."""
    global _PROFILES_MTIME, _PROFILES_DOC
    path = CONFIG['profiles_path']
    try:
        mtime = os.path.getmtime(path)
        if not force and mtime == _PROFILES_MTIME and _PROFILES_DOC is not None:
            # unchanged since the last read; hand back what we parsed so a caller that is about to
            # MERGE into the document (apply_profiles_edit) does not silently drop worker_env/limits.
            return _PROFILES_DOC
        data = load_profiles(path)
    except SystemExit as e:
        log(f'profiles reload refused: {e}')
        return _PROFILES_DOC
    except Exception as e:
        log(f'profiles reload failed: {e!r}')
        return _PROFILES_DOC
    _PROFILES_MTIME = mtime
    _PROFILES_DOC = data
    CONFIG.update({'profiles': data['profiles'], 'default': data.get('default')})
    return data


def write_profiles(path, doc):
    """Atomic replace with one backup. Both services then act on it without a restart: this process
    reloads CONFIG here, and gateway.py re-reads the file when its mtime moves (its workers carry
    OPENAI_HOST/GOOSE_MODEL from exec, so it also drops the workers of any profile that changed)."""
    import yaml
    tmp = path + '.new'
    with open(tmp, 'w', encoding='utf-8') as f:
        f.write('# our model catalogue for goose-web - edited in Settings > Models (web build) or by\n'
                '# hand; a machine-written copy, previous version kept as profiles.yaml.bak\n')
        yaml.safe_dump(doc, f, sort_keys=False, allow_unicode=True)
    if os.path.exists(path):
        try:
            shutil.copyfile(path, path + '.bak')
        except OSError as e:
            log(f'WARNING: could not keep {path}.bak ({e!r})')
    os.replace(tmp, path)
    CONFIG.update({'profiles': doc['profiles'], 'default': doc.get('default')})


def _gateway_origin():
    """http(s) origin of the gateway service, from what we already know: the ACP URL the browser dials
    (ws://host:3281/acp), overridable with GOOSE_WEB_GATEWAY_URL. No new required setting, because this
    is a best-effort invalidation ping, not a dependency."""
    explicit = (os.environ.get('GOOSE_WEB_GATEWAY_URL') or '').strip()
    if explicit:
        return explicit.rstrip('/')
    acp = (CONFIG.get('acp_url') or '').strip()
    if not acp:
        return ''
    port = re.sub(r'^(wss?|https?)://', '', acp).split('/')[0].split(':')[-1]
    # 127.0.0.1, deliberately, not the host in GOOSE_WEB_ACP_URL: that one is the PUBLIC url the browser
    # dials (http://10.0.0.93:3281), and dialling it from here returns with peer 10.0.0.93 - which the
    # gateway's loopback-only guard then rejects (measured: POST /gateway/internal/drop 403). The two
    # services are co-located by design (one systemd unit each on this box), so talk over the loopback.
    return f'http://127.0.0.1:{port}' if port.isdigit() else ''


def open_turns_for(user, session=None):
    """Which of THIS person's chats still have a prompt in flight - asked over here, for the browser.

    Why the page does not ask the gateway itself (measured 20 Dec): the browser is served from
    http://10.0.0.93 and the gateway answers on :3281, and `curl -i -H 'Origin: http://10.0.0.93'
    http://10.0.0.93:3281/gateway/debug-chats` comes back 200 with NO Access-Control-Allow-Origin, so the
    fetch is blocked and the F5-during-a-turn claim never paints (the arm passed one run and failed the
    next on the same build). Loopback from this process has no such rule.

    It also filters by person: /gateway/debug-chats reports EVERY user's open turns, and a staff browser
    has no business reading them. Best effort by design - no answer is a page that looks idle, which is the
    behaviour before this existed, never a broken chat.
    """
    origin = _gateway_origin()
    if not origin:
        return []
    try:
        req = urllib.request.Request(f'{origin}/gateway/debug-chats',
                                     headers={'Accept': 'application/json'})
        with urllib.request.urlopen(req, timeout=4) as resp:
            data = json.loads(resp.read().decode('utf-8', 'replace') or '{}')
        rows = data.get('open_turns') or []
    except Exception as e:
        log('open turns lookup failed', repr(e)[:160])
        return []
    want = str(user).lower()
    out = []
    for row in rows:
        try:
            who, sid, age = row[0], row[1], row[2]
        except Exception:
            continue                                   # a malformed row is not this person's turn
        if str(who).lower() != want:
            continue
        if session and str(sid) != str(session):
            continue
        out.append([str(who), str(sid), age])
    return out


def ask_gateway_drop(profile):
    """Tell the GATEWAY process to drop its workers of one profile.

    gateway.py is imported as a library here (backend.py:45), so each service has its own WORKERS cache.
    Without this call, an admin edit in Settings > Models only replaced the workers the backend started
    (the /api/sessions path) and the browser kept talking to a goose still holding the old host, model and
    context window - the same symptom the per-profile homes fix removed, reached from the other side.
    Best effort by design: a stale worker is a worse failure than an unanswered ping, and the route itself
    is loopback-only with an optional shared token.
    """
    origin = _gateway_origin()
    if not origin:
        log(f'  (no gateway origin known; workers of edited profile {profile} stay in the other process '
            f'until it restarts - set GOOSE_WEB_GATEWAY_URL or GOOSE_WEB_ACP_URL)')
        return False
    tok = (os.environ.get('GOOSE_WEB_INTERNAL_TOKEN') or '').strip()
    url = f'{origin}/gateway/internal/drop?profile={urllib.parse.quote(profile)}'
    try:
        req = urllib.request.Request(url, method='POST',
                                     headers={'X-Cow-Internal': tok} if tok else {})
        with urllib.request.urlopen(req, timeout=5) as r:
            body = r.read().decode('utf-8', 'replace')
        log(f'  gateway dropped workers of {profile}: {body[:120]}')
        return True
    except Exception as e:
        log(f'  WARNING: gateway drop for {profile} unanswered ({repr(e)[:120]})')
        return False


def apply_profiles_edit(payload, user):
    """Validate, keep the keys the panel never saw, write, and tell the gateway who to drop.
    Returns (status_code, body_dict) so the handler stays thin and this is testable."""
    # What decides whether a worker has to go is the ENVIRONMENT it was started with, not the panel's
    # field list: goose fixes provider, model AND the context window at exec (GOOSE_PATH_ROOT /
    # OPENAI_HOST / GOOSE_MODEL / GOOSE_CONTEXT_LIMIT). The first version compared only host+model, so an
    # edit that changed just `context` updated the file and left every running worker compacting against
    # the old window - the panel looked like it worked. Snapshot the gateway's own build before and after.
    try:
        before = gateway.env_snapshot()
    except Exception as e:
        log(f'WARNING: env snapshot unavailable before the edit ({e!r}); falling back to host/model')
        before = {p.get('name'): (p.get('host'), p.get('model')) for p in CONFIG['profiles']}
    # Read the file FIRST: if anyone (this panel or an operator with a shell) changed it since startup,
    # the edit must be validated against, and merged into, the CURRENT document - not a stale one.
    doc = reload_profiles(force=True) or {}
    rows, errors = validate_profiles(payload, CONFIG['profiles'])
    if errors:
        return 400, {'error': 'not saved', 'errors': errors}
    doc['profiles'] = rows
    doc['default'] = str(payload.get('default') or '').strip() or rows[0]['name']
    try:
        write_profiles(CONFIG['profiles_path'], doc)
    except Exception as e:
        return 500, {'error': f'write failed: {e!r}'}
    try:
        # we just wrote it, so the 2 s stat throttle must not answer 'nothing moved'
        gateway.refresh_profiles(force=True)
        after = gateway.env_snapshot()
    except Exception as e:
        log(f'WARNING: env snapshot unavailable after the edit ({e!r}); falling back to host/model')
        after = {p['name']: (p.get('host'), p.get('model')) for p in rows}
    changed = [n for n in set(before) | set(after) if before.get(n) != after.get(n)]
    for n in changed:
        try:
            gateway.invalidate_profile(n)         # the workers THIS process started
        except Exception as e:
            log(f'WARNING: could not drop workers for edited profile {n} ({e!r})')
        ask_gateway_drop(n)                        # the browser's, over in the gateway service
    # a user who had picked a model that no longer exists falls back to the default on their next turn
    reset = []
    for u, pref in list(USER_PREF.items()):
        if pref not in after:
            USER_PREF[u] = doc['default']
            reset.append(u)
    if reset or not USER_PREF:
        save_user_prefs()          # the file must not keep resurrecting a profile we just deleted
    log(f'{user} saved {len(rows)} model profiles; default={doc["default"]}; '
        f'changed={changed or "none"}; prefs_reset_for={reset or "none"}')
    return 200, {'saved': len(rows), 'default': doc['default'], 'changed': changed}


# ---------------------------------------------------------------- ACP client (server side only)

class Acp:
    """One ACP connection to one worker. stdlib http.client: POST fires, the SSE stream answers."""

    def __init__(self, port, key, on_update=None, on_permission=None):
        self.port, self.key = port, key
        self.conn_id = None
        self.session_id = None          # set after session/new; see _post
        self.on_update = on_update or (lambda sid, upd: None)
        self.on_permission = on_permission or (lambda sid, rid, params: None)
        self.replies = {}                 # rpc id -> queue.Queue
        self.history = None               # when set, session/update is also collected here (session/load)
        self._seq = 0
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._reader = None

    def _post(self, payload):
        c = http.client.HTTPConnection('127.0.0.1', self.port, timeout=30)
        h = {'X-Secret-Key': self.key, 'Content-Type': 'application/json',
             'Accept': 'application/json, text/event-stream'}
        if self.conn_id:
            h['Acp-Connection-Id'] = self.conn_id
        # The transport routes a reply to the stream by session, so once we know the session id it goes
        # on every request - without it goose answers the model but our stream never sees the turn.
        if self.session_id:
            h['Acp-Session-Id'] = self.session_id
        c.request('POST', '/acp', body=json.dumps(payload), headers=h)
        r = c.getresponse()
        body = r.read()
        cid = r.getheader('Acp-Connection-Id')
        c.close()
        return r.status, body, cid

    def _next_id(self):
        with self._lock:
            self._seq += 1
            return self._seq

    def _read_stream(self):
        h = {'X-Secret-Key': self.key, 'Accept': 'text/event-stream'}
        if self.conn_id:
            h['Acp-Connection-Id'] = self.conn_id
        if self.session_id:
            h['Acp-Session-Id'] = self.session_id
        try:
            c = http.client.HTTPConnection('127.0.0.1', self.port, timeout=None)
            c.request('GET', '/acp', headers=h)
            r = c.getresponse()
            while not self._stop.is_set():
                line = r.readline()
                if not line:
                    break
                line = line.decode('utf-8', 'replace').strip()
                if not line or not line.startswith('data:'):
                    continue
                try:
                    o = json.loads(line[5:].strip())
                except Exception:
                    continue
                self._dispatch(o)
        except Exception as e:
            log('acp stream ended:', repr(e)[:160])

    def _dispatch(self, o):
        if 'id' in o and 'method' in o:                       # agent -> client request
            if o['method'] == 'session/request_permission':
                sid = (o.get('params') or {}).get('sessionId')
                PENDING_PERM[(sid, o['id'])] = queue.Queue()
                self.on_permission(sid, o['id'], o.get('params') or {})
            return
        if 'id' in o:                                          # a reply to one of our requests
            q = self.replies.pop(o['id'], None)
            if q:
                q.put(o)
            return
        if o.get('method') == 'session/update':
            p = o.get('params') or {}
            upd = p.get('update') or {}
            if self.history is not None:
                self.history.append(upd)
            self.on_update(p.get('sessionId'), upd)

    def set_session(self, sid):
        """Re-open the stream for this session.

        goose routes a session's traffic by Acp-Session-Id; a stream opened before any session existed
        does not receive it, which is exactly how 'the model answered but our job buffer stayed empty'
        looked. Restarting the reader is cheap and makes the routing explicit.
        """
        self.session_id = sid
        self._stop.set()
        time.sleep(0.2)
        self._stop = threading.Event()
        self._reader = threading.Thread(target=self._read_stream, daemon=True)
        self._reader.start()

    def start(self):
        self._reader = threading.Thread(target=self._read_stream, daemon=True)
        self._reader.start()

    def initialize(self, params, timeout=45):
        """initialize is answered IN THE POST BODY (measured: 200 + result, and it is what hands us
        `acp-connection-id`), while every later request is 202 with the answer on the stream. So this
        happens BEFORE the stream opens - a stream opened without the connection id is not the stream
        the server will route our replies to.
        """
        rid = self._next_id()
        status, body, cid = self._post({'jsonrpc': '2.0', 'id': rid,
                                        'method': 'initialize', 'params': params})
        if cid:
            self.conn_id = cid
        if status != 200 or not body:
            raise RuntimeError(f'initialize -> HTTP {status} body={body[:160]!r}')
        o = json.loads(body.decode('utf-8', 'replace'))
        if 'error' in o:
            raise RuntimeError(f'initialize failed: {o["error"]}')
        self.start()                       # now the stream carries our later replies
        return o

    def request(self, method, params, timeout=120):
        rid = self._next_id()
        q = queue.Queue()
        self.replies[rid] = q
        status, body, cid = self._post({'jsonrpc': '2.0', 'id': rid,
                                        'method': method, 'params': params})
        if cid and not self.conn_id:
            self.conn_id = cid
        if status >= 400:
            self.replies.pop(rid, None)
            raise RuntimeError(f'{method} -> HTTP {status}: {body[:200]!r}')
        # Some methods answer inline (200 + body); most answer 202 and arrive on the stream. Accept
        # either, or the client hangs waiting for a reply that already came.
        if body:
            try:
                o = json.loads(body.decode('utf-8', 'replace'))
                if isinstance(o, dict) and o.get('id') == rid and ('result' in o or 'error' in o):
                    self.replies.pop(rid, None)
                    return o
            except Exception:
                pass
        try:
            return q.get(timeout=timeout)                     # the answer comes on the SSE stream
        except queue.Empty:
            self.replies.pop(rid, None)
            raise TimeoutError(f'{method}: no reply on the stream in {timeout}s')

    def notify_response(self, rid, result):
        self._post({'jsonrpc': '2.0', 'id': rid, 'result': result})

    def close(self):
        self._stop.set()
        try:
            self._post({'jsonrpc': '2.0', 'method': 'session/close'})
        except Exception:
            pass


# ---------------------------------------------------------------- sessions + jobs

SESSIONS_DB = {}     # session_id -> {'user','profile','title','acp','cwd','updated'}
USER_PREF = {}       # user   -> profile name, the model chip's choice, applied to the NEXT message

# USER_PREF used to live only in memory, and that is how the switcher 'broke again': a service restart (my
# ship at 15:47 on 20 Dec) dropped every staff member back to the DEFAULT profile mid-day, so a chat created
# on Deep had its next prompt served by the Fast worker and goose 404'd asking Deep's model of Fast's host.
# The choice is a fact about the person's session, so it is written to disk beside the homes and reloaded at
# boot. Never fatal: an unreadable file means 'no stored choice', not a dead app.
def _user_pref_path():
    try:
        homes = (CONFIG.get('homes') or '').rstrip('/\\') or '.'
        return os.path.join(os.path.dirname(homes) or homes, 'goose-web-user-prefs.json')
    except Exception:
        return 'goose-web-user-prefs.json'


def load_user_prefs():
    try:
        path = _user_pref_path()
        if not os.path.isfile(path):
            return 0
        with open(path, 'r', encoding='utf-8') as fh:
            doc = json.load(fh)
        if isinstance(doc, dict):
            for user, prof in doc.items():
                if isinstance(user, str) and isinstance(prof, str) and prof:
                    USER_PREF[user] = prof
            return len(USER_PREF)
    except Exception as e:
        log(f'user prefs load skipped: {e!r}')
    return 0


def save_user_prefs():
    try:
        path = _user_pref_path()
        tmp = path + '.tmp'
        os.makedirs(os.path.dirname(path) or '.', exist_ok=True)
        with open(tmp, 'w', encoding='utf-8') as fh:
            json.dump(USER_PREF, fh)
        os.replace(tmp, path)
        return True
    except Exception as e:
        log(f'user prefs save skipped: {e!r}')
        return False


def profile_for_chat(user, sid):
    """Which model THIS chat was born on. The chat owns it, not the person: two chats in two tabs of one
    account can be on different models, and a restart must not move either one.

    Order: our own session record, then the gateway's chat marker on disk (a chat the browser created over
    ACP never touches SESSIONS_DB), then None so the caller falls back to the user's stored choice.
    """
    if not sid:
        return None
    try:
        s = SESSIONS_DB.get(sid)
        if s and s.get('user') == user and s.get('profile'):
            return s['profile']
    except Exception:
        pass
    try:
        p = gateway.chat_profile(user, sid)
        if p:
            return p
    except Exception:
        pass
    return None


def session_model(user, sid):
    """The model name goose recorded for this chat (sessions.model_config_json), or ''.

    The chat's own record is the only thing that still knows what it is talking to once OUR binding is gone:
    a chat the browser created over ACP never touches SESSIONS_DB, and a backend restart empties it. Measured
    on the box: his 'Telefocal login logs summary' chat says model_name qwen3.8-27b (Deep) while the request
    it made went to 10.58.1.2:8000 (Fast) and answered 'The model qwen3.8-27b does not exist'.

    Read-only and tolerant by design - this is a hint that beats a guess, not an authority that can break a
    chat view. mode=ro so we can never write to his sessions even by accident.
    """
    if not sid:
        return ''
    try:
        path = _session_store_path(user)
    except Exception:
        return ''
    if not path or not os.path.exists(path):
        return ''
    # Copy it out with its -wal/-shm and read the copy, exactly like session_row_exists (see the lesson
    # written there): an immutable=1 read ignores goose's recent writes, and a sqlite URI built from a
    # Windows path fails to open here while the file plainly exists. Both mistakes answer '' - a silent lie
    # that this function would then hand to the router as 'the chat does not know its model'.
    tmp = os.path.join(tempfile.gettempdir(),
                       f'cowweb-sessionmodel-{os.getpid()}-{threading.get_ident()}.db')
    try:
        import sqlite3
        for suffix in ('', '-wal', '-shm'):
            if os.path.exists(path + suffix):
                shutil.copy(path + suffix, tmp + suffix)
            elif os.path.exists(tmp + suffix):
                os.remove(tmp + suffix)
        con = sqlite3.connect(tmp, timeout=3)
        try:
            row = con.execute('select model_config_json from sessions where id = ? limit 1',
                              (str(sid),)).fetchone()
        finally:
            con.close()
        if not row or not row[0]:
            return ''
        doc = json.loads(row[0])
        return str(doc.get('model_name') or '').strip() if isinstance(doc, dict) else ''
    except Exception as e:
        log(f'session model lookup failed session={str(sid)[:40]} {e!r}')
        return ''
    finally:
        for suffix in ('', '-wal', '-shm'):
            try:
                if os.path.exists(tmp + suffix):
                    os.remove(tmp + suffix)
            except OSError:
                pass


def profile_for_session_model(user, sid, prof):
    """Fall back to what the CHAT says, not to what the person last clicked - but only where we are guessing.

    Corrects only when (a) the chat's own record names a model, (b) exactly ONE profile owns that model, and
    (c) it is not the profile we were about to serve. Anything else keeps `prof`: a chat whose model nobody
    owns, a model shared by two profiles, or an unreadable row must not be answered with a coin flip. Callers
    pass this only when there was no binding, so a deliberate click on the chip is never overridden.
    """
    model = session_model(user, sid)
    if not model:
        return prof
    try:
        profiles = gateway.STATE.get('profiles') or {}
        owners = [n for n, env in profiles.items()
                  if str((env or {}).get('GOOSE_MODEL') or '') == model]
    except Exception:
        return prof
    if len(owners) != 1:
        if len(owners) > 1:
            log(f'acp-info session={str(sid)[:40]} model={model} is owned by {len(owners)} profiles; '
                f'keeping profile={prof} rather than guessing')
        return prof
    want = owners[0]
    if want == prof:
        return prof
    log(f'acp-info session={str(sid)[:40]} had no binding: profile={prof} by default, but the chat says '
        f'model={model} -> serving profile={want}')
    return want


def reap_finished_jobs():
    """Drop job buffers that are DONE and older than job_buffer_ttl_s. Never a live job.

    Why: the seq-numbered buffer is what lets a closed tab re-attach (the brief's long-run rule), so it
    has to outlive a 30-60 minute turn - but it is also unbounded memory in a process that restarts
    rarely. Only finished jobs are reaped, so a client can always re-attach to a turn that is still
    running; a session's transcript is not lost either, because history comes from goose (session/load),
    not from this buffer.
    """
    ttl = int((CONFIG['limits'] or {}).get('job_buffer_ttl_s', 7200))
    cutoff = time.time() - ttl
    dropped = 0
    with LOCK:
        for jid, j in list(JOBS.items()):
            if j.get('done') and j.get('created', 0) < cutoff:
                JOBS.pop(jid, None)
                s = SESSIONS_DB.get(j.get('session'))
                if s and jid in s.get('jobs', []):
                    s['jobs'].remove(jid)
                lst = USER_JOBS.get(j.get('user')) or []
                if j in lst:
                    lst.remove(j)
                dropped += 1
    if dropped:
        log(f'reaped {dropped} finished job buffer(s) older than {ttl}s')
    return dropped


def reap_loop():
    while True:
        time.sleep(300)
        try:
            reap_finished_jobs()
        except Exception as e:                       # a bad TTL must not kill the reaper
            log(f'reap error: {e!r}')


def worker_key(user, profile):
    return f'{user}+{profile}'


def ensure_session(user, profile_name, cwd=None, mode=None):
    p = profile_by_name(profile_name) or profile_by_name(CONFIG['default'])
    if not p:
        raise RuntimeError('no such profile')
    ok, detail = probe_health(p)
    if not ok:
        # The brief: grey it out, never silently use a different model. So this is an error the UI shows.
        raise RuntimeError(f'profile {p["name"]} is down ({detail}); pick another')
    # ONE home per profile on this path too. Until now this second spawn site (POST /api/sessions + jobs,
    # used by our own page and by prove_backend) called gateway.worker_for with the SHARED homes/<user>
    # root and no GOOSE_CONTEXT_LIMIT - precisely the shape that produced 'the model qwen3.8-flash-next
    # does not exist' on the other path, because goose persists the provider AND the model in its home.
    # Ask the gateway's own per-profile builder instead of restating its rules here, so profiles.yaml
    # stays the single place host, model and context are decided (and both paths share one worker).
    w, _used = gateway.worker_for_profile(user, p['name'])
    root = gateway.profile_home(user, p['name'])
    os.makedirs(root, exist_ok=True)
    job = {'user': user, 'profile': p['name']}
    # ONE FOLDER PER CHAT, decided here and not by the browser (Shane, 2026-12-18: 'if it can already do
    # per user, it should be able to have chat folders'). The session's cwd is that folder, so a file the
    # agent writes with a relative path lands in it, uploads go in it, and 'files from this chat' means
    # exactly that instead of every file the user has ever put on the box.
    # goose names the session, so we cannot name the folder after the id up front: mint a folder token now
    # and remember sid -> folder in the home (chat_folder), which is also what survives a restart.
    chat_token = f'{time.strftime("%Y%m%d-%H%M%S")}-{secrets.token_hex(3)}'
    chat = os.path.join(CONFIG['homes'], user, CHAT_SUBDIR, chat_token)
    if cwd:
        # an explicit cwd from a caller (our own page, a control) still wins; otherwise the chat owns it
        session_cwd = cwd
        chat = None
    else:
        os.makedirs(chat, exist_ok=True)
        session_cwd = chat

    def on_update(sid, upd):
        s = SESSIONS_DB.get(sid)
        if not s:
            return
        s['updated'] = time.time()
        for jid in list(s['jobs']):
            add_event(jid, upd, sid)

    def on_permission(sid, rid, params):
        s = SESSIONS_DB.get(sid)
        if not s:
            return
        for jid in list(s['jobs']):
            add_event(jid, {'sessionUpdate': 'permission_request', 'requestId': rid,
                            'toolCall': params.get('toolCall'),
                            'options': params.get('options') or []}, sid)
        log(f'permission requested session={sid} rpc={rid} - waiting for a human')

    acp = Acp(w['port'], w['key'], on_update=on_update, on_permission=on_permission)
    try:
        acp.initialize({'protocolVersion': 1,
                        'clientCapabilities': {'fs': {'readTextFile': False,
                                                      'writeTextFile': False}}})
    except Exception as e:
        raise RuntimeError(f'ACP initialize with the worker failed: {e}')
    r = acp.request('session/new', {'cwd': session_cwd or root, 'mcpServers': []}, timeout=240)
    # (a session that outlives its worker re-dials it in redial_session, below)
    if 'error' in r:
        raise RuntimeError(f'session/new failed: {r["error"]}')
    sid = r['result']['sessionId']
    acp.set_session(sid)                  # re-open the stream so this session's traffic routes to us
    if mode and mode != 'auto':
        # The brief: "No auto-approve by default." goose's default mode is auto, so asking for approve is
        # what makes session/request_permission actually reach the UI instead of tools just running.
        try:
            acp.request('session/set_mode', {'sessionId': sid, 'modeId': mode}, timeout=30)
        except Exception as e:
            log(f'session/set_mode {mode} failed for {sid}: {e!r} (staying in the default mode)')
    SESSIONS_DB[sid] = {'user': user, 'profile': p['name'], 'title': None,
                        'acp': acp, 'cwd': session_cwd or root, 'jobs': [], 'updated': time.time()}
    if chat:
        # sid -> folder, persisted: a backend restart must not orphan the chat's files or make its uploads
        # unreachable (chat_folder reads this)
        remember_chat_folder(user, sid, chat)
    log(f'session {sid} user={user} profile={p["name"]} worker={w["port"]}')
    return sid


def redial_session(user, sid, force=False):
    """Give a session a live worker, or hand back the one it already has.

    A session holds an Acp bound to ONE worker's port. An admin edit in Settings > Models (or a crash)
    removes that process, and until now every later message in that session died with
    `Ran into this error: Request failed ... Connection refused` until the user happened to start a new
    chat. Ask the gateway for the profile's worker again - it returns the cached one, or starts a fresh
    process carrying the CURRENT host/model/context - and rebuild the client only when it is a different
    worker. The conversation itself is safe: goose owns the session store on that home, so we re-attach
    with session/load rather than create a second one.
    """
    s = SESSIONS_DB.get(sid)
    if not s:
        return None
    try:
        w, _used = gateway.worker_for_profile(user, s['profile'])
    except Exception as e:
        log(f'WARNING: could not re-resolve a worker for session {sid} ({e!r}); keeping the old client')
        return s.get('acp')
    acp_old = s.get('acp')
    if not force and acp_old is not None and getattr(acp_old, 'port', None) == w['port'] \
            and getattr(acp_old, 'key', None) == w['key']:
        return acp_old

    def on_update(sid2, upd):
        s2 = SESSIONS_DB.get(sid2)
        if not s2:
            return
        s2['updated'] = time.time()
        for jid in list(s2['jobs']):
            add_event(jid, upd, sid2)

    def on_permission(sid2, rid, params):
        s2 = SESSIONS_DB.get(sid2)
        if not s2:
            return
        for jid in list(s2['jobs']):
            add_event(jid, {'sessionUpdate': 'permission_request', 'requestId': rid,
                            'toolCall': params.get('toolCall'),
                            'options': params.get('options') or []}, sid2)
        log(f'permission requested session={sid2} rpc={rid} - waiting for a human')

    acp = Acp(w['port'], w['key'], on_update=on_update, on_permission=on_permission)
    try:
        acp.initialize({'protocolVersion': 1,
                        'clientCapabilities': {'fs': {'readTextFile': False,
                                                      'writeTextFile': False}}})
        acp.set_session(sid)
        load = acp.request('session/load', {'sessionId': sid, 'cwd': s.get('cwd'),
                                            'mcpServers': []}, timeout=240)
        if 'error' in load:
            log(f'session/load {sid} on the new worker answered {str(load["error"])[:120]}; '
                f'continuing with what the client still holds')
    except Exception as e:
        log(f'WARNING: redial of session {sid} failed ({e!r}); keeping the old client')
        return acp_old
    s['acp'] = acp
    log(f'session {sid} re-dialled worker={w["port"]} (profile {s["profile"]})')
    return acp


def add_event(job_id, update, sid):
    with LOCK:
        j = JOBS.get(job_id)
        if not j:
            return
        seq = len(j['events'])
        j['events'].append({'seq': seq, 'event': 'update', 'update': update})
        # Titles: the brief says auto-generate after the first reply, using Flash with thinking off.
        if update.get('sessionUpdate') == 'agent_message_chunk' and not j.get('titled'):
            j['titled'] = True
            s = SESSIONS_DB.get(sid)
            if s is not None and not s.get('title'):
                txt = ((update.get('content') or {}).get('text') or '').strip()
                s['title'] = (txt[:60] + ('...' if len(txt) > 60 else '')) if txt else 'Untitled'


def _running_count(user, exclude=None):
    with LOCK:
        return sum(1 for j in USER_JOBS.get(user, [])
                   if j['state'] == 'running' and j['id'] != exclude)


def _profile_running_count(profile, exclude=None):
    """Jobs running against one model server, across users. vLLM caps each endpoint at 16 sequences
    and the three hosts are shared by the whole team, so a profile gets its own cap
    (profiles.yaml: max_concurrency) on top of the per-user one."""
    with LOCK:
        return sum(1 for j in JOBS.values()
                   if j['state'] == 'running' and j.get('profile') == profile and j['id'] != exclude)


def _slot_free(user, profile, job_id, cap, pcap):
    if _running_count(user, exclude=job_id) >= cap:
        return False
    if pcap and _profile_running_count(profile, exclude=job_id) >= pcap:
        return False
    return True


def _session_store_path(user):
    """The shared session store this user's chats live in (profile homes reach it by symlink)."""
    return os.path.join(CONFIG['homes'], user, 'data', 'sessions', 'sessions.db')


def session_row_exists(user, sid):
    """Ownership evidence when our in-memory record is gone (a backend restart empties SESSIONS_DB): the
    row is in THIS user's store or it is not theirs. Read the copy with its -wal, never immutable=1 - a
    first attempt did that and SQLite ignored goose's recent writes, so the counts lied."""
    src = _session_store_path(user)
    if not os.path.exists(src):
        return False
    # tempfile.gettempdir(), not '/tmp': this module runs on the Linux box AND in the Windows controls, and
    # a hardcoded /tmp made shutil.copy raise on Windows - which this function SWALLOWS and answers False.
    # So every Windows-side arm that asked 'is the row in the store' got a polite lie, and a delete arm
    # 'passed' because the purge found nothing to do. Measured: the row was in the file (sqlite said so
    # directly) while this returned False.
    tmp = os.path.join(tempfile.gettempdir(), f'cowweb-ownership-{os.getpid()}-{threading.get_ident()}.db')
    try:
        import sqlite3
        for suffix in ('', '-wal', '-shm'):
            if os.path.exists(src + suffix):
                shutil.copy(src + suffix, tmp + suffix)
            elif os.path.exists(tmp + suffix):
                os.remove(tmp + suffix)
        con = sqlite3.connect(tmp)
        try:
            return bool(con.execute('select 1 from sessions where id = ? limit 1', (sid,)).fetchone())
        finally:
            con.close()
    except Exception as e:
        log(f'session_row_exists({sid}) could not read the store: {e!r}')
        return False
    finally:
        for suffix in ('', '-wal', '-shm'):
            try:
                if os.path.exists(tmp + suffix):
                    os.remove(tmp + suffix)
            except OSError:
                pass


def purge_session_row(user, sid):
    """Remove the stored session so it cannot come back on reload.

    Measured on the box (cow/web/probe_delete.py, 2026-12-18): ACP `session/delete` is answered OK, the
    row is STILL in sessions.db, and session/list keeps returning it - which is exactly 'the chats stay on
    server/history'. goose owns this file but the goose-web service user does too, and a delete that
    leaves the history behind is not a delete. Only the one row and its children, only inside this user's
    store, and a failure says so instead of pretending.
    """
    src = _session_store_path(user)
    if not os.path.exists(src):
        return 'no store'
    try:
        import sqlite3
        con = sqlite3.connect(src, timeout=10)
        try:
            if not con.execute('select 1 from sessions where id = ? limit 1', (sid,)).fetchone():
                return 'row absent'
            children = []
            for table in ('messages', 'usage_ledger'):
                try:
                    cols = [c[1] for c in con.execute(f'pragma table_info("{table}")')]
                except Exception:
                    continue
                if 'session_id' in cols:
                    n = con.execute(f'delete from "{table}" where session_id = ?', (sid,)).rowcount
                    children.append(f'{table}:{n}')
            con.execute('delete from sessions where id = ?', (sid,))
            con.commit()
            return 'deleted ' + ' '.join(children)
        finally:
            con.close()
    except Exception as e:
        log(f'purge_session_row({sid}) failed: {e!r}')
        return f'failed {type(e).__name__}'


def chat_index_has(user, sid):
    """Do we hold a folder for this session id? That is OUR evidence that the chat is this user's, and it
    exists for chats the browser created over ACP - which never touch SESSIONS_DB, because the tab talks to
    the worker through the gateway and backend.py only records the chats it created itself."""
    if not sid:
        return False
    try:
        if _safe_sid(sid) in _chat_index_read(user):
            return True
    except Exception:
        return False
    return bool(_chat_folder_from_marker(user, sid))


def delete_session(user, sid, keep_files=False):
    """Delete a chat for real: goose's live session, goose's stored row, our record and jobs, the folder.

    Ordered goose-first: if the worker refuses, the user still should not see the chat again after a
    reload, and the return value says what happened instead of claiming a clean delete.

    Ownership comes from three places, because a chat can be known to only one of them: our in-memory
    record, a row in THIS user's goose store, or a folder the harness allocated for that session id. The
    third one is what makes this work for the chats staff actually delete - the browser creates those over
    ACP via the gateway (backend.py:1421 hands out the gateway's socket), so SESSIONS_DB has never seen
    them, and the first version of this answered 403 and left the folder behind (measured: the chat
    vanished from the sidebar after the UI delete, and /api/files?session= still listed its file).
    """
    s = SESSIONS_DB.get(sid)
    owned = bool(s and s.get('user') == user)
    folder_known = chat_index_has(user, sid)
    if not owned and not folder_known and not session_row_exists(user, sid):
        return None                                   # not theirs: the route answers 403
    goose = 'not tried'
    try:
        acp = (s or {}).get('acp') or redial_session(user, sid)
        if acp:
            r = acp.request('session/delete', {'sessionId': sid}, timeout=30)
            goose = 'deleted' if 'error' not in (r or {}) else f'error {str((r or {}).get("error"))[:90]}'
    except Exception as e:
        goose = f'failed {type(e).__name__}: {str(e)[:90]}'
    store = purge_session_row(user, sid)
    with LOCK:
        if s:
            for jid in list(s.get('jobs') or []):
                JOBS.pop(jid, None)
            SESSIONS_DB.pop(sid, None)
        USER_JOBS[user] = [j for j in USER_JOBS.get(user, []) if j.get('session') != sid]
    removed = False if keep_files else forget_chat_folder(user, sid)
    log(f'{user} deleted chat {sid}: goose={goose} store={store} files_removed={removed} '
        f'(record={bool(s)} folder_known={folder_known})')
    return {'deleted': sid, 'goose': goose, 'store': store, 'files_removed': removed,
            'record': bool(s), 'folder_known': folder_known}


def start_prompt(user, sid, text):
    s = SESSIONS_DB.get(sid)
    if not s:
        raise KeyError('no such session')
    if s['user'] != user:
        raise PermissionError('not your session')          # no cross-user resume, per the brief
    cap = int((CONFIG['limits'] or {}).get('per_user_concurrency', 2))
    prof0 = profile_by_name(s['profile']) or {}
    pcap = int(prof0.get('max_concurrency') or 0) or None
    job_id = f'j{secrets.token_hex(6)}'
    # Decide the state HERE and return it. The first version let the worker thread set 'running' before
    # the handler could answer, so every prompt reported 'running' and the cap looked broken.
    state = 'running' if _slot_free(user, s['profile'], None, cap, pcap) else 'queued'
    JOBS[job_id] = {'id': job_id, 'user': user, 'session': sid, 'events': [],
                    'done': False, 'error': None, 'created': time.time(), 'state': state}
    s['jobs'].append(job_id)
    USER_JOBS[user].append(JOBS[job_id])

    def run():
        # Re-dial first: an admin edit or a dead worker must not turn this session into a permanent
        # 'Connection refused' for the user. Returns the same client when nothing changed.
        acp = redial_session(user, sid) or s['acp']
        prof = profile_by_name(s['profile']) or {}
        params = {'sessionId': sid, 'prompt': [{'type': 'text', 'text': text}]}
        if prof.get('thinking') == 'off':
            # Per the brief: thinking off per request. goose forwards unknown params to the provider,
            # and vLLM reads chat_template_kwargs.enable_thinking.
            params['_meta'] = {'chat_template_kwargs': {'enable_thinking': False}}
        # A queued job really waits - a shared endpoint stays under its sequence cap instead of all
        # three going at once and the UI just labelling two of them 'queued'.
        if state == 'queued':
            deadline = time.time() + 300
            while time.time() < deadline:
                if _slot_free(user, s['profile'], job_id, cap, pcap):
                    with LOCK:
                        JOBS[job_id]['state'] = 'running'
                    break
                time.sleep(0.5)
            else:
                with LOCK:
                    JOBS[job_id].update(done=True, state='done',
                                        error='queue timeout (endpoint busy)')
                return
        else:
            with LOCK:
                JOBS[job_id]['state'] = 'running'
        def ask(client, secs):
            return client.request('session/prompt', params, timeout=secs)

        try:
            try:
                r = ask(acp, 600)
                failed = bool(r.get('error'))
            except Exception as e:
                log(f'session/prompt on {sid} raised {e!r}; re-dialling once and retrying')
                r, failed = None, True
            if failed or r is None:
                # One retry, over a FRESH client. Measured: the first turn after an admin edit killed this
                # session's worker sat until my control gave up at 300s - the connection belonged to the
                # dead process, so nothing could answer it. Forcing the re-dial (not just when the port
                # differs) is what turns that into a slow-but-successful message.
                try:
                    acp = redial_session(user, sid, force=True) or acp
                    r = ask(acp, 180)
                except Exception as e2:
                    with LOCK:
                        JOBS[job_id]['error'] = f'{repr(e2)[:160]} (after one re-dial)'
                    return
            with LOCK:
                j = JOBS[job_id]
                j['events'].append({'seq': len(j['events']), 'event': 'result', 'result': (r or {}).get('result'),
                                    'error': (r or {}).get('error')})
                if (r or {}).get('error'):
                    j['error'] = str(r['error'].get('message'))[:200]
        except Exception as e:
            with LOCK:
                JOBS[job_id]['error'] = repr(e)[:200]
        finally:
            with LOCK:
                JOBS[job_id]['done'] = True
                JOBS[job_id]['state'] = 'done'
    threading.Thread(target=run, daemon=True).start()
    return job_id, state


def load_history(user, sid):
    """Replay a session's stored turns by asking goose (ACP session/load) - no DB of our own.

    This is why sessions can outlive the tab: the transcript is goose's, in that user's home, and we
    re-render it from the updates the agent sends back.
    """
    s = SESSIONS_DB.get(sid)
    if not s:
        raise KeyError('no such session')
    if s['user'] != user:
        raise PermissionError('not your session')
    acp = s['acp']
    acp.history = []
    try:
        acp.request('session/load', {'sessionId': sid, 'cwd': s['cwd'], 'mcpServers': []}, timeout=90)
        return list(acp.history)
    finally:
        acp.history = None


def stop_job(user, job_id):
    j = JOBS.get(job_id)
    if not j or j['user'] != user:
        return False
    s = SESSIONS_DB.get(j['session'])
    if s:
        try:
            s['acp'].request('session/cancel', {'sessionId': j['session']}, timeout=20)
        except Exception as e:
            log('cancel failed:', repr(e)[:120])
    return True


def answer_permission(user, sid, rid, option_id):
    j = None
    for k, v in JOBS.items():
        if v['session'] == sid and v['user'] == user:
            j = v
            break
    if j is None:
        return False
    s = SESSIONS_DB.get(sid)
    if not s or s['user'] != user:
        return False
    q = PENDING_PERM.pop((sid, rid), None)
    s['acp'].notify_response(rid, {'outcome': {'outcome': 'selected', 'optionId': option_id}})
    if q:
        q.put('answered')
    return True


# ---------------------------------------------------------------- auth (SSO or dev)

# ------------------------------------------------------------------ the admin panel (item 6)
#
# 'build admin panel on the left side of admin that shows all users, and clicking users shows
# session/chat names lilst, and can open that session. with stats of sorts'
#
# Three routes, all gated on is_admin() - which is a ROLE in the verified token (goose-admins), not a
# username and not a header. The data comes from the same places our own delete path reads: the homes
# tree (folders, files, bytes) and goose's own sessions.db (read WITH its -wal, opened normally, which
# is the only honest way - immutable=1 ignores uncheckpointed writes and has lied here before).
#
# DECISION RECORDED (never ask and wait): 'open that session' is a READ-ONLY transcript of the other
# person's chat, not a live takeover. Loading their session into YOUR worker would run their agent with
# their home under your browser and blur whose actions are whose; the transcript answers what an admin
# actually wants ('what did staff ask, and did it work') and says plainly that it is somebody else's
# conversation. Live handoff is a separate, deliberate feature with its own audit trail.

def list_home_users():
    """People, not profile homes. homes/<user> is a person; homes/<user>__<profile> is one person's
    per-model scratch home and must not show up as a second human being."""
    root = CONFIG['homes']
    if not root or not os.path.isdir(root):
        return []
    out = []
    for name in sorted(os.listdir(root)):
        if '__' in name or not re.fullmatch(r'[A-Za-z0-9._-]{1,64}', name):
            continue
        if os.path.isdir(os.path.join(root, name)):
            out.append(name)
    return out


def _copy_of_store(user):
    """A usable copy of this user's sessions.db (plus -wal/-shm) in temp, or None.

    Same reason session_row_exists makes one: we must not read a live SQLite file behind goose's back,
    and we must not open it immutable (the WAL is where the recent turns are)."""
    src = _session_store_path(user)
    if not os.path.exists(src):
        return None
    tmp = os.path.join(tempfile.gettempdir(),
                       f'cowweb-admin-{os.getpid()}-{threading.get_ident()}.db')
    try:
        for suffix in ('', '-wal', '-shm'):
            if os.path.exists(src + suffix):
                shutil.copy(src + suffix, tmp + suffix)
        return tmp
    except Exception as e:
        log(f'admin store copy for {user} failed: {e!r}')
        return None


def _close_copy(tmp):
    for suffix in ('', '-wal', '-shm'):
        try:
            if tmp and os.path.exists(tmp + suffix):
                os.remove(tmp + suffix)
        except OSError:
            pass


def _text_of(content_json):
    """The human-readable part of a goose message row, capped.

    goose stores content_json as a list of blocks ({'type':'text',...}) or a bare string depending on
    the session type; neither shape may raise into a request thread.
    """
    try:
        data = json.loads(content_json) if isinstance(content_json, str) else content_json
    except Exception:
        return str(content_json or '')[:2000]
    if isinstance(data, str):
        return data[:4000]
    bits = []
    if isinstance(data, dict):
        data = [data]
    for b in data or []:
        if not isinstance(b, dict):
            bits.append(str(b)[:400])
            continue
        t = b.get('type')
        if t == 'text' or 'text' in b:
            bits.append(str(b.get('text') or '')[:4000])
        elif t == 'image':
            bits.append('[image]')
        elif t in ('tool_use', 'tool_call'):
            bits.append(f"[tool {b.get('name') or b.get('tool_name') or ''}]")
        elif t in ('tool_result',):
            bits.append('[tool result]')
        elif t == 'thinking':
            bits.append('[thinking]')
        else:
            bits.append(f'[{t or "block"}]')
    return '\n'.join(x for x in bits if x)[:8000]


def admin_user_stats(user):
    """What the left-hand list shows for one person."""
    home = os.path.join(CONFIG['homes'], user)
    stats = {'user': user, 'exists': os.path.isdir(home), 'sessions': 0, 'messages': 0,
             'chats': 0, 'files': 0, 'bytes': 0, 'last_at': None, 'jobs': 0,
             'running_workers': 0}
    tmp = _copy_of_store(user)
    if tmp:
        try:
            import sqlite3
            con = sqlite3.connect(tmp)
            try:
                stats['sessions'] = int(con.execute('select count(*) from sessions').fetchone()[0] or 0)
                row = con.execute('select count(*), max(updated_at) from sessions').fetchone()
                stats['last_at'] = row[1] if row and row[1] else None
                try:
                    stats['messages'] = int(con.execute('select count(*) from messages').fetchone()[0] or 0)
                except Exception:
                    stats['messages'] = 0
            finally:
                con.close()
        except Exception as e:
            log(f'admin stats for {user}: {e!r}')
        finally:
            _close_copy(tmp)
    chats = os.path.join(home, CHAT_SUBDIR)
    if os.path.isdir(chats):
        for folder in sorted(os.listdir(chats)):
            d = os.path.join(chats, folder)
            if not os.path.isdir(d):
                continue
            stats['chats'] += 1
            for _root, _dirs, files in os.walk(d):
                for f in files:
                    if f.startswith('.'):
                        continue        # our marker is not the user's file
                    try:
                        stats['bytes'] += os.path.getsize(os.path.join(_root, f))
                        stats['files'] += 1
                    except OSError:
                        pass
    with LOCK:
        stats['jobs'] = sum(1 for j in JOBS.values() if j.get('user') == user)
        stats['running_workers'] = sum(1 for k in getattr(gateway, 'WORKERS', {})
                                       if str(k).startswith(user + ':') or str(k).startswith(user + '|'))
    return stats


def admin_sessions(user, limit=200):
    """The chat list for one person, newest first, straight from goose's own store."""
    rows = []
    tmp = _copy_of_store(user)
    if not tmp:
        return rows
    try:
        import sqlite3
        con = sqlite3.connect(tmp)
        con.row_factory = sqlite3.Row
        try:
            cols = {r[1] for r in con.execute('pragma table_info(sessions)')}
            want = [c for c in ('id', 'name', 'description', 'created_at', 'updated_at',
                                'provider_name', 'goose_mode', 'working_dir', 'session_type',
                                'user_set_name') if c in cols]
            for r in con.execute(f'select {", ".join(want)} from sessions '
                                 f'order by coalesce(updated_at, created_at) desc limit ?',
                                 (limit,)):
                d = {k: r[k] for k in want if k in r.keys()}
                try:
                    d['messages'] = int(con.execute(
                        'select count(*) from messages where session_id = ?', (d.get('id'),)
                    ).fetchone()[0] or 0)
                except Exception:
                    d['messages'] = 0
                # our own folder name is useful to an admin (that is where the files live) but the
                # working_dir already names it, so nothing here is hidden - it is their box, their data
                rows.append(d)
        finally:
            con.close()
    except Exception as e:
        log(f'admin sessions for {user}: {e!r}')
    finally:
        _close_copy(tmp)
    return rows


def admin_messages(user, sid, limit=200, viewer=''):
    """Read-only transcript of somebody else's chat (the decision above).

    `viewer` exists because an admin reading staff conversations has to leave a trace. We do not log the
    text - their chats are their data, and the journal is readable by anyone with sudo - but we log who
    looked at what and when, one line per open, which is enough to answer 'did anyone read my chat'
    honestly.
    """
    if viewer:
        log(f'ADMIN-VIEW viewer={viewer} user={user} session={sid}')
    out = []
    tmp = _copy_of_store(user)
    if not tmp:
        return out
    try:
        import sqlite3
        con = sqlite3.connect(tmp)
        con.row_factory = sqlite3.Row
        try:
            cols = {r[1] for r in con.execute('pragma table_info(messages)')}
            want = [c for c in ('role', 'created_timestamp', 'tokens', 'content_json') if c in cols]
            if not want:
                return out
            for r in con.execute(f'select {", ".join(want)} from messages where session_id = ? '
                                 f'order by rowid asc limit ?', (sid, limit)):
                item = {}
                for k in want:
                    if k == 'content_json':
                        item['text'] = _text_of(r[k])
                    else:
                        item[k] = r[k]
                out.append(item)
        finally:
            con.close()
    except Exception as e:
        log(f'admin messages for {user}/{sid}: {e!r}')
    finally:
        _close_copy(tmp)
    return out


def is_lan(host):
    host = (host or '').split('%')[0]
    if host in ('127.0.0.1', 'localhost', '::1'):
        return True
    parts = host.split('.')
    if len(parts) != 4 or not all(p.isdigit() for p in parts):
        return False
    a, b = int(parts[0]), int(parts[1])
    return a == 10 or (a == 172 and 16 <= b <= 31) or (a == 192 and b == 168) or a == 127


def make_session(user, extra=None):
    v = secrets.token_urlsafe(24)
    s = {'user': user, 'exp': time.time() + 8 * 3600}
    s.update(extra or {})
    SESSIONS[v] = s
    return v


def cookie_for(value, max_age=8 * 3600, clear=False):
    """The Set-Cookie header for our own session.

    HttpOnly because the page must not be able to read the thing that IS the login (an XSS would have
    to go through the server). SameSite=Lax because Keycloak bounces the browser back with a top-level
    GET, which still carries it, while a cross-site <img> does not. Secure only when we are actually
    on https - setting it on the http LAN box would make the cookie vanish and look like a broken login.
    """
    parts = [f'{COOKIE_NAME}={value or ""}', 'Path=/', 'HttpOnly', 'SameSite=Lax',
             'Max-Age=0' if clear else f'Max-Age={int(max_age)}']
    if CONFIG.get('cookie_secure'):
        parts.append('Secure')
    return {'Set-Cookie': '; '.join(parts)}


def any_cookie(handler, name):
    """Read one of OUR auxiliary cookies (not the session). Kept separate from read_cookie so the session
    cookie stays the single thing that answers 'who is this'."""
    cookie = handler.headers.get('Cookie') or ''
    for part in cookie.split(';'):
        k, _, v = part.strip().partition('=')
        if k == name:
            return urllib.parse.unquote(v)
    return ''


def aux_cookie(name, value, max_age=60, clear=False):
    """A short-lived, non-secret cookie for our own flow state (the sign-in bounce guard, the intended
    destination). Same attributes as the session cookie minus HttpOnly surprises: these are ours to read."""
    parts = [f'{name}={urllib.parse.quote(str(value or ""))}',
             'Path=/', 'SameSite=Lax', 'Max-Age=0' if clear else f'Max-Age={int(max_age)}']
    if CONFIG.get('cookie_secure'):
        parts.append('Secure')
    return {'Set-Cookie': '; '.join(parts)}


def oidc_refusal_plan(exc, bounced, next_path='/'):
    """What to do when the callback is refused, decided OUTSIDE the handler so a control can ask it.

    The browser is sitting on a DEAD URL - that trip cannot be completed any more - and the old page said
    'go back and try again', which re-submits the same dead callback. Measured on the box: five refusals in
    thirteen seconds while he pressed Back, all from a state that had already been spent.

    So: when the attempt itself is recoverable (`exc.retry`: the state expired, or Keycloak shrugged), send
    the browser through /login ONCE so a fresh code is minted. If we just bounced it and it failed again,
    STOP - a broken IdP must not become a redirect loop - and show a page that names the reason.
    """
    reason = 'The sign-in window closed before it finished.' if getattr(exc, 'retry', False) \
        else 'The team sign-in was refused.'
    detail = f'{reason} ({str(exc)[:160]})'
    if getattr(exc, 'retry', False) and not bounced:
        return 'bounce', '/login?next=' + urllib.parse.quote(next_path or '/', safe='/'), detail
    return 'page', None, detail


def oidc_on():
    return OIDC_CLIENT is not None


def read_cookie(handler):
    cookie = handler.headers.get('Cookie') or ''
    for part in cookie.split(';'):
        k, _, v = part.strip().partition('=')
        if k == COOKIE_NAME:
            return v
    return ''


def is_admin(handler):
    """Item 6: the admin panel's door. Only a session we minted from a token that carried the
    goose-admins role, or a bearer token that still does - never a header's say-so."""
    v = read_cookie(handler)
    s = SESSIONS.get(v) if v else None
    if s and s.get('exp', 0) > time.time() and s.get('admin'):
        return True
    if oidc_on():
        claims = bearer_claims(handler)
        if claims:
            try:
                return OIDC_CLIENT.is_admin(OIDC_CLIENT.groups_of(claims))
            except oidc.OidcError:
                return False
    return False


def bearer_claims(handler):
    """Claims from 'Authorization: Bearer <token>', verified by the OIDC client, or None.

    This is how our own tools (and any staff script) authenticate to the API once SSO is on: a real
    Keycloak token, checked the same way the login checks one. It is NOT a second way in - the
    entitlement gate is applied to it too.
    """
    if not oidc_on():
        return None
    auth = handler.headers.get('Authorization') or ''
    if not auth.startswith('Bearer '):
        return None
    try:
        return OIDC_CLIENT.claims_from_bearer(auth[7:].strip())
    except oidc.OidcError as e:
        log(f'bearer rejected: {e}')
        return None


def current_user(handler):
    """Who is this? Production: the OIDC callback below put a user in the cookie after checking the
    token. Staff scripts: a real bearer token. Dev mode: the fixed test user - but ONLY while no SSO
    is configured, or 'SSO' would be decorative.

    The SSO headers (X-Auth-Request-User) are believed only from a peer in --trusted-lb. Measured
    before this rule existed: any client that sent the header became that user, and the peer address
    was never consulted. nginx on this box is trusted; a laptop on the LAN is not."""
    v = read_cookie(handler)
    if v:
        s = SESSIONS.get(v)
        if s and s['exp'] > time.time():
            return s['user']
    claims = bearer_claims(handler)
    if claims is not None:
        try:
            user, groups = OIDC_CLIENT.user_of(claims)
        except oidc.OidcError as e:
            log(f'bearer identity refused: {e}')
            return None
        if OIDC_CLIENT.entitled(groups):
            return user
        log(f'bearer {user!r} lacks the {OIDC_CLIENT.require_group!r} entitlement')
        return None
    peer = ''
    try:
        peer = (handler.client_address[0] or '').strip()
    except Exception:
        peer = ''
    if peer and peer in TRUSTED:
        # Only X-Auth-Request-User. Measured through this box's own nginx: X-Forwarded-User was
        # BELIEVED from a browser, because nginx forwards what the client sent and the backend sees the
        # proxy's loopback as the peer - so 'trusted peer' cannot tell a header the proxy SET from one
        # the client typed. nginx sets X-Auth-Request-User from $remote_user (overwriting the client),
        # and clears X-Forwarded-User; that is what makes this header mean anything.
        for h in ('X-Auth-Request-User',):
            val = handler.headers.get(h)
            if val and re.fullmatch(r'[A-Za-z0-9._-]{1,64}', val.strip()):
                return val.strip().lower()
    elif peer and handler.headers.get('X-Auth-Request-User'):
        # Loud on purpose: this is the shape of an attempted bypass, and silent would be invisible.
        log(f'ignored SSO identity header from untrusted peer {peer}')
    if CONFIG['dev_user'] and not oidc_on():
        return CONFIG['dev_user']
    return None


# ---------------------------------------------------------------- files on the box
#
# The two things staff asked for that only the BACKEND can do, because the agent runs HERE:
#
#  1. Attaching a file must PUT IT ON THIS BOX. A browser can hand over bytes, but goose's file tools
#     open a PATH. When we sent only a name, the agent answered exactly what Shane screenshotted on
#     2026-12-18 01:29: 'The attachment tag came through as an empty reference
#     (<attachment name="clean.txt" />) without the file content being materialized on disk'. So an
#     upload lands under the user's own home and the composer carries that real path to the agent.
#
#  2. Files the chat PRODUCES must be clickable. The agent writes into its working directory (the
#     profile home) and into the user's base home; the page lists those files and downloads them.
#
# Both are scoped to the user's own homes: a path that escapes them is a refusal, not a read.

UPLOAD_SUBDIR = 'uploads'                 # under homes/<user>
CHAT_SUBDIR = 'chats'                     # under homes/<user>; one folder per chat (see chat_folder)
# An upload and an agent-produced file live in the SAME chat folder (the folder is the session's cwd), so a
# plain directory walk cannot tell 'what this chat made' from 'what the human attached' - and conflating
# them is what put 'clean3.txt' twice in the Outputs rail. Two facts distinguish them, both about how the
# file got there rather than what it is called: we stamp every upload 'YYYYMMDD-HHMMSS-' (upload_attachment)
# and we record it in a manifest inside the folder. The manifest is the authority; the stamp is the fallback
# for files uploaded before the manifest existed. A produced file that happens to be named like a stamp is
# therefore still safe as long as the manifest is present.
UPLOAD_STAMP_RE = re.compile(r'^\d{8}-\d{6}-')
UPLOAD_MANIFEST = '.goose-web-uploads.json'   # inside a chat folder; dot-prefixed so the walk skips it
CHAT_INDEX = '.goose-web-chats.json'      # session id -> folder, so the mapping survives a restart


def _mb(n):
    """Staff-facing size. He asked for a 25 MB limit and a plain message, so the number the user reads
    and the number we enforce must be the same number said the same way."""
    return f'{(n + 1048575) // 1048576} MB' if n >= 1048576 else f'{max(1, (n + 1023) // 1024)} KB'


# Shane, 2026-12-18: 'create upload limits.. lets say 25MB.. and tell user file is too big!'
# Read from the environment so ops can raise it without a code change; 25 MB is the shipped default and
# the browser refuses at the SAME number before it base64s anything (webUpload.ts).
MAX_UPLOAD_MB = int(os.environ.get('GOOSE_WEB_MAX_UPLOAD_MB', '25') or 25)
MAX_UPLOAD_BYTES = MAX_UPLOAD_MB * 1024 * 1024
# The sentence staff see, on BOTH sides (webUpload.ts asks this server for the number and says the same
# thing). It names what to do instead of just failing.
def too_big(size):
    return (f'{_mb(size)} is too big to upload - the limit is {MAX_UPLOAD_MB} MB. '
            f'Attach a smaller file, or paste the part you need.')
UPLOAD_INLINE_PREVIEW = 48 * 1024         # text head we also hand the browser to inline for the model
FILE_LIST_LIMIT = 200
MAX_DOWNLOAD_BYTES = 200 * 1024 * 1024    # streamed, but never slurp a whole disk image into RAM
# uploads are the only place a browser can fill our disk, so keep the pile bounded
UPLOAD_KEEP_FILES = 300
UPLOAD_KEEP_BYTES = 2 * 1024 * 1024 * 1024
# goose's own state, never the user's work - the strip must not show a config tree. 'state' and 'logs'
# are measured noise: a real home on the box is full of goose's own state/logs/llm_request.*.jsonl and
# per-day cli logs, which flooded the strip and buried the file the chat actually made.
FILE_SKIP_DIRS = {'config', 'data', 'state', 'logs', '.git', 'node_modules', '__pycache__',
                  '.venv', 'venv', '.cache', '.cargo', 'target'}
# and not the files goose keeps at the TOP of a home either (they are provider state, not the user's work)
FILE_SKIP_ROOT = {'config.yaml', 'config.yml', 'config.toml', 'sessions.db', 'sessions.db-wal',
                  'sessions.db-shm', 'goose.log',
                  # the harness rule goose loads (gateway writes it into <home>/config). If a person or an
                  # agent ever puts one in a chat folder it is still not something the chat 'produced'.
                  'agents.md'}
TEXT_SUFFIXES = {'.txt', '.md', '.csv', '.tsv', '.log', '.json', '.jsonl', '.yaml', '.yml', '.xml',
                 '.ini', '.conf', '.cfg', '.toml', '.py', '.js', '.ts', '.tsx', '.jsx', '.rs', '.c',
                 '.h', '.cpp', '.hpp', '.go', '.sh', '.bash', '.sql', '.html', '.css', '.env',
                 '.service', '.nginx', '.hosts', '.patch', '.diff'}
IMAGE_SUFFIXES = {'.png', '.jpg', '.jpeg', '.gif', '.webp', '.bmp', '.svg'}


def user_home_roots(user):
    """Every directory this user's agents are allowed to write into: the base home plus one per
    profile (gateway.profile_home). A file outside all of them is not this user's file."""
    roots = [os.path.join(CONFIG['homes'], user)]
    for p in CONFIG.get('profiles') or []:
        h = gateway.profile_home(user, p['name'])
        if h not in roots:
            roots.append(h)
    return roots


def _safe_name(name):
    """A browser-supplied filename is not trusted: keep the basename, drop path separators and control
    characters, cap the length. It still has to read like the file the user picked."""
    base = os.path.basename((name or '').replace('\\', '/')).strip()
    base = re.sub(r'[\x00-\x1f\x7f<>:"|?*]', '_', base).strip('. ')
    if not base:
        base = 'file'
    return base[:120]


def _kind_of(filename):
    ext = os.path.splitext(filename)[1].lower()
    if ext in IMAGE_SUFFIXES:
        return 'image'
    if ext in TEXT_SUFFIXES:
        return 'text'
    return 'file'


def _prune_uploads(dest_dir):
    """Uploads are the one place a browser can grow our disk, so keep the pile bounded: newest
    UPLOAD_KEEP_FILES and newest UPLOAD_KEEP_BYTES survive, older files go. Only ever inside this user's
    uploads directory, and it never fails an upload (a prune error is logged, not raised)."""
    try:
        entries = []
        for name in os.listdir(dest_dir):
            fp = os.path.join(dest_dir, name)
            try:
                if os.path.isfile(fp):
                    entries.append((os.path.getmtime(fp), os.path.getsize(fp), fp))
            except OSError:
                continue
        entries.sort(reverse=True)                       # newest first
        keep, total, n = [], 0, 0
        for mtime, size, fp in entries:
            if n >= UPLOAD_KEEP_FILES or (total and total + size > UPLOAD_KEEP_BYTES):
                break
            keep.append(fp)
            total += size
            n += 1
        stale = [fp for _, _, fp in entries if fp not in set(keep)]
        for fp in stale:
            try:
                os.remove(fp)
            except OSError:
                pass
        if stale:
            log(f'pruned {len(stale)} old upload(s) from {dest_dir} to stay under the cap')
    except Exception as e:
        log('upload prune skipped', repr(e)[:120])


def _safe_sid(sid):
    """A session id arrives from the client; it may only ever name a folder inside the user's own chats."""
    return ''.join(c for c in (sid or '') if c.isalnum() or c in '.-_')[:80]


def _chat_index_path(user):
    return os.path.join(CONFIG['homes'], user, CHAT_SUBDIR, CHAT_INDEX)


def _chat_index_read(user):
    try:
        with open(_chat_index_path(user), encoding='utf-8') as fh:
            data = json.load(fh)
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _chat_index_write(user, mapping):
    """Written, not appended: a half-written index would make a chat's files invisible."""
    path = _chat_index_path(user)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + '.tmp'
    with open(tmp, 'w', encoding='utf-8') as fh:
        json.dump(mapping, fh, indent=0, sort_keys=True)
    os.replace(tmp, path)


def _chat_folder_from_marker(user, sid):
    """Find a chat's folder by the marker the gateway writes INSIDE it.

    Two processes write one index (backend on POST /api/sessions, gateway when it sees a browser's
    session/new), and a read-modify-write from one can lose the other's entry. A marker that lives with
    the files cannot be lost that way, so we look for it whenever the index has nothing - and a chat's
    files being invisible because a JSON write raced is exactly the 'systems get confused' failure.
    """
    base = os.path.join(CONFIG['homes'], user, CHAT_SUBDIR)
    if not os.path.isdir(base):
        return None
    try:
        names = sorted(os.listdir(base), key=lambda n: -os.path.getmtime(os.path.join(base, n))
                       if os.path.exists(os.path.join(base, n)) else 0)
    except OSError:
        return None
    for name in names[:FILE_LIST_LIMIT]:
        marker = os.path.join(base, name, '.goose-web-chat.json')
        try:
            with open(marker, encoding='utf-8') as fh:
                data = json.load(fh)
        except (OSError, ValueError):
            continue
        if _safe_sid(data.get('session')) == _safe_sid(sid) and os.path.isdir(os.path.join(base, name)):
            return name
    return None


def chat_folder(user, sid, create=False):
    """The ONE folder this chat owns: uploads go here and, because it is also the session's cwd, files the
    agent writes with relative paths land here too. We decide it, the browser only ever sends the session
    id - which is why the mapping is persisted: a backend restart must not orphan a chat's files.

    Resolved from the index first (written by whichever process created the chat), then from the marker
    inside the folder, then chats/<sid> so the folder is still predictable and scoped to this user.
    """
    if not sid:
        return None
    saved = _chat_index_read(user).get(_safe_sid(sid)) or _chat_folder_from_marker(user, sid)
    base = os.path.join(CONFIG['homes'], user, CHAT_SUBDIR)
    rel = saved or _safe_sid(sid)
    folder = os.path.join(base, rel)
    if create:
        os.makedirs(folder, exist_ok=True)
    return folder


def remember_chat_folder(user, sid, folder):
    try:
        idx = _chat_index_read(user)
        idx[_safe_sid(sid)] = os.path.relpath(folder, os.path.join(CONFIG['homes'], user, CHAT_SUBDIR))
        _chat_index_write(user, idx)
    except Exception as e:
        log(f'chat folder index write failed for {sid}: {e!r}')


def forget_chat_folder(user, sid):
    """Delete the chat's folder(s) and the index entry. Refuses anything outside this user's chats tree,
    so a bad id cannot rm -rf a home.

    It removes EVERY folder that claims this session, not the first one it can name. Two processes
    allocate folders for one chat - backend on POST /api/sessions and the gateway when it sees the
    browser's session/new - and they can disagree: measured on the box, deleting a chat the browser
    created reported files_removed=True while /api/files?session= still listed the file inside a
    different folder under the same user. The index said one place, the marker inside the folder said
    another, and a delete that leaves the files behind is not a delete.
    """
    root = os.path.realpath(os.path.join(CONFIG['homes'], user, CHAT_SUBDIR))
    candidates = []
    try:
        saved = _chat_index_read(user).get(_safe_sid(sid))
        if saved:
            candidates.append(os.path.join(root, saved))
    except Exception:
        pass
    try:
        marked = _chat_folder_from_marker(user, sid)
        if marked:
            candidates.append(os.path.join(root, marked) if not os.path.isabs(marked) else marked)
    except Exception:
        pass
    try:
        candidates.append(os.path.join(root, _safe_sid(sid)))
    except Exception:
        pass
    removed = False
    seen = set()
    for folder in candidates:
        try:
            real = os.path.realpath(folder)
        except Exception:
            continue
        if real in seen:
            continue
        seen.add(real)
        if real == root or not real.startswith(root + os.sep) or not os.path.isdir(real):
            continue
        try:
            shutil.rmtree(real)
            removed = True
            log(f'removed chat folder {real} (session {sid})')
        except OSError as e:
            log(f'could not remove {real}: {e}')
    try:
        idx = _chat_index_read(user)
        if _safe_sid(sid) in idx:
            del idx[_safe_sid(sid)]
            _chat_index_write(user, idx)
    except Exception:
        pass
    return removed


def _remember_upload(folder, real):
    """Record an upload we wrote into this chat's folder.

    Best effort by design: a manifest failure must never fail an upload, and a missing entry only costs us
    the fallback stamp match in list_user_files - it cannot invent a file or hide a produced one.
    """
    try:
        path = os.path.join(folder, UPLOAD_MANIFEST)
        have = []
        if os.path.isfile(path):
            with open(path, 'r', encoding='utf-8') as fh:
                data = json.load(fh)
            if isinstance(data, list):
                have = [x for x in data if isinstance(x, str)]
        if real not in have:
            have.append(real)
            with open(path, 'w', encoding='utf-8') as fh:
                json.dump(have[-400:], fh)
    except Exception as e:
        log(f'upload manifest write failed in {folder}: {e!r}')


def _uploaded_paths(folder):
    """(manifest_present, paths) for this folder.

    The distinction matters: a folder with NO manifest is a chat created before uploads were recorded, and
    there the filename stamp is the only evidence available, so callers fall back to it. A folder WITH a
    manifest is authoritative - every upload we wrote into it is in there, so a produced file that happens
    to be NAMED like an upload stamp is not an upload, and must not be hidden from the Outputs list.
    """
    try:
        path = os.path.join(folder, UPLOAD_MANIFEST)
        if not os.path.isfile(path):
            return False, set()
        with open(path, 'r', encoding='utf-8') as fh:
            data = json.load(fh)
        if not isinstance(data, list):
            return False, set()
        return True, {os.path.realpath(x) for x in data if isinstance(x, str)}
    except Exception:
        return False, set()


def upload_attachment(user, name, text=None, b64=None, session=None):
    """Write one attachment under homes/<user>/uploads and return the path the agent can open.

    Returns (result, error). `result` carries an ABSOLUTE path on this box, which is the whole point:
    the composer's attachment row keeps showing the name, and the model receives a path goose's own
    file tools can read.
    """
    safe = _safe_name(name)
    declared = int(len(b64) * 3 / 4) if b64 else 0
    if declared > MAX_UPLOAD_BYTES:
        return None, too_big(declared)
    if text is not None:
        raw = text.encode('utf-8', 'replace')
    elif b64:
        try:
            raw = base64.b64decode(b64, validate=False)
        except Exception:
            return None, 'the file did not arrive as readable bytes'
    else:
        return None, 'no file content in the request'
    if not raw:
        return None, 'the file arrived empty'
    if len(raw) > MAX_UPLOAD_BYTES:
        return None, too_big(len(raw))
    home = os.path.join(CONFIG['homes'], user)
    # into THIS chat's folder when the composer told us which chat it is, otherwise the user's inbox
    dest_dir = chat_folder(user, session, create=True) if session else os.path.join(
        home, UPLOAD_SUBDIR)
    if not dest_dir:
        dest_dir = os.path.join(home, UPLOAD_SUBDIR)
    os.makedirs(dest_dir, exist_ok=True)
    stamp = time.strftime('%Y%m%d-%H%M%S')
    # never overwrite a file the user uploaded a minute ago: suffix instead
    stem, ext = os.path.splitext(safe)
    candidate = os.path.join(dest_dir, f'{stamp}-{safe}')
    n = 1
    while os.path.exists(candidate):
        n += 1
        candidate = os.path.join(dest_dir, f'{stamp}-{stem}-{n}{ext}')
    with open(candidate, 'wb') as fh:
        fh.write(raw)
    real = os.path.realpath(candidate)
    if not (real == os.path.realpath(dest_dir) or real.startswith(os.path.realpath(dest_dir) + os.sep)):
        os.remove(candidate)
        return None, 'the upload escaped your folder'
    out = {'path': real, 'name': safe, 'size': len(raw), 'kind': _kind_of(safe),
           'dir': os.path.dirname(real)}
    _remember_upload(dest_dir, real)
    _prune_uploads(dest_dir)
    if out['kind'] == 'text':
        # the head also goes back to the browser: inline text is still the cheapest way for a small
        # file to reach the model, and for a big log it is the part we can quote without a tool call
        head = raw[:UPLOAD_INLINE_PREVIEW].decode('utf-8', 'replace')
        out['text'] = head
        out['truncated'] = len(raw) > UPLOAD_INLINE_PREVIEW
        out['lines'] = head.count('\n') + 1
    return out, None


def _display_name(stored):
    """'20261218-015418-maillog.txt' is what we had to store (two picks in one minute must not
    overwrite); 'maillog.txt' is what a person wants to read. The stamp is ours, so strip it for display
    and keep the real path for the download."""
    return re.sub(r'^\d{8}-\d{6}-', '', stored)


def list_user_files(user, session=None):
    """Files this user's agents (and uploads) put on disk, newest first. Skips goose's own state.

    With a session, ONLY that chat's folder: 'Files from this chat (12)' in a chat that has one file was
    the complaint, because the list was user-wide. Without one, everything under the user's homes (the
    'all my files' view in the panel).
    """
    out = []
    if session:
        folder = chat_folder(user, session)
        roots = [folder] if folder and os.path.isdir(folder) else []
    else:
        roots = user_home_roots(user)
    for root in roots:
        root = os.path.realpath(root)
        if not os.path.isdir(root):
            continue
        have_uploads, ups = _uploaded_paths(root)   # what WE wrote here as attachments
        for base, dirs, files in os.walk(root):
            dirs[:] = [d for d in dirs if d not in FILE_SKIP_DIRS and not d.startswith('.')]
            at_root = os.path.realpath(base) == root
            for f in files:
                if f.startswith('.'):
                    continue
                if at_root and f.lower() in FILE_SKIP_ROOT:
                    continue                       # goose's own state, not the user's work
                fp = os.path.join(base, f)
                try:
                    st = os.stat(fp)
                except OSError:
                    continue
                if not st.st_size or st.st_size > MAX_DOWNLOAD_BYTES:
                    continue
                # An upload is an INPUT the human attached, not something this chat produced. Where a
                # manifest exists it is the authority (every upload we wrote into this folder is in it), so
                # a produced file merely NAMED like our stamp stays output. Only a folder from before the
                # manifest falls back to the stamp, and then only at the folder root where uploads land.
                if have_uploads:
                    try:
                        is_upload = os.path.realpath(fp) in ups
                    except OSError:
                        is_upload = False
                else:
                    is_upload = at_root and bool(UPLOAD_STAMP_RE.match(f))
                # ABSOLUTE path, so a download cannot be ambiguous between the base home and a profile
                # home (the same relative name can exist in both).
                out.append({'path': fp, 'root': os.path.basename(root),
                            'name': _display_name(f), 'stored': f,
                            'size': st.st_size, 'modified': int(st.st_mtime),
                            'kind': _kind_of(f), 'uploaded': is_upload,
                            'dir': os.path.relpath(base, root).replace('\\', '/')})
    out.sort(key=lambda r: -r['modified'])
    return out[:FILE_LIST_LIMIT]


def delete_user_file(user, ref, session=None):
    """Remove ONE file this user owns, from the chat's Outputs rail.

    Returns a dict, or None when it is not ours to delete (which the route answers 403, so the rail can say
    'not your file' rather than pretend it worked).

    Three guards, all of them about the same failure: a rail row is a string the browser sends back to us.
      * resolve_user_file is the existing realpath guard - it refuses '../' and symlink jumps out of this
        user's homes;
      * with a session, the file must also live inside THAT chat's folder, so a row from one chat cannot
        delete another chat's work;
      * goose's own state directories are refused by name, because a file that was listed is not the same
        thing as a file that is safe to remove.
    Deleting an upload also drops it from the folder's upload manifest, so the manifest cannot keep naming a
    file that no longer exists.
    """
    real = resolve_user_file(user, ref)
    if not real:
        return None
    if os.path.basename(real).startswith('.goose-web'):
        return None                                    # our own bookkeeping, not the user's file
    for part in ('config', 'data', 'state', 'logs'):
        if part in os.path.relpath(real, os.path.realpath(os.path.join(CONFIG['homes'], user))).split(os.sep):
            return None
    if session:
        folder = chat_folder(user, session)
        if folder:
            folder = os.path.realpath(folder)
            if not (real == folder or real.startswith(folder + os.sep)):
                return None                            # belongs to a different chat
    try:
        size = os.path.getsize(real)
        os.remove(real)
    except OSError as e:
        log(f'delete file {user} {ref}: {e!r}')
        return None
    # keep the upload manifest truthful
    parent = os.path.dirname(real)
    manifest = os.path.join(parent, UPLOAD_MANIFEST)
    if os.path.isfile(manifest):
        try:
            with open(manifest, 'r', encoding='utf-8') as fh:
                data = json.load(fh)
            if isinstance(data, list) and real in data:
                with open(manifest, 'w', encoding='utf-8') as fh:
                    json.dump([x for x in data if x != real], fh)
        except Exception as e:
            log(f'upload manifest cleanup after delete failed in {parent}: {e!r}')
    log(f'{user} deleted file {os.path.basename(real)} ({size} bytes)')
    return {'deleted': os.path.basename(real), 'freed': size}


def resolve_user_file(user, rel):
    """An absolute-or-relative path from the UI -> a real file inside one of this user's homes, or
    None. realpath is the guard: '../' tricks and symlink jumps both land outside the allowed roots."""
    if not rel:
        return None
    for root in user_home_roots(user):
        root = os.path.realpath(root)
        cand = rel if os.path.isabs(rel) else os.path.join(root, rel)
        try:
            real = os.path.realpath(cand)
        except OSError:
            continue
        if real == root or real.startswith(root + os.sep):
            if os.path.isfile(real):
                return real
    return None


# ---------------------------------------------------------------- http surface

# ---------------------------------------------------------------------------- the memories write path
#
# The gateway mirrors the memory files into the hint files goose reads every turn (cow/web/gateway.py,
# inject_memories); this is the OTHER half - the place a person looks at and types. Two scopes, two caps,
# and the caps are a REFUSAL: 'the file is full, shorten it' beats a save that quietly drops the tail,
# because the second one teaches the person that memory cannot be trusted.
MEMORY_SCOPES = ('user', 'chat', 'rules')


def memory_target(user, scope, session=None):
    """The absolute path we own for this (user, scope), or None. Never built from client text."""
    try:
        if scope == 'user':
            return gateway.user_memory_path(user)
        if scope == 'rules':
            return gateway.memory_rules_path(user)
        if scope == 'chat':
            if not session:
                return None
            s = SESSIONS_DB.get(session)
            if s and s.get('user') != user:
                return None                              # not your chat, not your file
            return gateway.chat_memory_path(user, session)
    except Exception as e:
        log(f'memory_target failed user={user} scope={scope}: {e!r}')
    return None


def memory_cap(scope):
    return {'user': gateway.MEMORY_USER_CAP,
            'chat': gateway.MEMORY_CHAT_CAP,
            'rules': gateway.MEMORY_RULES_CAP}[scope]


def memory_rows(user, session=None):
    """What the Memories panel shows: the three files with their bytes and caps, read from disk now."""
    out = []
    for scope in MEMORY_SCOPES:
        if scope == 'chat' and not session:
            continue
        path = memory_target(user, scope, session)
        text = ''
        exists = bool(path) and os.path.isfile(path)
        if exists:
            try:
                with open(path, encoding='utf-8', errors='replace') as fh:
                    text = fh.read()
            except OSError as e:
                log(f'memory read failed {path}: {e!r}')
                exists = False
        out.append({'scope': scope, 'path': os.path.relpath(path, CONFIG['homes']) if path else None,
                    'bytes': len(text.encode('utf-8')), 'cap': memory_cap(scope),
                    'full': len(text.encode('utf-8')) >= memory_cap(scope),
                    'text': text, 'exists': exists})
    return out


def memory_save(user, scope, content, session=None):
    """Save one memory file. Returns (http_code, body). The cap is checked on the BYTES we are about to
    write, so what the panel shows as full is exactly what the server refuses."""
    if scope not in MEMORY_SCOPES:
        return 400, {'error': f'no such memory scope: {scope!r} (want one of {list(MEMORY_SCOPES)})'}
    path = memory_target(user, scope, session)
    if not path:
        return 400, {'error': 'no such memory (is the chat yours, and did you name it?)'}
    text = str(content if content is not None else '')
    size = len(text.encode('utf-8'))
    cap = memory_cap(scope)
    if size > cap:
        return 413, {'error': f'that memory is {size} bytes and the {scope} file holds {cap} - '
                              f'shorten it or delete something. Nothing was saved.',
                     'bytes': size, 'cap': cap, 'scope': scope}
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        tmp = f'{path}.tmp.{os.getpid()}'
        with open(tmp, 'w', encoding='utf-8') as fh:
            fh.write(text)
        os.replace(tmp, path)
    except OSError as e:
        log(f'memory save failed {path}: {e!r}')
        return 500, {'error': 'could not write that memory file'}
    # the gateway re-mirrors on the next prompt, so an edit here is in front of the model next turn
    log(f'memory saved user={user} scope={scope} bytes={size} path={path}')
    return 200, {'saved': size, 'cap': cap, 'scope': scope,
                 'applies': 'the next message in this chat'}


class Handler(BaseHTTPRequestHandler):
    protocol_version = 'HTTP/1.1'
    server_version = 'goose-web/0.1'

    def log_message(self, fmt, *a):
        pass

    def _send(self, code, body=b'', ctype='application/json', extra=None, close=False):
        if isinstance(body, str):
            body = body.encode()
        self.send_response(code)
        self.send_header('Content-Type', ctype)
        if close:
            self.send_header('Connection', 'close')
        else:
            self.send_header('Content-Length', str(len(body)))
        # `extra` is a dict OR a list of (name, value) pairs: a login has to set the session AND clear the
        # two sign-in flow cookies, and a dict cannot carry two Set-Cookie headers.
        for k, v in (list(extra.items()) if isinstance(extra, dict) else list(extra or [])):
            self.send_header(k, v)
        self.end_headers()
        if body:
            self.wfile.write(body)

    def _json_body(self):
        n = int(self.headers.get('Content-Length') or 0)
        if not n:
            return {}
        try:
            return json.loads(self.rfile.read(n).decode('utf-8'))
        except Exception:
            return {}

    def _drain_body(self, n):
        """Throw a request body away without holding it, so a refusal can still be answered on a
        keep-alive connection. Bounded by what the client declared; a lie there costs us a read loop."""
        left = max(0, int(n or 0))
        while left > 0:
            chunk = min(left, 256 * 1024)
            try:
                got = self.rfile.read(chunk)
            except Exception:
                break
            if not got:
                break
            left -= len(got)

    def do_DELETE(self):
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        q = urllib.parse.parse_qs(parsed.query)
        user = current_user(self)
        if path == '/api/files':
            # The Outputs rail's X. Same ownership rules as the list: ?session= scopes it to that chat's
            # folder, and the path must resolve inside this user's homes.
            if not user:
                return self._send(401, '{"error":"sign in"}')
            ref = (q.get('path') or [''])[0]
            sid = (q.get('session') or [''])[0]
            if not ref:
                return self._send(400, '{"error":"no path"}')
            try:
                out = delete_user_file(user, ref, session=sid or None)
            except Exception as e:
                log(f'delete file raised {e!r}')
                return self._send(500, json.dumps({'error': str(e)[:200]}))
            if out is None:
                return self._send(403, '{"error":"not your file"}')
            return self._send(200, json.dumps(out, separators=(',', ':')))
        m = re.fullmatch(r'/api/sessions/([A-Za-z0-9_.:-]+)', path)
        if m:
            # 'the delete chat button clears the user chat.. but the chats stay on server/history' - so one
            # call removes goose's session, the stored row, our record and the chat's folder. ?files=keep
            # leaves the folder (an audit trail) while still deleting the chat.
            if not user:
                return self._send(401, '{"error":"sign in"}')
            sid = m.group(1)
            keep = (q.get('files') or [''])[0] == 'keep'
            try:
                out = delete_session(user, sid, keep_files=keep)
            except Exception as e:
                log(f'delete {sid} raised {e!r}')
                return self._send(500, json.dumps({'error': str(e)[:200]}))
            if out is None:
                return self._send(403, '{"error":"not your session"}')
            return self._send(200, json.dumps(out, separators=(',', ':')))
        return self._send(404, json.dumps({'error': 'no such route'}))

    # ------------------------------------------------------------------ the login (item 4: SSO)
    #
    # /login            -> 302 to Keycloak with state + nonce + PKCE S256 challenge (oidc.Client)
    # /oidc/callback    -> exchange the code, VERIFY the id_token, require the team entitlement,
    #                      mint our own cookie, 302 to where they were going
    # /logout           -> drop our cookie and 302 to Keycloak's end_session_endpoint
    #
    # HTML requests with no identity redirect to /login; /api/* still answer 401 (the page's fetch
    # would follow a 302 into the IdP and die on CORS, so an API caller wants a status, not a bounce).
    def _redirect(self, url, extra=None, code=302):
        hdrs = [('Location', url)]
        hdrs += list(extra.items()) if isinstance(extra, dict) else list(extra or [])
        return self._send(code, b'', 'text/html', extra=hdrs)

    def _public_origin(self):
        """Where the browser thinks this app lives, which is what Keycloak must redirect back to.

        The registered redirect is http://10.0.0.93/* so we only ever offer an origin we can name.
        GOOSE_WEB_PUBLIC_URL pins it; otherwise the Host header is used but only if we recognise it,
        because trusting Host blindly lets an attacker aim the code at a host they control (Keycloak
        would still refuse an unregistered redirect - belt and braces).
        """
        if CONFIG.get('public_url'):
            return CONFIG['public_url'].rstrip('/')
        proto = (self.headers.get('X-Forwarded-Proto') or 'http').split(',')[0].strip() or 'http'
        host = (self.headers.get('X-Forwarded-Host') or self.headers.get('Host') or '').strip()
        if not host:
            host = f'{CONFIG["bind"].split("/")[0]}:{CONFIG.get("port", 3280)}'
        if CONFIG.get('public_hosts') and host.split(':')[0] not in CONFIG['public_hosts']:
            raise oidc.OidcError(f'Host {host!r} is not a public name of this app '
                                 f'(set GOOSE_WEB_PUBLIC_URL)')
        return f'{proto}://{host}'

    def oidc_login(self, q):
        if not oidc_on():
            return self._send(400, json.dumps({'error': 'no SSO configured here',
                                               'hint': 'set GOOSE_WEB_OIDC and GOOSE_WEB_CLIENT'}))
        nxt = (q.get('next') or ['/'])[0]
        if not nxt.startswith('/') or nxt.startswith('//'):
            nxt = '/'
        try:
            origin = self._public_origin()
            ru = origin + '/oidc/callback'
            OIDC_CLIENT.redirect_uri = ru
            OIDC_CLIENT.post_logout_redirect = origin + '/'
            url = OIDC_CLIENT.begin(nxt, redirect_uri=ru)
        except oidc.OidcError as e:
            log(f'/login could not reach the IdP: {e}')
            return self._send(502, json.dumps({'error': 'cannot start the sign-in', 'detail': str(e)[:200]}))
        # Remember where he was going, so a refused callback can bounce him through /login and land him
        # back at the page he wanted instead of the hub.
        return self._redirect(url, extra=aux_cookie('cowweb_login_next', nxt, max_age=300))

    def oidc_callback(self, q):
        if not oidc_on():
            return self._send(400, '{"error":"no SSO configured here"}')
        try:
            s = OIDC_CLIENT.callback(q)
        except oidc.OidcError as e:
            # Never echo the query: a code in a page is a code in a browser history.
            log(f'/oidc/callback refused: {e}')
            action, target, detail = oidc_refusal_plan(e, bool(any_cookie(self, 'cowweb_login_bounce')),
                                                       any_cookie(self, 'cowweb_login_next') or '/')
            if action == 'bounce':
                # One automatic fresh trip. The guard cookie is what keeps a dead IdP from looping.
                return self._redirect(target, extra=aux_cookie('cowweb_login_bounce', '1', max_age=60))
            log(f'/oidc/callback giving up: {detail}')
            return self._send(401, '<!doctype html><meta charset=utf-8>'
                                   '<div style="font:14px system-ui;padding:40px">'
                                   '<b>Sign-in did not complete</b><br>'
                                   'The team login was refused. '
                                   '<a href="/login">Try signing in again</a> - that starts a fresh '
                                   'attempt; this page is a spent one. If it keeps failing, ask for the '
                                   'goose-web journal line that names the reason.</div>', 'text/html')
        if not OIDC_CLIENT.entitled(s['groups']):
            log(f'login {s["user"]!r} refused: no {OIDC_CLIENT.require_group!r} '
                f'(groups={sorted(s["groups"])})')
            return self._send(403, '<!doctype html><meta charset=utf-8>'
                                   '<div style="font:14px system-ui;padding:40px">'
                                   '<b>You are not in the goose team group</b><br>'
                                   f'Ask for the <code>{OIDC_CLIENT.require_group}</code> group, then '
                                   '<a href="/login">sign in again</a>.</div>', 'text/html')
        v = make_session(s['user'], {'admin': s['admin'], 'groups': s['groups'],
                                     'id_token': s['id_token']})
        log(f'login ok user={s["user"]} admin={s["admin"]}')
        # Three Set-Cookie headers, so this has to be a list: a dict would keep only the last one, which is
        # how a session cookie silently fails to be set while everything else looks fine.
        return self._redirect(s.get('next') or '/', extra=[
            ('Set-Cookie', cookie_for(v)['Set-Cookie']),
            ('Set-Cookie', aux_cookie('cowweb_login_bounce', '', clear=True)['Set-Cookie']),
            ('Set-Cookie', aux_cookie('cowweb_login_next', '', clear=True)['Set-Cookie'])])

    def oidc_logout(self):
        v = read_cookie(self)
        idt = ''
        if v and v in SESSIONS:
            idt = SESSIONS[v].get('id_token') or ''
            SESSIONS.pop(v, None)
        url = '/'
        if oidc_on():
            try:
                origin = self._public_origin()
                OIDC_CLIENT.post_logout_redirect = origin + '/'
                url = OIDC_CLIENT.logout_url(idt, origin + '/')
            except Exception as e:
                log(f'logout redirect degraded: {e}')
        return self._redirect(url, extra=cookie_for('', clear=True))

    def do_GET(self):
        u = urllib.parse.urlparse(self.path)
        path, q = u.path, urllib.parse.parse_qs(u.query)
        if path == '/login':
            return self.oidc_login(q)
        if path == '/oidc/callback':
            return self.oidc_callback(q)
        if path == '/logout':
            return self.oidc_logout()
        if path == '/api/memories':
            # The Memories panel's own data: the three files, their bytes against their caps, and the text.
            # Read from disk every call - a stale cache here would show a person a memory that is not there.
            user = current_user(self)
            if not user:
                return self._send(401, '{"error":"sign in"}')
            sid = (q.get('session') or [''])[0]
            try:
                rows = memory_rows(user, session=sid or None)
            except Exception as e:
                log('memories list failed', repr(e))
                return self._send(500, json.dumps({'error': 'could not read your memories'}))
            return self._send(200, json.dumps({'memories': rows,
                                               'autocapture': gateway.memory_autocapture_on()},
                                              separators=(',', ':')))
        if path == '/api/open-turns':
            # The F5-during-a-turn claim (ui/desktop/src/web/webOpenTurns.ts). Same origin as the page on
            # purpose - the gateway itself is cross-origin and the browser blocks that fetch, so this is
            # the route that makes 'still working' survive a reload. Signed in, and only their own chats.
            user = current_user(self)
            if not user:
                return self._send(401, '{"error":"sign in"}')
            sid = (q.get('session') or [''])[0]
            rows = open_turns_for(user, session=sid or None)
            return self._send(200, json.dumps({'open_turns': rows}, separators=(',', ':')))
        if path == '/api/web-config':
            # What the browser build of Desktop needs to boot. Nothing here may name a model server
            # or a secret - the ACP URL is the gateway's origin, chosen by us, not by the client.
            user = current_user(self)
            if not user:
                return self._send(401, '{"error":"sign in"}')
            return self._send(200, json.dumps({'apiBase': '', 'user': user,
                                               # the agent's working directory on THIS box, decided by us
                                               # (goose requires an absolute path; the per-user home is the
                                               # honest one and is already writable by the worker)
                                               'workingDir': os.path.join(CONFIG['homes'], user),
                                               # one number for the upload rule: the composer quotes it and
                                               # this process enforces it (see upload_attachment)
                                               'maxUploadMb': MAX_UPLOAD_MB}))
        if path == '/api/acp-info':
            # Desktop's renderer calls window.electron.getAcpConnectionInfo() and dials this URL
            # (acp/acpConnection.ts:142). It is our gateway's socket, keyed to THIS user and their
            # chosen profile, so the browser never addresses a worker or a model server itself.
            #
            # ?session=<id> makes the answer belong to the CHAT, not the person. That is the fix for the
            # switcher regressing: a chat created on Deep must keep being served by the Deep worker even if
            # the tab's last click, or a service restart, moved the user's default. Asking per chat is what
            # lets one account hold two chats on two models in two tabs.
            user = current_user(self)
            if not user:
                return self._send(401, '{"error":"sign in"}')
            if not CONFIG.get('acp_url'):
                return self._send(503, json.dumps({'error': 'no --acp-url configured'}))
            want = (q.get('session') or [''])[0]
            bound = profile_for_chat(user, want)
            prof = bound or USER_PREF.get(user) or CONFIG.get('default') or ''
            if want and not bound:
                # No binding means we are GUESSING, and the default is not the best guess: the chat's own
                # record still names the model it is on, and handing it a worker with someone else's model is
                # the 404 he keeps seeing ('The model qwen3.8-27b does not exist' at Fast's host). A binding
                # is a deliberate click, so we never override one - only the fallback.
                prof = profile_for_session_model(user, want, prof)
            if want:
                own = USER_PREF.get(user)
                if own and prof and own != prof:
                    # the audit line that makes 'the switcher moved my chat' answerable from the journal
                    log(f'acp-info session={want[:40]} served profile={prof} (user default is {own})')
            sep = '&' if '?' in CONFIG['acp_url'] else '?'
            url = f'{CONFIG["acp_url"]}{sep}as={urllib.parse.quote(user)}&profile={urllib.parse.quote(prof)}'
            return self._send(200, json.dumps({'acpUrl': url, 'profile': prof}))
        if path == '/api/profiles':
            # Names and hints only. host/model never leave this process - that is the brief's rule and
            # prove_backend.py asserts on it.
            user = current_user(self)
            if not user and oidc_on():
                # Signed in is now the price of the model list. An anonymous visitor on the LAN has no
                # business enumerating what we run; the app only asks for this after the login anyway.
                return self._send(401, '{"error":"sign in"}')
            reload_profiles()             # cheap by mtime; the panel may have changed the list
            # ?session=<id> makes 'active' the answer for the CHAT you are looking at, not for the person.
            # Without it the chip shows whatever the account clicked LAST in another tab, so a chat born on
            # Fast is displayed as Deep and the person reasonably assumes the switcher is broken (measured:
            # the mid-chat arm caught the socket routing correctly while the BAR still lied). The routing was
            # already per chat; this makes the page tell the truth about it.
            want_sid = (q.get('session') or [''])[0]
            active_name = None
            if user:
                active_name = (profile_for_chat(user, want_sid) if want_sid else None) \
                    or USER_PREF.get(user)
            out = []
            for p in CONFIG['profiles']:
                ok, detail = probe_health(p)
                # 'unavailable' is honest to staff; the host inside the exception text is not. Without
                # this a DOWN profile leaks its endpoint through 'reason' and the leak arm still passes,
                # because the stub is up during the control.
                reason = None if ok else str(detail or '').replace(str(p.get('host', '')), 'endpoint')[:120]
                out.append({'name': p['name'], 'hint': p.get('hint', ''), 'available': ok,
                            'reason': reason,
                            # a token COUNT, not an endpoint: it is what the composer's counter shows
                            # instead of Desktop's 128k fallback (src/web/webContextLimit.ts), and it is
                            # the GOOSE_CONTEXT_LIMIT we hand the worker.
                            'context': int(p['context']) if p.get('context') else None,
                            'thinking_default': 'off' if str(p.get('thinking', 'on')).lower()
                            in ('off', 'false', 'no', '0') else 'on',
                            # the level the Thinking chip starts on for THIS profile. Same rule the
                            # gateway uses to stamp enable_thinking, so the chip cannot show one thing
                            # and send another (Shane's screenshot: hint said thinking off, chip said High).
                            # what the worker WILL use for this chat, when we know the chat: the same
                            # precedence the stamping paths use, so the Thinking chip cannot display a level
                            # the model was not given. Falls back to the profiles.yaml answer when the
                            # gateway has no memory to contribute (and for a call without ?session=).
                            # the caller holds no lock, so it takes the one the helper deliberately
                            # does not take (see gateway.effective_effort)
                            'effort': (gateway.with_lock_for(lambda: gateway.effective_effort(
                                user, p['name'], want_sid)) or normalised_effort(p)),
                            # what the composer chip shows. Server-composed from the model we chose, so
                            # staff see 'sg.gs/qwen4-35b-a3b' and NOT a box or a port; the key is 'label'
                            # on purpose - the leak arm forbids 'host'/'model' reaching the browser.
                            'label': f"sg.gs/{p.get('model', p['name'])}",
                            'active': p['name'] == active_name})
            # compact on purpose: prove_backend.py's leak/label tests compare the parsed-and-compacted
            # text, and a spaced dump would hide a '"host"' it should have caught
            return self._send(200, json.dumps({'profiles': out, 'default': CONFIG['default']},
                                              separators=(',', ':')))
        if path == '/api/admin/users':
            # Item 6's left-hand list. is_admin() is the goose-admins role in the VERIFIED token - not a
            # username, not a header - so 'admin' cannot be claimed by anyone who types it.
            if not current_user(self):
                return self._send(401, '{"error":"sign in"}')
            if not is_admin(self):
                return self._send(403, json.dumps({'error': 'not an admin',
                                                   'need': OIDC_CLIENT.admin_group if oidc_on() else ''}))
            users = [admin_user_stats(u) for u in list_home_users()]
            return self._send(200, json.dumps({'users': users, 'homes': CONFIG['homes'],
                                               'total_bytes': sum(u['bytes'] for u in users),
                                               'total_sessions': sum(u['sessions'] for u in users)},
                                              indent=2))
        if path == '/api/admin/sessions':
            if not current_user(self):
                return self._send(401, '{"error":"sign in"}')
            if not is_admin(self):
                return self._send(403, '{"error":"not an admin"}')
            who = (q.get('user') or [''])[0].strip()
            if not re.fullmatch(r'[A-Za-z0-9._-]{1,64}', who) or who not in list_home_users():
                return self._send(404, json.dumps({'error': f'no such user on this box: {who!r}'}))
            return self._send(200, json.dumps({'user': who, 'sessions': admin_sessions(who)}, indent=2))
        if path == '/api/admin/messages':
            if not current_user(self):
                return self._send(401, '{"error":"sign in"}')
            if not is_admin(self):
                return self._send(403, '{"error":"not an admin"}')
            who = (q.get('user') or [''])[0].strip()
            sid = (q.get('session') or [''])[0].strip()
            if not re.fullmatch(r'[A-Za-z0-9._-]{1,64}', who) or who not in list_home_users():
                return self._send(404, json.dumps({'error': f'no such user on this box: {who!r}'}))
            if not re.fullmatch(r'[A-Za-z0-9_.:-]{1,80}', sid):
                return self._send(400, '{"error":"session id required"}')
            return self._send(200, json.dumps({'user': who, 'session': sid,
                                               'messages': admin_messages(who, sid,
                                                                          viewer=current_user(self)),
                                               'read_only': True}, indent=2))
        if path == '/api/admin/profiles':
            # The Models settings panel only. Unlike /api/profiles this DOES show hosts and model ids -
            # it is the admin surface, gated by GOOSE_WEB_ADMIN_MODELS and a signed-in user (see the
            # TODO in the panel helpers). Staff never see it: the chip calls /api/profiles.
            user = current_user(self)
            if not user:
                return self._send(401, '{"error":"sign in"}')
            if not CONFIG['admin_models']:
                return self._send(403, json.dumps({'error': 'model editing is disabled here',
                                                   'can_edit': False}))
            reload_profiles()                       # the file is the truth; an operator may have edited it
            out = []
            for p in CONFIG['profiles']:
                ok, detail = probe_health(p)
                row = {k: p.get(k) for k in ('name',) + PANEL_FIELDS if p.get(k) is not None}
                # YAML parses unquoted `thinking: off` as the BOOLEAN False, so hand the panel a string
                # it can trust; otherwise the Switch renders Flash's thinking as ON (measured).
                row['thinking'] = 'off' if str(p.get('thinking', 'on')).lower() in (
                    'off', 'false', 'no', '0') else 'on'
                row['available'] = ok
                row['reason'] = None if ok else detail
                out.append(row)
            return self._send(200, json.dumps({'profiles': out, 'default': CONFIG['default'],
                                               'can_edit': True}, indent=2))
        if path == '/api/files':
            # Files this user's chats put on disk, newest first, so the page can offer a click. It is a
            # LIST of paths inside their own homes - nothing outside is visible or downloadable. With
            # ?session=<id> it is ONLY that chat's folder, which is what 'Files from this chat' has to
            # mean (a user-wide list there was the complaint).
            user = current_user(self)
            if not user:
                return self._send(401, '{"error":"sign in"}')
            sid = (q.get('session') or [''])[0]
            if sid:
                s = SESSIONS_DB.get(sid)
                if s and s.get('user') != user:
                    return self._send(403, '{"error":"not your session"}')
            try:
                rows = list_user_files(user, session=sid or None)
            except Exception as e:
                log('files list failed', repr(e))
                return self._send(500, json.dumps({'error': 'could not read your folder'}))
            return self._send(200, json.dumps({'files': rows}, separators=(',', ':')))
        if path == '/api/files/download':
            user = current_user(self)
            if not user:
                return self._send(401, '{"error":"sign in"}')
            rel = (q.get('path') or [''])[0]
            real = resolve_user_file(user, rel)
            if not real:
                return self._send(404, json.dumps({'error': 'not a file you can download'}))
            try:
                size = os.path.getsize(real)
            except OSError as e:
                return self._send(500, json.dumps({'error': f'could not read it: {e}'}))
            if size > MAX_DOWNLOAD_BYTES:
                # do not hand a browser a whole disk image; say so instead of hanging it
                return self._send(413, json.dumps(
                    {'error': f'{_mb(size)} is too big to download - the limit is '
                              f'{MAX_DOWNLOAD_BYTES // 1048576} MB'}))
            ctype = mimetypes.guess_type(real)[0] or 'application/octet-stream'
            quoted = urllib.parse.quote(os.path.basename(real))
            self.send_response(200)
            self.send_header('Content-Type', ctype)
            self.send_header('Content-Length', str(size))
            self.send_header('Content-Disposition', f"attachment; filename*=UTF-8''{quoted}")
            self.send_header('Cache-Control', 'no-store')
            self.end_headers()
            # stream it: this is the one place we push a whole file through a stdlib handler
            try:
                with open(real, 'rb') as fh, self.wfile as out:
                    while True:
                        chunk = fh.read(256 * 1024)
                        if not chunk:
                            break
                        out.write(chunk)
            except (BrokenPipeError, ConnectionResetError):
                pass                                  # the user closed the tab mid-download
            return
        if path == '/healthz':
            workers = {k: {'port': w['port'], 'alive': w['proc'].poll() is None}
                       for k, w in getattr(gateway, 'WORKERS', {}).items()}
            return self._send(200, json.dumps({'ok': True, 'workers': workers,
                                               'sessions': len(SESSIONS_DB),
                                               'jobs': len(JOBS)}, indent=2))
        if path == '/whoami':
            user = current_user(self)
            # admin is here too because the browser build decides whether to show the admin panel from
            # this call (item 6), and it must not decide that from a guess about the username.
            return self._send(200 if user else 401, json.dumps(
                {'user': user, 'admin': bool(user) and is_admin(self),
                 'sso': oidc_on(),
                 'login': '/login' if oidc_on() else ''}))
        m = re.fullmatch(r'/api/sessions/([A-Za-z0-9_:-]+)/messages', path)
        if m:
            user = current_user(self)
            if not user:
                return self._send(401, '{"error":"sign in"}')
            try:
                updates = load_history(user, m.group(1))
            except PermissionError:
                return self._send(403, '{"error":"not your session"}')
            except Exception as e:
                return self._send(502, json.dumps({'error': str(e)[:200]}))
            return self._send(200, json.dumps({'updates': updates}))
        m = re.fullmatch(r'/api/sessions/([A-Za-z0-9_:-]+)/jobs', path)
        if m:
            # Lets the page re-attach after its OWN reload: the jobs of this session that are still
            # running or queued, with each job's event count so the client can ask for ?from=0.
            user = current_user(self)
            if not user:
                return self._send(401, '{"error":"sign in"}')
            s = SESSIONS_DB.get(m.group(1))
            if not s or s['user'] != user:
                return self._send(403, '{"error":"not your session"}')
            out = []
            with LOCK:
                for jid in s['jobs']:
                    j = JOBS.get(jid)
                    if j and not j['done']:
                        out.append({'job_id': jid, 'state': j['state'], 'events': len(j['events'])})
            return self._send(200, json.dumps({'jobs': out}))
        m = re.fullmatch(r'/api/jobs/([A-Za-z0-9]+)/stream', path)
        if m:
            return self.stream_job(m.group(1), q)
        if path == '/api/sessions':
            user = current_user(self)
            if not user:
                return self._send(401, '{"error":"sign in"}')
            rows = [{'id': sid, 'title': s.get('title'), 'profile': s['profile'],
                     'updated': s['updated']}
                    for sid, s in SESSIONS_DB.items() if s['user'] == user]
            rows.sort(key=lambda r: -r['updated'])
            limit = int((CONFIG['limits'] or {}).get('session_list_limit', 50))
            return self._send(200, json.dumps({'sessions': rows[:limit]}, indent=2))
        return self.serve_ui(path)

    def do_POST(self):
        parsed_post = urllib.parse.urlparse(self.path)
        path = parsed_post.path
        q = urllib.parse.parse_qs(parsed_post.query)   # /api/internal/drop-workers?profile= reads this
        user = current_user(self)
        if path == '/api/attachments':
            # The browser hands us the bytes; we put them on disk and hand back the PATH. Without this
            # the agent got `<attachment name="x.txt" />` with nothing behind it and could only guess
            # (screenshot 2026-12-18). Text files also come back with a head we can inline, so a small
            # file still reaches the model without the agent having to open it.
            if not user:
                return self._send(401, '{"error":"sign in"}')
            # Refuse on the DECLARED size first: a 400 MB pick must not be read into memory just so we can
            # say no. base64 inflates by 4/3, plus the JSON wrapper.
            declared = int(self.headers.get('Content-Length') or 0)
            if declared > int(MAX_UPLOAD_BYTES * 4 / 3) + 8192:
                log(f'{user} tried to upload {declared} bytes of JSON (cap '
                    f'{MAX_UPLOAD_BYTES} bytes of file); refused')
                # Answer on a keep-alive connection only AFTER the request body is consumed, or the client
                # is left holding a half-written request and never sees this answer (measured: a 27 MB POST
                # raised a connection error instead of returning our message). Drained, never buffered.
                self._drain_body(declared)
                self._send(413, json.dumps({'error': too_big(int(declared * 3 / 4))}))
                return
            b = self._json_body()
            name = b.get('name') or 'file'
            session = (b.get('session') or '').strip()
            if session:
                s = SESSIONS_DB.get(session)
                if s and s.get('user') != user:
                    return self._send(403, '{"error":"not your session"}')
            result, err = upload_attachment(user, name, text=b.get('text'), b64=b.get('content_base64'),
                                            session=session or None)
            if err:
                code = 413 if 'too big' in err else 400
                log(f'{user} upload refused: {err}')
                return self._send(code, json.dumps({'error': err}))
            log(f'{user} uploaded {result["name"]} -> {result["path"]} ({result["size"]} bytes)'
                + (f' for chat {session}' if session else ' (inbox)'))
            return self._send(200, json.dumps(result, separators=(',', ':')))
        if path == '/api/memories':
            if not user:
                return self._send(401, '{"error":"sign in"}')
            b = self._json_body()
            code, body = memory_save(user, (b.get('scope') or '').strip(),
                                     b.get('content'), (b.get('session') or '').strip() or None)
            return self._send(code, json.dumps(body, separators=(',', ':')))
        if path == '/api/profile':
            # The composer's model chip switching profiles. Applied from the NEXT message on: an
            # in-flight job keeps the model it started with (the brief's long-run rule).
            if not user:
                return self._send(401, '{"error":"sign in"}')
            b = self._json_body()
            name = (b.get('profile') or '').strip()
            if not profile_by_name(name):
                return self._send(400, json.dumps({'error': f'no such profile: {name!r}'}))
            ok, why = probe_health(profile_by_name(name))
            if not ok:
                return self._send(503, json.dumps({'error': f'{name} is not reachable: {why}'}))
            USER_PREF[user] = name
            save_user_prefs()
            # The profile is a property of the CHAT you are looking at, so the click has to move that chat's
            # record too - not just the person's default. Without this the per-chat routing I just added
            # would keep serving the model the chat was created on and the chip would look dead.
            moved = None
            try:
                sid = (b.get('session') or '').strip()
                if sid:
                    moved = gateway.chat_set_profile(user, sid, name)
            except Exception as e:
                log(f'chat profile move skipped for {user}: {e!r}')
            log(f'{user} switched model to {name} (applies from the next message; chat={moved})')
            return self._send(200, json.dumps({'profile': name, 'applies': 'next message'}))
        if path == '/api/admin/profiles':
            if not user:
                return self._send(401, '{"error":"sign in"}')
            if not CONFIG['admin_models']:
                return self._send(403, json.dumps({'error': 'model editing is disabled here',
                                                   'can_edit': False}))
            code, body = apply_profiles_edit(self._json_body(), user)
            return self._send(code, json.dumps(body, indent=2))
        if path == '/api/sessions':
            if not user:
                return self._send(401, '{"error":"sign in"}')
            b = self._json_body()
            try:
                sid = ensure_session(user, b.get('profile') or USER_PREF.get(user),
                                     b.get('cwd'), b.get('mode'))
            except Exception as e:
                return self._send(503, json.dumps({'error': str(e)[:300]}))
            return self._send(200, json.dumps({'session_id': sid}))
        m = re.fullmatch(r'/api/sessions/([A-Za-z0-9_:-]+)/prompt', path)
        if m:
            if not user:
                return self._send(401, '{"error":"sign in"}')
            b = self._json_body()
            text = (b.get('text') or '').strip()
            if not text:
                return self._send(400, '{"error":"empty prompt"}')
            try:
                job, jstate = start_prompt(user, m.group(1), text)
            except PermissionError:
                return self._send(403, '{"error":"not your session"}')
            except Exception as e:
                return self._send(500, json.dumps({'error': str(e)[:200]}))
            # The state decided at accept time, not read back after the thread started - the first
            # version read it back and the thread had already labelled everything 'running'.
            return self._send(200, json.dumps({'job_id': job, 'state': jstate}))
        m = re.fullmatch(r'/api/jobs/([A-Za-z0-9]+)/stop', path)
        if m:
            if not user:
                return self._send(401, '{"error":"sign in"}')
            return self._send(200, json.dumps({'stopped': stop_job(user, m.group(1))}))
        m = re.fullmatch(r'/api/sessions/([A-Za-z0-9_:-]+)/permission', path)
        if m:
            if not user:
                return self._send(401, '{"error":"sign in"}')
            b = self._json_body()
            ok = answer_permission(user, m.group(1), b.get('request_id'), b.get('option_id'))
            return self._send(200 if ok else 404, json.dumps({'answered': ok}))
        if path == '/api/internal/drop-workers':
            # The mirror of the gateway's /gateway/internal/drop, for THIS process's worker cache. The two
            # services each import gateway.py as a library, so each holds its own WORKERS dict; the browser
            # path needs the gateway to drop, and this path (our own page, /api/sessions jobs) needs the
            # backend. Loopback + optional shared token, because a drop interrupts a live agent.
            peer = str(getattr(self, 'client_address', ('',))[0] or '')
            if not peer.startswith('127.') and peer not in ('::1', 'localhost'):
                return self._send(403, '{"error":"loopback only"}')
            tok = (os.environ.get('GOOSE_WEB_INTERNAL_TOKEN') or '').strip()
            if tok and self.headers.get('X-Cow-Internal') != tok:
                return self._send(401, '{"error":"bad token"}')
            prof = (q.get('profile') or [''])[0]
            if not prof or prof == '*':
                return self._send(400, json.dumps({'error': 'profile required, and not *'}))
            reload_profiles(force=True)          # the file is the truth; the workers must match it
            dropped = 0
            try:
                dropped = gateway.invalidate_profile(prof)
            except Exception as e:
                log(f'WARNING: internal drop-workers for {prof} failed ({e!r})')
            # a session whose worker just went away re-dials on its next prompt (redial_session)
            log(f'internal drop-workers profile={prof} dropped={dropped}')
            return self._send(200, json.dumps({'dropped': dropped, 'profile': prof}))
        if path == '/api/logout':
            # The page asks us to end the session; drop ours and hand back where to send the browser
            # (Keycloak's end_session_endpoint) so 'log out' means out, not 'close the tab'.
            v = read_cookie(self)
            idt = ''
            if v and v in SESSIONS:
                idt = SESSIONS[v].get('id_token') or ''
                SESSIONS.pop(v, None)
            url = '/'
            if oidc_on():
                try:
                    url = OIDC_CLIENT.logout_url(idt, '/')
                except Exception as e:
                    log(f'logout url degraded: {e}')
            return self._send(200, json.dumps({'ok': True, 'logout': url}),
                              extra=cookie_for('', clear=True))
        return self._send(404, '{"error":"not found"}')

    # ---- the replayable stream ----
    def stream_job(self, job_id, q):
        user = current_user(self)
        j = JOBS.get(job_id)
        if not j:
            return self._send(404, '{"error":"no such job"}')
        if user != j['user']:
            return self._send(403, '{"error":"not your job"}')
        frm = int((q.get('from') or ['0'])[0])
        self.send_response(200)
        self.send_header('Content-Type', 'text/event-stream')
        self.send_header('Cache-Control', 'no-cache')
        self.send_header('X-Accel-Buffering', 'no')
        self.send_header('Connection', 'close')
        self.end_headers()

        def emit(obj):
            self.wfile.write(f'data: {json.dumps(obj, ensure_ascii=False)}\n\n'.encode())
            self.wfile.flush()

        # Replay everything already recorded, then follow live. That is the whole point of owning the
        # ACP socket here: a refresh re-attaches with ?from=N instead of killing the turn.
        i = frm
        idle = 0.0
        try:
            while True:
                with LOCK:
                    events = j['events'][i:] if i < len(j['events']) else []
                    done = j['done']
                    err = j['error']
                for e in events:
                    emit({'seq': e['seq'], **{k: v for k, v in e.items() if k != 'seq'}})
                    i += 1
                if done and i >= len(j['events']):
                    emit({'event': 'done', 'error': err})
                    break
                time.sleep(0.2)
                # Keep the connection obviously alive (a phone's EventSource reconnects on its own
                # otherwise) and let a caller tell 'waiting' from 'dead'.
                idle += 0.2
                if idle >= 2.0:
                    idle = 0.0
                    self.wfile.write(b': ping\n\n')
                    self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError):
            # The tab closed / phone locked. That is the normal case, not an error - the job keeps
            # running and the client will come back with ?from=N.
            log(f'client detached from job {job_id} at seq {i}; job still running')

    # ---- the page ----
    # The browser build of Goose Desktop is built by ui/desktop/vite.web.config.mts and its entry is
    # index-web.html (vite names the output after the input). Serve either name so the same backend
    # can host our simple page or the Desktop build.
    INDEX_NAMES = ('index.html', 'index-web.html')
    MIME = {'.html': 'text/html', '.js': 'text/javascript', '.mjs': 'text/javascript',
            '.css': 'text/css', '.json': 'application/json', '.svg': 'image/svg+xml',
            '.png': 'image/png', '.jpg': 'image/jpeg', '.jpeg': 'image/jpeg', '.gif': 'image/gif',
            '.webp': 'image/webp', '.ttf': 'font/ttf', '.woff': 'font/woff', '.woff2': 'font/woff2',
            '.ico': 'image/x-icon', '.map': 'application/json'}

    def serve_ui(self, path):
        root = CONFIG['ui']
        if path in ('/', ''):
            found = find_index(root)
            path = '/' + os.path.basename(found) if found else '/index.html'
        if path.startswith('/acp'):
            # The brief's rule, enforced: no ACP route on this server. The dev proxy in gateway.py still
            # has it, and prove_backend.py asserts this one answers 404.
            return self._send(404, json.dumps({'error': 'the browser does not speak ACP here',
                                               'hint': 'use /api/* - the backend owns the ACP socket'}))
        rel = os.path.normpath(path).lstrip('/\\')
        full = os.path.join(root, rel)
        if not root or not os.path.isfile(full) or \
           not os.path.abspath(full).startswith(os.path.abspath(root)):
            # SPA fallback: an unknown path is a route, not a missing file, so answer with the app.
            full = find_index(root)
            if not full:
                return self._send(404, '{"error":"no ui dir - pass --ui"}')
        ext = os.path.splitext(full)[1].lower()
        ctype = self.MIME.get(ext, 'application/octet-stream')
        # The gate: an unauthenticated browser gets the login, not an empty app. Only for HTML -
        # scripts, css and fonts stay open because they carry no one's data and a 302 on an asset is
        # how you get a page that half-boots and shows a spinner forever.
        if ext == '.html' and oidc_on() and not current_user(self):
            return self._redirect('/login?next=' + urllib.parse.quote(self.path or '/'))
        # A stale app.js after a deploy is a support ticket: the page looks old only for some people.
        # no-cache (not no-store) still allows a 304 when we add ETags later.
        return self._send(200, open(full, 'rb').read(), ctype,
                          extra={'Cache-Control': 'no-cache'})


def find_index(root):
    """Which index file to serve: our simple page, or the Goose Desktop browser build.

    Module level (not a Handler method) so startup_checks can call it before any request exists.
    """
    if not root:
        return None
    for name in Handler.INDEX_NAMES:
        f = os.path.join(root, name)
        if os.path.isfile(f):
            return f
    return None


def startup_checks(a):
    """Fail HERE, in the journal, with the fix in the message.

    Each of these was a confusing failure on the real box: Ubuntu's system python has no PyYAML, and a
    service account does not have our goose binary on its PATH. Discovered at the first chat, both look
    like 'the model is broken'; discovered here they name the command to run.
    """
    try:
        import yaml  # noqa: F401  - the one third-party import in this file
    except ImportError:
        raise SystemExit('FATAL: PyYAML is missing. sudo apt-get install -y python3-yaml, or put it in '
                         'the venv that PYTHONPATH names (see /etc/default/goose-web).')
    goose = a.goose or ''
    if not (goose and (os.path.exists(goose) or shutil.which(goose))):
        raise SystemExit('FATAL: no goose binary. Set GOOSE_BIN=/opt/goose-web/bin/goose in '
                         '/etc/default/goose-web, or stage it with GOOSE_TGZ=<our linux artifact> '
                         'bash deploy/install.sh.')
    log(f'goose binary: {goose}')


def env_default(name, fallback=''):
    """Read a setting from the process environment.

    Why this exists instead of ${GOOSE_WEB_PORT:-3280} in the unit: measured on sggs-llm-webui,
    systemd 255 passes ${VAR:-default} through literally ('invalid int value: ${GOOSE_WEB_PORT:-3280}')
    and warns that a ${VAR:+word} reference is unset. So the unit must contain NO shell substitutions,
    and the optional settings have to be read here.
    """
    v = os.environ.get(name)
    return v if v not in (None, '') else fallback


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--port', type=int, default=int(env_default('GOOSE_WEB_PORT', '3280')))
    # The unit does not pass --goose: a service account has no login PATH, so the binary location comes
    # from GOOSE_BIN in the environment file (staged by deploy/install.sh) and this is only the fallback.
    ap.add_argument('--goose', default=env_default('GOOSE_BIN', shutil.which('goose') or ''))
    ap.add_argument('--homes', required=True)
    ap.add_argument('--profiles', required=True)
    ap.add_argument('--ui', default=env_default('GOOSE_WEB_UI', ''))
    ap.add_argument('--bind', default=env_default('GOOSE_WEB_BIND', '127.0.0.1'),
                    help='LAN CIDR or address (dev mode refuses non-LAN)')
    ap.add_argument('--dev-user', default=env_default('GOOSE_WEB_DEV_USER', ''),
                    help='inject this identity; LAN only')
    ap.add_argument('--oidc', default=env_default('GOOSE_WEB_OIDC', ''),
                    help='realm issuer, e.g. http://10.0.0.90:32080/realms/sggs')
    ap.add_argument('--issuer', default=env_default('GOOSE_WEB_ISSUER', ''),
                    help='expected iss if it differs from --oidc (rare; we compare against --oidc)')
    ap.add_argument('--client-id', default=env_default('GOOSE_WEB_CLIENT', ''))
    ap.add_argument('--client-secret', default=env_default('GOOSE_WEB_CLIENT_SECRET', ''),
                    help='the confidential client secret, or @<file> to read one the service account '
                         'owns - the unit file is world-readable through systemd, so on the box use @')
    ap.add_argument('--redirect-uri', default=env_default('GOOSE_WEB_REDIRECT_URI', ''),
                    help='pin the callback URL; default is <public-url>/oidc/callback')
    ap.add_argument('--public-url', default=env_default('GOOSE_WEB_PUBLIC_URL', ''),
                    help='where staff reach this app, e.g. http://10.0.0.93 (what Keycloak redirects to)')
    ap.add_argument('--public-host', default=env_default('GOOSE_WEB_PUBLIC_HOST', ''),
                    help='comma list of Host names accepted when --public-url is not set')
    ap.add_argument('--require-group', default=env_default('GOOSE_WEB_REQUIRE_GROUP', 'llm-users'))
    ap.add_argument('--admin-group', default=env_default('GOOSE_WEB_ADMIN_GROUP', 'goose-admins'),
                    help='the realm role that opens the admin panel (item 6); empty means nobody')
    ap.add_argument('--trusted-lb', default=env_default('GOOSE_WEB_TRUSTED_LB', ''),
                    help='comma list of LB IPs allowed to set X-Forwarded-*')
    # The browser build of Goose Desktop dials THIS url for ACP (our gateway), because the brief keeps
    # the ACP socket off this server. Left empty, the Desktop build shows a sign-in page with no chat.
    ap.add_argument('--acp-url', default=env_default('GOOSE_WEB_ACP_URL', ''),
                    help='ws(s) URL the browser uses for ACP, e.g. ws://10.0.0.93:3281/acp')
    a = ap.parse_args()

    global _PROFILES_MTIME
    data = load_profiles(a.profiles)
    _PROFILES_MTIME = os.path.getmtime(a.profiles)
    CONFIG.update({'profiles': data['profiles'], 'default': data.get('default'),
                   'worker_env': data.get('worker_env') or {},
                   'limits': data.get('limits') or {},
                   'profiles_path': a.profiles,
                   'admin_models': env_default('GOOSE_WEB_ADMIN_MODELS', '1').lower()
                   in ('1', 'true', 'yes', 'on'),
                   'ui': a.ui, 'homes': a.homes, 'oidc': a.oidc, 'issuer': a.issuer,
                   'client_id': a.client_id, 'dev_user': a.dev_user, 'acp_url': a.acp_url,
                   'public_url': a.public_url.rstrip('/'), 'port': a.port,
                   'cookie_secure': env_default('GOOSE_WEB_COOKIE_SECURE', '').lower()
                   in ('1', 'true', 'yes', 'on')})
    CONFIG['public_hosts'] = {h.strip() for h in (a.public_host or '').split(',') if h.strip()}
    # staff model choices survive a restart (they used to live in memory only, so my ship at 15:47 on
    # 20 Dec silently moved everyone to the default profile mid-day)
    n = load_user_prefs()
    if n:
        log(f'restored {n} stored model choice(s) from {_user_pref_path()}')
    TRUSTED.clear()
    TRUSTED.update({'127.0.0.1', '::1'})            # nginx and our own box-side controls
    for h in (a.trusted_lb or '').split(','):
        if h.strip():
            TRUSTED.add(h.strip())
    # The login itself. Built here, once, so a request thread never discovers the IdP is down.
    if a.oidc and a.client_id:
        try:
            global OIDC_CLIENT
            OIDC_CLIENT = oidc.Client(issuer=a.issuer or a.oidc, client_id=a.client_id,
                                      client_secret=oidc.secret_from(a.client_secret),
                                      redirect_uri=a.redirect_uri or
                                      ((a.public_url.rstrip('/') + '/oidc/callback')
                                       if a.public_url else ''),
                                      post_logout_redirect=(a.public_url.rstrip('/') + '/')
                                      if a.public_url else '',
                                      require_group=a.require_group, admin_group=a.admin_group,
                                      # 'roles'/'groups' are NOT scopes in this realm - asking for them
                                      # made Keycloak bounce back invalid_scope (measured). The group
                                      # claim comes from the client's mapper, so plain openid is enough.
                                      scope=env_default('GOOSE_WEB_OIDC_SCOPE',
                                                        'openid profile email'),
                                      log=log)
            d = OIDC_CLIENT.discovery()
            log(f'OIDC: {d.get("issuer")} client={a.client_id} '
                f'require_group={a.require_group!r} admin_group={a.admin_group!r}')
        except (oidc.OidcError, SystemExit) as e:
            if a.dev_user:
                log(f'WARNING: OIDC unusable ({e}); continuing in DEV MODE only')
                OIDC_CLIENT = None
            else:
                raise SystemExit(f'FATAL: --oidc set but unusable: {e} (or start with --dev-user on a '
                                 'LAN bind for testing)')
    elif a.oidc or a.client_id:
        log('WARNING: need BOTH --oidc and --client-id for SSO; falling back to headers/dev user only')
    gateway.STATE['goose'] = a.goose
    gateway.STATE['homes'] = a.homes
    # This process also starts goose workers (it owns the ACP client), so the worker pool has to be able
    # to see the same catalogue the Settings panel edits - point it at the file and load it once here.
    gateway.STATE['profiles_path'] = a.profiles
    try:
        gateway.load_profiles_into_state(a.profiles)
    except Exception as e:
        log(f'WARNING: worker catalogue not loaded into the gateway ({e!r}); ?profile= falls back to default')
    startup_checks(a)

    if a.dev_user and not is_lan(a.bind if '/' not in a.bind else '10.0.0.1'):
        raise SystemExit(f'FATAL: --dev-user with a non-LAN bind ({a.bind}) would hand goose to the '
                         'internet. Drop --dev-user or wire --oidc.')
    if a.dev_user:
        log(f'DEV MODE: every request is {a.dev_user!r}; LAN bind only ({a.bind})')
        if OIDC_CLIENT is not None:
            log(f'  ...but SSO is configured, so --dev-user is IGNORED (a header must not outrank a '
                f'verified token). Unset GOOSE_WEB_DEV_USER to make that obvious in the journal.')
    if not a.dev_user and OIDC_CLIENT is None:
        log('WARNING: no usable --oidc and no --dev-user; only an identity header from a trusted peer '
            f'({sorted(TRUSTED)}) will identify anyone')

    # The same probe the greyed-out dropdown uses, printed once at startup so 'why is Fast unavailable'
    # is answered by the journal instead of by a user's report.
    for p in CONFIG['profiles']:
        ok, why = probe_health(p, (p.get('health') or {}).get('timeout_s', 4))
        log(f'profile {p["name"]:<8} {p["host"]} -> {"reachable" if ok else why}')
        if not ok:
            log(f'  model for {p["name"]} could not be confirmed: {why}')

    # The Desktop browser build needs an ACP url to dial; without it the page renders and cannot chat,
    # so say which of the two we are serving and whether the socket is wired.
    idx = find_index(a.ui)
    log(f'ui: {idx if idx else "(none - pass --ui)"}')
    if idx and os.path.basename(idx) == 'index-web.html':
        log('ui is the Goose Desktop browser build'
            f' (acp url: {a.acp_url or "NOT SET - the page will not be able to chat"})')
        if not a.acp_url:
            log('  set GOOSE_WEB_ACP_URL=ws://<this box>:3281/acp in /etc/default/goose-web')
    elif a.acp_url:
        log(f'acp url configured but the simple page is served: {a.acp_url}')

    # GOOSE_WEB_BIND is a CIDR (10.0.0.0/24) to say 'this box is LAN-only' - we cannot bind a CIDR, so
    # it guards dev mode above and we bind all interfaces here. Name an ADDRESS to pin the socket.
    bind_host = a.bind.split('/')[0] if '/' not in a.bind else '0.0.0.0'
    threading.Thread(target=reap_loop, daemon=True).start()
    srv = ThreadingHTTPServer((bind_host, a.port), Handler)
    log(f'listening on {bind_host}:{a.port}  ui={a.ui or "(none)"}  profiles='
        f'{[p["name"] for p in CONFIG["profiles"]]}  default={CONFIG["default"]}')
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == '__main__':
    main()
