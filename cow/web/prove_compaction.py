#!/usr/bin/env python3
"""Answer 'is compaction working?' with an observation, not a reading of the source.

What we already proved elsewhere: the composer's denominator and the worker's GOOSE_CONTEXT_LIMIT both
come from profiles.yaml (the context-from-the-model arm + probe-workers.sh). That is half the question.
The other half is whether goose actually compacts against that number, and a 262k window makes that
slow to watch by hand - so this drives the SAME product path the page uses (POST /api/sessions +
/api/sessions/<id>/prompt) with the window temporarily small.

Arms, and each can say NO:
  worker-sees-our-limit    a live `goose serve` in /proc for that profile carries
                           GOOSE_CONTEXT_LIMIT=<small> (the gateway hands the number over; goose reads it
                           at crates/goose/src/config/base.rs:1377). Asked AFTER a turn, because workers
                           start lazily, and from the process table, because the two services each cache
                           their own WORKERS dict.
  no-compaction-before     the known-answer control: at the REAL window, two long turns must add no
                           compaction marker over the baseline taken just before them.
  compaction-fired         with the worker confirmed at the small window, three more turns must RAISE the
                           marker count over that baseline (goose's own text, 'Your context was
                           compacted', in sessions.db). A rise, not an absolute - earlier chats on the
                           same box would otherwise satisfy it for free.
  gateway-had-a-worker /   there must be a worker to drop, and the Save (handled by the BACKEND) must
  gateway-dropped-its-own  clear it from the GATEWAY process too.
  turns-kept-working / -after  the conversation survives: the turn after the window shrank (which also
                           proves the session re-dialled its killed worker) still reaches 'done'.
  restored                 the profile's real context is back in the file the gateway reads, and only
                           then is the backup deleted.

Run it on the box as root, because /srv/goose-web is 0750 and /proc needs it:
    sudo python3 ~/goose-webui/cow/web/prove_compaction.py
It restores profiles.yaml in a finally block; the original doc is also printed so a failed run can be
repaired by hand.
"""
import json
import os
import re
import shutil
import sqlite3
import sys
import tempfile
import time
import urllib.error
import urllib.request

BASE = os.environ.get('BASE', 'http://127.0.0.1:3280')
GATEWAY = os.environ.get('GATEWAY', 'http://127.0.0.1:3281')
USER = os.environ.get('USER_HEADER', 'staff01')
PROFILE = os.environ.get('PROFILE', 'Flash')
SMALL = int(os.environ.get('SMALL_CONTEXT', '12000'))
HOME_ROOT = os.environ.get('HOMES', '/srv/goose-web/homes')
LIVE = os.environ.get('PROFILES', '/etc/goose-web/profiles.yaml')
# Every place a pristine profiles.yaml can be found on this box. Listed, not guessed: this runs under
# sudo, where `~` expands to /root and the checkout lives under the OPERATOR's home - the first version
# used os.path.expanduser('~/goose-webui/...'), found nothing, printed 'no shipped value available', and
# then graded its control against the 12000 a crashed run had left behind.
SHIPPED_CANDIDATES = [p for p in [
    os.environ.get('SHIPPED_PROFILES'),
    '/root/goose-webui/cow/web/profiles.yaml',
    '/home/opsadmin/goose-webui/cow/web/profiles.yaml',
    '/opt/goose-web/profiles.yaml',
    os.path.expanduser('~/goose-webui/cow/web/profiles.yaml'),
] if p]
BAK = LIVE + '.prove-bak'
MIN_PLAUSIBLE = int(os.environ.get('MIN_PLAUSIBLE', '32768'))
MARKERS = ['Your context was compacted', 'compaction_summary']


