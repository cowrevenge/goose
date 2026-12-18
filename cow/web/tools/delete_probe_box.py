"""Does deleting a chat actually delete its files? Ask each layer separately, on the box.

The browser arm reports the file still listed after the UI delete. Three layers could be lying and they
are not the same bug:

  forget_chat_folder (backend.py:1563)  - did rmtree run, and did the directory really go?
  list_user_files  (backend.py:1652)    - with ?session= it must show ONLY that chat's folder; if the
                                          folder is gone but it falls back to the user-wide list, the
                                          delete was fine and the LISTING is what misleads staff.
  the UI panel / the arm                - reads the listing, so it inherits the second bug.

So: create a chat the way the backend does, upload a file into it, delete it, then print all three views
- the endpoint's answer, what the endpoint lists for that session, and what is actually on disk under the
user's chats/ and uploads/ trees (read over ssh, so the answer cannot be a cache of the process we are
testing).

    python delete_probe_box.py
"""
import json
import os
import subprocess
import sys
import time
import urllib.parse
import urllib.request

WEB = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, WEB)
BOX = 'opsadmin@10.0.0.93'
BASE = 'http://10.0.0.93'
USER = 'staff01'
for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding='utf-8', errors='replace')
    except Exception:
        pass

import prove_sso as PS  # noqa: E402


def api(path, method='GET', body=None, cookie=''):
    url = BASE + path
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, method=method)
    req.add_header('Content-Type', 'application/json')
    if cookie:
        req.add_header('Cookie', f'cowweb_session={cookie}')
    try:
        with urllib.request.urlopen(req, timeout=40) as r:
            return r.status, json.loads(r.read().decode() or '{}')
    except Exception as e:
        return 0, {'err': str(e)[:200]}


def sh(cmd):
    p = subprocess.run(['ssh', '-o', 'BatchMode=yes', BOX, cmd], capture_output=True,
                       text=True, encoding='utf-8', errors='replace', timeout=150)
    return (p.stdout or '').strip() + (p.stderr or '').strip()


def main():
    st = PS.load(PS.STAFF_CRED)
    su, sp = st.get('user_staff01'), st.get('password_staff01')
    ck = PS.login_cookie(BASE, su, sp)
    if not ck:
        print('no cookie - the login is the first thing to fix')
        return 2
    stem = f'DELPROBE-{int(time.time())}'
    code, sess = api('/api/sessions', 'POST', {'profile': 'Fast'}, cookie=ck)
    sid = sess.get('session_id') or sess.get('id') or ''
    print(f'POST /api/sessions -> {code} {str(sess)[:120]}')
    if not sid:
        return 2
    code, up = api('/api/attachments', 'POST',
                   {'name': f'{stem}.txt', 'session': sid,
                    'content_base64': 'ZGVsZXRlIG1lIHBsZWFzZQ==', 'text': 'delete me please'},
                   cookie=ck)
    print(f'POST /api/attachments -> {code} {str(up)[:160]}')
    code, files1 = api('/api/files?session=' + urllib.parse.quote(sid), cookie=ck)
    print(f'files for the chat BEFORE delete -> {code} '
          f'{[f.get("name") for f in (files1.get("files") or [])]}')
    # NB the stored name is PREFIXED with the folder timestamp (20261218-102935-DELPROBE-...txt), so a
    # find for "DELPROBE-..." matches nothing and the disk check silently reports '(none)'. Wildcards on
    # both sides, or the evidence is a number nobody measured.
    disk1 = sh(f'sudo find /srv/goose-web/homes/{USER}/chats -name "*{stem}*" -printf "%p\\n" 2>/dev/null')
    print('on disk under chats/ BEFORE:', disk1.replace('\n', ' | ') or '(none)')
    up1 = sh(f'sudo find /srv/goose-web/homes/{USER}/uploads -name "*{stem}*" -printf "%p\\n" 2>/dev/null')
    print('on disk under uploads/ BEFORE:', up1.replace('\n', ' | ') or '(none)')

    code, dele = api('/api/sessions/' + urllib.parse.quote(sid), 'DELETE', cookie=ck)
    print(f'DELETE /api/sessions/{sid} -> {code} {json.dumps(dele)[:260]}')
    # POLL, like the arm does: the delete runs behind the request, so one snapshot at 1.5 s can report a
    # file that is gone at 3 s and send me off to fix a product that is not broken.
    names2, paths2 = [], []
    end = time.time() + 25
    while time.time() < end:
        code, files2 = api('/api/files?session=' + urllib.parse.quote(sid), cookie=ck)
        names2 = [f.get('name') for f in (files2.get('files') or [])]
        paths2 = [str(f.get('path') or '') for f in (files2.get('files') or [])]
        if not names2:
            break
        time.sleep(2)
    print(f'files for the chat AFTER delete -> {code} {names2}')
    for p in paths2[:3]:
        print('   still listed at:', p[:140])
    # BOTH-SIDE wildcards, again: the folder copy is stored as <folder-ts>-<stem>.txt, so a prefix-only
    # find says '(none)' while the file is sitting right there (this is what made the delete look fixed).
    disk2 = sh(f'sudo find /srv/goose-web/homes/{USER}/chats -name "*{stem}*" -printf "%p\\n" 2>/dev/null')
    print('on disk under chats/ AFTER:', disk2.replace('\n', ' | ') or '(none)')
    diskdir = sh(f'sudo ls -d /srv/goose-web/homes/{USER}/chats/*{sid}* 2>/dev/null | head -3')
    print('the chat folder itself:', diskdir.replace('\n', ' | ') or '(gone)')
    store = sh(f"sudo journalctl -u goose-web --since '-3 min' --no-pager | grep -c 'deleted chat'")
    print('journal lines saying "deleted chat":', store)
    j = sh(f"sudo journalctl -u goose-web --since '-3 min' --no-pager | grep 'deleted chat' | tail -2")
    for line in j.splitlines():
        print('   ', line[:200])

    print('=' * 46)
    still_on_disk = bool(disk2.strip())
    still_listed = stem in ' '.join(names2 or [])
    if not still_listed and not still_on_disk:
        print('VERDICT DELETE REMOVES THE FILES - the browser arm is measuring something else (a stale '
              'panel or a per-session fallback), so fix the ARM.')
    elif still_on_disk:
        print('VERDICT THE FILES ARE REALLY THERE - backend.delete_session did not remove the folder '
              'even though it reports files_removed; fix the PRODUCT (delete_session/forget_chat_folder).')
    else:
        print('VERDICT THE FOLDER IS GONE BUT THE API STILL LISTS IT - the delete is fine and '
              'list_user_files is falling back to a wider directory for an unknown session; fix the '
              'LISTING (it must return nothing for a chat that no longer exists).')
    return 0


if __name__ == '__main__':
    sys.exit(main())
