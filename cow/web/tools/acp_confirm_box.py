r"""CONFIRM status for the ACP error on the box, with every arm able to FIRE (known answers built in).

His screenshot: a chat on Deep answering
  'Request failed: Resource not found (404) at http://10.58.12.8000/v1/chat/completions:
   The model qwen3.8-27b does not exist.'

Order matters, because the drop arms need a LIVE worker to drop:

  1. the DEPLOYED gateway (/opt/goose-web/gateway.py) carries the diff-drop;
  2. a REAL chat on Deep answers with no ACP error  (the screenshot, re-run);
  3. the worker that chat used has the env profiles.yaml says (host + model, from /proc/<pid>/environ);
  4. a COSMETIC edit (hint, not in the frozen env) -> the gateway really re-read the file (journal proves
     it, so the arm cannot pass vacuously) and dropped NOBODY;
  5. a FROZEN edit (context, read at exec) -> the journal says 'dropped N worker(s) of edited profile
     Deep' and that pid is really gone;
     both edits go through /gateway/internal/drop with a profile name NO worker carries, so the route's
     own invalidate_profile cannot drop Deep - the ONLY code that can is the diff I added.
  6. the catalogue is restored and asserted BYTE-IDENTICAL (a control must not cost him his models).

Run: python C:\goose-src\cow\web\tools\acp_confirm_box.py
"""
import os
import re
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
WEB = os.path.dirname(HERE)                     # cow/web
BOX_HELPERS = HERE                              # the two helpers ship beside the control
BOX = 'opsadmin@10.0.0.93'
PROFILE = os.environ.get('PROFILE', 'Deep')
PROFILES_PATH = '/etc/goose-web/profiles.yaml'
FAILS = []

for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding='utf-8', errors='replace')
    except Exception:
        pass


def note(name, ok, detail=''):
    print(f'[{"PASS" if ok else "FAIL"}] {name}  {str(detail)[:200]}', flush=True)
    if not ok:
        FAILS.append(name)


def run(cmd, timeout=200):
    p = subprocess.run(['ssh', '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=10', BOX, cmd],
                       capture_output=True, text=True, errors='replace', timeout=timeout)
    return (p.stdout or '') + (p.stderr or '')


def scp(local_file, remote):
    p = subprocess.run(['scp', '-o', 'BatchMode=yes', local_file, f'{BOX}:{remote}'],
                       capture_output=True, text=True, errors='replace', timeout=90)
    return p.returncode == 0


def worker_rows():
    """Every live goose serve with the env it was EXEC'd with (that env is what the fix retires)."""
    out = run("pgrep -f 'goose serve'")
    rows = []
    for line in out.splitlines():
        pid = line.strip()
        if not pid.isdigit():
            continue
        e = run(f"sudo cat /proc/{pid}/environ 2>/dev/null | tr '\\0' '\\n' "
                f"| grep -E '^(OPENAI_HOST|GOOSE_MODEL|GOOSE_PATH_ROOT)='")
        d = dict(x.split('=', 1) for x in e.splitlines() if '=' in x)
        if d:
            rows.append((pid, d))
    return rows


def journal_since(when, pattern):
    return run(f"sudo journalctl -u goose-web-gateway --since '{when}' --no-pager | grep -E '{pattern}'")


def box_since():
    """The box runs UTC and this laptop runs JST: an --since built from the LOCAL clock is nine hours in
    the future and silently returns zero lines, which made two honest arms read as FAIL. Ask the box."""
    out = run('date -u +%Y-%m-%dT%H:%M:%S')
    stamp = [l.strip() for l in out.splitlines() if re.match(r'^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d$', l.strip())]
    return stamp[-1] if stamp else ''


def trigger_reread():
    """Ask the gateway to re-read profiles.yaml WITHOUT asking it to drop the profile under test."""
    out = run('sudo bash /tmp/box_trigger_reread.sh')
    print('  trigger:', ' | '.join(l.strip() for l in out.splitlines() if l.strip()), flush=True)
    return out


