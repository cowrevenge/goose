"""Offline control: the model a chat is on belongs to the CHAT and survives a restart.

Measured bug (20 Dec, staff surface): a chat created on Deep at 15:31 had its next prompt served by the
Fast worker at 15:56 and goose answered 'The model qwen3.8-27b does not exist' at Fast's host. Nothing in
the UI had changed the model - the gateway journal shows no config=model at all. Two defects made it
possible, and each gets arms here:

  A. the person's model choice lived only in memory, so a SERVICE RESTART moved everyone to the default;
  B. the choice was per PERSON, so a tab dials whatever the user last clicked, not what this chat is on.

Arms:
  A1 save + load round-trips the choice (the load function is what a restart calls);
  A2 a corrupt prefs file does not raise and does not invent a choice;
  B1 chat_remember records the profile in the marker, and gateway.chat_profile reads it back from disk;
  B2 chat_set_profile moves the chat (so the chip's click is not undone by the binding);
  B3 backend.profile_for_chat prefers our session record, then the marker, then nothing (None) - which is
     what lets /api/acp-info fall back to the user default only when the chat truly has no binding;
  B4 a chat belonging to someone else never lends us its profile through SESSIONS_DB (ownership check).
"""
import json
import os
import shutil
import sys
import tempfile

sys.path.insert(0, r'C:\goose-src\cow\web')
for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding='utf-8', errors='replace')
    except Exception:
        pass

import backend  # noqa: E402
import gateway  # noqa: E402

FAILS = []


def note(name, ok, detail=''):
    print(f'[{"PASS" if ok else "FAIL"}] {name}  {str(detail)[:170]}')
    if not ok:
        FAILS.append(name)


