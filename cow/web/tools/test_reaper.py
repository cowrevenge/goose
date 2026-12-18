"""Known-answer control for backend.reap_finished_jobs (an instrument that cannot fire is unproven).

Three jobs go in; exactly one must come out. Then a sabotage arm sets the TTL huge and requires
dropped == 0, so this test can actually FAIL rather than always agree.
"""
import sys
import time

sys.path.insert(0, r"C:\goose-src\cow\web")
import backend as B  # noqa: E402


def inject(jid, user, sid, created, done, state):
    job = {'id': jid, 'user': user, 'session': sid, 'events': [{'seq': 0}], 'done': done,
           'error': None, 'created': created, 'state': state}
    B.JOBS[jid] = job
    B.USER_JOBS[user].append(job)
    B.SESSIONS_DB[sid] = {'user': user, 'profile': 'Fast', 'title': 't', 'acp': None,
                          'cwd': '/tmp', 'jobs': [jid], 'updated': created}


def scenario(ttl):
    B.JOBS.clear(); B.SESSIONS_DB.clear(); B.USER_JOBS.clear()
    B.CONFIG['limits'] = {'job_buffer_ttl_s': ttl, 'per_user_concurrency': 2}
    now = time.time()
    inject('old_done', 'staff01', 's_old', now - 200, True, 'done')
    inject('fresh_done', 'staff01', 's_fresh', now - 1, True, 'done')
    inject('running', 'staff01', 's_run', now - 200, False, 'running')
    dropped = B.reap_finished_jobs()
    return dropped, sorted(B.JOBS.keys()), B.SESSIONS_DB['s_old']['jobs'], \
        [j['id'] for j in B.USER_JOBS['staff01']]


checks = []
dropped, kept, s_old_jobs, user_jobs = scenario(100)
checks.append(('only the old DONE job is reaped', dropped == 1 and kept == ['fresh_done', 'running'],
               f"dropped={dropped} kept={kept}"))
checks.append(('a RUNNING job is never touched', 'running' in kept, f'kept={kept}'))
checks.append(('the session no longer lists the dead job', s_old_jobs == [], f's_old jobs={s_old_jobs}'))
checks.append(('the per-user list dropped it too', set(user_jobs) == {'fresh_done', 'running'},
               f'user_jobs={user_jobs}'))
# sabotage: with an enormous TTL nothing may go - if this still drops, the TTL is not being honoured
d2, kept2, _, _ = scenario(10 ** 6)
checks.append(('SABOTAGE: huge TTL reaps nothing', d2 == 0 and len(kept2) == 3, f'dropped={d2} kept={kept2}'))

print('== reaper control')
bad = 0
for label, ok, detail in checks:
    print(f"  {'PASS' if ok else 'FAIL':4s} {label:34s} {detail}")
    bad += 0 if ok else 1
print('VERDICT REAPER OK' if not bad else f'VERDICT REAPER BROKEN ({bad})')
sys.exit(0 if not bad else 1)