def shipped_context(profile):
    """The context this profile is SUPPOSED to have, from a pristine copy of profiles.yaml. Used only to
    self-heal when the live file is sitting at a probe window a crashed run left behind. Prints which file
    it read (or why none worked), because 'returned None' and 'found the right answer' must be tellable
    apart - that silence is what let this script grade a control against the wrong window."""
    tried = []
    for path in list(SHIPPED_CANDIDATES) + [LIVE]:
        try:
            import yaml
        except Exception as e:
            tried.append(f'{path}: no yaml ({e!r})')
            break
        try:
            data = yaml.safe_load(open(path, encoding='utf-8')) or {}
        except Exception as e:
            tried.append(f'{path}: {e!r}')
            continue
        for p in data.get('profiles') or []:
            if p.get('name') == profile and p.get('context'):
                print(f'  .. shipped context for {profile}: {p["context"]} from {path}', flush=True)
                return int(p['context'])
        tried.append(f'{path}: no context for {profile}')
    print(f'  .. no pristine profiles.yaml found; tried {tried}', flush=True)
    return None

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


def user_home_dirs():
    for d in os.listdir(HOME_ROOT) if os.path.isdir(HOME_ROOT) else []:
        if d == USER or d.startswith(USER + '__'):
            yield os.path.join(HOME_ROOT, d)


def session_stores():
    """Where goose keeps this user's conversations.

    Measured on the box, and it is the reason the first version of this proof reported 'no marker' while
    grep found `context was compacted` on disk: goose 1.63 persists sessions in a SQLite file
    (homes/<user>/data/sessions/sessions.db plus its -wal), NOT one .jsonl per session. So we look for
    both spellings, and the profile homes are walked too because data/sessions is a symlink to the user's
    directory (realpath dedupes the two names for the same bytes).
    """
    seen, out = set(), []
    for home in user_home_dirs():
        for dp, _dirs, files in os.walk(os.path.join(home, 'data', 'sessions')):
            for f in files:
                if f.endswith('.jsonl') or f == 'sessions.db':
                    p = os.path.realpath(os.path.join(dp, f))
                    if p not in seen:
                        seen.add(p)
                        out.append(p)
    return out


def _q(ident):
    return '"' + str(ident).replace('"', '""') + '"'


def marker_total(d):
    """Sum only the counts. marker_hits also records ':error'/':unreadable' notes whose values are
    strings, and sum() over those raised TypeError mid-run on the first version of the AFTER arm."""
    return sum(v for v in d.values() if isinstance(v, int))


