"""Driver: run the store-side double-post query ON THE BOX and interpret it.

    python doublepost_store.py ["needle"]

Default needle is the message he showed doubled. The point is to separate three causes that look the
same on screen: the client appending a stream echo into the local echo (store clean), the worker writing
the text twice into ONE record, or two records being inserted. Only the first is ours to fix in
ui/desktop; the other two are the worker.
"""
import json
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
WEB = os.path.dirname(HERE)
BOX = 'opsadmin@10.0.0.93'
REMOTE = '/tmp/doublepost_store_remote.py'
for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding='utf-8', errors='replace')
    except Exception:
        pass


def ssh(cmd, timeout=120):
    p = subprocess.run(['ssh', '-o', 'BatchMode=yes', BOX, cmd], capture_output=True, text=True,
                       encoding='utf-8', errors='replace', timeout=timeout)
    return p.returncode, (p.stdout or '') + (p.stderr or '')


def main():
    needle = sys.argv[1] if len(sys.argv) > 1 else 'TODO lists from other chats'
    local = os.path.join(HERE, 'doublepost_store_remote.py')
    p = subprocess.run(['scp', '-o', 'BatchMode=yes', local, f'{BOX}:{REMOTE}'],
                       capture_output=True, text=True, timeout=120)
    if p.returncode != 0:
        print('scp failed:', (p.stderr or '')[:300])
        return 1
    rc, out = ssh(f"python3 {REMOTE} '{needle}'")
    rows = []
    for line in out.splitlines():
        line = line.strip()
        if not line.startswith('{'):
            if line:
                print('  ', line[:200])
            continue
        try:
            rows.append(json.loads(line))
        except Exception:
            print('  ', line[:200])
    hits = [r for r in rows if 'occurrences_in_this_row' in r]
    print(f'needle={needle!r}  matching messages={len(hits)}')
    for r in hits:
        print(f"  user={r.get('user')} session={r.get('session')} role={r.get('role')} "
              f"occ_in_row={r.get('occurrences_in_this_row')} blocks={r.get('blocks')} "
              f"mid={str(r.get('message_id'))[:16]}")
        print(f"      text={r.get('text_head')!r}")
    print('=' * 46)
    if not hits:
        print('NOTHING IN THE STORE CONTAINS IT - so either the chat is not on this box (he was in '
              'Desktop, not the web UI) or the duplicate is purely client-side. The client case is '
              'prove_desktop\'s to catch: run tools/doublepost_probe.py with the composer path.')
        return 0
    per_session = {}
    for r in hits:
        per_session.setdefault(r['session'], []).append(r)
    doubled_rows = [r for r in hits if (r.get('occurrences_in_this_row') or 0) >= 2]
    dup_sessions = [s for s, v in per_session.items()
                    if len([x for x in v if x.get('role') == 'user']) >= 2]
    if doubled_rows:
        print('VERDICT DOUBLE POST IS IN THE RECORD: a single stored message holds the text twice, so '
              'the worker appended the echo into the same row (not a client render).')
    elif dup_sessions:
        print('VERDICT DOUBLE POST IS TWO RECORDS in one session (sessions '
              f'{dup_sessions}): the echo and the stream each inserted a user message.')
    else:
        print('VERDICT STORE CLEAN: exactly one user row per session with the text once. The doubling '
              'is the CLIENT - the adapter appended the stream echo into the local echo '
              '(ui/desktop/src/acp/adapter/messages.ts:68, findMessageForChunk adopting the pending '
              'user message).')
    return 0


if __name__ == '__main__':
    sys.exit(main())