def main():
    base = tempfile.mkdtemp(prefix='cowweb-profile-')
    homes = os.path.join(base, 'homes')
    os.makedirs(homes, exist_ok=True)
    saved_cfg = dict(backend.CONFIG)
    saved_pref = dict(backend.USER_PREF)
    saved_homes = gateway.STATE.get('homes')
    try:
        backend.CONFIG['homes'] = homes
        gateway.STATE['homes'] = homes

        # ---- A: the person's choice survives a restart
        path = backend._user_pref_path()
        note('prefs-file-sits-beside-the-homes', os.path.dirname(path) == base, path)
        backend.USER_PREF.clear()
        backend.USER_PREF['staff01'] = 'Deep'
        note('save-returns-true', backend.save_user_prefs() is True, path)
        backend.USER_PREF.clear()
        note('memory-cleared-before-the-restart', 'staff01' not in backend.USER_PREF, '')
        n = backend.load_user_prefs()
        note('a-restart-restores-the-choice', backend.USER_PREF.get('staff01') == 'Deep',
             f'loaded={n}')
        with open(path, 'w', encoding='utf-8') as fh:
            fh.write('{ this is not json')
        backend.USER_PREF.clear()
        try:
            backend.load_user_prefs()
            note('a-corrupt-prefs-file-does-not-raise', True, '')
        except Exception as e:
            note('a-corrupt-prefs-file-does-not-raise', False, repr(e)[:120])
        note('a-corrupt-prefs-file-invents-no-choice', 'staff01' not in backend.USER_PREF,
             str(dict(backend.USER_PREF)))
        os.remove(path)

        # ---- B: the chat owns its model
        user = 'staff01'
        sid = '20261220_chatA'
        folder = backend.chat_folder(user, sid, create=True)
        note('chat_remember-writes-the-profile-into-the-marker',
             gateway.chat_remember(user, sid, folder, 'session/new', 'Deep') is True, folder)
        marker = json.load(open(os.path.join(folder, '.goose-web-chat.json'), encoding='utf-8'))
        note('marker-carries-profile', marker.get('profile') == 'Deep', str(marker)[:160])
        note('chat_profile-reads-it-back-from-disk', gateway.chat_profile(user, sid) == 'Deep',
             str(gateway.chat_profile(user, sid)))
        note('chat_profile-of-an-unknown-chat-is-None',
             gateway.chat_profile(user, 'no-such-chat') is None, '')
        # The resolver reads an INDEX first and only then scans markers. Without this arm a resolver that
        # never got past the index passes, and a chat whose index entry is lost (two processes write that
        # file) silently has no model and falls back to the default - which is the 404 we are fixing.
        gateway._chat_index_write(user, {k: v for k, v in
                                         (gateway._chat_index_read(user) or {}).items() if k != sid})
        note('an-index-entry-lost-still-resolves-from-the-marker',
             gateway.chat_profile(user, sid) == 'Deep',
             f'index={gateway._chat_index_read(user)} profile={gateway.chat_profile(user, sid)}')
        note('chat_set_profile-moves-the-chat',
             gateway.chat_set_profile(user, sid, 'Fast') is True, '')
        note('and-the-new-value-is-what-we-read', gateway.chat_profile(user, sid) == 'Fast',
             str(gateway.chat_profile(user, sid)))
        note('setting-the-same-profile-again-reports-no-change',
             gateway.chat_set_profile(user, sid, 'Fast') is False, '')
        note('setting-an-empty-profile-refuses',
             gateway.chat_set_profile(user, sid, '') is False, '')
        # A chat the browser created that the reply never bound has no marker at all. The first click must
        # still stick somewhere durable, or the switch is accepted by the server and lost.
        note('a-first-click-on-an-unbound-chat-binds-it',
             gateway.chat_set_profile(user, '20261220_chatUnbound', 'Deep') is True
             and gateway.chat_profile(user, '20261220_chatUnbound') == 'Deep',
             str(gateway.chat_profile(user, '20261220_chatUnbound')))

        # ---- B3/B4: the backend's resolver, in priority order, with ownership
        backend.SESSIONS_DB['20261220_chatA'] = {'user': user, 'profile': 'Flash'}
        note('our-session-record-wins-over-the-marker',
             backend.profile_for_chat(user, sid) == 'Flash', str(backend.profile_for_chat(user, sid)))
        note("another user's session record does not leak",
             backend.profile_for_chat('someoneelse', sid) != 'Flash',
             'they get their OWN chat binding (None here), never staff01s')
        del backend.SESSIONS_DB['20261220_chatA']
        note('without-a-record-the-marker-is-used',
             backend.profile_for_chat(user, sid) == 'Fast', '')
        note('a-chat-with-no-binding-answers-None-so-the-caller-falls-back',
             backend.profile_for_chat(user, 'never-bound') is None, '')
        note('no-session-no-answer', backend.profile_for_chat(user, '') is None, '')

        # ---- the two handlers that must USE it. Asserted on the source because these are HTTP handler
        # bodies that need a request cycle to execute; the live behaviour is cow/web/tools/switcher_box.py
        # on the box. Without these arms a refactor can drop the per-chat answer and the offline test above
        # still passes, which is exactly how the switcher regressed the second time.
        here = os.path.dirname(os.path.abspath(backend.__file__))
        src = open(os.path.join(here, 'backend.py'), encoding='utf-8').read() \
            if os.path.isfile(os.path.join(here, 'backend.py')) else \
            open(backend.__file__, encoding='utf-8').read()
        note('acp-info-answers-per-chat',
             "profile_for_chat(user, want)" in src and "acp-info session=" in src,
             'the socket URL is keyed to the chat and the answer is logged')
        note('profiles-marks-active-per-chat',
             "active_name = (profile_for_chat(user, want_sid)" in src
             and "'active': p['name'] == active_name" in src,
             'the model chip reads /api/profiles, so its active flag has to follow the chat too')
        here = os.path.dirname(backend.__file__)
        scope_path = os.path.normpath(os.path.join(here, '..', '..', 'ui', 'desktop', 'src',
                                                   'web', 'webChatScope.ts'))
        gate = open(scope_path, encoding='utf-8') if os.path.isfile(scope_path) else None
        note('a-chat-change-tells-the-per-chat-surfaces', gate is not None
             and 'cowweb:chat-changed' in gate.read(),
             f'{scope_path} must exist and announce the change')

        print()
        print('VERDICT', 'PROFILE ROUTING OK' if not FAILS else f'PROFILE ROUTING BROKEN: {FAILS}')
        return 0 if not FAILS else 1
    finally:
        backend.CONFIG.clear()
        backend.CONFIG.update(saved_cfg)
        backend.USER_PREF.clear()
        backend.USER_PREF.update(saved_pref)
        gateway.STATE['homes'] = saved_homes
        shutil.rmtree(base, ignore_errors=True)


if __name__ == '__main__':
    raise SystemExit(main())
