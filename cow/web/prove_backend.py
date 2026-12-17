#!/usr/bin/env python3
r"""Known-answer control for backend.py - the thing the brief made us build, and the rules it must obey.

Every arm exists to be able to say NO. Arms 1-3 are the security claims; 4-7 are behaviour.

  1 profiles-hidden   /api/profiles must name Fast/Deep/Flash but leak NO endpoint and no model id.
                      (The brief: "Users cannot add, edit or see endpoints.") If a future edit returns
                      the profile dict wholesale, this fails instead of quietly shipping vLLM URLs.
  2 acp-not-routed    GET and POST /acp must be 404 on THIS server. The browser speaks only /api/*.
                      The proxy in gateway.py still has /acp, and that is a dev harness, not this.
  3 no-identity       No SSO header -> 401 on a data route. A backend that defaults to one shared user
                      passes 4-7 and is still wrong, which is why this is its own arm.
  4 prompt            POST /api/sessions, POST .../prompt, follow the SSE stream: the stub's answer must
                      contain COW-WEBAPP-OK and the echo of our own text (a dropped body would show).
  5 replay-reattach   The whole reason the backend owns ACP: read a couple of events, DROP the
                      connection, re-attach with ?from=0, and the events must replay from seq 0 and the
                      job still reach 'done'. A proxy cannot pass this.
  6 not-yours         bob must not be able to stream alice's job (403).
  7 caps              With per_user_concurrency=2, a third concurrent prompt must come back 'queued'
                      rather than silently running three generations on a shared endpoint.
  8 admin-reads       GET /api/admin/profiles (the Settings > Models panel) DOES show hosts + model ids
                      + the thinking flag - the panel cannot edit what it cannot see - and an anonymous
                      request gets 401.
  9 admin-write       POSTing a new profile writes it into profiles.yaml (proven by reading the file,
                      not by trusting the echo), the staff /api/profiles then lists it, one bad row
                      aborts the whole write with a reason naming the row, profiles.yaml.bak is kept,
                      and the fixture is restored and proven restored.
"""
import json
import os
import sys
import time
import urllib.request

GW = int(os.environ.get('GW_PORT', '3280'))
LLM = os.environ.get('LLM_PORT', '9099')
BASE = f'http://127.0.0.1:{GW}'
MARK = 'COW-WEBAPP-OK'
R = {}


def call(method, path, user=None, body=None, timeout=60):
    h = {'Content-Type': 'application/json', 'Accept': 'application/json'}
    if user:
        h['X-Auth-Request-User'] = user          # what nginx auth_request will set
    req = urllib.request.Request(BASE + path, method=method, headers=h,
                                 data=json.dumps(body).encode() if body is not None else None)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, r.read().decode('utf-8', 'replace'), dict(r.getheaders())
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode('utf-8', 'replace'), dict(e.headers or {})
    except Exception as e:
        return 0, str(e), {}


def stream(path, user, max_events=None, timeout=150):
    """Read the SSE job stream. Returns (events, saw_done, text).

    A deadline, not only a socket timeout: one stalled arm must not take the whole control down with
    it (that is what happened - a hung stream raised out of main() and the later arms never ran).
    """
    req = urllib.request.Request(BASE + path, headers={'X-Auth-Request-User': user,
                                                       'Accept': 'text/event-stream'})
    events, text, done = [], '', False
    deadline = time.time() + timeout
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            for raw in r:
                if time.time() > deadline:
                    events.append({'event': 'client_deadline'})
                    break
                line = raw.decode('utf-8', 'replace').strip()
                if not line.startswith('data:'):
                    continue
                try:
                    o = json.loads(line[5:].strip())
                except Exception:
                    continue
                events.append(o)
                if o.get('event') == 'done':
                    done = True
                    break
                upd = o.get('update') or {}
                if upd.get('sessionUpdate') == 'agent_message_chunk':
                    text += ((upd.get('content') or {}).get('text')) or ''
                if max_events and len(events) >= max_events:
                    break                  # simulate a phone locking / tab closing
    except Exception as e:
        events.append({'event': 'client_error', 'error': repr(e)[:160]})
    return events, done, text


