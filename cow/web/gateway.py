#!/usr/bin/env python3
"""goose team gateway: one browser URL, one isolated goose serve per user, SSO at the edge.

Why this file exists
--------------------
goose has no web UI (checked upstream v1.63.0: 47 release assets are CLI tarballs and desktop
installers; the official remote story is `goose serve` + goose Desktop). goose's own ACP HTTP server
is single-tenant: one process, one GOOSE_PATH_ROOT, one permission.yaml (crates/goose/src/config/
paths.rs). So a team needs something in front that (1) authenticates, (2) maps identity -> a private
home, (3) starts a worker on demand, (4) keeps the per-user secret out of the browser. That is what
this is. No framework, so it runs on any sg.gs box with the distro python3.

The trust shape (the part worth getting right)
---------------------------------------------
    browser  --HTTPS/SSO-->  nginx (auth_request)  --X-Auth-Request-User-->  THIS  --127.0.0.1:port-->
                                                                              goose serve (GOOSE_PATH_ROOT
                                                                              = HOMES/<user>)
  * Workers bind loopback only. The team never reaches a port directly; there is nothing to brute force.
  * GOOSE_SERVER__SECRET_KEY is generated per user and known only to this process. The browser holds
    an SSO cookie, not a goose key - so a stolen browser profile cannot address another user's worker.
  * goose still checks Origin, so we pass it through (crates/goose/src/acp/transport/mod.rs
    enforce_websocket_origin) and run goose with --allowed-origin <our public origin>.

Identity
--------
Production: nginx `auth_request` to the SSO verifier sets X-Auth-Request-User. Local proof: a cookie
(cow_user=alice) or ?as=alice, which is how the known-answer control impersonates two users.

It proxies both halves of goose's transport
-------------------------------------------
  * HTTP  POST/GET/DELETE /acp   - GET is the server->client stream, so bytes are relayed as they
    arrive (no Content-Length, close at end); buffering it would make the UI look frozen.
  * WS    Upgrade: websocket     - relayed as raw bytes after the handshake, with ?token= appended
    here (a browser cannot set headers on a WebSocket handshake, which is why goose accepts ?token=).
    The client library that offers `acp.v1` is ours (cow/web/patches/acp-ui-goose-token.patch), because
    goose does not echo a subprotocol and RFC 6455 then fails the handshake.
"""
import argparse
import http.client
import json
import os
import secrets
import select
import shutil
import socket
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, parse_qs, urlencode, urlunparse

HOP_BY_HOP = {'connection', 'keep-alive', 'proxy-authenticate', 'proxy-authorization',
              'te', 'trailer', 'transfer-encoding', 'upgrade', 'content-length'}
# What the agent must never see: our edge credential. The worker has its own secret, injected below.
STRIP_ALWAYS = {'cookie', 'x-auth-request-user', 'x-forwarded-user', 'x-remote-user',
                'authorization'}

WORKERS = {}                  # user -> dict(proc, port, key, home, started)
LAST_FORWARD = []              # what we actually sent to a worker - see /gateway/debug-forwarded
THINK_STAMPS = []              # the last enable_thinking decisions - see /gateway/debug-thinking
# How much of the journal to keep, and serve. It has to be bigger than 'the last few requests': the
# controls ask for ONE row (the click that proves a switch or a thinking pick crossed the boundary) and
# they ask up to a minute later, while the staff tab's own extension polling appends a row per request.
# At 40 served / 80 kept those rows were evicted before the arm looked, which read as 'the page never
# asked' (measured 22 Dec: 'thinking-reaches-the-worker last=None' with the journal line present in
# journald). 400 rows of small dicts is nothing; losing the proof is the expensive failure.
RPC_STAMPS = []                # the last ACP methods the browser asked the worker for - /gateway/debug-rpc
# (user, id) -> (method, session_id) for a worker->browser REQUEST we still owe an answer to, so a reply
# can be stamped with what it answered. Bounded; evidence, never behaviour.
PENDING_INBOUND = {}
PENDING_INBOUND_KEEP = 400
RPC_STAMPS_KEEP = 400
MEMORY_STAMPS = []             # the last memory blocks written for a chat - /gateway/debug-memories
SESSION_EFFORT = {}            # (user, sessionId) -> thinking_effort the human picked by hand
STATE_EFFORT = {}              # profile -> the level profiles.yaml says to start on (thinking-derived)
USER_EFFORT = {}               # user -> their last picked level; a NEW chat must keep honouring it
LOCK = threading.Lock()
STATE = {'goose': '', 'homes': '', 'public_origin': '', 'static': '', 'extra_env': {},
         'profiles': {}, 'thinking': {}, 'pids': [], 'chat_folders': True,
         'memories': True,
         'profiles_path': '', 'profiles_mtime': 0.0, 'profiles_check': 0.0,
         'profiles_default': None}


# ---------------------------------------------------------- our model catalogue (edited at runtime)
#
# profiles.yaml is the only place a host or a model id is written down, and the web build's
# Settings > Models panel rewrites it in place (cow/web/backend.py validates, keeps a .bak and POSTs).
# Two consequences live HERE, in the process that starts the workers:
#   1. the file can move under a running service, so re-read it when its mtime changes instead of
#      restarting (a restart kills every in-flight goose worker and the tabs using them);
#   2. a worker's OPENAI_HOST / GOOSE_MODEL are fixed at exec, so editing a profile must DROP that
#      profile's live workers or the change would silently apply to nobody who is already connected.

def load_profiles_into_state(path):
    """Read profiles.yaml into STATE['profiles'] / ['thinking']. Raises on a surprise, which the two
    callers turn into 'keep what we had' - a half-parsed catalogue decides which model a user hits."""
    import yaml
    data = yaml.safe_load(open(path, encoding='utf-8')) or {}
    worker_env = data.get('worker_env') or {}
    profiles, thinking = {}, {}
    STATE_EFFORT.clear()
    for p in data.get('profiles') or []:
        if not (p.get('name') and p.get('host') and p.get('model')):
            raise ValueError(f'profile missing name/host/model: {p!r}')
        env = dict(worker_env)
        # OPENAI_HOST is precedence 1 over OPENAI_BASE_URL (crates/goose/src/providers/openai_def.rs:61-64),
        # so this is the spelling that actually lands.
        env.update({'OPENAI_HOST': p['host'], 'GOOSE_MODEL': p['model']})
        # goose reads the context window from the environment too (Config::get_goose_context_limit,
        # crates/goose/src/config/base.rs:1377), so 'context' in the panel is not decoration: it is what
        # the composer's token counter uses instead of the provider default.
        if p.get('context'):
            env['GOOSE_CONTEXT_LIMIT'] = str(int(p['context']))
        profiles[p['name']] = {k: str(v) for k, v in env.items() if v is not None}
        # profiles.yaml spells it 'thinking: on|off'; that string is the source of truth for the
        # per-request enable_thinking stamp.
        thinking[p['name']] = str(p.get('thinking', 'on')).lower() in ('on', 'true', 'yes', '1')
        # and 'effort: off|low|medium|high' is the level the composer's Thinking chip starts on. Derived
        # from thinking when not written, so one rule decides both what the chip shows and what we send.
        eff = str(p.get('effort', '') or '').strip().lower()
        STATE_EFFORT[p['name']] = eff if eff in ('off', 'low', 'medium', 'high') \
            else ('high' if thinking[p['name']] else 'off')
    STATE['profiles'] = profiles
    STATE['thinking'] = thinking
    STATE['profiles_default'] = data.get('default')
    STATE['profiles_mtime'] = os.path.getmtime(path)
    return data


def refresh_profiles(force=False):
    """Re-read profiles.yaml if it moved. Never raises: a bad edit by another operator must not take
    the socket down mid-conversation, so we keep the last good catalogue and log.

    force=True bypasses the 2 s throttle for the one caller that just WROTE the file and needs the new
    answer in the same request (backend.apply_profiles_edit deciding which workers to drop)."""
    path = STATE.get('profiles_path')
    if not path or not os.path.exists(path):
        return False
    now = time.time()
    if not force and now - STATE.get('profiles_check', 0.0) < 2.0:
        return False                                   # at most one stat every 2s, per request path
    STATE['profiles_check'] = now
    try:
        if os.path.getmtime(path) == STATE.get('profiles_mtime'):
            return False
        before = {k: dict(v) for k, v in (STATE.get('profiles') or {}).items()}
        load_profiles_into_state(path)
        after = {k: dict(v) for k, v in (STATE.get('profiles') or {}).items()}
        # What actually decides a running worker's provider is the environment it was EXEC'd with, so
        # compare that snapshot - not the yaml text. A thinking/effort edit is not in it and therefore
        # must not knock a live agent over; a context-window edit IS (GOOSE_CONTEXT_LIMIT), which is why
        # this is not just host/model.
        changed = [n for n in sorted(set(before) | set(after)) if before.get(n) != after.get(n)]
        STATE['profiles_changed'] = changed
        log(f"profiles re-read from {path}: {sorted(after)} changed={changed or 'none'}")
        try:
            for n in changed:
                invalidate_profile(n)
        except Exception as e:
            log(f'WARNING: profiles changed {changed} but dropping their workers failed ({e!r}); '
                f'the stale goose keeps answering on the old host until it is dropped')
        return True
    except Exception as e:
        log(f'WARNING: profiles reload refused ({e!r}); keeping {sorted(STATE["profiles"])}')
        return False


def env_snapshot(name=None):
    """The environment the gateway WOULD bake into a worker for each profile - what
    load_profiles_into_state built (OPENAI_HOST, GOOSE_MODEL, GOOSE_CONTEXT_LIMIT plus worker_env).

    This exists so 'did this profile change?' can be asked about the thing that is actually frozen at
    exec. Comparing only host/model (the first version) missed a profile edit that changed just `context`,
    so the panel could set a window and the running worker kept compacting against the old one -
    prove_compaction.py's worker-sees-our-limit arm is what caught it.
    """
    refresh_profiles()
    profiles = STATE.get('profiles') or {}
    if name is None:
        return {k: dict(v) for k, v in profiles.items()}
    return dict(profiles.get(name) or {})


def stop_worker(w, grace=3.0):
    """Really stop a worker. `proc.terminate()` alone was not enough: measured on the box, after
    'dropped 1 worker(s) of edited profile Flash' the goose process kept answering its port at the OLD
    GOOSE_CONTEXT_LIMIT, so the edit never took effect and prove_compaction's process-table arm stayed
    red. SIGTERM, wait, then SIGKILL - and only then believe it."""
    proc = w.get('proc')
    if proc is None:
        return True
    try:
        if proc.poll() is not None:
            return True
        proc.terminate()
        try:
            proc.wait(timeout=grace)
            return True
        except Exception:
            proc.kill()
            try:
                proc.wait(timeout=grace)
            except Exception:
                pass
            return proc.poll() is not None
    except Exception as e:
        log(f'WARNING: could not stop worker cleanly ({e!r})')
        return False


def invalidate_profile(name):
    """Drop cached workers of one profile (their model env is fixed at exec). Returns how many are
    actually gone - a worker that survives the kill is reported, not assumed."""
    dropped, stuck = [], []
    with LOCK:
        for k in [k for k in WORKERS if k.endswith('+' + str(name))]:
            w = WORKERS.pop(k)
            (dropped if stop_worker(w) else stuck).append(k)
    if dropped:
        log(f'dropped {len(dropped)} worker(s) of edited profile {name}')
    if stuck:
        log(f'WARNING: {len(stuck)} worker(s) of {name} ignored terminate and kill: {stuck}')
    return len(dropped)


def log(*a):
    print('[gateway]', *a, flush=True)


def free_port():
    s = socket.socket()
    s.bind(('127.0.0.1', 0))
    p = s.getsockname()[1]
    s.close()
    return p


def user_of(handler):
    """Who is this request from? SSO header first (nginx auth_request), then the local-proof forms."""
    for h in ('X-Auth-Request-User', 'X-Forwarded-User', 'X-Remote-User'):
        v = handler.headers.get(h)
        if v:
            return v.strip().lower()
    cookie = handler.headers.get('Cookie') or ''
    for part in cookie.split(';'):
        k, _, v = part.strip().partition('=')
        if k == 'cow_user' and v:
            return v.strip().lower()
    q = parse_qs(urlparse(handler.path).query)
    if q.get('as'):
        return q['as'][0].strip().lower()
    return None


def safe_user(u):
    return u and all(c.isalnum() or c in '.-_' for c in u) and len(u) <= 64


def profile_of(path):
    """?profile=<name> on an /acp request selects which model that worker talks to.

    The browser never names a host or a model: it names one of OUR profile labels, and the map comes
    from profiles.yaml server-side (STATE['profiles']). An unknown label falls back to the default
    worker rather than failing, so a stale tab still chats.
    """
    try:
        q = parse_qs(urlparse(path).query)
    except Exception:
        return None
    p = (q.get('profile') or [None])[0]
    return p or None


