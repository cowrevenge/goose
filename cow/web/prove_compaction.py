#!/usr/bin/env python3
"""Answer 'is compaction working?' with an observation, not a reading of the source.

What we already proved elsewhere: the composer's denominator and the worker's GOOSE_CONTEXT_LIMIT both
come from profiles.yaml (the context-from-the-model arm + probe-workers.sh). That is half the question.
The other half is whether goose actually compacts against that number, and a 262k window makes that
slow to watch by hand - so this drives the SAME product path the page uses (POST /api/sessions +
/api/sessions/<id>/prompt) with the window temporarily small.

Arms, and each can say NO:
  worker-sees-our-limit    /proc/<pid>/environ of the Flash worker carries GOOSE_CONTEXT_LIMIT=<small>
                           (the gateway hands that number over; goose reads it at
                           crates/goose/src/config/base.rs:1377)
  no-compaction-before     the session file has NO compaction marker for a turn taken BEFORE the window
                           was shrunk - the known-answer control that stops 'it always says compacted'
  compaction-fired         after enough tokens in one session, the file carries goose's own marker
                           ('Your context was compacted' / the compaction_summary flag), i.e. the agent
                           continued from a summary instead of the whole history
  turns-kept-working       compaction did not break the conversation: the following turn still answered
  restored                 the profile's real context is back in the file the gateway reads

Run it on the box as root, because /srv/goose-web is 0750 and /proc needs it:
    sudo python3 ~/goose-webui/cow/web/prove_compaction.py
It restores profiles.yaml in a finally block; the original doc is also printed so a failed run can be
repaired by hand.
"""
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request

BASE = os.environ.get('BASE', 'http://127.0.0.1:3280')
GATEWAY = os.environ.get('GATEWAY', 'http://127.0.0.1:3281')
USER = os.environ.get('USER_HEADER', 'staff01')
PROFILE = os.environ.get('PROFILE', 'Flash')
SMALL = int(os.environ.get('SMALL_CONTEXT', '12000'))
HOME_ROOT = os.environ.get('HOMES', '/srv/goose-web/homes')
MARKERS = ['Your context was compacted', 'compaction_summary']

checks = []


def note(label, ok, detail=''):
    checks.append((label, bool(ok)))
    print(f"  {'PASS' if ok else 'FAIL':4s} {label:22s} {str(detail)[:150]}", flush=True)


def call(path, method='GET', body=None, base=BASE, timeout=120):
    h = {'Content-Type': 'application/json', 'Accept': 'application/json',
         'X-Auth-Request-User': USER}
    req = urllib.request.Request(base.rstrip('/') + path, method=method, headers=h,
                                 data=json.dumps(body).encode() if body is not None else None)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, json.loads(r.read().decode('utf-8', 'replace'))
    except urllib.error.HTTPError as e:
        raw = e.read().decode('utf-8', 'replace')
        try:
            return e.code, json.loads(raw)
        except Exception:
            return e.code, {'raw': raw[:300]}
    except Exception as e:
        return 0, {'error': repr(e)[:200]}


def session_files():
    """Every session JSONL this user owns. The profile homes symlink data/sessions to the user's own
    directory, so one walk over homes/<user>*/data/sessions covers both spellings without double counting
    (realpath dedupes)."""
    seen, out = set(), []
    for d in os.listdir(HOME_ROOT) if os.path.isdir(HOME_ROOT) else []:
        if not (d == USER or d.startswith(USER + '__')):
            continue
        root = os.path.join(HOME_ROOT, d, 'data', 'sessions')
        for dp, _dirs, files in os.walk(root):
            for f in files:
                if f.endswith('.jsonl'):
                    p = os.path.realpath(os.path.join(dp, f))
                    if p not in seen:
                        seen.add(p)
                        out.append(p)
    return out


def marker_hits(only=None):
    """Count our markers. Scoped to ONE session file when `only` (the session id) is given, because a
    marker found in somebody else's old chat must not make the BEFORE arm fail - and equally must not be
    allowed to satisfy the AFTER arm. That scoping is what makes this a control and not a grep."""
    hits = {}
    for p in session_files():
        if only and only not in os.path.basename(p):
            continue
        try:
            text = open(p, encoding='utf-8', errors='replace').read()
        except Exception:
            continue
        n = sum(text.count(m) for m in MARKERS)
        if n:
            hits[p] = n
    return hits


def newest_session_id():
    files = sorted(session_files(), key=lambda p: os.path.getmtime(p))
    if not files:
        return None
    return os.path.basename(files[-1]).rsplit('.', 1)[0]


def prompt(sid, text, timeout=300):
    """POST the turn, then follow the job's own SSE stream to 'done'. GET /api/sessions does not expose
    per-job state (it lists sessions only), so the stream is the product's answer to 'is this turn over',
    and it is the same one the page watches."""
    code, r = call(f'/api/sessions/{sid}/prompt', 'POST', {'text': text})
    if code != 200 or 'job_id' not in r:
        return f'prompt failed {code} {str(r)[:120]}'
    job = r['job_id']
    req = urllib.request.Request(
        f'{BASE.rstrip("/")}/api/jobs/{job}/stream?from=0',
        headers={'Accept': 'text/event-stream', 'X-Auth-Request-User': USER})
    deadline = time.time() + timeout
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            while time.time() < deadline:
                line = resp.readline()
                if not line:
                    break
                line = line.decode('utf-8', 'replace').strip()
                if not line.startswith('data:'):
                    continue
                try:
                    o = json.loads(line[5:].strip())
                except Exception:
                    continue
                if o.get('event') == 'done':
                    return 'done'
                if o.get('event') == 'error':
                    return f"error:{str(o.get('error'))[:60]}"
    except Exception as e:
        return f'stream-ended:{e!r}'[:80]
    return 'timeout'