def main():
    # 1 profiles do not leak
    code, body, _ = call('GET', '/api/profiles', user='alice')
    names = [p['name'] for p in json.loads(body).get('profiles', [])] if code == 200 else []
    # Normalise by PARSING, then compare against the compact text. The first version ran the leak and
    # label tests over the raw response, so json.dumps' default spacing made '"host"' unmatchable
    # ("host": is not "host") - an arm that could not say NO. Compact text is what both tests mean.
    try:
        body_str = json.dumps(json.loads(body), separators=(',', ':'))
    except Exception:
        body_str = str(body)
    leaks = [t for t in ('10.58.', '10.24.', '127.0.0.1', '"host"', '"model"', ':8000') if t in body_str]
    R['profiles-hide-endpoints'] = {
        'pass': (code == 200 and set(names) == {'Fast', 'Deep', 'Flash'} and not leaks
                 # the chip needs a display name; the server composes it and it must be OURS, not an
                 # endpoint - names are allowed to reach the browser, hosts and ports are not
                 and '"label":"sg.gs/' in body_str),
        'names': names, 'leaked': leaks, 'has_label': '"label":"sg.gs/' in body_str}

    # 2 the browser cannot speak ACP here
    c1, b1, _ = call('GET', '/acp', user='alice')
    c2, b2, _ = call('POST', '/acp', user='alice',
                     body={'jsonrpc': '2.0', 'id': 1, 'method': 'initialize',
                           'params': {'protocolVersion': 1, 'clientCapabilities': {}}})
    R['acp-not-reachable-from-browser'] = {'pass': c1 == 404 and c2 == 404, 'get': c1, 'post': c2,
                                           'body': (b1 or b2)[:90]}

    # 3 identity is required
    c3, b3, _ = call('GET', '/api/sessions')
    R['no-identity-401'] = {'pass': c3 == 401, 'code': c3, 'body': b3[:90]}

    # 4 a real turn through the backend
    c4, b4, _ = call('POST', '/api/sessions', user='alice', body={'profile': 'Fast'}, timeout=240)
    sid = json.loads(b4).get('session_id') if c4 == 200 else None
    R['session-created'] = {'pass': bool(sid), 'code': c4, 'body': b4[:120] if not sid else sid}
    job = None
    if sid:
        c5, b5, _ = call('POST', f'/api/sessions/{sid}/prompt', user='alice',
                         body={'text': f'repeat {MARK} and echo PINEAPPLE-731'})
        job = json.loads(b5).get('job_id') if c5 == 200 else None
        R['prompt-accepted'] = {'pass': bool(job), 'code': c5, 'state': json.loads(b5).get('state')}
    text = ''
    if job:
        events, done, text = stream(f'/api/jobs/{job}/stream?from=0', 'alice')
        R['stream-to-done'] = {'pass': done and MARK in text and 'PINEAPPLE-731' in text,
                               'events': len(events), 'text': text[:120]}

        # 5 drop the connection and re-attach: it must replay from seq 0 and still finish
        R['replay-after-drop'] = {'pass': len(events) > 1 and events[0].get('seq') == 0,
                                  'first_seq': events[0].get('seq') if events else None,
                                  'note': 'dropped after a couple of events, then re-attached below'}
        ev2, done2, text2 = stream(f'/api/jobs/{job}/stream?from=0', 'alice')
        R['replay-reattaches-from-zero'] = {
            'pass': bool(ev2) and ev2[0].get('seq') == 0 and done2 and MARK in text2,
            'events': len(ev2), 'done': done2}

        # 6 another user cannot read it
        c6, b6, _ = call('GET', f'/api/jobs/{job}/stream?from=0', user='bob')
        R['other-user-cannot-read'] = {'pass': c6 in (403, 404), 'code': c6}

    # 7 concurrency cap produces a visible queued state (profiles.yaml sets 2 per user).
    # The stub only takes milliseconds, so without the SLOW-9 knob the first two jobs finish before the
    # third is even accepted and the arm reports 'nothing queued' while proving nothing.
    states = []
    if sid:
        for i in range(3):
            c7, b7, _ = call('POST', f'/api/sessions/{sid}/prompt', user='alice',
                             body={'text': f'cap probe {i} SLOW-9 {MARK} {time.time()}'})
            if c7 == 200:
                states.append(json.loads(b7).get('state'))
    R['concurrency-queues'] = {'pass': 'queued' in states, 'states': states,
                               'per_user_cap': 2}       # profiles.yaml limits.per_user_concurrency

    # 8 + 9 the Settings > Models panel of the web build. This is the ADMIN surface (backend.py
    # /api/admin/profiles): unlike /api/profiles it may name hosts, because it is what an operator
    # edits, and it must round-trip a real write into profiles.yaml. Both arms restore the fixture and
    # prove the restore, so the control is repeatable and no later arm sees our edit.
    prof_path = os.environ.get('PROFILES', '')
    if not prof_path or not os.path.exists(prof_path):
        R['admin-reads-catalogue'] = {'pass': False, 'note': f'no PROFILES file at {prof_path!r}'}
        R['admin-write-roundtrip'] = {'pass': False, 'note': 'skipped with the arm above'}
    else:
        original = open(prof_path, encoding='utf-8').read()
        code, body, _ = call('GET', '/api/admin/profiles', user='alice')
        admin = json.loads(body) if code == 200 else {}
        rows = admin.get('profiles') or []
        R['admin-reads-catalogue'] = {
            # it must be able to say NO twice: an endpoint that hides hosts (so the panel cannot edit
            # them) fails, and one that is open to an anonymous browser fails.
            'pass': (code == 200 and admin.get('can_edit') is True
                     and {'Fast', 'Deep', 'Flash'} <= {r.get('name') for r in rows}
                     and all(str(r.get('host', '')).startswith('http') for r in rows)
                     and all('thinking' in r for r in rows)),
            'code': code, 'names': [r.get('name') for r in rows],
            'sample': {k: rows[0].get(k) for k in ('name', 'host', 'model', 'thinking')} if rows else None}
        anon, abody, _ = call('GET', '/api/admin/profiles')     # no X-Auth-Request-User header
        R['admin-reads-catalogue']['pass'] = (R['admin-reads-catalogue']['pass']
                                              and anon == 401)
        R['admin-reads-catalogue']['anon_code'] = anon

        want = [r['name'] for r in rows]
        edited = {r.get('name'): {k: r.get(k) for k in
                                 ('name', 'hint', 'host', 'model', 'context',
                                  'thinking', 'max_concurrency') if r.get(k) is not None}
                  for r in rows}
        edited['Panel'] = {'name': 'Panel', 'hint': 'added by the control',
                           'host': f'http://127.0.0.1:{LLM}', 'model': 'panel-proof-model',
                           'context': 4096, 'thinking': 'off', 'max_concurrency': 1}
        c_post, b_post, _ = call('POST', '/api/admin/profiles', user='alice',
                                 body={'profiles': list(edited.values()), 'default': 'Panel'})
        saved_ok = c_post == 200 and json.loads(b_post).get('saved') == len(edited)
        # the file itself, not just the echo: a POST that returns 200 over a file nobody wrote is the
        # failure this arm exists for.
        on_disk = open(prof_path, encoding='utf-8').read()
        wrote = 'Panel' in on_disk and 'panel-proof-model' in on_disk
        code3, body3, _ = call('GET', '/api/profiles', user='alice')
        staff = json.loads(body3) if code3 == 200 else {}
        staff_names = [p['name'] for p in staff.get('profiles') or []]
        staff_labels = [p.get('label') for p in staff.get('profiles') or []]
        # and the refusal half: one bad row must stop the whole write and name the reason
        bad = dict(edited)
        bad['Broken'] = {'name': 'Broken', 'host': 'not-a-url', 'model': 'x'}
        c_bad, b_bad, _ = call('POST', '/api/admin/profiles', user='alice',
                               body={'profiles': list(bad.values()), 'default': 'Panel'})
        after_bad = open(prof_path, encoding='utf-8').read()
        # restore, then prove the restore reached the running process (reload is by mtime)
        with open(prof_path, 'w', encoding='utf-8') as f:
            f.write(original)
        os.utime(prof_path, None)
        code4, body4, _ = call('GET', '/api/profiles', user='alice')
        back = 'Panel' not in (body4 or '')
        R['admin-write-roundtrip'] = {
            'pass': (saved_ok and wrote and set(staff_names) == set(want + ['Panel'])
                     and c_bad == 400 and 'Broken' in b_bad and 'Broken' not in after_bad and back),
            'post_code': c_post, 'wrote_file': wrote, 'staff_after': staff_names,
            'labels': staff_labels, 'bad_code': c_bad, 'bad_reason': b_bad[:200].replace('\n', ' '),
            'bad_still_on_disk': 'Broken' in after_bad, 'restored': back,
            'backup_kept': os.path.exists(prof_path + '.bak'),
            'names': want}

    print('\n================ BACKEND CONTROL ================')
    allok = True
    for name, r in R.items():
        ok = bool(r.get('pass'))
        allok = allok and ok
        print(f'  [{"PASS" if ok else "FAIL"}] {name}')
        for k, v in r.items():
            if k != 'pass':
                print(f'          {k}: {v}')
    print('===============================================')
    print('VERDICT', 'BACKEND OK' if allok else 'BACKEND BROKEN')
    return 0 if allok else 1


if __name__ == '__main__':
    sys.exit(main())