def ensure_agents_rules(home):
    """Put the harness rule in the place goose already reads on EVERY request: <home>/config/AGENTS.md.

    Shane, 19 Dec, pasted the rule and said it is an ALL requirement: 'they're fenced code blocks in
    Markdown, one command per block under numbered steps. The box and copy button aren't from the AI. It only
    writes plain text, and the chat app draws the rest... Put the rule in the system prompt or a rules file
    (CLAUDE.md, AGENTS.md) that the harness sends with every request.'

    Two facts decided the placement, both read from this tree rather than assumed:
      * goose loads a global hints file from its config dir (crates/goose/src/hints/load_hints.rs:232
        global_hint_paths -> Paths::in_config_dir('AGENTS.md')), and Paths::config_dir() honours
        GOOSE_PATH_ROOT (crates/goose/src/config/paths.rs:41-48) - which is exactly the home we set per
        user+profile. So one file per home covers every chat that home runs, with no per-chat writes and no
        AGENTS.md littering the chat folder (where it would show up in the Outputs rail as something the
        agent 'produced').
      * the small local fleets we run copy a SAMPLE more reliably than they follow a description
        ('Keep the example in there'), so the rule below carries his example verbatim.

    Ours to refresh, not to own: a file carrying our marker is rewritten when the rule changes, and a file a
    human wrote themselves (no marker) is left completely alone.
    """
    cfg_dir = os.path.join(home, 'config')
    path = os.path.join(cfg_dir, AGENTS_RULES_FILENAME)
    try:
        if os.path.isfile(path):
            with open(path, 'r', encoding='utf-8', errors='replace') as fh:
                now = fh.read()
            if AGENTS_RULES_MARKER not in now:
                log(f'agents rules left alone (written by a human): {path}')
                return False
            if now == AGENTS_RULES_TEXT:
                return False
        os.makedirs(cfg_dir, exist_ok=True)
        with open(path, 'w', encoding='utf-8') as fh:
            fh.write(AGENTS_RULES_TEXT)
        log(f'agents rules written: {path} ({len(AGENTS_RULES_TEXT)} bytes)')
        return True
    except OSError as e:
        # a rules file is polish; a home that cannot take one must still start a chat
        log(f'agents rules skipped for {home}: {e!r}')
        return False


AGENTS_RULES_FILENAME = 'AGENTS.md'
AGENTS_RULES_MARKER = '# written by cow/web/gateway.py'
AGENTS_RULES_TEXT = AGENTS_RULES_MARKER + ' - the team rule for how to give a person a command.\n' + '''
## Commands for the user to run

A person copies a command; they do not retype one. Prose they have to retype is how a small fleet
gets a bad afternoon, so when you tell someone to run something, finish the answer with ONE fenced
```json block in exactly this shape:

```json
{"steps":[
  {"title":"Extract the kit","lang":"powershell","command":"Expand-Archive $HOME\\Downloads\\kit.zip"},
  {"title":"Dry run","lang":"powershell","command":"pwsh $HOME\\Downloads\\kit\\kit.ps1"},
  {"title":"Apply, only if the dry run ends clean","lang":"powershell","command":"pwsh $HOME\\Downloads\\kit\\kit.ps1 -Apply"}
]}
```

Rules for that block:
- One step per entry. Never put two steps in one `command`.
- `command` holds ONLY the runnable line: no prompt characters (`PS>`, `$`), no comments, no output,
  no trailing explanation.
- Write every command out in full. Never say "same as above with -Apply".
- `lang` is the shell (`powershell`, `bash`) so the card can say which one it is.
- `title` is one short line saying what the step does. Put the safety note there, not in the command
  ("Apply, only if the dry run ends clean").
- Order: extract, dry run, apply. Apply is always its own step.
- The UI turns this block into numbered cards with a copy button, so do NOT also paste the same
  commands as prose or as extra code blocks - say the reasoning in prose, put the commands once, in
  the json block.
- Use inline `code` for file names and flags in a sentence, never for a command to run.
- If you have nothing for the person to run, leave the block out. Never invent a step to fill it.
- The shape above is an EXAMPLE, not a template to copy back. Never send `...`, an ellipsis, or a quoted
  "..." anywhere in the block: every `command` is a real line you would paste yourself, and every `title`
  says what that line does. One block only, at the very end.
- Before you send, CHECK the answer ends with that json block whenever you named a command anywhere
  above it. A smaller model that wrote the commands as prose, or as a plain ```powershell block, has
  not finished the answer: rewrite them into the json block and delete the other copies. The person
  has nothing to copy without it, which makes the reply useless even when the advice is right.
'''


# ------------------------------------------------------------------ memories (person + per chat)
#
# His spec (pasted 20 Dec, [all]): memories/user.md carries what goose knows about the PERSON, and
# memories/chats/<session_id>.md what it knows about ONE chat; both are read FROM DISK EVERY TURN and put in
# front of the model as <user_memory> / <chat_memory>; memory_rules.md says when to write. Two of those words
# decide where the code goes on this surface:
#   - 'every turn' - goose loads the working directory's hints file on every prompt build
#     (crates/goose/src/agents/prompt_manager.rs:90 with_hints -> load_hint_files(working_dir, ...)), and the
#     chat's cwd IS its own folder (chat_new_session). So rewriting <chat folder>/AGENTS.md as the prompt
#     leaves the tab injects that chat's memory for THAT turn, from disk, with no restart and no Rust build.
#     The per-home copy is the same trick for the person file: goose reads <home>/config/AGENTS.md as a global
#     hint (hints/load_hints.rs:241 Paths::in_agents_home_dir), which is how the commands rule already gets in.
#   - 'the PERSON, not the profile' - a staff member's chats live under homes/<user>, while the worker runs
#     with GOOSE_PATH_ROOT=homes/<user>__<profile>. Memories therefore live in the PERSON's tree and are
#     LINKED into each profile home (the same shape as link_shared_sessions for data/sessions), so switching
#     Fast -> Deep does not amnesia the person.
#
# The caps are the other half of the spec (8 KB person, 4 KB chat) and they are enforced on the WRITE path in
# backend.py (/api/memories), where an over-cap save is an ERROR and never a silent cut.
MEMORY_USER_CAP = 8192
MEMORY_CHAT_CAP = 4096
MEMORY_RULES_CAP = 4096
MEMORY_FILENAME_USER = 'user.md'
MEMORY_DIR_CHATS = 'chats'
MEMORY_FILENAME_RULES = 'memory_rules.md'
MEMORY_FILE_MARKER = '# written by cow/web/gateway.py (memory)'
MEMORY_SECTION_MARKER = '# memory (cow/web/gateway.py)'

MEMORY_BLOCK_USER = 'user_memory'
MEMORY_BLOCK_CHAT = 'chat_memory'
MEMORY_RULES_DEFAULT = """# When to write a memory

Write a memory when it would be STUPID to ask the same thing twice. Anything else is noise.

- `user.md` (the person): their name, role, machines, standing preferences, decisions they have already
  made, the words they use for things. Never a one-off question.
- `chats/<session_id>.md` (this chat): the task, the state of it, what was tried and failed, the next action.
  This file is thrown away with the chat, so be specific and be short.
- Write after the exchange that taught you the thing, not at the end of the session - a memory saved late is
  a memory lost to a closed tab.
- Keep the file as short bullet lines. It is re-sent to the model every turn, so every line costs attention.
- If the file is full, the save is REFUSED with an error. Delete or shorten something; do not let the tail be
  cut silently.
"""


def memories_root(user):
    """homes/<user>/memories - the PERSON's memory, shared by every profile home of theirs."""
    return os.path.join(STATE['homes'], user, 'memories')


def chat_memory_dir(user, sid):
    return os.path.join(memories_root(user), MEMORY_DIR_CHATS)


def chat_memory_path(user, sid):
    safe = _safe_sid(sid)
    if not safe:
        return None
    return os.path.join(memories_root(user), MEMORY_DIR_CHATS, f'{safe}.md')


def user_memory_path(user):
    return os.path.join(memories_root(user), MEMORY_FILENAME_USER)


def memory_rules_path(user):
    return os.path.join(memories_root(user), MEMORY_FILENAME_RULES)


def read_memory_file(path, cap=0):
    """The bytes of a memory file, or '' when absent. A file that cannot be read is '' with a log line:
    a memory that will not load must not take a chat down, and it must not look like an empty memory."""
    if not path:
        return ''
    try:
        with open(path, encoding='utf-8', errors='replace') as fh:
            text = fh.read()
    except FileNotFoundError:
        return ''
    except OSError as e:
        log(f'memory unreadable {path}: {e!r}')
        return ''
    if cap and len(text.encode('utf-8')) > cap:
        # never a silent cut on the READ path either: say so, so a person can go shorten the file
        return text[:cap] + f'\n... (truncated: the file is over {cap} bytes - shorten it)\n'
    return text


def ensure_memory_files(user, sid=None):
    """Create the person's memories tree, seed memory_rules.md once, and - when a chat is named - lay the
    BLANK files that chat's own instructions tell the agent to read.

    Ours to write, never to own: a rules file a human edited (no marker) is left exactly as they left it,
    same policy as ensure_agents_rules. The blank files are the second half of that promise: the AGENTS.md
    we write every turn names memories/user.md and memories/chats/<sid>.md, and the agent goes and Reads
    them. Measured on the box, that made the first two calls of his new chat come back
    'No such file or directory (os error 2)' - user.md had never been created, and the chat file only
    appeared when the auto-capture ran at the END of the turn. An empty file is the honest state of 'this
    person has not saved a memory yet', it costs nothing, and Settings > Memories still shows 0 bytes.
    Never truncates an existing file: that would be somebody's memory.
    """
    out = {'root': memories_root(user), 'created': []}
    try:
        os.makedirs(os.path.join(memories_root(user), MEMORY_DIR_CHATS), exist_ok=True)
        rules = memory_rules_path(user)
        if not os.path.isfile(rules):
            with open(rules, 'w', encoding='utf-8') as fh:
                fh.write(MEMORY_FILE_MARKER + '\n' + MEMORY_RULES_DEFAULT)
            out['rules_seeded'] = True
        else:
            out['rules_seeded'] = False
        for path in memory_files_expected(user, sid):
            try:
                if os.path.exists(path):
                    continue
                parent = os.path.dirname(path)
                if parent:
                    os.makedirs(parent, exist_ok=True)
                with open(path, 'a', encoding='utf-8'):
                    pass                          # 'a' creates; it can never rewrite what is there
                out['created'].append(os.path.relpath(path, memories_root(user)))
            except OSError as e:
                log(f'WARNING: could not create memory file {path} ({e!r})')
        if out['created']:
            log(f'memory files created blank user={user} session={str(sid)[:40]} files={out["created"]}')
        return out
    except OSError as e:
        log(f'memory tree unavailable for {user}: {e!r}')
        out['error'] = repr(e)[:120]
        return out


def memory_files_expected(user, sid=None):
    """The memory files a turn's instructions point the agent at. One place, so the promise and the files
    cannot drift apart: whatever this returns is what ensure_memory_files lays and what the prompt path
    asks for."""
    root = memories_root(user)
    paths = [os.path.join(root, 'user.md')]
    sid_s = str(sid or '').strip()
    if sid_s:
        paths.append(os.path.join(root, MEMORY_DIR_CHATS, f'{sid_s[:80]}.md'))
    return paths


def link_person_memories(home, user):
    """Point a profile home's memories/ at the person's, so the memory does not change when the model does."""
    shared = memories_root(user)
    own = os.path.join(home, 'memories')
    try:
        os.makedirs(shared, exist_ok=True)
        if home == os.path.join(STATE['homes'], user):
            return False                      # that IS the person's tree
        if os.path.islink(own):
            return False
        if os.path.isdir(own):
            import shutil as _sh
            backup = own + '.was-a-dir'
            if os.path.exists(backup):
                _sh.rmtree(backup)
            os.rename(own, backup)
            log(f'moved {own} aside to {backup} to share memories across profiles')
        os.symlink(shared, own)
        log(f'{home}/memories -> {shared}')
        return True
    except OSError as e:
        # a worker must still start if the convenience fails; it just keeps its own memories that way
        log(f'WARNING: could not share memories for {home} ({e!r})')
        return False