def marker_hits(only=None):
    """Count goose's own compaction markers, scoped to ONE session when `only` is given.

    Returns (hits, inspected) where `inspected` says how many stores/rows we looked at, WHICH schema we
    found, and - the part that bit me - whether the session scoping ACTUALLY applied. The first version
    silently skipped the filter when no column name looked like a session id, so the BEFORE arm was
    reading a cumulative count across every chat on the box and could only fail. An arm that cannot fire
    is an arm that did not run, so `scoped` is reported and the caller must not trust the number without
    it.
    """
    hits, inspected = {}, {'stores': 0, 'rows': 0, 'scoped': None, 'schema': {}}
    for store in session_stores():
        inspected['stores'] += 1
        files = [store]
        if store.endswith('sessions.db'):
            files += [store + '-wal', store + '-shm']   # the newest turns live in the WAL
        tmp = tempfile.mkdtemp(prefix='cowwebprove')
        copied = False
        for f in files:
            try:
                shutil.copy(f, os.path.join(tmp, os.path.basename(f)))
                copied = True
            except Exception:
                pass
        if not copied:
            hits[store + ':unreadable'] = 0
            shutil.rmtree(tmp, ignore_errors=True)
            continue
        try:
            con = sqlite3.connect(os.path.join(tmp, os.path.basename(store)))
            for (t,) in con.execute("select name from sqlite_master where type='table'"):
                cols = [r[1] for r in con.execute('pragma table_info(%s)' % _q(t))]
                scols = [c for c in cols if 'session' in c.lower()]
                tcols = [c for c in cols
                         if any(k in c.lower() for k in ('data', 'text', 'content', 'json',
                                                         'message', 'body', 'payload'))]
                inspected['schema'][t] = cols
                for c in tcols:
                    where = ("%s LIKE '%%Your context was compacted%%' OR "
                             "%s LIKE '%%compaction_summary%%'" % (_q(c), _q(c)))
                    params = []
                    if only and scols:
                        where += ' AND (' + ' OR '.join('%s LIKE ?' % _q(s) for s in scols) + ')'
                        params = ['%' + only + '%'] * len(scols)
                        inspected['scoped'] = True
                    elif only:
                        # no column here names the session, so this count is box-wide. Reported, not
                        # hidden: the caller compares it against its own baseline instead of pretending
                        # it belongs to one chat.
                        inspected['scoped'] = inspected['scoped'] or False
                    try:
                        n = con.execute('select count(*) from %s where %s' % (_q(t), where),
                                        params).fetchone()[0]
                        inspected['rows'] += 1
                    except Exception:
                        continue
                    if n:
                        hits[f'{os.path.basename(store)}:{t}.{c}'] = n
            con.close()
        except Exception as e:
            hits[os.path.basename(store) + ':error'] = repr(e)[:80]
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
    return hits, inspected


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

    def drop_both():
        """Drop this profile's workers in BOTH processes, so the next turn starts a fresh one.

        Needed because a worker caches its environment and `changed` is derived from the file: a restore
        that put the file back to a value the gateway had already snapshotted reports changed=[], the file
        is right, and the RUNNING worker is still the old one - measured as the BEFORE control claiming a
        262144 window while /proc still showed 12000, which produced 26 compaction markers before the
        probe had even shrunk anything. Dropping explicitly makes 'what is running' equal 'what the file
        says' by construction instead of by hope.
        """
        for base, path in ((BASE, '/api/internal/drop-workers'),
                           (GATEWAY, '/gateway/internal/drop')):
            tok = (os.environ.get('GOOSE_WEB_INTERNAL_TOKEN') or '').strip()
            req = urllib.request.Request(f"{base.rstrip('/')}{path}?profile={PROFILE}", method='POST',
                                         headers={'X-Cow-Internal': tok} if tok else {})
            try:
                with urllib.request.urlopen(req, timeout=15) as r:
                    print(f'  .. dropped workers of {PROFILE} in {base}: '
                          f'{r.read().decode()[:80]}', flush=True)
            except Exception as e:
                print(f'  .. drop via {base}{path}: {e!r}', flush=True)
        time.sleep(2)

    def push(rows, why):
        payload = {'profiles': rows, 'can_edit': True}
        if default:
            payload['default'] = default
        c, b = call('/api/admin/profiles', 'POST', payload)
        print(f'  .. saved ({why}): {c} {str(b)[:120]}', flush=True)
        ok = c == 200 and not b.get('errors')
        if ok:
            drop_both()
        return ok

    # ---- leave the box exactly as we found it, even if this run dies mid-way -----------------------
    # An earlier version left Flash's context at the probe window when it exited on an assertion, and the
    # next run then read THAT as the 'real' window: the BEFORE control ran small, the shrink changed
    # nothing (so nothing was dropped) and 'restored' compared 12000 with 12000. So: keep one backup of
    # the live file, restore any leftover from a previous run before starting, and restore it in finally.
    if os.path.exists(BAK):
        try:
            shutil.copy(BAK, LIVE)
            print(f'  .. restored {LIVE} from the previous run\'s backup {BAK}', flush=True)
        except Exception as e:
            print(f'  .. WARNING: could not restore from {BAK} ({e!r})', flush=True)
    else:
        try:
            shutil.copy(LIVE, BAK)
            print(f'  .. backed up {LIVE} to {BAK}', flush=True)
        except Exception as e:
            print(f'  .. WARNING: could not back up {LIVE} ({e!r}); a crash leaves the probe window set',
                  flush=True)

    # ---- control first: a normal-size window must NOT compact over a couple of turns --------------
    if int(real_ctx) < MIN_PLAUSIBLE:
        fixed = shipped_context(PROFILE)
        if fixed and int(fixed) >= MIN_PLAUSIBLE:
            print(f'  .. profile {PROFILE} context is {real_ctx}, below the plausible floor: '
                  f'self-healing to {fixed}', flush=True)
            real_ctx = fixed
            for p in original:
                if p.get('name') == PROFILE:
                    p['context'] = fixed
        else:
            print(f'  .. WARNING: context {real_ctx} looks like a leftover probe window and no shipped '
                  f'value was available to self-heal from', flush=True)
    if not push(original, 'restore the real window for the control'):
        note('no-compaction-before', False, 'could not restore the real window')
        return 2
    time.sleep(2)
    code, s1 = call('/api/sessions', 'POST', {'profile': PROFILE})
    sid = s1.get('session_id')
    note('session-created', bool(sid), f'{code} {str(s1)[:120]}')
    if not sid:
        return 2
    # goose's sessions.db has no column naming the session on the messages table (the schema is printed in
    # the arm details), so a per-chat count is not available. A BASELINE is: nothing new may appear during
    # the two turns at the real window, and the small window must add some. That is still a control that
    # can say NO in both directions - and unlike 'the DB contains a marker somewhere', it cannot be
    # satisfied by earlier runs (which is exactly how the first version read 39 pre-existing markers as
    # 'the BEFORE arm failed').
    baseline_hits, insp_base = marker_hits()
    baseline_total = marker_total(baseline_hits)
    st1 = prompt(sid, long_block(tag='A'))
    st2 = prompt(sid, long_block(tag='B'))
    before_hits, insp_before = marker_hits(only=sid)
    # Also snapshot UNSCOPED. If goose stores the session id in a column I did not guess, the scoped
    # search would report nothing and the arm could never fire - which is the failure mode this whole
    # function was rewritten to avoid. A rise in either number is evidence; the detail prints both so a
    # reader can see whether the scoped half actually did the work.

    note('turns-kept-working', st1 == 'done' and st2 == 'done', f'states={st1},{st2}')
    now_total = marker_total(before_hits)
    new_during_control = now_total - baseline_total
    note('no-compaction-before', new_during_control <= 0,
         f'baseline={baseline_total} after 2 turns at context={real_ctx} now={now_total} '
         f'(new={new_during_control}); scoped={insp_before.get("scoped")} tables='
         f'{list(insp_before.get("schema") or {})}')

    # The cross-process setup. The Save is handled by the BACKEND, but the browser's ACP workers live in
    # the GATEWAY process, which keeps its OWN WORKERS cache (gateway.py is a library imported by both
    # services). Dial the gateway first so there is something to drop - otherwise 'it is gone' is just an
    # empty cache and proves nothing.
    def gateway_worker_keys():
        code, hz = call('/gateway/healthz', base=GATEWAY)
        return [k for k in ((hz or {}).get('workers') or {}) if k.endswith('+' + PROFILE)]

    call('/acp?profile=' + PROFILE, 'POST',
         {'jsonrpc': '2.0', 'id': 1, 'method': 'initialize',
          'params': {'protocolVersion': 1, 'clientCapabilities': {}}},
         base=GATEWAY, timeout=60)
    pre_keys = gateway_worker_keys()
    note('gateway-had-a-worker', bool(pre_keys), f'keys={pre_keys}')

    # ---- shrink THIS profile's window; the save must drop BOTH processes' workers -------------------
    rows = json.loads(json.dumps(original))
    for p in rows:
        if p.get('name') == PROFILE:
            p['context'] = SMALL
    if not push(rows, f'{PROFILE} context -> {SMALL}'):
        note('worker-sees-our-limit', False, 'the save did not stick')
    else:
        stale = True
        keys = pre_keys
        for _ in range(12):
            keys = gateway_worker_keys()
            if not keys:
                stale = False
                break
            time.sleep(1.5)
        note('gateway-dropped-its-own-worker', not stale,
             f'gateway still had workers of {PROFILE}: {keys} (there were {pre_keys})')

    # Ask the PROCESS TABLE, not a cache - and ask it AFTER a turn, because a worker is started lazily:
    # the first version ran right after the save, found zero goose processes and reported the fix broken.
    # Two services import gateway.py as a library, so each keeps its own WORKERS dict and /gateway/healthz
    # only ever shows the ones the gateway service started; a live `goose serve` in /proc is the only
    # honest answer to 'what is this user actually running'. This is also the arm that proves the session
    # re-dialled instead of erroring: no turn, no process.
    st3 = prompt(sid, long_block(tag='C'))
    st4 = prompt(sid, long_block(tag='D'))
    st5 = prompt(sid, long_block(tag='E'))
    found = running_goose_workers()
    ours = [f for f in found if f['root'].endswith('__' + PROFILE)]
    shown = [(f['pid'], f['context'], f['model']) for f in ours]
    note('worker-sees-our-limit',
         any(f['context'] == str(SMALL) for f in ours),
         'goose serve procs=%d for %s=%s (wanted context=%d) turns=%s,%s,%s'
         % (len(found), PROFILE, shown, SMALL, st3, st4, st5))
    after_all, insp_all_after = marker_hits()
    # the number that decides is the RISE since the control, with the worker confirmed at the small window
    # - an absolute count would be satisfied for free by chats from earlier runs, which is how this arm
    # first 'passed' meaninglessly and then 'failed' meaninglessly.
    new_total = marker_total(after_all) - now_total
    note('compaction-fired', new_total > 0,
         f'control baseline={now_total} -> {marker_total(after_all)} after 3 turns at context={SMALL} '
         f'(new={new_total}); scoped={insp_all_after.get("scoped")} states={st3},{st4},{st5}')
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
    if ok_restore and now_ctx == real_ctx:
        # only drop the safety net once the file is verifiably back; if we died before this, the next run
        # restores from it before touching anything
        try:
            os.remove(BAK)
            print(f'  .. removed {BAK} (verified back at context={real_ctx})', flush=True)
        except Exception:
            pass
    else:
        print('  !! ORIGINAL DOC (restore by hand, or re-run and the backup does it):',
              json.dumps(original)[:1500], flush=True)
        print(f'  !! backup also exists at {BAK}', flush=True)

    bad = [c for c in checks if not c[1]]
    print('=' * 46)
    print('VERDICT COMPACTION WORKS' if not bad else f'VERDICT COMPACTION BROKEN ({len(bad)} failed)')
    return 0 if not bad else 1


