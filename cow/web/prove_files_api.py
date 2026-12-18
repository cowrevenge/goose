"""The file API, proven against a live backend ON THE BOX (run as root: it checks the disk too).

    sudo python3 ~/goose-webui/cow/web/prove_files_api.py --user staff01

Why this exists next to prove_desktop.py: the browser control proves the product path (a pick in the
composer really lands on the box) but it is slow and depends on model turns. These arms are the HTTP
contract itself - where an upload lands, what a download may reach, and what we say when a pick is over
the 25 MB cap - and each one can say NO.

Measured reasons the arms look like they do:
  - curl through ssh is a liar here: PowerShell eats the -w format and the query quoting, so a working
    download read as 404. Use urllib in a real file, run remotely (the same lesson as every other probe
    on this box).
  - a real goose home is full of state/logs/llm_request.*.jsonl. If the list does not skip goose's own
    state, the strip buries the file the chat made - so that is an arm, not a preference.
"""
import argparse
import base64
import json
import os
import shutil
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

FAILS = []


def note(label, ok, detail=''):
    print(f'[{"PASS" if ok else "FAIL"}] {label}  {detail}')
    if not ok:
        FAILS.append(label)


def call(base, path, user, method='GET', body=None, timeout=180):
    h = {'Accept': 'application/json', 'X-Auth-Request-User': user}
    data = None
    if body is not None:
        data = json.dumps(body).encode()
        h['Content-Type'] = 'application/json'
    req = urllib.request.Request(base.rstrip('/') + path, method=method, headers=h, data=data)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            raw = r.read()
            return r.status, dict(r.headers), raw
    except urllib.error.HTTPError as e:
        return e.code, dict(e.headers or {}), e.read() or b''
    except Exception as e:
        return 0, {}, repr(e).encode()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--base', default='http://127.0.0.1:3280')
    ap.add_argument('--user', default='staff01')
    ap.add_argument('--homes', default='/srv/goose-web/homes')
    ap.add_argument('--profile', default='Fast')
    a = ap.parse_args()

    code, _, raw = call(a.base, '/api/web-config', a.user)
    cfg = json.loads(raw or b'{}')
    note('web-config-publishes-the-limit', code == 200 and cfg.get('maxUploadMb') == 25,
         f'{code} maxUploadMb={cfg.get("maxUploadMb")}')

    mark = 'BOXPROOF-MARK-9182'
    name = 'box proof 附件.txt'                       # a space and non-ASCII, as staff really name things
    code, _, raw = call(a.base, '/api/attachments', a.user, 'POST',
                        {'name': name, 'content_base64':
                         base64.b64encode(f'inside is {mark}\n'.encode()).decode()})
    up = json.loads(raw or b'{}')
    path = up.get('path') or ''
    note('upload-returns-a-path-in-the-users-home',
         code == 200 and path.startswith(os.path.join(a.homes, a.user, 'uploads')),
         f'{code} {str(up)[:200]}')
    on_disk = bool(path) and os.path.isfile(path)
    body_on_disk = ''
    if on_disk:
        try:
            body_on_disk = open(path, encoding='utf-8', errors='replace').read()
        except OSError as e:
            body_on_disk = f'<unreadable {e}>'
    note('upload-actually-writes-the-bytes', on_disk and mark in body_on_disk,
         f'exists={on_disk} marker_on_disk={mark in body_on_disk}')
    note('upload-keeps-the-name-the-user-picked', up.get('name') == name, f'name={up.get("name")!r}')

    code, _, raw = call(a.base, '/api/files', a.user)
    listed = json.loads(raw or b'{}').get('files') or []
    names = [r.get('name') for r in listed]
    note('files-lists-the-upload', name in names, f'first={names[:3]}')
    junk = [n for n in names if 'llm_request' in n or n.endswith('.log')]
    note('files-hides-goose-state', not junk, f'leaked={junk[:3]}')

    q = '/api/files/download?' + urllib.parse.urlencode({'path': path})
    code, hdr, raw = call(a.base, q, a.user)
    note('download-returns-the-bytes',
         code == 200 and mark in (raw or b'').decode('utf-8', 'replace'),
         f'{code} bytes={len(raw or b"")}')
    note('download-is-an-attachment',
         'attachment' in (hdr.get('Content-Disposition') or hdr.get('Content-disposition') or ''),
         str(hdr.get('Content-Disposition') or hdr.get('Content-disposition'))[:90])

    code, _, raw = call(a.base, '/api/files/download?' + urllib.parse.urlencode({'path': '/etc/passwd'}),
                        a.user)
    note('download-refuses-etc-passwd', code == 404 and b'root:' not in (raw or b''),
         f'{code} {raw[:60]!r}')
    other = os.path.join(a.homes, 'cowweb-other-user', 'uploads', 'their.txt')
    os.makedirs(os.path.dirname(other), exist_ok=True)
    with open(other, 'w') as fh:
        fh.write('their business\n')
    os.chmod(other, 0o644)
    code, _, raw = call(a.base, '/api/files/download?' + urllib.parse.urlencode({'path': other}), a.user)
    note('download-refuses-another-users-file', code == 404 and b'their business' not in (raw or b''),
         f'{code} {raw[:60]!r}')
    try:
        os.remove(other)
        os.removedirs(os.path.dirname(other))
    except OSError:
        pass

    big = base64.b64encode(b'q' * (26 * 1024 * 1024)).decode()
    code, _, raw = call(a.base, '/api/attachments', a.user, 'POST',
                        {'name': 'huge.txt', 'content_base64': big})
    said = (raw or b'').decode('utf-8', 'replace')
    note('oversize-upload-refused-with-the-sentence',
         code in (400, 413) and 'too big' in said.lower() and '25 MB' in said,
         f'{code} {said[:150]}')
    stored = [n for n in (os.listdir(os.path.join(a.homes, a.user, 'uploads'))
                          if os.path.isdir(os.path.join(a.homes, a.user, 'uploads')) else [])
              if 'huge' in n]
    note('oversize-upload-wrote-nothing', not stored, f'stored={stored}')

    # --- per-chat folders and a delete that deletes (the two things Shane said were wrong) ---------
    code, _h, s1raw = call(a.base, '/api/sessions', a.user, 'POST', {'profile': a.profile}, timeout=240)
    s1 = json.loads(s1raw or b'{}')
    sid1 = s1.get('session_id')
    code, _h, s2raw = call(a.base, '/api/sessions', a.user, 'POST', {'profile': a.profile}, timeout=240)
    s2 = json.loads(s2raw or b'{}')
    sid2 = s2.get('session_id')
    note('two-chats-created', bool(sid1) and bool(sid2), f'{code} {sid1} {sid2}')

    def upload_into(sid, tag):
        return call(a.base, '/api/attachments', a.user, 'POST',
                    {'name': f'{tag}.txt', 'session': sid,
                     'content_base64': base64.b64encode(f'{tag} content'.encode()).decode()},
                    timeout=120)

    c1, _h1, u1 = upload_into(sid1, 'onlychatA')
    c2, _h2, u2 = upload_into(sid2, 'onlychatB')
    p1 = json.loads(u1 or b'{}').get('path', '')
    p2 = json.loads(u2 or b'{}').get('path', '')
    note('upload-lands-in-the-chat-folder',
         c1 == 200 and '/chats/' in p1 and p1 != p2 and sid1 not in p2,
         f'A={p1}')

    def listed(sid):
        c, _hh, raw = call(a.base, '/api/files?session=' + urllib.parse.quote(sid), a.user)
        return c, [r.get('name') for r in (json.loads(raw or b'{}').get('files') or [])]

    c1l, names1 = listed(sid1)
    c2l, names2 = listed(sid2)
    note('files-list-is-scoped-to-one-chat',
         c1l == 200 and names1 == ['onlychatA.txt'] and names2 == ['onlychatB.txt'],
         f'A={names1} B={names2} (user-wide would show both)')

    c3, _h3, raw3 = call(a.base, '/api/files/download?path=' + urllib.parse.quote(p2), a.user)
    note('download-still-works-by-path', c3 == 200 and b'onlychatB content' in (raw3 or b''),
         f'{c3} {raw3[:60]!r}')

    code, _h, mineraw = call(a.base, '/api/sessions', a.user)
    ids_before = {s.get('id') for s in (json.loads(mineraw or b'{}').get('sessions') or [])}

    # 'the chats stay on server/history' is a claim about GOOSE's store, not our record - that is what the
    # sidebar reloads from. This control runs as root on the box, so ask the store itself. Read the copy
    # WITH its -wal (opening immutable=1 makes SQLite ignore goose's recent writes and the counts lie -
    # the mistake cow/web/probe_delete.py made first).
    def db_rows(sid):
        import sqlite3
        base = os.path.join(a.homes, a.user, 'data', 'sessions', 'sessions.db')
        if not os.path.exists(base):
            return None
        tmp = f'/tmp/cow-proof-{os.getpid()}.db'
        for suffix in ('', '-wal', '-shm'):
            if os.path.exists(base + suffix):
                shutil.copy(base + suffix, tmp + suffix)
            elif os.path.exists(tmp + suffix):
                os.remove(tmp + suffix)
        out = [None, None]
        try:
            con = sqlite3.connect(tmp)
            try:
                out[0] = 1 if con.execute('select 1 from sessions where id = ? limit 1',
                                          (sid,)).fetchone() else 0
                try:
                    out[1] = con.execute('select count(*) from messages where session_id = ?',
                                         (sid,)).fetchone()[0]
                except sqlite3.Error:
                    out[1] = -1          # no such table: say so instead of claiming a purge
            finally:
                con.close()
        except Exception as e:
            return f'error {e!r}'[:120]
        finally:
            for suffix in ('', '-wal', '-shm'):
                try:
                    if os.path.exists(tmp + suffix):
                        os.remove(tmp + suffix)
                except OSError:
                    pass
        return tuple(out)

    before = db_rows(sid2)
    if not (isinstance(before, tuple) and before[0] == 1):
        # A chat nobody ever prompted never reached goose's store, so 'was in the store before delete'
        # would be an arm that cannot fail. Give it a real turn - which is also the only state a staff
        # member ever deletes a chat from.
        call(a.base, '/api/sessions/' + urllib.parse.quote(sid2) + '/prompt', a.user,
             'POST', {'text': 'Reply with the single word HISTORYPROOF and nothing else.'}, timeout=240)
        deadline = time.time() + 150
        while time.time() < deadline:
            b2 = db_rows(sid2)
            if isinstance(b2, tuple) and b2[0] == 1 and (b2[1] or 0) > 0:
                before = b2
                break
            time.sleep(5)
    code, _h, raw = call(a.base, '/api/sessions/' + urllib.parse.quote(sid2), a.user, 'DELETE')
    out = json.loads(raw or b'{}')
    note('delete-answered', code == 200 and out.get('deleted') == sid2, f'{code} {str(out)[:180]}')
    c4l, names_after = listed(sid2)
    note('delete-removed-the-chat-folder', not names_after, f'files left={names_after}')
    note('delete-left-the-other-chat-alone', listed(sid1)[1] == ['onlychatA.txt'], listed(sid1)[1])
    code, _h, mineraw2 = call(a.base, '/api/sessions', a.user)
    ids_after2 = {s.get('id') for s in (json.loads(mineraw2 or b'{}').get('sessions') or [])}
    note('delete-removed-it-from-the-list', sid2 not in ids_after2 and sid1 in ids_after2,
         f'before={len(ids_before)} after={len(ids_after2)}')
    note('the-chat-was-in-goose-store-before-delete', isinstance(before, tuple) and before[0] == 1,
         f'(session, messages)={before}')
    after = db_rows(sid2)
    note('delete-purged-it-from-goose-store',
         isinstance(after, tuple) and after[0] == 0 and after[1] in (0, -1),
         f'(session, messages)={after} - this is what session/list reads')
    keep = db_rows(sid1)
    note('delete-left-the-other-chats-row-alone',
         isinstance(keep, tuple) and keep[0] == 1, f'other chat still stored={keep}')

    print()
    print('VERDICT', 'FILE API OK' if not FAILS else f'FILE API BROKEN: {FAILS}')
    return 0 if not FAILS else 1


if __name__ == '__main__':
    sys.exit(main())