def inject_memories(user, folder, sid):
    """Put the memory where goose reads it on EVERY turn: the chat's own AGENTS.md.

    Why a file and not the prompt body: goose builds the system prompt per turn and reads the working
    directory's context files as it does (crates/goose/src/agents/prompt_manager.rs:227 with_hints ->
    hints/load_hints.rs:160 load_hint_files over get_context_filenames() = .goosehints + AGENTS.md). The
    chat's cwd IS its own folder (chat_new_session), so <chat folder>/AGENTS.md is read on THAT chat's next
    prompt and never on another chat's - which is the per-chat scope the spec asks for, with no restart and
    no Rust build to wait for. The person block travels in the same file (it is the PERSON's memory and it
    belongs to every one of their chats), and the rules go with it so the model knows when to write.

    Returns a small dict for the log line, so a control can prove the bytes went in instead of trusting that
    the code path ran.
    """
    out = {'user_bytes': 0, 'chat_bytes': 0, 'file': None}
    if not folder:
        out['skipped'] = 'no chat folder'
        return out
    try:
        ensure_memory_files(user)
        rules = read_memory_file(memory_rules_path(user), MEMORY_RULES_CAP).strip()
        user_text = read_memory_file(user_memory_path(user), MEMORY_USER_CAP).strip()
        chat_text = read_memory_file(chat_memory_path(user, sid), MEMORY_CHAT_CAP).strip()
        blocks = []
        if rules:
            blocks.append('## Memory rules' + chr(10) + chr(10) + rules)
        # ...and WHERE, because the files are not in this chat's working directory and a model with no
        # address will invent one - a guessed path is a memory nobody can ever find again. Only when there
        # is a memory story at all: a chat with no rules, no person file and no chat file gets no section
        # (that is what the 'take our section OUT' path below is for).
        chat_path = chat_memory_path(user, sid)
        if rules or user_text or chat_text:
            blocks.append(chr(10).join([
            '## Where to write a memory',
            '',
            '- About this person: `' + str(user_memory_path(user)) + '` (cap '
            + str(MEMORY_USER_CAP) + ' bytes)',
            '- About THIS chat: `' + str(chat_path) + '` (cap ' + str(MEMORY_CHAT_CAP) + ' bytes)',
            '- Read the file first, then write the whole file back with your file tools. If the result would '
            'go over the cap, shorten it - never let the tail be cut silently.',
            '- Lines starting with `- [auto] ` are the systems own rolling note (one per turn). Leave them '
            'or delete them; do not rewrite one into something else.',
        ]))
        if user_text:
            blocks.append('<' + MEMORY_BLOCK_USER + '>' + chr(10) + user_text
                          + chr(10) + '</' + MEMORY_BLOCK_USER + '>')
            out['user_bytes'] = len(user_text.encode('utf-8'))
        if chat_text:
            blocks.append('<' + MEMORY_BLOCK_CHAT + '>' + chr(10) + chat_text
                          + chr(10) + '</' + MEMORY_BLOCK_CHAT + '>')
            out['chat_bytes'] = len(chat_text.encode('utf-8'))
        path = os.path.join(folder, AGENTS_RULES_FILENAME)
        if not blocks:
            # nothing to say: take OUR section OUT rather than leaving a stale one behind - a memory the
            # person deleted must stop being injected on the very next turn
            out['file'] = _write_memory_md(path, '')
            return out
        out['file'] = _write_memory_md(path, chr(10).join(blocks))
        return out
    except OSError as e:
        log(f'memory inject skipped user={user} ({e!r})')
        out['error'] = repr(e)[:120]
        return out


def _write_memory_md(path, body):
    """Write (or clear) OUR section inside an AGENTS.md, leaving anyone else's text alone.

    Two writers can share this file: the chat's human may keep their own AGENTS.md and goose may write one.
    So our section is delimited by a marker and everything before it is preserved verbatim; with no marker
    and content that is not ours, we do not touch it and SAY so - losing a person's rules file to our
    convenience is the kind of bug that ends a rollout.
    """
    try:
        now = ''
        if os.path.isfile(path):
            with open(path, encoding='utf-8', errors='replace') as fh:
                now = fh.read()
        head, sep, _tail = now.partition(MEMORY_SECTION_MARKER)
        if not sep and now.strip() and not now.startswith(AGENTS_RULES_MARKER):
            return 'human-owned'
        new = head.rstrip() + ((chr(10) + chr(10) + MEMORY_SECTION_MARKER + chr(10) + body) if body else '')
        new = (new + chr(10)) if new else ''
        if new == now:
            return 'same'
        os.makedirs(os.path.dirname(path), exist_ok=True)
        tmp = f'{path}.tmp.{os.getpid()}'
        with open(tmp, 'w', encoding='utf-8') as fh:
            fh.write(new)
        os.replace(tmp, path)
        return f'{len(new)} bytes'
    except OSError as e:
        log(f'memory file skipped {path}: {e!r}')
        return f'error {type(e).__name__}'


def provision_home(home, spec, user=None, profile=None):
    """Give a fresh goose home the tools staff need, so 'run a command' is a real tool call.

    Why here: a per-user GOOSE_PATH_ROOT starts empty, and goose serve enables no extensions until one
    is configured (crates/goose/src/config/extensions.rs reads the `extensions:` map; a builtin entry is
    `{enabled: true, type: builtin, name: developer}` - crates/goose/src/agents/extension_config.rs:55).
    With nothing enabled the agent answers from memory and the Desktop tool cards never appear, which
    looks like a broken GUI rather than an unconfigured agent.

    We write it once, only when absent, so an operator's edit to a home wins on every later start.
    A NEW profile home inherits the user's existing config (their extension choices), then diverges -
    see profile_home() for why config has to be per profile.
    """
    cfg_dir = os.path.join(home, 'config')
    cfg = os.path.join(cfg_dir, 'config.yaml')
    if os.path.exists(cfg):
        return False
    os.makedirs(cfg_dir, exist_ok=True)
    # inherit: the user's base home, then any other profile home of theirs
    if user:
        for cand in ([os.path.join(STATE['homes'], user, 'config', 'config.yaml')]
                     + [os.path.join(STATE['homes'], d, 'config', 'config.yaml')
                        for d in sorted(os.listdir(STATE['homes']))
                        if d.startswith(f'{user}__') and d != os.path.basename(home)]):
            try:
                if os.path.isfile(cand):
                    shutil.copyfile(cand, cfg)
                    log(f'seeded {cfg} from {cand}')
                    return True
            except OSError:
                pass
    enabled = spec.get('enabled_extensions') or ['developer']
    body = {'extensions': {k: {'enabled': True, 'type': 'builtin', 'name': k} for k in enabled}}
    try:
        import yaml
        text = yaml.safe_dump(body, sort_keys=False)
    except Exception:
        text = ''.join(f'extensions:\n') + ''.join(
            f'  {k}:\n    enabled: true\n    type: builtin\n    name: {k}\n' for k in enabled)
    with open(cfg, 'w', encoding='utf-8') as fh:
        fh.write('# written by cow/web/gateway.py on first worker start for this user.\n'
                 '# Tools staff need to do the job; delete this file to manage the home by hand.\n' + text)
    log(f'provisioned {cfg} extensions={enabled}')
    return True


def worker_for_profile(user, profile):
    """(worker, profile_used). Two profiles for one user are two goose serve processes, because goose
    reads its provider from the environment at startup (crates/goose/src/providers/factory.rs).

    And they are two HOMES, not two processes over one home. Measured on sggs-llm-webui after staff saw
    `Resource not found (404) at http://10.58.1.2:8000/v1/chat/completions: The model qwen3.8-flash-next
    does not exist`: both workers' /proc/<pid>/environ carried the RIGHT pair (Fast -> 10.58.1.2 +
    qwen4-35b-a3b, Flash -> 10.24.1.1 + qwen3.8-flash-next) while GOOSE_PATH_ROOT was
    /srv/goose-web/homes/staff01 for both. goose persists the model it uses in that home's config, so a
    turn on Flash rewrote the model the Fast worker then read - host from one profile, model from the
    other. One home per profile is what makes the pair travel together again; the chat history stays
    shared through a symlinked data/sessions, because 'my conversations' is a person, not a model.
    """
    refresh_profiles()        # 2s-throttled stat; the panel may have moved this profile to another host
    entry = STATE['profiles'].get(profile) if profile else None
    if not entry:
        return worker_for(user), None
    return (worker_for(user, env_extra=dict(entry), key=f'{user}+{profile}',
                       home=profile_home(user, profile), profile=profile), profile)


def profile_home(user, profile):
    """homes/<user>__<profile> - a goose home holds the provider AND the model goose last used, so two
    profiles over one home is one shared config with two different answers. Sanitised: the profile label
    comes from the query string and must not be able to name a path."""
    if not profile:
        return os.path.join(STATE['homes'], user)
    safe = ''.join(c for c in profile if c.isalnum() or c in '.-_')[:32] or 'default'
    return os.path.join(STATE['homes'], f'{user}__{safe}')


def link_shared_sessions(home, user):
    """Sessions live in the user's base home so switching models does not hide yesterday's chat.
    Only the sessions directory is shared; config and state (the things that carry a model) are not."""
    shared = os.path.join(STATE['homes'], user, 'data', 'sessions')
    own_parent = os.path.join(home, 'data')
    own = os.path.join(own_parent, 'sessions')
    try:
        os.makedirs(shared, exist_ok=True)
        os.makedirs(own_parent, exist_ok=True)
        if home == os.path.join(STATE['homes'], user):
            return                              # that IS the shared dir
        if os.path.islink(own):
            return
        if os.path.isdir(own):
            # a home created before this change: move its sessions into the shared dir, don't lose them
            import shutil as _sh
            backup = own + '.was-a-dir'
            if os.path.exists(backup):
                _sh.rmtree(backup)
            os.rename(own, backup)
            log(f'moved {own} aside to {backup} to share sessions across profiles')
        os.symlink(shared, own)
        log(f'{home}/data/sessions -> {shared}')
    except OSError as e:
        # Never fail a worker start over a convenience: worst case that profile keeps its own history.
        log(f'WARNING: could not share sessions for {home} ({e!r})')