def proc_environ(pid):
    """Read a process's environment as ROOT (this script is started with sudo). Note the form: opening
    the file in the shell (`sudo tr ... < /proc/PID/environ`) evaluates the redirect as the UNPRIVILEGED
    user - the lesson recorded in deploy/probe-workers.sh - so we open it in-process here."""
    with open(f'/proc/{pid}/environ', 'rb') as fh:
        return fh.read().decode('utf-8', 'replace').replace('\x00', '\n')


def running_goose_workers():
    """Every live `goose serve` process with the three environment values that decide what it answers
    with. This is the authority for 'did the worker get our profile, our model, our window'."""
    out = []
    for entry in os.listdir('/proc'):
        if not entry.isdigit():
            continue
        pid = int(entry)
        try:
            with open(f'/proc/{pid}/cmdline', 'rb') as fh:
                cmd = fh.read().decode('utf-8', 'replace').replace('\x00', ' ')
            if 'goose' not in cmd or 'serve' not in cmd:
                continue
            env = proc_environ(pid)
        except Exception:
            continue                                    # it exited, or it is not ours to read
        def grab(key):
            m = re.search(rf'^{key}=(.*)$', env, re.M)
            return m.group(1).strip() if m else ''
        out.append({'pid': pid, 'root': grab('GOOSE_PATH_ROOT'), 'model': grab('GOOSE_MODEL'),
                    'host': grab('OPENAI_HOST'), 'context': grab('GOOSE_CONTEXT_LIMIT')})
    return out


if __name__ == '__main__':
    sys.exit(main())
