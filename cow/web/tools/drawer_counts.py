"""Is the Team drawer actually empty now? Ask the admin route the drawer itself calls.

He said 'you were supposed to clear all these sessions' with a screenshot reading 489 chats, so the claim
to check is the number the drawer shows, not my belief that clear_sessions.py ran. This signs in as the
admin and reads /api/admin/users - the same route `WebAdminPanel` renders from - and prints each person's
chats/messages/files/bytes, then a verdict.
"""
import json
import os
import sys
import urllib.request

sys.path.insert(0, r'C:\goose-src\cow\web')
for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding='utf-8', errors='replace')
    except Exception:
        pass
import prove_sso as PS  # noqa: E402

BASE = os.environ.get('BASE', 'http://10.0.0.93')
cred = PS.load(PS.ADMIN_CRED)
ck = PS.login_cookie(BASE, cred.get('user'), cred.get('password'))
if not ck:
    print('no admin cookie - the login is the thing to fix first')
    raise SystemExit(2)
req = urllib.request.Request(BASE + '/api/admin/users',
                             headers={'Cookie': f'cowweb_session={ck}'})
j = json.loads(urllib.request.urlopen(req, timeout=40).read().decode() or '{}')
users = j.get('users') or []
tot_chats = tot_files = tot_bytes = 0
for u in users:
    c = int(u.get('chats') or 0)
    f = int(u.get('files') or 0)
    b = int(u.get('bytes') or 0)
    tot_chats += c
    tot_files += f
    tot_bytes += b
    print(f"  {u.get('user'):<16} chats={c:<4} msgs={u.get('messages')!s:<5} files={f:<4} bytes={b}")
print(f'TOTAL chats={tot_chats} files={tot_files} bytes={tot_bytes} '
      f'(archive of what was cleared: /var/backups/goose-web/clear-20261218-140028)')
print('VERDICT DRAWER CLEAN' if tot_chats <= 1 and tot_files == 0 else 'VERDICT STILL LITTERED')