def worker_for(user, env_extra=None, key=None, home=None, profile=None):
    """The user's goose serve, started on first use. One process per home is the isolation unit.

    env_extra lets a caller vary the worker environment per profile (OPENAI_HOST / GOOSE_MODEL) and
    `key` keeps those workers apart - the same user on Fast and on Deep is two processes, because goose
    reads its provider from the environment at startup. The secret stays ours either way.
    """
    cache_key = key if key is not None else user
    with LOCK:
        w = WORKERS.get(cache_key)
        if w:
            # A cached worker that has died poisons every later request: the caller connects to its port
            # and gets ConnectionRefused forever, because nothing else clears the entry. Seen on
            # sggs-llm-webui right after the workers were killed to switch to per-profile homes - the
            # gateway kept handing out the dead port and the browser never reloaded. Check liveness here,
            # at the one place that owns the cache.
            try:
                alive = w['proc'].poll() is None
            except Exception:
                alive = False
            if alive:
                return w
            log(f'cached worker key={cache_key} is dead (exit={getattr(w["proc"], "returncode", "?")}); '
                f'starting a fresh one')
            WORKERS.pop(cache_key, None)
        home = home or os.path.join(STATE['homes'], user)
        os.makedirs(home, exist_ok=True)
        if home != os.path.join(STATE['homes'], user):
            link_shared_sessions(home, user)
            link_person_memories(home, user)   # memories are the person's, not the profile's
        provision_home(home, STATE.get('provision') or {}, user=user, profile=profile)
        ensure_agents_rules(home)   # the command-format rule goose sends with every request
        port = free_port()
        key_secret = 'goose-acp-' + secrets.token_urlsafe(24).replace('-', 'x').replace('_', 'x')[:32]
        env = dict(os.environ)
        env.update({
            'GOOSE_PATH_ROOT': home,
            'GOOSE_SERVER__SECRET_KEY': key_secret,
            'GOOSE_DISABLE_KEYRING': '1',
            'GOOSE_TELEMETRY_ENABLED': 'false',
            'GOOSE_DISABLE_UPDATE_CHECK': '1',
        })
        env.update(STATE['extra_env'])
        env.update(env_extra or {})
        cmd = [STATE['goose'], 'serve', '--host', '127.0.0.1', '--port', str(port),
               '--platform', 'desktop']
        if STATE['public_origin']:
            cmd += ['--allowed-origin', STATE['public_origin']]
        log(f'starting worker key={cache_key} user={user} port={port} home={home} '
            f'model={env.get("GOOSE_MODEL", "-")}')
        proc = subprocess.Popen(cmd, env=env, cwd=home,
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        STATE['pids'].append(proc.pid)
        w = {'proc': proc, 'port': port, 'key': key_secret, 'home': home, 'started': time.time()}
        # Do not hand out a worker that is not listening yet: the first prompt would just fail.
        deadline = time.time() + 60
        while time.time() < deadline:
            if proc.poll() is not None:
                log(f'worker key={cache_key} DIED exit={proc.returncode}')
                raise RuntimeError(f'goose serve exited ({proc.returncode}) for {cache_key}')
            try:
                c = http.client.HTTPConnection('127.0.0.1', port, timeout=2)
                c.request('GET', '/health')
                r = c.getresponse()
                ok = r.status == 200
                r.read()
                c.close()
                if ok:
                    break
            except Exception:
                pass
            time.sleep(0.25)
        else:
            proc.terminate()
            raise RuntimeError(f'goose serve never became healthy for {cache_key}')
        WORKERS[cache_key] = w
        log(f'worker ready key={cache_key} in {time.time() - w["started"]:.1f}s')
        return w


def record_forward(kind, user, port, headers):
    """Keep what we ACTUALLY sent, so the control can assert on the wire, not on my reading of it.

    This is the same code path that sends, so it cannot disagree with the request - and it masks the
    secret so /gateway/debug-forwarded is safe to look at.
    """
    masked = {}
    for k, v in headers.items():
        lk = k.lower()
        if 'secret' in lk or lk == 'token' or 'authorization' in lk:
            masked[k] = f'<set {len(str(v))} chars>'
        else:
            masked[k] = v
    LAST_FORWARD.append({'kind': kind, 'user': user, 'port': port, 't': time.time(), 'headers': masked})
    del LAST_FORWARD[:-20]


def stamp_thinking(user, method, path, body):
    """Put the profile's thinking choice on EVERY prompt, not just the ones our own page sends.

    Why here: staff now use Goose Desktop's renderer, whose prompts go straight to the worker over the
    gateway's ACP relay - backend.py's per-request _meta never sees them. vLLM's Qwen models read
    chat_template_kwargs.enable_thinking per request (a worker-level env would make the whole profile
    agree forever), so the gateway stamps it as the request passes, merging with anything the client
    already set. profiles.yaml stays the single source of truth (thinking_default per profile).
    """
    if method != 'POST' or not body:
        return body, None
    try:
        msg = json.loads(body)
    except Exception:
        return body, None
    if not isinstance(msg, dict) or not str(msg.get('method', '')).endswith('session/prompt'):
        return body, None
    profile = profile_of(path)
    refresh_profiles()                # 'thinking' lives in profiles.yaml, which the panel may have just edited
    params = msg.get('params')
    if not isinstance(params, dict):
        return body, None
    # Same rule as the websocket path: a level the human picked for THIS profile wins, then the session's
    # own choice, then the profile's default in profiles.yaml. Keyed by profile so a High chosen on Fast
    # does not turn thinking on for Flash.
    with LOCK:
        chosen = effective_effort(user, profile, params.get('sessionId'))
    want = (chosen != 'off') if chosen else bool(STATE['thinking'].get(profile, True))
    if not isinstance(params, dict):
        return body, None
    meta = params.get('_meta')
    if not isinstance(meta, dict):
        meta = {}
        params['_meta'] = meta
    kwargs = meta.get('chat_template_kwargs')
    if not isinstance(kwargs, dict):
        kwargs = {}
        meta['chat_template_kwargs'] = kwargs
    if 'enable_thinking' not in kwargs:
        kwargs['enable_thinking'] = bool(want)
    log(f'thinking stamped user={user} profile={profile} enable_thinking={kwargs["enable_thinking"]}')
    with LOCK:
        THINK_STAMPS.append({'t': time.time(), 'user': user, 'profile': profile,
                             'enable_thinking': kwargs['enable_thinking'],
                             # name the chat, so a control can ask about ITS prompt instead of 'the last
                             # thing this user did' (see the ws stamp site below for why that mattered)
                             'session_id': (params or {}).get('sessionId'),
                             'prompt_id': msg.get('id')})
    return json.dumps(msg).encode(), kwargs['enable_thinking']


def _brief(v, limit=80):
    """A value from an ACP frame, safe to keep in a ring buffer: short, never a prompt."""
    if isinstance(v, (dict, list)):
        return json.dumps(v, default=str)[:limit]
    return str(v)[:limit]


# The inspection cap (a payload this big is not a prompt we need to stamp) and a HARD ceiling past which we
# stop believing the header: waiting for a 1 TB 'frame' is how a pipe becomes a dam.
WS_FRAME_MAX = 1 << 20
WS_FRAME_HARD = 64 << 20
WS_PASSTHROUGH = []          # what we forwarded without reading, newest last - see /gateway/debug-chats


def _ws_pass(why, opcode, n):
    try:
        WS_PASSTHROUGH.append({'t': time.time(), 'why': why, 'opcode': opcode, 'bytes': n})
        if len(WS_PASSTHROUGH) > 50:
            del WS_PASSTHROUGH[:-50]
    except Exception:
        pass


def _ws_take_frame(buf):
    """One complete client->server WebSocket frame from the front of buf, or None ONLY if bytes are still in
    flight.

    Permissive on CONSUMPTION, conservative on INSPECTION, and the reason is the bug this file already fixed on
    the other side (see _ws_take_server_frame): the pump keeps what we do not consume in `pending` and re-prepends
    it to the next read, so a frame we DECLINE does not merely go unexamined - it blocks EVERY browser frame
    behind it, forever, because the bytes of the declined frame are all already here. A browser ping/pong/close,
    a fragmented first chunk, an unmasked frame or a prompt bigger than our cap therefore used to park the pipe
    with the session/prompt queued behind it: the staff tab then sat on 'no answer yet - still waiting on the
    model' while the worker had never been asked.

    So slice by length for every opcode and only LOOK at a masked text/binary payload within the cap. Anything
    else returns (consumed, opcode, b''): the caller re-encodes nothing and forwards those bytes untouched, which
    is what 'the relay stays a pipe' always promised. None now means exactly one thing - not all the bytes are
    here yet - so we never forward half a frame either.
    """
    if len(buf) < 2:
        return None
    b0, b1 = buf[0], buf[1]
    opcode = b0 & 0x0F
    masked = bool(b1 & 0x80)
    fin = bool(b0 & 0x80)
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
    if ln > WS_FRAME_HARD:
        # the header is not to be believed; forward what we have instead of waiting for a number
        _ws_pass('declared length past the hard ceiling', opcode, len(buf))
        return len(buf), opcode, b''
    if masked:
        if len(buf) < i + 4:
            return None
        key = buf[i:i + 4]
        i += 4
    else:
        key = None
    if len(buf) < i + ln:
        return None                          # genuinely still arriving: the ONLY reason to hold bytes
    if key is None or opcode not in (0x1, 0x2) or not fin or ln > WS_FRAME_MAX:
        why = ('unmasked' if key is None else
               'control/continuation opcode' if opcode not in (0x1, 0x2) or not fin else
               'payload over the inspection cap')
        _ws_pass(why, opcode, ln)
        return i + ln, opcode, b''           # pass through untouched, do not inspect, do not hold
    payload = bytes(buf[i:i + ln])
    return i + ln, opcode, bytes(c ^ key[j % 4] for j, c in enumerate(payload))


def _ws_encode(payload, opcode):
    """A masked client->server frame (the client MUST mask; the worker will reject it otherwise)."""
    import os as _os
    key = _os.urandom(4)
    ln = len(payload)
    head = bytearray([0x80 | opcode])
    if ln < 126:
        head.append(0x80 | ln)
    elif ln < (1 << 16):
        head.append(0x80 | 126)
        head += ln.to_bytes(2, 'big')
    else:
        head.append(0x80 | 127)
        head += ln.to_bytes(8, 'big')
    head += key
    return bytes(head) + bytes(c ^ key[j % 4] for j, c in enumerate(payload))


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
    # 'chat-' prefix because a chat with no turn yet has no title of its own, and Desktop falls back to the
    # basename of the working dir - so staff would otherwise see a bare '20261218-030404-a39d77' in the
    # sidebar where the name belongs. 'chat-...' at least reads like a conversation.
    folder = os.path.join(_chat_root(user),
                          f"chat-{time.strftime('%Y%m%d-%H%M%S')}-{secrets.token_hex(3)}")
    try:
        os.makedirs(folder, exist_ok=True)
        return folder
    except OSError as e:
        log(f'chat folder {folder}: {e}')
        return None


def chat_remember(user, sid, folder, source, profile=None):
    """Record sid -> folder, twice. The index is what list/delete read today; the marker beside the files
    survives an index write lost to the other process (backend.py also writes this file).

    It also records WHICH PROFILE (model) the chat was created on. That is the whole point of the marker for
    routing: the profile used to be a property of the PERSON, held in memory, so a service restart silently
    moved staff onto the default model mid-chat (measured 20 Dec: a chat created on Deep at 15:31 had its
    next prompt served by the Fast worker at 15:56 after my restart, and goose 404'd asking Deep's model of
    Fast's host). The chat, not the person, owns the model.
    """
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
                       'profile': profile, 't': time.time()}, fh)
    except OSError as e:
        log(f'chat marker write {folder}: {e}')
    with LOCK:
        CHAT_LOG.append({'t': time.time(), 'user': user, 'session': sid,
                         'folder': folder, 'via': source, 'profile': profile})
        del CHAT_LOG[:-60]
    log(f'chat folder bound user={user} session={sid} via={source} profile={profile} folder={folder}')
    return True


def _chat_marker_folder(user, sid):
    """Where this chat's marker lives. chat_own_folder already reads the index AND scans the markers, so
    there is exactly one resolver; the only reason this wrapper exists is that a broad except here once
    turned a NameError into a legitimate-looking 'no binding'. Log, do not swallow."""
    try:
        return chat_own_folder(user, sid)
    except Exception as e:
        log(f'chat marker lookup failed user={user} sid={sid}: {e!r}')
        return None


def chat_profile(user, sid):
    """The profile this chat is on, or None. Read from disk, so a service restart cannot lose it.

    A chat's profile belongs to the CHAT, but it is not immutable: when staff move this chat to another
    model with the chip, the record moves with it (chat_set_profile) - otherwise the server keeps honouring
    the old binding and silently undoes the click they just made.
    """
    try:
        folder = _chat_marker_folder(user, sid)
        if not folder:
            return None
        path = os.path.join(folder, '.goose-web-chat.json')
        if not os.path.isfile(path):
            return None
        with open(path, 'r', encoding='utf-8') as fh:
            data = json.load(fh)
        p = data.get('profile')
        return str(p) if isinstance(p, str) and p else None
    except Exception as e:
        # log it: an exception here looks exactly like 'this chat has no binding', which is how a broken
        # name would hide forever and quietly send every chat to the user default
        log(f'chat_profile failed user={user} sid={sid}: {e!r}')
        return None


def chat_set_profile(user, sid, profile):
    """Move a chat to another model, durably. Returns True when the record changed.

    Without this, my per-chat fix would have become a new bug: the server would keep serving the profile the
    chat was created on and the chip's click would appear to do nothing.
    """
    if not profile:
        return False
    try:
        folder = _chat_marker_folder(user, sid)
        if not folder:
            # a chat the browser created that we never bound (lost reply): make the predictable folder and
            # bind it, so the choice has somewhere to live instead of being dropped on the floor
            folder = os.path.join(_chat_root(user), _safe_sid(sid))
            os.makedirs(folder, exist_ok=True)
        path = os.path.join(folder, '.goose-web-chat.json')
        if not os.path.isfile(path):
            return bool(chat_remember(user, sid, folder, 'profile-switch', profile))
        with open(path, 'r', encoding='utf-8') as fh:
            data = json.load(fh)
        if data.get('profile') == profile:
            return False
        data['profile'] = profile
        data['profile_changed_at'] = time.time()
        tmp = path + '.tmp'
        with open(tmp, 'w', encoding='utf-8') as fh:
            json.dump(data, fh)
        os.replace(tmp, path)
        log(f'chat profile moved user={user} session={_safe_sid(sid)} profile={profile}')
        return True
    except Exception as e:
        log(f'chat profile move failed user={user} sid={sid}: {e!r}')
        return False


def _pending_parts(value):
    """(folder, t, profile) from a pending entry, tolerating the older 2-tuple shape."""
    folder = value[0]
    t = value[1] if len(value) > 1 else time.time()
    profile = value[2] if len(value) > 2 else None
    return folder, t, profile


def _pending_put(user, rid, folder, profile=None):
    with LOCK:
        mine = PENDING_CHATS.setdefault(user, {})
        mine[rid] = (folder, time.time(), profile)
        while len(mine) > CHAT_PENDING_MAX:
            mine.pop(next(iter(mine)))


def _pending_take(user, rid):
    with LOCK:
        return (PENDING_CHATS.get(user) or {}).pop(rid, None)


def _pending_oldest(user):
    """Adopt the OLDEST folder this user is still owed - the browser creates a chat and then prompts it,
    so the oldest unbound allocation is the one that session was born with. Returns (folder, profile)."""
    with LOCK:
        mine = PENDING_CHATS.get(user) or {}
        ready = []
        for rid, value in mine.items():
            f, t, p = _pending_parts(value)
            if time.time() - t <= CHAT_BIND_AFTER_SECS:
                ready.append((t, f, p, rid))
        if not ready:
            return None
        ready.sort()
        _t, folder, profile, rid = ready[0]
        mine.pop(rid, None)
        return folder, profile


def chat_own_folder(user, sid):
    """The folder WE gave this session, or None if we never allocated one. Reads the same index
    backend.chat_folder uses, plus the marker inside the folder (two processes write one index, and a
    lost entry must not silently move a live chat's writes)."""
    sid = _safe_sid(sid)
    if not sid:
        return None
    root = _chat_root(user)
    rel = None
    idx = _chat_index_read(user)
    if sid in idx:
        rel = idx[sid]
    else:
        try:
            for name in os.listdir(root):
                marker = os.path.join(root, name, '.goose-web-chat.json')
                try:
                    with open(marker, encoding='utf-8') as fh:
                        data = json.load(fh)
                except (OSError, ValueError):
                    continue
                if _safe_sid(data.get('session')) == sid:
                    rel = name
                    break
        except OSError:
            return None
    if not rel:
        return None
    folder = os.path.normpath(os.path.join(root, rel))
    return folder if os.path.isdir(folder) else None


def chat_harmonise_load(user, params):
    """`session/load` carries a cwd the browser round-tripped from goose. If we own the folder, we say so."""
    if not chat_folders_on() or not isinstance(params, dict):
        return False
    folder = chat_own_folder(user, params.get('sessionId'))
    if not folder or params.get('cwd') == folder:
        return False
    params['cwd'] = folder
    log(f'chat folder restored on load user={user} session={_safe_sid(params.get("sessionId"))} '
        f'folder={folder}')
    return True


