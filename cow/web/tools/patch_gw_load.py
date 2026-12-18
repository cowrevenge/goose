"""gateway.py follow-up: a RESUMED chat keeps the folder the harness gave it.

Measured: the browser's resume path is `loadAcpSession` (ui/desktop/src/acp/sessions.ts:217-225), which
asks goose for the session info and then sends `session/load` with `cwd: initialSessionInfo.cwd`. So it
echoes back what we recorded - normally fine. But that value is now a round trip through the browser, and
two things can spoil it: a client that does not know the chat (an older build, a forked tab) sends a cwd
of its own, and goose would happily run the resumed agent somewhere else, so 'files from this chat' stops
being true mid-conversation. If we already own a folder for that session id, we send it - the browser
carries the id, the harness carries the layout, which is the rule he gave.

Only ever a rewrite of a value we allocated, and only when it exists. A session we never saw keeps
whatever the client sent (we have nothing better to offer, and guessing would be worse).

Run:  python patch_gw_load.py            apply
      python patch_gw_load.py --revert   restore
"""
import os
import py_compile
import shutil
import sys

TARGET = r'C:\goose-src\cow\web\gateway.py'
BAK = TARGET + '.bakgwl'
MARKERS = ['def chat_own_folder(', 'def chat_harmonise_load(']

ADD = '''

def chat_own_folder(user, sid):
    """The folder WE gave this session, or None if we never allocated one. Reads the same index
    backend.chat_folder uses, plus the marker inside the folder (two processes write one index, and a
    lost entry must not silently move a live chat's writes)."""
    sid = _safe_sid(sid)
    if not sid:
        return None
    root = _chat_root(user)
    rel = None
    idx = _chat_index_read(user)
    if sid in idx:
        rel = idx[sid]
    else:
        try:
            for name in os.listdir(root):
                marker = os.path.join(root, name, '.goose-web-chat.json')
                try:
                    with open(marker, encoding='utf-8') as fh:
                        data = json.load(fh)
                except (OSError, ValueError):
                    continue
                if _safe_sid(data.get('session')) == sid:
                    rel = name
                    break
        except OSError:
            return None
    if not rel:
        return None
    folder = os.path.normpath(os.path.join(root, rel))
    return folder if os.path.isdir(folder) else None


def chat_harmonise_load(user, params):
    """`session/load` carries a cwd the browser round-tripped from goose. If we own the folder, we say so."""
    if not chat_folders_on() or not isinstance(params, dict):
        return False
    folder = chat_own_folder(user, params.get('sessionId'))
    if not folder or params.get('cwd') == folder:
        return False
    params['cwd'] = folder
    log(f'chat folder restored on load user={user} session={_safe_sid(params.get("sessionId"))} '
        f'folder={folder}')
    return True

'''

WS_BEFORE = """                if method.endswith('session/new') and chat_new_session(user, profile, msg, params):
                    new = json.dumps(msg).encode()"""
WS_AFTER = """                if method.endswith('session/new') and chat_new_session(user, profile, msg, params):
                    new = json.dumps(msg).encode()
                if method.endswith('session/load') and chat_harmonise_load(user, params):
                    new = json.dumps(msg).encode()"""

HTTP_BEFORE = """    if m.endswith('session/new'):
        changed = chat_new_session(user, profile_of(path), msg, params)
    elif m.endswith('session/prompt'):
        chat_note_prompt(user, params)"""
HTTP_AFTER = """    if m.endswith('session/new'):
        changed = chat_new_session(user, profile_of(path), msg, params)
    elif m.endswith('session/load'):
        changed = chat_harmonise_load(user, params)
    elif m.endswith('session/prompt'):
        chat_note_prompt(user, params)"""


def _read():
    with open(TARGET, encoding='utf-8', newline='') as fh:
        return fh.read()


def apply():
    text = _read()
    for m in MARKERS:
        if m in text:
            sys.exit(f'already applied ({m!r}) - revert first')
    for b, _a in ((WS_BEFORE, WS_AFTER), (HTTP_BEFORE, HTTP_AFTER)):
        assert text.count(b) == 1, f'anchor not unique/found: {b[:60]!r}'
    anchor = 'def chat_new_session(user, profile, msg, params):'
    assert text.count(anchor) == 1, 'helper anchor'
    text = text.replace(anchor, ADD.strip('\n') + '\n\n\n' + anchor)
    text = text.replace(WS_BEFORE, WS_AFTER)
    text = text.replace(HTTP_BEFORE, HTTP_AFTER)
    shutil.copy2(TARGET, BAK)
    with open(TARGET, 'w', encoding='utf-8', newline='') as fh:
        fh.write(text)
    try:
        py_compile.compile(TARGET, doraise=True)
    except py_compile.PyCompileError as e:
        shutil.copy2(BAK, TARGET)
        sys.exit(f'py_compile failed, reverted:\n{e}')
    print('applied; markers:', all(m in _read() for m in MARKERS))


def revert():
    if not os.path.exists(BAK):
        sys.exit('no backup')
    shutil.copy2(BAK, TARGET)
    py_compile.compile(TARGET, doraise=True)
    print('reverted')


if __name__ == '__main__':
    revert() if '--revert' in sys.argv else apply()
