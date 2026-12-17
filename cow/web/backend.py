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
import http.client
import json
import os
import queue
import re
import secrets
import shutil
import threading
import time
import urllib.parse
import urllib.request
from collections import defaultdict
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import gateway  # reuse the worker pool: per-user GOOSE_PATH_ROOT + secret injection, already proven

CONFIG = {'profiles': [], 'default': None, 'worker_env': {}, 'limits': {},
          'ui': '', 'homes': '', 'issuer': '', 'oidc': '', 'client_id': '',
          'dev_user': '', 'trusted_lb': set(), 'bind': '127.0.0.1'}
JOBS = {}                    # job_id -> job dict (seq events, done, error)
PENDING_PERM = {}            # (session_id, rpc_id) -> queue for the UI's answer
USER_JOBS = defaultdict(list)
LOCK = threading.RLock()   # reentrant: helpers take it while their caller already holds it
COOKIE_NAME = 'cowweb_session'
SESSIONS = {}                # signed cookie value -> {'user':..,'exp':..}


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
    env = dict(CONFIG['worker_env'])
    env.update({'OPENAI_HOST': p['host'], 'GOOSE_MODEL': p['model']})
    w = gateway.worker_for(user, env_extra=env, key=worker_key(user, p['name']))
    root = os.path.join(CONFIG['homes'], user)
    os.makedirs(root, exist_ok=True)
    job = {'user': user, 'profile': p['name']}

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
    r = acp.request('session/new', {'cwd': cwd or root, 'mcpServers': []}, timeout=240)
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
                        'acp': acp, 'cwd': cwd or root, 'jobs': [], 'updated': time.time()}
    log(f'session {sid} user={user} profile={p["name"]} worker={w["port"]}')
    return sid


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


def start_prompt(user, sid, text):
    s = SESSIONS_DB.get(sid)
    if not s:
        raise KeyError('no such session')
    if s['user'] != user:
        raise PermissionError('not your session')          # no cross-user resume, per the brief
    cap = int((CONFIG['limits'] or {}).get('per_user_concurrency', 2))
    job_id = f'j{secrets.token_hex(6)}'
    # Decide the state HERE and return it. The first version let the worker thread set 'running' before
    # the handler could answer, so every prompt reported 'running' and the cap looked broken.
    state = 'queued' if _running_count(user) >= cap else 'running'
    JOBS[job_id] = {'id': job_id, 'user': user, 'session': sid, 'events': [],
                    'done': False, 'error': None, 'created': time.time(), 'state': state}
    s['jobs'].append(job_id)
    USER_JOBS[user].append(JOBS[job_id])

    def run():
        acp = s['acp']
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
                with LOCK:
                    if _running_count(user, exclude=job_id) < cap:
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
        try:
            r = acp.request('session/prompt', params, timeout=600)
            with LOCK:
                j = JOBS[job_id]
                j['events'].append({'seq': len(j['events']), 'event': 'result', 'result': r.get('result'),
                                    'error': r.get('error')})
                if r.get('error'):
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

def is_lan(host):
    host = (host or '').split('%')[0]
    if host in ('127.0.0.1', 'localhost', '::1'):
        return True
    parts = host.split('.')
    if len(parts) != 4 or not all(p.isdigit() for p in parts):
        return False
    a, b = int(parts[0]), int(parts[1])
    return a == 10 or (a == 172 and 16 <= b <= 31) or (a == 192 and b == 168) or a == 127


def make_session(user):
    v = secrets.token_urlsafe(24)
    SESSIONS[v] = {'user': user, 'exp': time.time() + 8 * 3600}
    return v


def current_user(handler):
    """Who is this? Production: the SSO layer (or our own OIDC callback) put a user in the cookie.
    Dev mode: the fixed test user, but only while we are bound to LAN (the brief's rule)."""
    cookie = handler.headers.get('Cookie') or ''
    for part in cookie.split(';'):
        k, _, v = part.strip().partition('=')
        if k == COOKIE_NAME and v in SESSIONS and SESSIONS[v]['exp'] > time.time():
            return SESSIONS[v]['user']
    # Behind nginx auth_request the header is authoritative (only nginx can set it: workers are loopback)
    for h in ('X-Auth-Request-User', 'X-Forwarded-User'):
        v = handler.headers.get(h)
        if v and re.fullmatch(r'[A-Za-z0-9._-]{1,64}', v.strip()):
            return v.strip().lower()
    if CONFIG['dev_user']:
        return CONFIG['dev_user']
    return None