def chat_new_session(user, profile, msg, params):
    """One browser-initiated chat: take the cwd away from the browser and give it the folder we made."""
    if not chat_folders_on():
        return False
    folder = new_chat_folder(user)
    if not folder:
        return False
    # 'global' memory follows the PERSON, so this profile's home must point at the person's tree. The worker
    # path (worker_for) only reaches its own call when it SPAWNS, and a reused worker is the common case on a
    # busy box - measured: staff01__Fast/memories stayed a real directory with no journal line at all. Doing
    # it here is idempotent and costs one stat plus a symlink when it is missing.
    try:
        link_person_memories(profile_home(user, profile), user)
    except Exception as e:
        log(f'WARNING: person memories share skipped user={user} profile={profile} ({e!r})')
    params['cwd'] = folder
    rid = msg.get('id')
    if rid is not None:
        _pending_put(user, rid, folder, profile)
    with LOCK:
        CHAT_LOG.append({'t': time.time(), 'user': user, 'profile': profile,
                         'id': rid, 'folder': folder, 'via': 'session/new'})
        del CHAT_LOG[:-60]
    log(f'chat folder allocated user={user} profile={profile} folder={folder}')
    return True


def with_lock_for(fn):
    """Run fn while holding LOCK, for a caller that is NOT already holding it.

    Separate from effective_effort because that helper must stay callable from inside a `with LOCK:` block:
    gateway.LOCK is a plain threading.Lock, and re-entering it from the same thread parks the turn forever.
    """
    try:
        with LOCK:
            return fn()
    except Exception:
        return None


def effective_effort(user, profile, session_id=None):
    """THE thinking precedence, in one place, for everybody who has to agree about it.

    This chat's own pick wins, then this person's last pick for this profile, then the level profiles.yaml
    says the profile starts on. Three dictionaries, one order.

    Both the stamping paths AND /api/profiles (which is what the Thinking chip reads) call this. They used to
    disagree: the chip got `normalised_effort(p)` - what profiles.yaml SAYS - while the worker got the result
    of this chain, so a per-user memory nothing on screen could show made the bar lie about a level the model
    would still use (measured on the box: chip 'Off', stamp effort='high', same profile, different chats).

    Returns None when it has nothing to say, so a caller can fall back to its own honest answer instead of
    inventing 'off'.
    """
    # NO LOCK HERE, on purpose. gateway.LOCK is threading.Lock() - NOT reentrant - and the stamping paths
    # call this from inside `with LOCK:`; a second acquire on the same thread never returns, and the thread
    # that forwards a prompt parks forever (measured: the first chat of a run painted its own message and the
    # agent never answered, so agent-replies and tools-ran went red while later sections, on fresh threads,
    # stayed green). Reading these dicts is atomic under the GIL. A caller that is NOT already holding the
    # lock (backend.py's /api/profiles) wraps the call itself.
    try:
        return ((SESSION_EFFORT.get((user, session_id)) if session_id else None)
                or USER_EFFORT.get((user, profile))
                or STATE_EFFORT.get(profile or ''))
    except Exception:
        # Evidence must never break the turn it is describing.
        return None


def note_inbound(user, profile, obj, via='ws'):
    """Record a worker->browser JSON-RPC request (it has a method AND an id we must answer).

    Deliberately blunt: this is evidence, not behaviour. It never changes what is relayed and never raises.
    """
    try:
        if not isinstance(obj, dict):
            return
        method = obj.get('method')
        if not method:
            return
        # A request (method + id) is the worker asking us something - the fact item 2 needs. A notification
        # (no id) is recorded too, as the CONTROL on that silence: during any chat the worker must send
        # session/update through this same parse site, so if the notifications are missing the stamp is
        # blind and 'no permission request' would mean nothing.
        direction = 'in' if 'id' in obj else 'in-note'
        if direction == 'in':
            # Remember what we were asked, keyed by the id the browser must answer. Without this the reply
            # is unpairable: it carries an id and a result but no method and no sessionId, so an arm cannot
            # tell 'the answer went back' from 'the page kept the decision to itself'.
            with LOCK:
                PENDING_INBOUND[(user, obj.get('id'))] = (
                    str(method),
                    (obj.get('params') or {}).get('sessionId')
                    if isinstance(obj.get('params'), dict) else None)
                while len(PENDING_INBOUND) > PENDING_INBOUND_KEEP:
                    PENDING_INBOUND.pop(next(iter(PENDING_INBOUND)), None)
        # The heartbeat the browser's stalled-turn reconciler trusts. An entry is stamped when the PROMPT
        # crosses, and TURN_OPEN_TTL is 600s - without this a real twelve-minute turn stops being claimed
        # while the worker is demonstrably still streaming frames for it, and the page is left with a spinner
        # the server no longer backs. Refresh ONLY an entry that already exists: this table means 'the server
        # owes this chat an answer', so a notification must never create one.
        if direction == 'in-note':
            note_sid = (obj.get('params') or {}).get('sessionId') if isinstance(obj.get('params'), dict) else None
            if note_sid and (user, str(note_sid)[:80]) in TURN_OPEN:
                TURN_OPEN[(user, str(note_sid)[:80])] = time.time()
        with LOCK:
            RPC_STAMPS.append({'t': time.time(), 'user': user, 'profile': profile,
                               'method': str(method), 'dir': direction, 'via': via,
                               # the id the browser MUST answer with. Without it, 'the reply crossed' and
                               # 'the reply the worker will accept' are different claims and the journal
                               # cannot tell them apart.
                               'id': obj.get('id'),
                               'session_id': (obj.get('params') or {}).get('sessionId')
                               if isinstance(obj.get('params'), dict) else None})
            del RPC_STAMPS[:-RPC_STAMPS_KEEP]
    except Exception:
        return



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
    return chat_remember(user, result.get('sessionId'), held[0], 'reply',
                         held[2] if len(held) > 2 else None)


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
    if isinstance(folder, tuple):
        folder, profile = folder[0], (folder[1] if len(folder) > 1 else None)
    else:
        profile = None
    return chat_remember(user, sid, folder, 'prompt', profile)


MEMORY_AUTOCAPTURE_LINES = 40                           # one line per turn, newest last
MEMORY_AUTO_PREFIX = '- [auto] '


def memory_autocapture_on():
    """The switch, read at call time so an operator can flip it in the environment file and restart - and so
    a control can prove the OFF path without editing code."""
    return os.environ.get('COWWEB_MEMORY_AUTOCAPTURE', 'on').strip().lower() not in (
        'off', '0', 'no', 'false')


def _prompt_text_of(params):
    """The human's own text out of an ACP session/prompt, joined. A prompt can also carry resource links and
    images, so anything that is not a text block is skipped rather than stringified."""
    try:
        blocks = (params or {}).get('prompt') or []
        return ' '.join(str(b.get('text') or '') for b in blocks
                        if isinstance(b, dict) and b.get('type') in (None, 'text'))
    except Exception:
        return ''


def note_turn_memory(user, sid, prompt_text):
    """Auto-capture one turn into the chat's memory file. Returns a dict for the journal; never raises.

    Three rules that are easy to get wrong and are asserted by arms in test_memories.py:
      - a RETRY is not a turn: the same line twice in a row would let a flaky transport fill the file;
      - the person's own lines outrank ours: when the file is over the chat cap, our auto-lines are dropped
        oldest-first and their lines survive;
      - the cap is a refusal, not a cut: if not even one line fits, the file is left as it was and the
        journal says so, rather than silently writing a half file.
    """
    if not memory_autocapture_on():
        return {'auto': 'off'}
    text = ' '.join(str(prompt_text or '').split())
    if len(text) < 8:
        return {'auto': 'nothing worth keeping'}
    path = chat_memory_path(user, sid)
    if not path:
        return {'auto': 'no session id'}
    line = MEMORY_AUTO_PREFIX + text[:160] + ('...' if len(text) > 160 else '')
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        now = ''
        if os.path.isfile(path):
            with open(path, encoding='utf-8', errors='replace') as fh:
                now = fh.read()
        lines = now.splitlines()
        auto = [l for l in lines if l.startswith(MEMORY_AUTO_PREFIX)]
        own = [l for l in lines if not l.startswith(MEMORY_AUTO_PREFIX)]
        if auto and auto[-1] == line:
            return {'auto': 'same'}
        auto = (auto + [line])[-MEMORY_AUTOCAPTURE_LINES:]
        body_own = (chr(10).join(own) + chr(10)).encode('utf-8') if own else b''
        if len(body_own) >= MEMORY_CHAT_CAP:
            # their own text already fills the file: keep it, refuse to squeeze them out
            return {'auto': 'refused (their own lines fill the cap)'}
        room = MEMORY_CHAT_CAP - len(body_own) - 64
        kept = []
        used = 0
        for l in reversed(auto):
            cost = len((l + chr(10)).encode('utf-8'))
            if used + cost > max(room, 0):
                break
            kept.insert(0, l)
            used += cost
        if not kept:
            return {'auto': 'refused (no room for one more line)'}
        body = (chr(10).join(own + kept).strip() + chr(10)) if (own or kept) else ''
        tmp = f'{path}.tmp.{os.getpid()}'
        with open(tmp, 'w', encoding='utf-8') as fh:
            fh.write(body)
        os.replace(tmp, path)
        return {'auto': 'kept', 'lines': len(kept), 'dropped': len(auto) - len(kept),
                'bytes': len(body.encode('utf-8'))}
    except OSError as e:
        log(f'auto-capture skipped user={user} session={sid}: {e!r}')
        return {'auto': f'error {type(e).__name__}'}

# --------------------------------------------------------------------------------- open turns (web F5)
# The browser loses 'a turn is running' when it reloads: the chat session store is per page load, and
# chatState is only Streaming while an attempt id is set. The gateway is the one thing that KNOWS a prompt is
# outstanding, so it says so and the web layer paints the waiting state again. Bounded by age on purpose: a
# stale entry would strand a spinner over a finished answer, which is worse than showing no spinner.
TURN_OPEN = {}
TURN_OPEN_TTL = 600            # seconds; older than this we stop claiming the turn is running

# The relay pump's idle policy. WS_SELECT_S is how often select wakes us; WS_IDLE_BREAK_S is how long a
# connection with NO live turn may sit silent before we stop pumping it; WS_IDLE_MAX_S is the same for a
# connection whose turn is still open. The middle value is the bug this kills: it used to be a flat 30 and
# Deep's first byte arrived at 34s, so a live answer was thrown away.
WS_SELECT_S = 30
WS_IDLE_BREAK_S = 300
WS_IDLE_MAX_S = 1800


def turn_is_open(user):
    """Any live turn for this person right now? The relay policy wants the fact, not a guess."""
    try:
        now = time.time()
        return any(u == user and now - t <= TURN_OPEN_TTL for (u, _s), t in TURN_OPEN.items())
    except Exception:
        return False


def ws_pump_should_break(idle_s, user):
    """Pure: with `idle_s` seconds of silence on a connection for `user`, stop pumping?

    Kept out of the socket loop so it can be armed offline - this failure otherwise shows up only as a
    silently missing answer minutes later, the worst kind of thing to chase through a browser.
    """
    try:
        limit = WS_IDLE_MAX_S if turn_is_open(user) else WS_IDLE_BREAK_S
        return bool(idle_s > limit)
    except Exception:
        return False                      # never kill a live pipe on a bookkeeping error
PROMPT_IDS = {}                # (user, sessionId) -> JSON-RPC ids still owed a response


def mark_turn_open(user, params, msg=None):
    """Record that this chat has a prompt in flight. Never raises - it is on the prompt path.

    The request id is remembered too, because the only honest way to STOP saying 'still running' is to see
    the answer. Without it the sole exit was the 600s TTL, a browser that trusted us would strand a spinner
    for ten minutes on a finished answer, and the page had learned to release early instead - which then
    deleted the spinner mid-stream (measured from window.__gooseWebOpenTurnsLog).
    """
    try:
        if not user or not isinstance(params, dict):
            return
        sid = str(params.get('sessionId') or '')[:80]
        if not sid:
            return
        TURN_OPEN[(user, sid)] = time.time()
        # the id comes from the parsed frame, never from params: params is RELAYED to the worker and an
        # invented key there would be a protocol surprise we have no business adding.
        rid = msg.get('id') if isinstance(msg, dict) else None
        if rid is not None:
            key = (user, sid)
            ids = PROMPT_IDS.setdefault(key, set())
            ids.add(str(rid))
            # bounded like the table itself: a response that never arrives must not grow a set forever
            if len(ids) > 32:
                PROMPT_IDS[key] = set(list(ids)[-32:])
        # keep the table small no matter how many chats a person opens
        for k in [k for k, t in TURN_OPEN.items() if time.time() - t > TURN_OPEN_TTL * 3]:
            TURN_OPEN.pop(k, None)
    except Exception as e:
        log(f'WARNING: open-turn note failed user={user} ({e!r})')


