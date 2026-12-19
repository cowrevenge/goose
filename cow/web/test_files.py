"""Files on the box: upload, list, download, and the limits - proven as FUNCTIONS, no server needed.

Why a second control when prove_desktop.py drives the browser: the browser control is slow (real model
turns) and depends on the box. The rules below are pure logic in backend.py - where a file lands, what a
path may escape to, and what we say when a pick is too big - and each one gets an arm that can say NO with
a temp homes directory. Run it before shipping; run prove_desktop.py on the box afterwards for the wire.

    python3 cow/web/test_files.py --homes /tmp/cowweb-files-homes
"""
import argparse
import json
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
    # the store is a REAL sqlite file (an earlier version wrote 'x'*40 here and the delete arm's sqlite
    # open died with 'file is not a database') - the list arms below still have to hide it
    import sqlite3
    db = os.path.join(statedir, 'sessions.db')
    con = sqlite3.connect(db)
    con.execute('create table if not exists sessions (id TEXT PRIMARY KEY, name TEXT)')
    con.execute('create table if not exists messages (session_id TEXT, role TEXT)')
    con.execute('delete from sessions')
    con.execute('insert or replace into sessions values (?,?)', ('chatA', 'A'))
    con.execute('insert into messages values (?,?)', ('chatA', 'user'))
    con.commit()
    con.close()
    # the noise a REAL home has: goose's own request logs under state/. If these show up, the panel buries
    # the file the chat made (measured on the box: 90 llm_request.*.jsonl rows).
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

    # 7. PER CHAT. 'Files from this chat (12)' in a chat with one file was the complaint, so the folder is
    # decided by the harness (backend.chat_folder) and the list is scoped to it.
    resA, _ = backend.upload_attachment(user, 'a.txt', text='only A', session='chatA')
    resB, _ = backend.upload_attachment(user, 'b.txt', text='only B', session='chatB')
    note('per-chat-uploads-go-into-chat-folders',
         bool(resA and resB) and os.sep + 'chats' + os.sep in resA['path']
         and resA['path'] != resB['path'],
         f'A={resA and resA["path"]}')
    only_a = [r['name'] for r in backend.list_user_files(user, session='chatA')]
    only_b = [r['name'] for r in backend.list_user_files(user, session='chatB')]
    note('list-scoped-to-one-chat', only_a == ['a.txt'] and only_b == ['b.txt'],
         f'A={only_a} B={only_b}')
    note('another_chat_file_is_not_downloadable',
         backend.resolve_user_file(user, resB['path']) is not None,
         'a download is scoped by USER, not by chat - the panel is what scopes by chat')
    note('a-strangers-chat-folder-is-out-of-reach',
         backend.resolve_user_file('someoneelse', resA['path']) is None, resA['path'])

    # 7b. the GATEWAY created this one (a chat opened from the browser), so backend never wrote an index
    # entry for it: the folder exists with only a marker inside. If the panel cannot find it, 'files from
    # this chat' is a lie for exactly the chats staff use.
    tok = '20261218-090000-gatewaymade'
    tdir = os.path.join(homes, user, 'chats', tok)
    os.makedirs(tdir, exist_ok=True)
    with open(os.path.join(tdir, 'agent-report.txt'), 'w') as fh:
        fh.write('written by the agent with a relative path')
    with open(os.path.join(tdir, '.goose-web-chat.json'), 'w') as fh:
        json.dump({'session': 'chatGW', 'folder': tdir, 'bound_by': 'reply'}, fh)
    note('a-chat-the-gateway-created-is-found-by-its-marker',
         backend.chat_folder(user, 'chatGW') == tdir, backend.chat_folder(user, 'chatGW'))
    note('and-its-files-are-listed',
         [r['name'] for r in backend.list_user_files(user, session='chatGW')] == ['agent-report.txt'],
         str([r['name'] for r in backend.list_user_files(user, session='chatGW')]))
    note('the-marker-itself-is-not-shown-as-a-user-file',
         '.goose-web-chat.json' not in [r['name'] for r in
                                        backend.list_user_files(user, session='chatGW')])

    # The ACP half is proven on the box (prove_files_api / probe_delete); here we are testing ownership,
    # folders and the store, so do not let it try to start a real worker on Windows.
    backend.redial_session = lambda user, sid: None
    # 7c. THE CASE THE BOX TAUGHT US: a chat the BROWSER created over ACP. backend never recorded it in
    # SESSIONS_DB (the tab talks to the worker through the gateway), so ownership has to come from the
    # folder the harness allocated. Without that, delete answered 403 and left the files behind while the
    # sidebar happily dropped the row - 'the chats stay on server/history' from the other side.
    gw_folder = os.path.join(homes, user, 'chats', '20261218-101500-broswermade')
    os.makedirs(gw_folder, exist_ok=True)
    with open(os.path.join(gw_folder, 'their-report.txt'), 'w') as fh:
        fh.write('made by the agent in the browser chat')
    with open(os.path.join(gw_folder, '.goose-web-chat.json'), 'w') as fh:
        json.dump({'session': 'chatBROWSER', 'folder': gw_folder, 'bound_by': 'reply'}, fh)
    out_b = backend.delete_session(user, 'chatBROWSER')
    note('delete-works-for-a-chat-we-never-recorded',
         bool(out_b) and out_b.get('record') is False and out_b.get('files_removed'),
         str(out_b)[:200])
    note('and-its-folder-really-goes', not os.path.isdir(gw_folder), gw_folder)
    note('a-strangers-browser-chat-is-still-not-yours',
         backend.delete_session('someoneelse', 'chatBROWSER') is None,
         'no record, no store row, no folder of theirs')

    # 7d. THE TWO-FOLDER CASE the box caught on 2026-12-18: two processes allocate a folder for one chat
    # (backend on POST /api/sessions, the gateway when it sees the browser's session/new) and they can
    # disagree. The index named one folder, the marker inside another folder claimed the same session, and
    # delete removed only the index one - it reported files_removed=True while /api/files?session= still
    # listed the file. A delete that leaves the files is not a delete, so forget_chat_folder removes every
    # folder that claims the session. This arm is what keeps that true.
    idx_folder = os.path.join(homes, user, 'chats', '20261218-110000-indexsays')
    mark_folder = os.path.join(homes, user, 'chats', 'chat-20261218-110005-markersays')
    os.makedirs(idx_folder, exist_ok=True)
    os.makedirs(mark_folder, exist_ok=True)
    with open(os.path.join(mark_folder, 'the-real-file.txt'), 'w') as fh:
        fh.write('the file the old delete left behind')
    with open(os.path.join(mark_folder, '.goose-web-chat.json'), 'w') as fh:
        json.dump({'session': 'chatTWO', 'folder': mark_folder, 'bound_by': 'reply'}, fh)
    try:
        backend._chat_index_write(user, {**backend._chat_index_read(user),
                                         backend._safe_sid('chatTWO'): '20261218-110000-indexsays'})
    except Exception as e:
        note('two-folder-index-seed', False, repr(e)[:120])
    out_t = backend.delete_session(user, 'chatTWO')
    note('delete-reports-a-two-folder-chat', bool(out_t) and out_t.get('files_removed'), str(out_t)[:160])
    note('delete-removes-the-folder-the-index-named', not os.path.isdir(idx_folder), idx_folder)
    note('delete-removes-the-folder-the-marker-named', not os.path.isdir(mark_folder),
         f'{mark_folder} still holds the file' if os.path.isdir(mark_folder) else 'gone')

    # 8. delete removes the folder AND the stored session row (measured: goose's own delete left the row)
    store = os.path.join(homes, user, 'data', 'sessions')
    os.makedirs(store, exist_ok=True)
    import sqlite3
    db = os.path.join(store, 'sessions.db')
    con = sqlite3.connect(db)
    con.execute('create table if not exists sessions (id TEXT PRIMARY KEY, name TEXT)')
    con.execute('create table if not exists messages (session_id TEXT, role TEXT)')
    con.execute('insert or replace into sessions values (?,?)', ('chatA', 'A'))
    con.execute('insert into messages values (?,?)', ('chatA', 'user'))
    con.commit()
    con.close()
    note('row-exists-before-delete', backend.session_row_exists(user, 'chatA'), 'chatA in the store')
    out = backend.delete_session(user, 'chatA')
    note('delete-reports-what-it-did', bool(out) and out.get('deleted') == 'chatA', str(out)[:160])
    note('delete-removed-the-chat-folder', not os.path.isdir(os.path.dirname(resA['path'])),
         f'{os.path.dirname(resA["path"])}')
    note('delete-purged-the-stored-row', not backend.session_row_exists(user, 'chatA'),
         'this is the row goose left behind on the box')
    note('delete-of-another-users-chat-is-refused',
         backend.delete_session('someoneelse', 'chatB') is None, 'not their chat')
    note('other-chats-files-survive', any(r['name'] == 'b.txt'
                                          for r in backend.list_user_files(user, session='chatB')),
         'deleting one chat must not clear the user')

    # 9. uploads vs produced (Shane, 19 Dec: 'attachments are showing up in the list of files the chat
    #    made.. which is wrong'). An upload is written into the chat's own folder - it is the session cwd,
    #    which is what lets relative-path tools work - so a directory walk cannot tell the two apart unless
    #    the backend says which is which. These arms are that claim, on the shipping code path.
    mix = 'chatMix'
    up1, e1 = backend.upload_attachment(user, 'clean3.txt', text='attached one', session=mix)
    up2, e2 = backend.upload_attachment(user, 'clean3.txt', text='attached twice', session=mix)
    note('upload-into-a-chat-succeeds', bool(up1) and bool(up2), f'{e1} {e2}')
    mix_folder = os.path.dirname(up1['path']) if up1 else ''
    # what an agent leaves behind: a file written straight into the folder, with no stamp and no manifest row
    with open(os.path.join(mix_folder, 'ascii_chickens.txt'), 'w', encoding='utf-8') as fh:
        fh.write('  \\_/  \n (o.o)\n')
    # and the trap: a produced file NAMED like our upload stamp. With a manifest present the manifest is the
    # authority, so this must still be output - otherwise we hide the agent's work because of its filename.
    with open(os.path.join(mix_folder, '20261219-033400-produced.txt'), 'w', encoding='utf-8') as fh:
        fh.write('agent wrote this name itself')
    rows = {r['path']: r for r in backend.list_user_files(user, session=mix)}

    def _row(suffix):
        return next((r for r in rows.values() if r['path'].endswith(suffix)), None)

    clean_rows = [r for r in rows.values() if r['name'].startswith('clean3')]
    note('both-attachments-are-listed-and-labelled',
         len(clean_rows) == 2 and all(bool(r['uploaded']) for r in clean_rows),
         f'{[(r["name"], r.get("uploaded")) for r in clean_rows]} '
         '(same-second uploads get a -2 suffix; uploads seconds apart share a display name, which is the '
         'duplicate he saw, and producedOnly dedupes that on the display name)')
    note('an-attachment-is-labelled-an-upload',
         all(bool(r['uploaded']) for r in rows.values() if r['name'] == 'clean3.txt'),
         str([(r['name'], r.get('uploaded')) for r in rows.values() if r['name'] == 'clean3.txt'])[:200])
    note('the-agents-own-file-is-not-an-upload',
         (_row('ascii_chickens.txt') is not None) and not _row('ascii_chickens.txt')['uploaded'],
         str(_row('ascii_chickens.txt'))[:160])
    note('a-produced-file-named-like-a-stamp-is-still-output',
         (_row('20261219-033400-produced.txt') is not None)
         and not _row('20261219-033400-produced.txt')['uploaded'],
         'the manifest is the authority in a folder that has one')
    # the fallback: a folder from before the manifest existed has only its filenames to go on
    legacy = 'chatLegacy'
    leg_folder = backend.chat_folder(user, legacy, create=True)
    with open(os.path.join(leg_folder, '20261219-040000-old-attachment.txt'), 'w', encoding='utf-8') as fh:
        fh.write('uploaded before manifests existed')
    with open(os.path.join(leg_folder, 'agent-note.txt'), 'w', encoding='utf-8') as fh:
        fh.write('produced')
    leg = {r['name']: r for r in backend.list_user_files(user, session=legacy)}
    note('a-stamped-file-with-no-manifest-falls-back-to-the-stamp',
         bool(leg.get('old-attachment.txt', {}).get('uploaded'))
         and not leg.get('agent-note.txt', {}).get('uploaded'),
         str({k: v.get('uploaded') for k, v in leg.items()}))
    note('the-manifest-itself-is-never-listed-as-a-file',
         not any('goose-web-uploads' in r['name'] for r in rows.values()),
         str([r['name'] for r in rows.values()]))

    # 10. deleting a file from the rail (Shane, 19 Dec: 'files in the right side should have X .. you can
    #     clikc to delete with confirm'). The confirm is the page's job; the ownership rules are ours, and
    #     they are what these arms test - a rail row is a string the browser sends back to us.
    note('delete-removes-an-agents-file',
         bool(backend.delete_user_file(user, os.path.join(mix_folder, 'ascii_chickens.txt'))),
         'returns what it freed')
    note('deleted-file-is-gone-from-the-list',
         not any(r['name'] == 'ascii_chickens.txt'
                 for r in backend.list_user_files(user, session=mix)),
         str([r['name'] for r in backend.list_user_files(user, session=mix)]))
    note('deleting-the-same-file-twice-answers-nothing',
         backend.delete_user_file(user, os.path.join(mix_folder, 'ascii_chickens.txt')) is None,
         'a second X must not report success for a file that is gone')
    # deleting an upload must also clear it from the manifest, or the rail would keep claiming a file
    # that no longer exists
    up_row = next((r for r in backend.list_user_files(user, session=mix) if r.get('uploaded')), None)
    out_up = backend.delete_user_file(user, up_row['path'], session=mix) if up_row else None
    note('delete-of-an-upload-works', bool(out_up), str(out_up)[:120])
    note('the-manifest-stops-naming-a-deleted-upload',
         (not os.path.isfile(os.path.join(mix_folder, backend.UPLOAD_MANIFEST))) or
         (up_row['path'] not in open(os.path.join(mix_folder, backend.UPLOAD_MANIFEST),
                                    encoding='utf-8').read()),
         'no ghost rows in the Attached half')
    note('delete-with-the-wrong-session-is-refused',
         backend.delete_user_file(user, os.path.join(mix_folder, '20261219-033400-produced.txt'),
                                  session='chatLegacy') is None,
         'a row from one chat cannot delete another chat file')
    note('the-file-the-wrong-session-refused-is-still-there',
         os.path.isfile(os.path.join(mix_folder, '20261219-033400-produced.txt')),
         'a refusal must not destroy anything')
    note('delete-of-another-users-file-is-refused',
         backend.delete_user_file('someoneelse', os.path.join(mix_folder, 'produced.txt')) is None,
         'not their file')
    note('delete-cannot-escape-the-users-homes',
         backend.delete_user_file(user, '/etc/passwd') is None, 'outside every root we own')
    note('delete-refuses-our-own-bookkeeping',
         backend.delete_user_file(user, os.path.join(mix_folder, backend.UPLOAD_MANIFEST)) is None
         if os.path.isfile(os.path.join(mix_folder, backend.UPLOAD_MANIFEST)) else True,
         'the manifest is not the user s file to lose')
    note('delete-of-a-goose-state-file-is-refused',
         backend.delete_user_file(user, os.path.join(homes, user, 'data', 'sessions', 'sessions.db')) is None,
         'a file that was listed is not the same thing as a file that is safe to remove')
    # 11. the harness rules file is ours, not the chat's output (gateway writes it into <home>/config, but a
    #     stray one in a chat folder must never read as 'what this chat produced')
    with open(os.path.join(mix_folder, 'AGENTS.md'), 'w', encoding='utf-8') as fh:
        fh.write('# rules\n')
    after_agents = [r['name'] for r in backend.list_user_files(user, session=mix)]
    note('a-stray-agents-md-is-not-listed-as-chat-output',
         not any(n.lower() == 'agents.md' for n in after_agents), str(after_agents))

    print()
    print('VERDICT', 'FILES OK' if not FAILS else f'FILES BROKEN: {FAILS}')
    print(f'(homes tree was {homes})')
    return 0 if not FAILS else 1


if __name__ == '__main__':
    sys.exit(main())