def spawn_worker(user, profile):
    """Make the gateway allocate a worker for (user, profile) WITHOUT a browser.
    A POST /acp goes through proxy() which calls worker_for_profile(user, profile_of(path)) - the same
    allocation the browser's first prompt triggers - so curl reaching it is enough to bring the worker up.
    Without this, 'every Deep worker matches the file' can pass on an EMPTY list right after a drop, which
    is exactly the vacuous arm that has burned me before. (A curl websocket handshake reached do_GET but
    never completed, so the HTTP route is what I use.)"""
    body = ('{"jsonrpc":"2.0","id":1,"method":"initialize","protocolVersion":1,'
            '"clientCapabilities":{}}')
    out = run(f"curl -s -m 25 -o /dev/null -w '%{{http_code}}' -X POST "
              f"'http://127.0.0.1:3281/acp?as={user}&profile={profile}' "
              f"-H 'Content-Type: application/json' -d '{body}'")
    return out


def main():
    print('== 1. the DEPLOYED artifact carries the fix')
    out = run(f'sudo grep -c profiles_changed /opt/goose-web/gateway.py').strip()
    note('deployed-gateway-has-the-drop', out.isdigit() and int(out) >= 1, f'matches={out}')

    print('\n== 2. push the two box helpers this control needs')
    note('edit-helper-pushed', scp(os.path.join(BOX_HELPERS, 'edit_one_profile.py'),
                                   '/tmp/edit_one_profile.py'), '/tmp/edit_one_profile.py')
    note('trigger-helper-pushed', scp(os.path.join(BOX_HELPERS, 'box_trigger_reread.sh'),
                                      '/tmp/box_trigger_reread.sh'), '/tmp/box_trigger_reread.sh')
    run(f'sudo cp -a {PROFILES_PATH} /root/profiles.before-acp')

    print('\n== 3. a REAL chat on Deep answers, with no ACP error (his screenshot)')
    env = dict(os.environ, PROFILE=PROFILE, SECONDS='300')
    p = subprocess.run([sys.executable, os.path.join(WEB, 'tools', 'contract_probe_one.py')],
                       capture_output=True, text=True, errors='replace', timeout=900, env=env,
                       creationflags=0x08000000 if os.name == 'nt' else 0)
    text = (p.stdout or '') + (p.stderr or '')
    print(text[-2500:], flush=True)
    bad = [s for s in ('Ran into this error', 'does not exist', 'Resource not found', 'Valid aliases')
           if s in text]
    note('the-deep-chat-produced-no-acp-error', not bad, f'error strings seen={bad}')
    note('the-deep-chat-actually-answered', 'page says' in text and 'chars' in text,
         'the page reported reply text')

    print('\n== 4. the worker that chat used has the env the file says')
    want = run(f'sudo cat {PROFILES_PATH}')
    block = re.search(rf'- name: {PROFILE}\n(.*?)(?=\n-\s|\nworker_env|\Z)', want, re.S)
    host = re.search(r'host:\s*(\S+)', block.group(1)).group(1) if block else '?'
    model = re.search(r'model:\s*(\S+)', block.group(1)).group(1) if block else '?'
    print(f'  profiles.yaml {PROFILE}: host={host} model={model}')
    print('  spawn:', ' | '.join(l.strip() for l in spawn_worker('staff01', PROFILE).splitlines() if l.strip())[:200],
          flush=True)
    time.sleep(5)
    rows = [(pid, d) for pid, d in worker_rows()
            if d.get('GOOSE_PATH_ROOT', '').endswith(f'__{PROFILE}')]
    note(f'a-{PROFILE.lower()}-worker-is-alive', bool(rows), f'rows={[(p, r.get("OPENAI_HOST")) for p, r in rows]}')
    note('every-deep-worker-matches-the-file',
         bool(rows) and all(d.get('OPENAI_HOST') == host and d.get('GOOSE_MODEL') == model
                            for _, d in rows),
         str([(p, d.get('OPENAI_HOST'), d.get('GOOSE_MODEL')) for p, d in rows]))
    note('no-worker-holds-the-screenshots-host',
         all('10.58.12.8000' not in (d.get('OPENAI_HOST') or '') for _, d in worker_rows()),
         'the box-wide grep for that string already found no FILE; this closes the process side')

    print('\n== 5. a cosmetic edit must NOT retire anyone (and prove the re-read really ran)')
    since = box_since()
    o = run(f"sudo python3 /tmp/edit_one_profile.py {PROFILES_PATH} {PROFILE} hint cosmetic-test "
            f'/root/profiles.acp.bak')
    note('cosmetic-edit-applied', 'EDITED' in o or 'NOCHANGE' in o, o.strip()[-120:])
    time.sleep(4)
    trigger_reread()
    time.sleep(8)
    rr = journal_since(since, 'profiles re-read|edited profile')
    print('  journal:', ' | '.join(l.strip()[-150:] for l in rr.splitlines()[-4:]), flush=True)
    note('the-gateway-actually-re-read-the-file', 'profiles re-read' in rr,
         f'lines={len(rr.splitlines())}')
    note('a-cosmetic-edit-drops-nobody', f'edited profile {PROFILE}' not in rr,
         f'no drop line for {PROFILE}')

    print('\n== 6. a frozen edit MUST retire that profile (the bug his screenshot showed)')
    if not rows:
        note('a-deep-worker-exists-to-be-dropped', False, 'section 3 should have created one')
    pids_before = [pid for pid, _ in rows]
    since2 = box_since()
    o = run(f"sudo python3 /tmp/edit_one_profile.py {PROFILES_PATH} {PROFILE} context 262143 "
            f'/root/profiles.acp.bak')
    note('frozen-edit-applied', 'EDITED' in o, o.strip()[-120:])
    time.sleep(4)
    trigger_reread()
    time.sleep(12)
    rr2 = journal_since(since2, 'profiles re-read|dropped|ignored terminate')
    print('  journal:', ' | '.join(l.strip()[-160:] for l in rr2.splitlines()[-6:]), flush=True)
    note('a-frozen-edit-retires-that-profile-s-workers',
         'dropped' in rr2 and f'edited profile {PROFILE}' in rr2,
         f'journal lines={len(rr2.splitlines())}')
    time.sleep(3)
    alive_after = [pid for pid, _ in worker_rows()]
    note('the-dropped-worker-really-died',
         all(p not in alive_after for p in pids_before),
         f'before={pids_before} still-alive={[p for p in pids_before if p in alive_after]}')

    print('\n== 7. restore the catalogue BYTE FOR BYTE')
    run('sudo cp -a /root/profiles.before-acp ' + PROFILES_PATH)
    a = run(f'sudo sha256sum {PROFILES_PATH} /root/profiles.before-acp')
    hashes = [l.split()[0] for l in a.splitlines() if len(l.split()) >= 2]
    note('catalogue-restored-identical', len(hashes) == 2 and hashes[0] == hashes[1],
         a.strip().replace('\n', ' | ')[-170:])
    time.sleep(3)
    trigger_reread()
    time.sleep(6)
    print('  spawn:', ' | '.join(l.strip() for l in spawn_worker('staff01', PROFILE).splitlines() if l.strip())[:200],
          flush=True)
    time.sleep(6)
    rows2 = [(pid, d) for pid, d in worker_rows() if d.get('GOOSE_PATH_ROOT', '').endswith(f'__{PROFILE}')]
    note('a-worker-spawns-after-the-restore', bool(rows2), f'rows={[(p, d.get("OPENAI_HOST")) for p, d in rows2]}')
    note('after-the-restore-the-profile-still-answers-from-the-right-host',
         bool(rows2) and all(d.get('OPENAI_HOST') == host and d.get('GOOSE_MODEL') == model
                             for _, d in rows2),
         str([(p, d.get('OPENAI_HOST'), d.get('GOOSE_MODEL')) for p, d in rows2]))

    print()
    print('VERDICT', 'ACP ERROR GONE' if not FAILS else f'ACP ERROR STILL BROKEN: {FAILS}')
    return 0 if not FAILS else 1


if __name__ == '__main__':
    try:
        raise SystemExit(main())
    except Exception as e:
        print('VERDICT ACP CONFIRM ERRORED:', repr(e)[:300])
        raise SystemExit(1)