def close_turn_on_response(user, obj):
    """Clear the outstanding-turn entry when the prompt's OWN response comes back. True if we closed one.

    A response is a frame with an 'id' and no 'method' - a notification has a method and is the model
    talking, not the answer. The id must be one we recorded for THAT chat, so a reply to somebody else's
    request cannot close our turn (and a page that keeps asking must not believe a finished answer).
    """
    try:
        if not user or not isinstance(obj, dict) or 'method' in obj:
            return False
        rid = obj.get('id')
        if rid is None:
            return False
        sid = str((obj.get('params') or {}).get('sessionId') or '')[:80] if isinstance(obj.get('params'), dict) else ''
        keys = [(user, sid)] if sid else [k for k in PROMPT_IDS if k[0] == user]
        hit = False
        for k in keys:
            ids = PROMPT_IDS.get(k)
            if not ids or str(rid) not in ids:
                continue
            ids.discard(str(rid))
            if not ids:
                PROMPT_IDS.pop(k, None)
            TURN_OPEN.pop(k, None)
            hit = True
        return hit
    except Exception:
        return False


def open_turn_for(user, sid):
    """Is a turn outstanding for THIS chat right now? Returns the age in seconds, or None."""
    try:
        t = TURN_OPEN.get((user, str(sid or '')))
        if not t:
            return None
        age = time.time() - t
        return age if age <= TURN_OPEN_TTL else None
    except Exception:
        return None


def note_memory(user, params):
    """Per-turn memory hook: refresh the chat's AGENTS.md from the memory files and log what went in.

    Fail-safe by design - a memory that cannot be written must never stop a prompt from reaching the model,
    so every path here swallows its own error and the journal line is the evidence, not an exception.
    """
    if not chat_folders_on() or not STATE.get('memories', True):
        return
    try:
        sid = params.get('sessionId')
        folder = chat_own_folder(user, sid)
        # 'send out the message of a new chat' is the moment to lay the blanks (his call): this runs on the
        # way out of every prompt, before the model sees the instruction that names these paths.
        ensure_memory_files(user, sid)
        # capture first, then mirror: the mirror has to carry THIS turn's note, and a mirror
        # written before the capture would be one turn stale forever.
        got = dict(note_turn_memory(user, sid, _prompt_text_of(params)))
        got.update(inject_memories(user, folder, sid) or {})
        log(f'memory injected user={user} session={sid} user_bytes={got.get("user_bytes")} '
            f'chat_bytes={got.get("chat_bytes")} file={got.get("file")} '
            f'auto={got.get("auto")} auto_lines={got.get("lines")} '
            + (f'skipped={got.get("skipped")}' if got.get('skipped') else '')
            + (f' error={got.get("error")}' if got.get('error') else ''))
        with LOCK:
            MEMORY_STAMPS.append({'t': time.time(), 'user': user, 'session_id': sid, **got})
            del MEMORY_STAMPS[:-60]
    except Exception as e:
        log(f'memory inject failed user={user}: {e!r}')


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
    elif m.endswith('session/load'):
        changed = chat_harmonise_load(user, params)
    elif m.endswith('session/prompt'):
        chat_note_prompt(user, params)
        mark_turn_open(user, params, msg)
        note_memory(user, params)
    return json.dumps(msg).encode() if changed else body


def _ws_take_server_frame(buf):
    """One COMPLETE worker->client frame, whatever it is, or None if the bytes are not all here yet.

    Deliberately permissive, and that is the whole point: this parses the direction that carries the
    conversation back to the staff member's tab. Anything it declines to frame (a ping, a pong, a close,
    a fragmented continuation, an opcode we do not know) would otherwise sit in the caller's leftover
    buffer and never reach the browser - a websocket that stops answering pings dies, and the tab would
    blame the model. So we slice by length for every opcode and only ever LOOK at a text payload.
    """
    if len(buf) < 2:
        return None
    b0, b1 = buf[0], buf[1]
    opcode = b0 & 0x0F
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
    if ln > (1 << 22):
        return None
    if len(buf) < i + ln:
        return None
    payload = bytes(buf[i:i + ln])
    if b1 & 0x80:
        # a server frame that is masked is not in the spec; take the bytes but read nothing from them
        return i + ln, opcode, b''
    return i + ln, opcode, payload


def chat_bind_stream(user, buf, profile=''):
    """Parse worker->browser frames ONLY to catch a session/new reply. Returns (bytes, leftover)."""
    out = bytearray()
    while buf:
        got = _ws_take_server_frame(buf)
        if not got:
            break
        consumed, opcode, payload = got
        if opcode == 0x1 and payload:
            try:
                _o = json.loads(payload)
                chat_bind_reply(user, _o)
            except Exception:
                # Not JSON, or a shape we did not expect: keep relaying, decide nothing.
                _o = None
            if _o is not None:
                # OUTSIDE the binding's try: a stamping bug must not hide as 'the frame was not json'
                # (measured: a NameError here made the stamp silently record nothing for hours).
                note_inbound(user, profile, _o)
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
    lines = data.split(b'\n')
    keep = lines.pop()                       # an incomplete tail line: resume when the rest arrives
    for ln in lines:
        ln = ln.strip()
        if not ln.startswith(b'data:'):
            continue
        try:
            _o = json.loads(ln[5:].strip())
            chat_bind_reply(user, _o)
            note_inbound(user, '', _o, via='sse')
        except Exception:
            continue
    return keep



def relay_profile(user, profile, sid):
    """Which profile a RELAYED frame belongs to, and where that answer came from.

    The websocket handshake names a profile once (?profile= on the upgrade URL), and
    profile_of() returns None for an empty one. That is fine for routing (the worker was already chosen) but
    it made every stamp for the DEFAULT profile read 'profile=None', and it silently applied the default
    profile's thinking setting to a chat bound to another one. So fall back to the chat's own binding -
    chat_profile() reads it from disk, so it survives a restart - and say which of the two answered, because
    'the URL said it' and 'we inferred it from the chat' are different facts to debug with.

    Fail-closed: no URL profile, no chat binding and no configured default returns (None, 'none'). The
    alternative - guessing - is what turns a missing binding into a wrong model that looks right.

    The last arm is an inference, not a fact from the wire, so it is LABELED: worker_for_profile(user, None)
    hands the connection the plain worker_for(user), the one started from the gateway process environment
    (deployment: the default profile). Recording STATE['profiles_default'] with src='default' says what we
    used AND how we know, which is the difference an arm can debug with. /gateway/debug-rpc carries
    profile_src for exactly this reason.
    """
    if profile:
        return profile, 'url'
    said = None
    if sid:
        try:
            said = chat_profile(user, sid)
        except Exception as e:                      # a broken read must not kill the relay
            log(f'relay_profile failed user={user} sid={sid}: {e!r}')
            said = None
    if said:
        return said, 'chat'
    try:
        default = STATE.get('profiles_default')
    except Exception:
        default = None
    if default:
        return default, 'default'
    return None, 'none'


def ws_stamp_stream(user, profile, buf):
    """Rewrite session/prompt frames as they leave the browser. Returns (bytes_to_send, leftover)."""
    refresh_profiles()          # thinking on/off is the panel's to decide; do not serve a stale copy
    out = bytearray()
    while buf:
        got = _ws_take_frame(buf)
        if not got:
            break
        consumed, opcode, payload = got
        new = None
        try:
            msg = json.loads(payload)
            method = str(msg.get('method', '')) if isinstance(msg, dict) else ''
            params = msg.get('params') if isinstance(msg, dict) else None
            # Resolve the profile for THIS frame before anything reads it. Everything below (the rpc stamp,
            # the thinking precedence, the user's chosen effort) is about a chat, and a chat knows its own
            # profile even when the socket it arrived on did not.
            prof_said, prof_src = relay_profile(user, profile,
                                                params.get('sessionId') if isinstance(params, dict) else None)
            # A REPLY has no method: it is the browser answering the worker, which is exactly what a
            # permission decision is. Pair it back to the request it answers and record that it crossed.
            if not method and isinstance(msg, dict) and ('result' in msg or 'error' in msg):
                asked = None
                with LOCK:
                    asked = PENDING_INBOUND.pop((user, msg.get('id')), None)
                with LOCK:
                    RPC_STAMPS.append({'t': time.time(), 'user': user, 'profile': prof_said,
                                       'profile_src': prof_src,
                                       'method': asked[0] if asked else 'unknown',
                                       'dir': 'out-reply', 'via': 'ws',
                                       'id': msg.get('id'),
                                       'session_id': asked[1] if asked else None,
                                       'errored': 'error' in msg,
                                       # only for a reply that PAIRED: an unpaired reply is an ordinary RPC answer and would
                                       # flood the 400-row window, and this line exists to answer one question about permission.
                                       'body': json.dumps(msg)[:700] if asked else None})
                    del RPC_STAMPS[:-RPC_STAMPS_KEEP]
                log('rpc reply out user=%s id=%s answers=%s session=%s errored=%s'
                    % (user, msg.get('id'), asked[0] if asked else '?',
                       asked[1] if asked else '?', 'error' in msg))
            # Record what the browser actually asked the worker for. This is how the control proves the
            # thinking chip, the Loop toggle and an Extensions switch really crossed the boundary - not
            # that they rendered. Names only plus the two fields we act on; never the prompt text.
            if method and isinstance(params, dict):
                interesting = (method.endswith('session/set_config_option')
                               or method.endswith('session/prompt')
                               or method.endswith('session/new')
                               or 'xtension' in method or 'grind' in method.lower())
                if method.endswith('session/new') and chat_new_session(user, prof_said, msg, params):
                    new = json.dumps(msg).encode()
                if method.endswith('session/load') and chat_harmonise_load(user, params):
                    new = json.dumps(msg).encode()
                if interesting:
                    with LOCK:
                        RPC_STAMPS.append({'t': time.time(), 'user': user, 'profile': prof_said,
                                           'profile_src': prof_src,
                                           'method': method,
                                           'session_id': params.get('sessionId'),
                                           'config_id': params.get('configId'),
                                           'value': _brief(params.get('value'))})
                        del RPC_STAMPS[:-RPC_STAMPS_KEEP]
                    log(f'rpc seen user={user} profile={prof_said}({prof_src}) method={method} '
                        f'config={params.get("configId")} value={_brief(params.get("value"))}')
                # A thinking level the staff member chose BY HAND outranks the profile default: it is the
                # same control Desktop has, and 'thinking: off' on a profile must not silently win after
                # the human picked High. (profiles.yaml still decides when nobody touched the chip.)
                if method.endswith('session/prompt'):
                    chat_note_prompt(user, params)
                    # the memory files are re-read from disk HERE, on the way out, so an edit made last turn
                    # (by the model or in Settings > Memories) is in front of goose on the NEXT prompt -
                    # 'read from disk every turn' is the spec and this is the one place on the web surface
                    # that sees every turn.
                    mark_turn_open(user, params, msg)
                    note_memory(user, params)
                if method.endswith('session/set_config_option') and params.get('configId') == 'thinking_effort':
                    eff = str(params.get('value') or '').strip().lower()
                    sid = params.get('sessionId')
                    if eff in ('off', 'none', 'low', 'medium', 'high', 'max', 'xhigh'):
                        level = 'off' if eff in ('off', 'none') else eff
                        with LOCK:
                            # keyed by PROFILE too: choosing High on Fast must not silently turn thinking
                            # on for Flash, whose whole point is a quick no-reasoning answer. That
                            # mismatch is what Shane caught in a screenshot ('the hint says thinking off
                            # but the button is not off').
                            USER_EFFORT[(user, prof_said)] = level
                            if sid:
                                SESSION_EFFORT[(user, sid)] = level
            if method.endswith('session/prompt') and isinstance(params, dict):
                meta = params.get('_meta')
                if not isinstance(meta, dict):
                    meta = {}
                    params['_meta'] = meta
                kwargs = meta.get('chat_template_kwargs')
                if not isinstance(kwargs, dict):
                    kwargs = {}
                    meta['chat_template_kwargs'] = kwargs
                if 'enable_thinking' not in kwargs:
                    with LOCK:
                        chosen = effective_effort(user, prof_said, params.get('sessionId'))
                    kwargs['enable_thinking'] = (chosen != 'off') if chosen \
                        else bool(STATE['thinking'].get(prof_said, True))
                with LOCK:
                    eff_now = effective_effort(user, prof_said, params.get('sessionId'))
                    THINK_STAMPS.append({'t': time.time(), 'user': user, 'profile': prof_said,
                                         'profile_src': prof_src,
                                         'enable_thinking': kwargs['enable_thinking'],
                                         'effort': eff_now,
                                         # Name the chat. Without this the control can only ask 'what did
                                         # this user last do', and by the time an arm checks thinking the
                                         # fold check has left a thinking=High chat behind it - so the arm
                                         # read someone else's prompt and failed a chat that was never asked
                                         # to think.
                                         'session_id': params.get('sessionId'),
                                         'via': 'websocket', 'prompt_id': msg.get('id')})
                log(f'thinking stamped (ws) user={user} profile={prof_said}({prof_src}) '
                    f'enable_thinking={kwargs["enable_thinking"]}')
                new = json.dumps(msg).encode()
        except Exception:
            new = None
        out += _ws_encode(new, opcode) if new is not None else bytes(buf[:consumed])
        buf = buf[consumed:]
    return bytes(out), bytes(buf)