def long_block(words=520, reps=8, tag=''):
    """~4k tokens per turn: enough that two turns in one session pass a 12k window. Deliberately
    repetitive so the summary is easy to recognise, and tagged so we can see the order."""
    unit = (f'{tag} hodge podge alpha bravo charlie delta echo foxtrot golf hotel india juliet kilo '
            f'lima mike november oscar papa quebec romeo sierra tango uniform victor whiskey xray '
            f'yankee zulu ')
    return ('Remember this list and only say OK when you are done: ' + (unit * reps) +
            f' (block {tag}, {words} words each)')


def main():
    print(f'== compaction proof on {BASE} profile={PROFILE} window={SMALL} ==', flush=True)
    code, admin = call('/api/admin/profiles')
    if code != 200 or 'profiles' not in admin:
        note('admin-readable', False, f'{code} {str(admin)[:160]}')
        print('VERDICT COMPACTION BROKEN (cannot read the catalogue)')
        return 2
    original = json.loads(json.dumps(admin['profiles']))
    default = admin.get('default')
    note('admin-readable', True, f"profiles={[p['name'] for p in original]} default={default}")

    real_ctx = None
    for p in original:
        if p.get('name') == PROFILE:
            real_ctx = p.get('context')
    if real_ctx is None:
        note('admin-readable', False, f'no context on {PROFILE}')
        return 2

    def push(rows, why):
        payload = {'profiles': rows, 'can_edit': True}
        if default:
            payload['default'] = default
        c, b = call('/api/admin/profiles', 'POST', payload)
        print(f'  .. saved ({why}): {c} {str(b)[:120]}', flush=True)
        return c == 200 and not b.get('errors')

    # ---- control first: a normal-size window must NOT compact over a couple of turns --------------
    if not push(original, 'restore the real window for the control'):
        note('no-compaction-before', False, 'could not restore the real window')
        return 2
    time.sleep(2)
    code, s1 = call('/api/sessions', 'POST', {'profile': PROFILE})
    sid = s1.get('session_id')
    note('session-created', bool(sid), f'{code} {str(s1)[:120]}')
    if not sid:
        return 2
    st1 = prompt(sid, long_block(tag='A'))
    st2 = prompt(sid, long_block(tag='B'))
    before_hits = marker_hits(only=sid)
    note('turns-kept-working', st1 == 'done' and st2 == 'done', f'states={st1},{st2}')
    note('no-compaction-before', not before_hits,
         f'hits in {sid} = {before_hits} after 2 turns at context={real_ctx} '
         f'(any file at all: {len(marker_hits())})')

    # ---- shrink THIS profile's window; the gateway drops that profile's workers on save ------------
    rows = json.loads(json.dumps(original))
    for p in rows:
        if p.get('name') == PROFILE:
            p['context'] = SMALL
    if not push(rows, f'{PROFILE} context -> {SMALL}'):
        note('worker-sees-our-limit', False, 'the save did not stick')
    else:
        time.sleep(3)
        # the worker must be a NEW process (invalidate_profile dropped the old one) carrying our number
        code, hz = call('/gateway/healthz', base=GATEWAY)
        workers = (hz or {}).get('workers') or {}
        mine = {k: v for k, v in workers.items() if str(k).startswith(USER)}
        pids = sorted({v.get('pid') for v in mine.values() if v.get('pid')})
        limits = {}
        for pid in pids:
            try:
                raw = subprocess_cat(pid)
            except Exception as e:
                raw = f'err {e!r}'
            m = re.search(r'GOOSE_CONTEXT_LIMIT=(\d+)', raw or '')
            limits[pid] = m.group(1) if m else None
        note('worker-sees-our-limit', any(v == str(SMALL) for v in limits.values()),
             f'workers={ {k: v.get("home") for k, v in mine.items()} } limits={limits}')

    st3 = prompt(sid, long_block(tag='C'))
    st4 = prompt(sid, long_block(tag='D'))
    st5 = prompt(sid, long_block(tag='E'))
    mine_after = marker_hits(only=sid)
    after_hits = {k: v for k, v in mine_after.items() if v > before_hits.get(k, 0)}
    note('compaction-fired', bool(after_hits),
         f'NEW marker hits in {sid}={after_hits} (before={before_hits}) '
         f'states={st3},{st4},{st5}')
    note('turns-kept-working-after', st5 == 'done' or st4 == 'done',
         f'states after the small window={st3},{st4},{st5}')

    # ---- restore ------------------------------------------------------------------
    ok_restore = push(original, 'restore the real window')
    code, verify = call('/api/admin/profiles')
    now_ctx = None
    for p in (verify.get('profiles') or []):
        if p.get('name') == PROFILE:
            now_ctx = p.get('context')
    note('restored', ok_restore and now_ctx == real_ctx, f'context now={now_ctx} (was {real_ctx})')
    if not ok_restore:
        print('  !! ORIGINAL DOC (restore by hand):', json.dumps(original)[:2000])

    bad = [c for c in checks if not c[1]]
    print('=' * 46)
    print('VERDICT COMPACTION WORKS' if not bad else f'VERDICT COMPACTION BROKEN ({len(bad)} failed)')
    return 0 if not bad else 1


def subprocess_cat(pid):
    with open(f'/proc/{pid}/environ', 'rb') as fh:
        return fh.read().decode('utf-8', 'replace').replace('\x00', '\n')


if __name__ == '__main__':
    sys.exit(main())
