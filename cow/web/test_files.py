"""Files on the box: upload, list, download, and the limits - proven as FUNCTIONS, no server needed.

Why a second control when prove_desktop.py drives the browser: the browser control is slow (real model
turns) and depends on the box. The rules below are pure logic in backend.py - where a file lands, what a
path may escape to, and what we say when a pick is too big - and each one gets an arm that can say NO with
a temp homes directory. Run it before shipping; run prove_desktop.py on the box afterwards for the wire.

    python3 cow/web/test_files.py --homes /tmp/cowweb-files-homes
"""
import argparse
import os
import shutil
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import backend  # the module under test

FAILS = []


def note(label, ok, detail=''):
    print(f'[{"PASS" if ok else "FAIL"}] {label}  {detail}')
    if not ok:
        FAILS.append(label)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--homes', default='')
    a = ap.parse_args()
    homes = a.homes or tempfile.mkdtemp(prefix='cowweb-files-')
    shutil.rmtree(homes, ignore_errors=True)
    os.makedirs(homes, exist_ok=True)
    backend.CONFIG['homes'] = homes
    # gateway keeps its OWN copy of the homes root (production sets it in main()); without this,
    # profile_home() would build paths relative to the current directory and the arms would pass for the
    # wrong reason.
    backend.gateway.STATE['homes'] = homes
    backend.CONFIG['profiles'] = [{'name': 'Fast'}, {'name': 'Deep'}]
    user = 'staff01'

    # 1. a text attachment lands under the user's own uploads and comes back with a real path
    res, err = backend.upload_attachment(user, 'maillog.txt',
                                         text='ip=203.0.113.9 COWBOX-MARK\n' * 30)
    note('upload-lands-in-the-users-uploads',
         bool(res) and os.path.isfile(res['path'])
         and os.path.realpath(res['path']).startswith(os.path.realpath(homes)),
         f'{err or res}')
    note('upload-says-it-is-text-and-keeps-a-head',
         bool(res) and res.get('kind') == 'text' and 'COWBOX-MARK' in (res.get('text') or ''),
         f"kind={res.get('kind')} lines={res.get('lines')}")

    # 2. the name from the browser cannot walk out of that folder
    res2, err2 = backend.upload_attachment(user, '../../../../etc/passwd', text='x')
    note('traversing-name-stays-inside-the-folder',
         bool(res2) and os.path.realpath(res2['path']).startswith(
             os.path.realpath(os.path.join(homes, user, 'uploads'))),
         f'name={res2 and res2["name"]} err={err2}')

    # 3. the limit he asked for: 25 MB, said out loud, and nothing written
    cap = backend.MAX_UPLOAD_BYTES
    note('limit-is-25-mb', cap == 25 * 1024 * 1024, f'MAX_UPLOAD_BYTES={cap}')
    big = 'y' * (cap + 4096)
    before = set(os.listdir(os.path.join(homes, user, 'uploads')))
    res3, err3 = backend.upload_attachment(user, 'huge.txt', text=big)
    note('oversize-upload-refused-with-a-reason',
         res3 is None and 'too big' in (err3 or '').lower() and '25 MB' in (err3 or ''),
         f'error={err3!r}')
    note('oversize-upload-wrote-nothing',
         before == set(os.listdir(os.path.join(homes, user, 'uploads'))),
         'the refused file is not on disk')
    # base64 is what actually arrives; the declared-size check runs before decoding
    import base64 as _b64
    res4, err4 = backend.upload_attachment(user, 'huge.bin',
                                           b64=_b64.b64encode(b'z' * (cap + 4096)).decode())
    note('oversize-base64-refused-before-decode',
         res4 is None and 'too big' in (err4 or '').lower(), f'error={err4!r}')
    note('server-message-and-browser-message-agree',
         'the limit is 25 MB' in backend.too_big(cap + 1), backend.too_big(cap + 1))

    # 4. download resolution is scoped to this user's homes
    inside = res['path']
    note('download-allows-own-file', backend.resolve_user_file(user, inside) == os.path.realpath(inside),
         inside)
    note('download-refuses-etc-passwd', backend.resolve_user_file(user, '/etc/passwd') is None,
         '/etc/passwd -> None')
    other = os.path.join(homes, 'someoneelse')
    os.makedirs(os.path.join(other, 'uploads'), exist_ok=True)
    secret = os.path.join(other, 'uploads', 'their.txt')
    with open(secret, 'w') as fh:
        fh.write('their business')
    note('download-refuses-another-users-file', backend.resolve_user_file(user, secret) is None, secret)
    note('another-user-sees-their-own-file', backend.resolve_user_file('someoneelse', secret) is not None,
         'the rule is per user, not per box')

    # 5. the list shows the user's work and not goose's state
    rows = backend.list_user_files(user)
    names = [r['name'] for r in rows]
    note('list-shows-the-upload', 'maillog.txt' in names, f'names={names[:6]}')
    statedir = os.path.join(homes, user, 'data', 'sessions')
    os.makedirs(statedir, exist_ok=True)
    with open(os.path.join(statedir, 'sessions.db'), 'w') as fh:
        fh.write('x' * 40)
    # the noise a REAL home has: goose's own request logs under state/. If these show up, the strip
    # buries the file the chat made (measured on the box: 90 llm_request.*.jsonl rows).
    logdir = os.path.join(homes, user, 'state', 'logs')
    os.makedirs(logdir, exist_ok=True)
    with open(os.path.join(logdir, 'llm_request.0.jsonl'), 'w') as fh:
        fh.write('{"secret":"prompt"}\n' * 30)
    with open(os.path.join(homes, user, 'config.yaml'), 'w') as fh:
        fh.write('model: secret\n' * 40)
    rows2 = backend.list_user_files(user)
    names2 = [r['name'] for r in rows2]
    note('list-hides-goose-state',
         'sessions.db' not in names2 and 'config.yaml' not in names2
         and not any('llm_request' in n or n.endswith('.log') for n in names2),
         f'names={names2[:8]}')
    # a profile home is the agents' working directory, so its files must be listable too
    phome = backend.gateway.profile_home(user, 'Fast')
    os.makedirs(phome, exist_ok=True)
    with open(os.path.join(phome, 'iplist.txt'), 'w') as fh:
        fh.write('203.0.113.9\n' * 20)
    rows3 = backend.list_user_files(user)
    note('list-shows-a-file-the-chat-wrote',
         any(r['name'] == 'iplist.txt' for r in rows3),
         f'names={[r["name"] for r in rows3][:6]}')
    note('newest-first', rows3[0]['modified'] >= rows3[-1]['modified'],
         f'{[r["modified"] for r in rows3][:4]}')

    # 6. the pile stays bounded
    keep = backend.UPLOAD_KEEP_FILES
    backend.UPLOAD_KEEP_FILES = 2
    up = os.path.join(homes, user, 'uploads')
    for i in range(5):
        with open(os.path.join(up, f'old-{i}.txt'), 'w') as fh:
            fh.write('x' * 100)
    backend._prune_uploads(up)
    left = sorted(os.listdir(up))
    note('uploads-pruned-to-the-keep-count', len(left) <= 2 + 1, f'left={left}')
    backend.UPLOAD_KEEP_FILES = keep

    print()
    print('VERDICT', 'FILES OK' if not FAILS else f'FILES BROKEN: {FAILS}')
    print(f'(homes tree was {homes})')
    return 0 if not FAILS else 1


if __name__ == '__main__':
    sys.exit(main())