def forward_http(user, method, path, headers, body):
    """One request to the user's worker. Returns (worker, connection, response)."""
    w, _used = worker_for_profile(user, profile_of(path))
    conn = http.client.HTTPConnection('127.0.0.1', w['port'], timeout=120)
    hdrs = {k: v for k, v in headers.items()
            if k.lower() not in HOP_BY_HOP and k.lower() not in STRIP_ALWAYS}
    hdrs['X-Secret-Key'] = w['key']
    hdrs['Host'] = f'127.0.0.1:{w["port"]}'
    record_forward(f'http:{method}', user, w['port'], hdrs)
    conn.request(method, path, body=body, headers=hdrs)
    resp = conn.getresponse()
    return w, conn, resp


LIST_METHOD = '_goose/unstable/config/extensions/list'
SET_ENABLED_METHOD = '_goose/unstable/config/extensions/set-enabled'


def acp_live_probe(user, profile, calls, timeout=15):
    """Ask the WORKER itself an ACP question and hand back its raw replies.

    Why this exists: the Extensions page rendered every extension as disabled while the config file in the
    home that very worker was started with said developer enabled: true, and the gateway had only ever seen
    the REQUESTS (RPC_STAMPS). Page, file, or worker - one of the three is wrong, and reading two of them
    cannot tell you which. This speaks the worker's own protocol: initialize (answered in the POST body,
    and it hands back acp-connection-id), then every later request answered on the GET /acp SSE stream -
    both measured facts recorded in backend.py's header comment.

    Fail-safe on purpose: any surprise comes back as a field. A debug route must never take the gateway
    down mid-conversation, so nothing here raises out.
    """
    out = {'user': user, 'profile': profile, 'replies': []}
    try:
        w, _used = worker_for_profile(user, profile)
    except Exception as e:
        out['error'] = f'worker_for_profile: {e!r}'
        return out
    out['port'] = w['port']
    out['home'] = w['home']
    replies = {}
    stop = threading.Event()

    def stream(cid):
        # The reply to a JSON-RPC request is NOT on the POST response; it arrives here. Same shape as
        # backend.Acp._read_stream, kept tiny and local so a bug cannot reach the real session path.
        conn = None
        try:
            conn = http.client.HTTPConnection('127.0.0.1', w['port'], timeout=None)
            conn.request('GET', '/acp', headers={'X-Secret-Key': w['key'],
                                                 'Acp-Connection-Id': cid,
                                                 'Accept': 'text/event-stream'})
            r = conn.getresponse()
            while not stop.is_set():
                line = r.readline()
                if not line:
                    break
                line = line.decode('utf-8', 'replace').strip()
                if not line.startswith('data:'):
                    continue
                try:
                    o = json.loads(line[5:].strip())
                except Exception:
                    continue
                if isinstance(o, dict) and 'id' in o and 'method' not in o:
                    replies[o['id']] = o
        except Exception as e:
            replies['stream_error'] = repr(e)[:200]
        finally:
            try:
                if conn:
                    conn.close()
            except Exception:
                pass

    def post(payload, cid=None):
        conn = None
        try:
            conn = http.client.HTTPConnection('127.0.0.1', w['port'], timeout=timeout)
            h = {'X-Secret-Key': w['key'], 'Content-Type': 'application/json',
                 'Accept': 'application/json, text/event-stream'}
            if cid:
                h['Acp-Connection-Id'] = cid
            conn.request('POST', '/acp', body=json.dumps(payload), headers=h)
            r = conn.getresponse()
            body = r.read()
            got = r.getheader('Acp-Connection-Id')
            return r.status, body.decode('utf-8', 'replace'), got
        except Exception as e:
            return 0, repr(e)[:200], None
        finally:
            try:
                if conn:
                    conn.close()
            except Exception:
                pass

    try:
        status, body, cid = post({'jsonrpc': '2.0', 'id': 1, 'method': 'initialize',
                                  'params': {'protocolVersion': 1,
                                             'clientCapabilities': {
                                                 'fs': {'readTextFile': False,
                                                        'writeTextFile': False}}}})
        out['initialize'] = {'status': status, 'body': _brief(body, 300)}
        if not cid:
            out['error'] = 'worker gave no Acp-Connection-Id'
            return out
        threading.Thread(target=stream, args=(cid,), daemon=True).start()
        rid = 1
        for method, params in calls:
            rid += 1
            post({'jsonrpc': '2.0', 'id': rid, 'method': method, 'params': params}, cid)
            waited = 0.0
            while rid not in replies and waited < timeout:
                time.sleep(0.2)
                waited += 0.2
            out['replies'].append({'method': method, 'params': params,
                                   'reply': replies.get(rid),
                                   'waited_s': round(waited, 1)})
    except Exception as e:
        out['error'] = repr(e)[:200]
    finally:
        stop.set()
    return out