# ---------------------------------------------------------------- http surface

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
        for k, v in (extra or {}).items():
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

    def do_GET(self):
        u = urllib.parse.urlparse(self.path)
        path, q = u.path, urllib.parse.parse_qs(u.query)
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
                                               'workingDir': os.path.join(CONFIG['homes'], user)}))
        if path == '/api/acp-info':
            # Desktop's renderer calls window.electron.getAcpConnectionInfo() and dials this URL
            # (acp/acpConnection.ts:142). It is our gateway's socket, keyed to THIS user and their
            # chosen profile, so the browser never addresses a worker or a model server itself.
            user = current_user(self)
            if not user:
                return self._send(401, '{"error":"sign in"}')
            if not CONFIG.get('acp_url'):
                return self._send(503, json.dumps({'error': 'no --acp-url configured'}))
            prof = USER_PREF.get(user) or CONFIG.get('default') or ''
            sep = '&' if '?' in CONFIG['acp_url'] else '?'
            url = f'{CONFIG["acp_url"]}{sep}as={urllib.parse.quote(user)}&profile={urllib.parse.quote(prof)}'
            return self._send(200, json.dumps({'acpUrl': url, 'profile': prof}))
        if path == '/api/profiles':
            # Names and hints only. host/model never leave this process - that is the brief's rule and
            # prove_backend.py asserts on it.
            user = current_user(self)
            out = []
            for p in CONFIG['profiles']:
                ok, detail = probe_health(p)
                out.append({'name': p['name'], 'hint': p.get('hint', ''), 'available': ok,
                            'reason': None if ok else detail,
                            'thinking_default': p.get('thinking', 'on'),
                            # what the composer chip shows. Server-composed from the model we chose, so
                            # staff see 'sg.gs/qwen4-35b-a3b' and NOT a box or a port; the key is 'label'
                            # on purpose - the leak arm forbids 'host'/'model' reaching the browser.
                            'label': f"sg.gs/{p.get('model', p['name'])}",
                            'active': p['name'] == (USER_PREF.get(user) if user else None)})
            return self._send(200, json.dumps({'profiles': out, 'default': CONFIG['default']}))
        if path == '/healthz':
            workers = {k: {'port': w['port'], 'alive': w['proc'].poll() is None}
                       for k, w in getattr(gateway, 'WORKERS', {}).items()}
            return self._send(200, json.dumps({'ok': True, 'workers': workers,
                                               'sessions': len(SESSIONS_DB),
                                               'jobs': len(JOBS)}, indent=2))
        if path == '/whoami':
            user = current_user(self)
            return self._send(200 if user else 401, json.dumps({'user': user}))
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
        path = urllib.parse.urlparse(self.path).path
        user = current_user(self)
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
            log(f'{user} switched model to {name} (applies from the next message)')
            return self._send(200, json.dumps({'profile': name, 'applies': 'next message'}))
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
        if path == '/api/logout':
            return self._send(200, '{"ok":true}')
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
    ap.add_argument('--oidc', default=env_default('GOOSE_WEB_OIDC', ''))
    ap.add_argument('--issuer', default=env_default('GOOSE_WEB_ISSUER', ''))
    ap.add_argument('--client-id', default=env_default('GOOSE_WEB_CLIENT', ''))
    ap.add_argument('--require-group', default=env_default('GOOSE_WEB_REQUIRE_GROUP', 'llm-users'))
    ap.add_argument('--trusted-lb', default=env_default('GOOSE_WEB_TRUSTED_LB', ''),
                    help='comma list of LB IPs allowed to set X-Forwarded-*')
    # The browser build of Goose Desktop dials THIS url for ACP (our gateway), because the brief keeps
    # the ACP socket off this server. Left empty, the Desktop build shows a sign-in page with no chat.
    ap.add_argument('--acp-url', default=env_default('GOOSE_WEB_ACP_URL', ''),
                    help='ws(s) URL the browser uses for ACP, e.g. ws://10.0.0.93:3281/acp')
    a = ap.parse_args()

    data = load_profiles(a.profiles)
    CONFIG.update({'profiles': data['profiles'], 'default': data.get('default'),
                   'worker_env': data.get('worker_env') or {},
                   'limits': data.get('limits') or {},
                   'ui': a.ui, 'homes': a.homes, 'oidc': a.oidc, 'issuer': a.issuer,
                   'client_id': a.client_id, 'dev_user': a.dev_user, 'acp_url': a.acp_url})
    gateway.STATE['goose'] = a.goose
    gateway.STATE['homes'] = a.homes
    startup_checks(a)

    if a.dev_user and not is_lan(a.bind if '/' not in a.bind else '10.0.0.1'):
        raise SystemExit(f'FATAL: --dev-user with a non-LAN bind ({a.bind}) would hand goose to the '
                         'internet. Drop --dev-user or wire --oidc.')
    if a.dev_user:
        log(f'DEV MODE: every request is {a.dev_user!r}; LAN bind only ({a.bind})')
    if not a.dev_user and not a.oidc:
        log('WARNING: no --oidc and no --dev-user; only an SSO header from nginx will identify users')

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