class Handler(BaseHTTPRequestHandler):
    protocol_version = 'HTTP/1.1'
    server_version = 'cow-goose-gateway/1'

    def log_message(self, fmt, *a):
        log(f'{self.address_string()} {fmt % a}')

    # ---- helpers ----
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

    def _read_body(self):
        n = int(self.headers.get('Content-Length') or 0)
        return self.rfile.read(n) if n else b''

    def _is_ws(self):
        return (self.headers.get('Upgrade', '').lower() == 'websocket'
                and 'upgrade' in (self.headers.get('Connection') or '').lower())

    # ---- routes ----
    def do_GET(self):
        parsed = urlparse(self.path)
        path = parsed.path
        q = parse_qs(parsed.query)          # /gateway/debug-extensions?user=... reads this
        if self._is_ws() and path.startswith('/acp'):
            return self.do_websocket()
        if path in ('/healthz', '/gateway/healthz'):
            with LOCK:
                info = {u: {'port': w['port'], 'home': w['home'],
                            'up_s': round(time.time() - w['started'], 1),
                            'pid': w['proc'].pid, 'alive': w['proc'].poll() is None}
                        for u, w in WORKERS.items()}
            return self._send(200, json.dumps({'workers': info, 'goose': STATE['goose']}, indent=2))
        if path == '/gateway/debug-forwarded':
            # Loopback-only in the nginx site file; it names users.
            return self._send(200, json.dumps(LAST_FORWARD, indent=2))
        if path == '/gateway/debug-thinking':
            # Loopback-only in practice: it names users. This is how the thinking stamp is proved
            # without reading the journal - the proof asks the same process that made the decision.
            return self._send(200, json.dumps(THINK_STAMPS[-20:], indent=2))
        if path == '/gateway/debug-memories':
            # What the memory layer holds for one chat, read FROM DISK at the moment you ask. A control
            # that only read the last injection stamp could not tell 'the file is empty' from 'the write
            # never happened', and those are different bugs in different files.
            who = (q.get('user') or [''])[0]
            if not safe_user(who):
                return self._send(400, json.dumps({'error': f'bad user {who!r}'}))
            sid = (q.get('session') or [''])[0]
            folder = chat_own_folder(who, sid) if sid else None
            preview = inject_memories(who, folder, sid) if folder else {'skipped': 'unknown session'}
            with LOCK:
                stamps = [s for s in MEMORY_STAMPS if s.get('user') == who
                          and (not sid or s.get('session_id') == sid)][-8:]
            return self._send(200, json.dumps({
                'user': who, 'session_id': sid, 'folder': folder, 'preview': preview,
                'paths': {'user': user_memory_path(who),
                          'chat': chat_memory_path(who, sid),
                          'rules': memory_rules_path(who)},
                'caps': {'user': MEMORY_USER_CAP, 'chat': MEMORY_CHAT_CAP},
                'stamps': stamps}, indent=2))
        if path == '/gateway/debug-rpc':
            # What the browser actually asked the worker for (thinking_effort, an extension switch, a
            # loop). The control asserts on this instead of trusting that a rendered button works.
            # serve the window we keep, not a fourth of it - the endpoint exists to be asked about a
            # specific click, and an arm that cannot see it draws the wrong conclusion about the product
            return self._send(200, json.dumps(RPC_STAMPS[-RPC_STAMPS_KEEP:], indent=2))
        if path == '/gateway/debug-chats':
            # What the harness gave each chat, and which of those bindings it could prove.
            return self._send(200, json.dumps({'on': chat_folders_on(),
                                               'allocations': CHAT_LOG[-40:],
                                               'open_turns': [[u, s, round(time.time() - t)]
                                                               for (u, s), t in TURN_OPEN.items()
                                                               if time.time() - t <= TURN_OPEN_TTL],
                                               'pending': {u: sorted((k, v[0]) for k, v in d.items())
                                                           for u, d in PENDING_CHATS.items()},
                                               # frames we forwarded WITHOUT reading them. Non-empty on a live
                                               # box is the evidence that the old code was parking them; see
                                               # _ws_take_frame.
                                               'ws_passthrough': WS_PASSTHROUGH[-20:]},
                                              indent=2))
        if path == '/gateway/debug-extensions':
            # Server-side truth for an Extensions switch. With ONE GOOSE HOME PER PROFILE there is no single
            # file: the switch writes into the home of the worker that answered, so report every home that
            # user has (?profile= narrows it to one). The control asserts on this, not on a switch that
            # only moved on screen - and the first version of this route read only the base home, which is
            # exactly why it kept saying enabled=True after a real switch.
            who = (q.get('user') or [''])[0]
            if not safe_user(who):
                return self._send(400, json.dumps({'error': f'bad user {who!r}'}))
            want = (q.get('profile') or [''])[0] or None
            # the base home is keyed 'base' and is NOT a profile name: sort the names first, then append
            # it. sorted(names + [None]) is a TypeError ('<' between NoneType and str) that killed the
            # whole request - caught by curling this route before running the 30-arm control.
            names = [want] if want else (sorted((STATE.get('profiles') or {})) + [None])
            out = {}
            for name in names:
                home = profile_home(who, name)
                cfg = os.path.join(home, 'config', 'config.yaml')
                key = name or 'base'
                if not os.path.isfile(cfg):
                    out[key] = {'exists': False, 'path': cfg}
                    continue
                try:
                    import yaml
                    data = yaml.safe_load(open(cfg, encoding='utf-8')) or {}
                except Exception as e:
                    out[key] = {'exists': True, 'path': cfg, 'error': repr(e)[:160]}
                    continue
                ext = data.get('extensions') or {}
                out[key] = {'exists': True, 'path': cfg,
                            'extensions': {k: {'enabled': bool((v or {}).get('enabled')),
                                               'type': (v or {}).get('type')}
                                           for k, v in ext.items() if isinstance(v, dict)}}
            return self._send(200, json.dumps({'user': who, 'homes': out}, indent=2))
        if path == '/gateway/debug-extensions-live':
            # The tie-breaker between page / file / worker. ?profile= names whose worker to ask, and
            # ?set=<name>:<on|off> performs a real switch through the SAME protocol the page uses, then
            # lists again - so 'the switch writes nothing' becomes an observation instead of an inference.
            who = (q.get('user') or [''])[0]
            if not safe_user(who):
                return self._send(400, json.dumps({'error': f'bad user {who!r}'}))
            prof = (q.get('profile') or [''])[0] or None
            calls = [(LIST_METHOD, {})]
            spec = (q.get('set') or [''])[0]
            if spec:
                name, _, want = spec.partition(':')
                calls.insert(0, (SET_ENABLED_METHOD,
                                 {'configKey': name,
                                  'enabled': str(want).lower() in ('1', 'true', 'on', 'yes')}))
            return self._send(200, json.dumps(acp_live_probe(who, prof, calls), indent=2))
        if path == '/gateway/debug-homes':
            # The proof for the 404 story: every profile must answer from ITS OWN home, so the model goose
            # persisted there can only ever be that profile's model. Shows the home path and the few keys
            # that decide which model a turn uses.
            who = (q.get('user') or [''])[0]
            if not safe_user(who):
                return self._send(400, json.dumps({'error': f'bad user {who!r}'}))
            out = {}
            for name in sorted(STATE['profiles']):
                home = profile_home(who, name)
                cfg = os.path.join(home, 'config', 'config.yaml')
                info = {'home': home, 'exists': os.path.isdir(home), 'config': None,
                        'sessions_link': os.path.realpath(os.path.join(home, 'data', 'sessions'))
                        if os.path.exists(os.path.join(home, 'data', 'sessions')) else None}
                if os.path.isfile(cfg):
                    try:
                        import yaml
                        data = yaml.safe_load(open(cfg, encoding='utf-8')) or {}
                        info['config'] = {k: v for k, v in data.items()
                                          if any(t in str(k).upper()
                                                 for t in ('MODEL', 'PROVIDER', 'HOST', 'CONTEXT'))}
                    except Exception as e:
                        info['config_error'] = repr(e)[:120]
                out[name] = info
            return self._send(200, json.dumps({'user': who, 'profiles': out}, indent=2))
        if path == '/cow-config.js':
            # Pre-configure ACP UI so staff see a chat box, not a settings page. The schema is the
            # web host's own: acp-ui/src/lib/host/index.ts keeps {agents:{name:{transport,url,headers}}}
            # under localStorage 'acp-ui:agents'. We write it once (never overwrite an edit the user
            # made) and the secret is NOT here - the gateway adds ?token= on the relay.
            js = (
                "(function(){var k='acp-ui:agents';"
                "var p=location.protocol==='https:'?'wss':'ws';"
                "var want={agents:{goose:{transport:'websocket',"
                "url:p+'://'+location.host+'/acp',"
                "headers:{'X-No-Subprotocol':'1'}}}};"
                "try{var c=JSON.parse(localStorage.getItem(k)||'null');"
                "if(!c||!c.agents||!c.agents.goose){localStorage.setItem(k,JSON.stringify(want));}}"
                "catch(e){localStorage.setItem(k,JSON.stringify(want));}})();\n"
            ).encode()
            return self._send(200, js, 'text/javascript')
        if path.startswith('/acp'):
            return self.proxy('GET')
        return self.serve_static(path)

    def do_POST(self):
        parsed_post = urlparse(self.path)
        if parsed_post.path == '/gateway/internal/drop':
            # Cross-process worker invalidation. backend.py imports gateway as a LIBRARY (backend.py:45),
            # so the two systemd services each hold their OWN WORKERS cache: 'Save' in Settings > Models
            # runs in the backend process and could only ever drop the workers THAT process started. The
            # browser's ACP workers live over here, so an edited host/model/window would have kept being
            # answered by a stale goose until this service restarted - the same 'the GUI is not sending
            # the other model' symptom, from the other direction. Loopback + optional shared token,
            # because dropping a worker interrupts a live agent.
            peer = str(getattr(self, 'client_address', ('',))[0] or '')
            if not peer.startswith('127.') and peer not in ('::1', 'localhost'):
                return self._send(403, '{"error":"loopback only"}')
            tok = (os.environ.get('GOOSE_WEB_INTERNAL_TOKEN') or '').strip()
            if tok and self.headers.get('X-Cow-Internal') != tok:
                return self._send(401, '{"error":"bad token"}')
            q = parse_qs(parsed_post.query)
            prof = (q.get('profile') or [''])[0]
            if not prof or prof == '*':
                # a named profile only: a wild card here would be an easy way to knock every agent over
                # from a script that got the path wrong
                return self._send(400, json.dumps({'error': 'profile required, and not *'}))
            refresh_profiles(force=True)      # we may be the process that did NOT write the file
            dropped = invalidate_profile(prof)
            if not tok:
                log('hint: set GOOSE_WEB_INTERNAL_TOKEN in /etc/default/goose-web to gate '
                    '/gateway/internal/drop (loopback is checked either way)')
            return self._send(200, json.dumps({'dropped': dropped, 'profile': prof}))
        if parsed_post.path.startswith('/acp'):
            return self.proxy('POST')
        return self._send(404, b'{"error":"not found"}')

    def do_DELETE(self):
        if urlparse(self.path).path.startswith('/acp'):
            return self.proxy('DELETE')
        return self._send(404, b'{"error":"not found"}')

    # ---- the proxy ----
    def proxy(self, method):
        user = user_of(self)
        if not safe_user(user):
            return self._send(401, json.dumps({
                'error': 'no identity', 'hint': 'put the SSO header (X-Auth-Request-User), '
                                                'or a cookie cow_user=<name>, or ?as=<name> '
                                                'for the local proof'}))
        body = self._read_body() if method in ('POST', 'PUT') else b''
        body, _stamped = stamp_thinking(user, method, self.path, body)
        body = chat_stamp_http(user, method, self.path, body)
        if method == 'POST' and b'/acp' in (self.path or '').encode():
            # A JSON-RPC REPLY from the browser has no method, only an id and a result. On this transport it
            # is the ONLY way a permission decision reaches the agent, so it must be visible in the same
            # journal as the ask - otherwise 'we answered' and 'the agent was told' are different claims.
            try:
                _o = json.loads(body) if body else None
            except Exception:
                _o = None
            if isinstance(_o, dict) and not _o.get('method') and ('result' in _o or 'error' in _o):
                asked = None
                with LOCK:
                    asked = PENDING_INBOUND.pop((user, _o.get('id')), None)
                with LOCK:
                    RPC_STAMPS.append({'t': time.time(), 'user': user, 'profile': profile_of(self.path),
                                       'profile_src': 'http', 'method': asked[0] if asked else 'unknown',
                                       'dir': 'out-reply', 'via': 'http',
                                       'id': _o.get('id'),
                                       'session_id': asked[1] if asked else None,
                                       'errored': 'error' in _o,
                                       'body': json.dumps(_o)[:700] if asked else None})
                    del RPC_STAMPS[:-RPC_STAMPS_KEEP]
                log('rpc reply out (http) user=%s id=%s answers=%s session=%s'
                    % (user, _o.get('id'), asked[0] if asked else '?',
                       asked[1] if asked else '?'))
        try:
            w, conn, resp = forward_http(user, method, self.path, self.headers, body)
        except Exception as e:
            return self._send(502, json.dumps({'error': f'worker for {user}: {e}'}))

        # Streaming (GET /acp is the notification stream): relay as it arrives, then close.
        if method == 'GET' and resp.status == 200:
            self.send_response(resp.status)
            for k, v in resp.getheaders():
                if k.lower() not in HOP_BY_HOP and k.lower() != 'content-type':
                    self.send_header(k, v)
            self.send_header('Content-Type', resp.getheader('Content-Type') or 'application/json')
            self.send_header('Connection', 'close')
            self.end_headers()
            sse_tail = b''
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
            return

        payload = resp.read()
        conn.close()
        headers = {k: v for k, v in resp.getheaders() if k.lower() not in HOP_BY_HOP}
        return self._send(resp.status, payload,
                         headers.get('Content-Type', 'application/json'),
                         {k: v for k, v in headers.items() if k.lower().startswith('acp-')})

    # ---- websocket relay ----
    def do_websocket(self):
        user = user_of(self)
        if not safe_user(user):
            return self._send(401, b'{"error":"no identity for websocket"}', close=True)
        w = worker_for_profile(user, profile_of(self.path))[0]
        # A browser cannot set headers on a WS handshake, so the secret goes in the query - goose
        # accepts ?token= exactly for this (crates/goose/src/acp/transport/auth.rs).
        q = parse_qs(urlparse(self.path).query)
        q['token'] = [w['key']]
        target = urlunparse(('', '', urlparse(self.path).path, '', urlencode(q, doseq=True), ''))

        up = socket.create_connection(('127.0.0.1', w['port']), timeout=10)
        lines = [f'GET {target} HTTP/1.1', f'Host: 127.0.0.1:{w["port"]}']
        sent = {'Host': lines[1][6:]}
        for k, v in self.headers.items():
            kl = k.lower()
            if kl in ('host', 'content-length') or kl in STRIP_ALWAYS:
                continue                      # the SSO cookie has no business reaching the agent
            lines.append(f'{k}: {v}')
            sent[k] = v
        # The WS secret rides the query (a browser cannot set headers on a handshake), so record it
        # as a sentinel - otherwise the control looks for a header that was never the design.
        if 'token=' in target:
            sent['?token'] = f'<set {len(w["key"])} chars>'
        record_forward('ws:upgrade', user, w['port'], sent)
        up.sendall(('\r\n'.join(lines) + '\r\n\r\n').encode())

        # Wait for the 101, then pump both directions raw. Frames are not parsed on purpose: this
        # relay is only allowed to be a pipe, so a frame bug can never be blamed on us.
        resp = b''
        deadline = time.time() + 15
        while b'\r\n\r\n' not in resp and time.time() < deadline:
            b = up.recv(4096)
            if not b:
                break
            resp += b
        if not resp.startswith(b'HTTP/1.1 101'):
            up.close()
            head = resp.split(b'\r\n')[0][:80] if resp else b'<no reply>'
            return self._send(502, json.dumps({'error': f'worker refused the upgrade: {head!r}'}),
                              close=True)
        rest = resp.split(b'\r\n\r\n', 1)[1]
        self.wfile.write(resp.split(b'\r\n\r\n', 1)[0] + b'\r\n\r\n')
        self.wfile.flush()
        if rest:
            self.wfile.write(rest)
            self.wfile.flush()

        socks = [self.connection, up]
        # Stamping runs on the browser->worker direction only, and any surprise (a fragmented frame, an
        # opcode we do not model, a codec error) turns it OFF for this connection and the bytes resume
        # flowing untouched - the relay stays a pipe, which is what its original comment demanded.
        profile = profile_of(self.path)
        idle = 0
        pending = b''
        pending_up = b''
        rewrite = STATE.get('ws_stamp', True)
        bind = chat_folders_on()
        try:
            while True:
                r, _, _ = select.select(socks, [], [], WS_SELECT_S)
                if not r:
                    idle += WS_SELECT_S
                    # Silence is not a closed tab - that arrives as recv() == b'' below as EOFError. The old
                    # flat 30s break hung up on a thinking model mid-turn (prompt 11:40:20, worker's first
                    # bytes 11:40:54) and the answer was written into a dead socket.
                    if ws_pump_should_break(idle, user):
                        log(f'ws relay idle {idle}s with no live turn, closing user={user}')
                        break
                    continue
                for s in r:
                    idle = 0                       # any traffic resets the idle clock
                    data = s.recv(65536)
                    if not data:
                        raise EOFError
                    if s is self.connection and rewrite:
                        try:
                            to_send, pending = ws_stamp_stream(user, profile, pending + data)
                        except Exception as e:
                            log(f'ws stamping off for this connection: {e!r}')
                            rewrite, to_send, pending = False, (pending + data), b''
                        if to_send:
                            up.sendall(to_send)
                    elif s is up and bind:
                        try:
                            to_browser, pending_up = chat_bind_stream(user, pending_up + data, profile)
                        except Exception as e:
                            log(f'chat binding off for this connection: {e!r}')
                            bind, to_browser, pending_up = False, (pending_up + data), b''
                        if to_browser:
                            self.connection.sendall(to_browser)
                    else:
                        (up if s is self.connection else self.connection).sendall(data)
        except Exception:
            pass
        finally:
            for s in socks:
                try:
                    s.close()
                except Exception:
                    pass

    # ---- static SPA ----
    def serve_static(self, path):
        root = STATE['static']
        if path in ('/', ''):
            path = '/index.html'
        rel = os.path.normpath(path).lstrip('/\\')
        full = os.path.join(root, rel)
        if not root or not os.path.isfile(full) or not os.path.abspath(full).startswith(os.path.abspath(root)):
            # Anything unmatched goes to the SPA, which owns client-side routing.
            full = os.path.join(root, 'index.html')
            if not os.path.isfile(full):
                return self._send(404, b'no static dir - start with --static <dist>')
        ctype = 'text/html' if full.endswith('.html') else (
            'text/javascript' if full.endswith(('.js', '.mjs')) else
            'text/css' if full.endswith('.css') else
            'application/json' if full.endswith('.json') else 'application/octet-stream')
        data = open(full, 'rb').read()
        if full.endswith('.html') and b'</head>' in data:
            # Inject the gateway's config so the UI needs no settings page: staff see a chat box,
            # not an agent-URL form (that patch is cow/web/patches/).
            data = data.replace(b'</head>',
                                b'<script src="/cow-config.js"></script>\n</head>', 1)
        return self._send(200, data, ctype)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--port', type=int, default=3280)
    ap.add_argument('--goose', required=True, help='path to the goose binary')
    ap.add_argument('--homes', default='/home/shane/cowweb/homes')
    ap.add_argument('--static', default='', help='dir to serve the SPA from (dist-web)')
    ap.add_argument('--origin', default='', help='public origin for goose --allowed-origin')
    # profiles.yaml is the SERVER-side model catalogue (name -> OPENAI_HOST/GOOSE_MODEL). The browser
    # only ever says a label, so a staff tab cannot point the agent at some other box.
    ap.add_argument('--profiles', default='', help='cow/web/profiles.yaml, to honour ?profile=<name>')
    ap.add_argument('--no-chat-folders', action='store_true',
                    help='let the browser keep its own cwd (turns the per-chat folder off)')
    ap.add_argument('--env', action='append', default=[],
                    help='KEY=VALUE passed to every worker (e.g. OPENAI_BASE_URL=... GOOSE_MODEL=...)')
    a = ap.parse_args()

    STATE['goose'] = a.goose
    STATE['homes'] = a.homes
    STATE['chat_folders'] = not a.no_chat_folders
    STATE['static'] = a.static
    if a.profiles:
        STATE['profiles_path'] = a.profiles
        try:
            load_profiles_into_state(a.profiles)
            log(f"profiles honour ?profile=: {sorted(STATE['profiles'])}")
        except Exception as e:
            log(f'WARNING: --profiles {a.profiles} not loaded ({e!r}); ?profile= falls back to default')
    STATE['public_origin'] = a.origin
    for kv in a.env:
        k, _, v = kv.partition('=')
        STATE['extra_env'][k] = v
    os.makedirs(a.homes, exist_ok=True)

    # The worker config for a proof run is env-only; goose reads them from the environment.
    log(f'goose={a.goose}')
    log(f'homes={a.homes} static={a.static or "(none)"} origin={a.origin or "(none)"}')
    log(f'worker env: { {k: v for k, v in STATE["extra_env"].items() if "KEY" not in k} }')
    srv = ThreadingHTTPServer(('0.0.0.0', a.port), Handler)
    log(f'listening on 0.0.0.0:{a.port}')
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        with LOCK:
            for u, w in list(WORKERS.items()):
                w['proc'].terminate()
                log(f'stopped worker {u}')
            WORKERS.clear()


if __name__ == '__main__':
    sys.exit(main())
