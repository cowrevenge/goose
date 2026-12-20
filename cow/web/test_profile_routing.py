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

        # ---- C: a worker's provider is FROZEN at exec, so the file must be able to retire it.
        # Measured 20 Dec on sggs-llm-webui: profiles.yaml held a mangled Deep host for minutes
        # (http://10.58.12.8000, a mistyped 10.58.1.2:8000). The file was repaired, every running
        # worker's environ and every file on the box were clean - and his Deep chat still answered
        #   'Resource not found (404) at http://10.58.12.8000/v1/chat/completions'
        # because the worker spawned inside the window kept the old OPENAI_HOST forever: the gateway
        # re-read the catalogue on mtime and dropped nobody.
        class FakeProc:
            def __init__(self):
                self.terminated = False

            def poll(self):
                return 0 if self.terminated else None

            def terminate(self):
                self.terminated = True

            def wait(self, timeout=None):
                return 0

            def kill(self):
                self.terminated = True

        def seed(key):
            proc = FakeProc()
            gateway.WORKERS[key] = {'proc': proc, 'port': 1, 'key': 'k', 'home': 'h',
                                    'started': 0.0}
            made.append(key)
            return proc

        def write_doc(profiles, worker_env=None):
            lines = ['version: 1', 'default: Fast', 'profiles:']
            for p in profiles:
                lines.append(f"- name: {p['name']}")
                lines.append(f"  host: {p['host']}")
                lines.append(f"  model: {p['model']}")
                if p.get('context'):
                    lines.append(f"  context: {p['context']}")
                lines.append(f"  thinking: '{p.get('thinking', 'on')}'")
            lines.append('worker_env:')
            for k, v in (worker_env or {'GOOSE_PROVIDER': 'openai'}).items():
                lines.append(f'  {k}: {v}')
            with open(ppath, 'w', encoding='utf-8') as fh:
                fh.write('\n'.join(lines) + '\n')
            gateway.STATE['profiles_mtime'] = 0.0     # force the stat to see a change

        def re_read():
            gateway.STATE['profiles_check'] = 0.0
            return gateway.refresh_profiles(force=True)

        ppath = os.path.join(base, 'profiles.yaml')
        saved_prof_state = {k: gateway.STATE.get(k) for k in
                            ('profiles_path', 'profiles_mtime', 'profiles_check',
                             'profiles', 'thinking', 'profiles_default')}
        saved_workers = dict(gateway.WORKERS)
        made = []
        try:
            base_profiles = [
                {'name': 'Fast', 'host': 'http://10.58.1.2:8000', 'model': 'qwen4-35b-a3b',
                 'context': 655360},
                {'name': 'Deep', 'host': 'http://10.58.1.1:8000', 'model': 'qwen3.8-27b',
                 'context': 262144},
                {'name': 'Flash', 'host': 'http://10.24.1.1:8000', 'model': 'qwen3.8-flash-next'},
            ]
            write_doc(base_profiles)
            gateway.STATE['profiles_path'] = ppath
            note('a-first-read-loads-the-catalogue', re_read() is True
                 and sorted(gateway.STATE['profiles']) == ['Deep', 'Fast', 'Flash'],
                 str(sorted(gateway.STATE['profiles'])))

            # 1. a changed host retires THAT profile's workers and leaves the others alone
            deep_proc = seed('staff01+Deep')
            fast_proc = seed('cowrevenge+Fast')
            bad = [dict(p) for p in base_profiles]
            bad[1]['host'] = 'http://10.58.12.8000'          # the typo from the screenshot
            write_doc(bad)
            re_read()
            note('a-changed-host-drops-that-profile-s-workers',
                 'staff01+Deep' not in gateway.WORKERS and deep_proc.terminated,
                 f'keys={sorted(gateway.WORKERS)}')
            note('the-untouched-profile-keeps-its-worker',
                 'cowrevenge+Fast' in gateway.WORKERS and not fast_proc.terminated,
                 'a model edit must not knock over someone else s live agent')
            note('the-gateway-says-which-profile-it-retired',
                 gateway.STATE.get('profiles_changed') == ['Deep'],
                 str(gateway.STATE.get('profiles_changed')))

            # 2. nothing moved: nobody is dropped
            seed('cowrevenge+Deep')
            seed('staff01+Fast')
            write_doc(bad)                                     # same words, new mtime
            re_read()
            note('an-unchanged-edit-drops-nobody',
                 all(k in gateway.WORKERS for k in ('cowrevenge+Deep', 'staff01+Fast')),
                 f'keys={sorted(gateway.WORKERS)} changed={gateway.STATE.get("profiles_changed")}')

            # 3. context-only: frozen at exec, so it must drop
            ctx = [dict(p) for p in bad]
            ctx[0]['context'] = 131072
            seed('staff01+Fast')
            write_doc(ctx)
            re_read()
            note('a-context-window-edit-drops-it-too', 'staff01+Fast' not in gateway.WORKERS,
                 'GOOSE_CONTEXT_LIMIT is read at startup, so the panel edit would be a lie without it')

            # 4. thinking-only: not frozen at exec, so it must NOT drop
            th = [dict(p) for p in ctx]
            th[2]['thinking'] = 'off'
            seed('staff01+Flash')
            write_doc(th)
            re_read()
            note('a-thinking-only-edit-leaves-the-agent-running',
                 'staff01+Flash' in gateway.WORKERS,
                 f'changed={gateway.STATE.get("profiles_changed")}')

            # 5. a new profile retires nobody
            plus = [dict(p) for p in th] + [
                {'name': 'Ultra', 'host': 'http://10.58.9.9:8000', 'model': 'qwen-ultra'}]
            seed('staff01+Flash')
            write_doc(plus)
            re_read()
            note('adding-a-profile-drops-nobody',
                 'staff01+Flash' in gateway.WORKERS and 'Ultra' in gateway.STATE['profiles'],
                 f'keys={sorted(gateway.WORKERS)}')

            # 6. removing a profile retires its workers
            minus = [p for p in plus if p['name'] != 'Flash']
            seed('staff01+Flash')
            write_doc(minus)
            re_read()
            note('a-removed-profile-s-workers-go', 'staff01+Flash' not in gateway.WORKERS,
                 f'keys={sorted(gateway.WORKERS)}')

            # 7. FAIL CLOSED: a bad edit must keep the last good catalogue and drop nobody
            before_profiles = sorted(gateway.STATE['profiles'])
            seed('cowrevenge+Deep')
            broken_doc = '\n'.join(['version: 1', 'default: Fast', 'profiles:',
                                     '- name: Broken', '  host: http://x', '']) 
            with open(ppath, 'w', encoding='utf-8') as fh:
                fh.write(broken_doc)
            gateway.STATE['profiles_mtime'] = 0.0
            try:
                re_read()
                raised = False
            except Exception:
                raised = True
            note('a-refused-reload-drops-nobody',
                 not raised and 'cowrevenge+Deep' in gateway.WORKERS
                 and sorted(gateway.STATE['profiles']) == before_profiles
                 and 'Broken' not in gateway.STATE['profiles'],
                 f'raised={raised} kept={before_profiles}')
        finally:
            for k in made:
                gateway.WORKERS.pop(k, None)
            gateway.WORKERS.update(saved_workers)
            for k, v in saved_prof_state.items():
                gateway.STATE[k] = v
            for _s in (sys.stdout, sys.stderr):
                try:
                    _s.reconfigure(encoding='utf-8', errors='replace')
                except Exception:
                    pass

        # ---- D: when there is no binding, the chat's own record beats the account default.
        # Measured today: his Deep chat (sessions.model_config_json qwen3.8-27b) was handed Fast's socket and
        # answered 'The model qwen3.8-27b does not exist' at http://10.58.1.2:8000. The fallback to the person's
        # default is what made that possible.
        import sqlite3
        user = 'staff01'
        saved_profiles = dict(gateway.STATE.get('profiles') or {})
        try:
            gateway.STATE['profiles'] = {
                'Fast': {'OPENAI_HOST': 'http://10.58.1.2:8000', 'GOOSE_MODEL': 'qwen4-35b-a3b'},
                'Deep': {'OPENAI_HOST': 'http://10.58.1.1:8000', 'GOOSE_MODEL': 'qwen3.8-27b'},
                'Twin': {'OPENAI_HOST': 'http://10.58.1.3:8000', 'GOOSE_MODEL': 'qwen3.8-27b'},
            }
            db = os.path.join(homes, user, 'data', 'sessions')
            os.makedirs(db, exist_ok=True)
            dbp = os.path.join(db, 'sessions.db')

            def write_session(sid, model):
                if os.path.exists(dbp):
                    os.remove(dbp)
                con = sqlite3.connect(dbp)
                con.execute('create table sessions (id text primary key, model_config_json text)')
                con.execute('insert into sessions values (?, ?)',
                            (sid, None if model is None
                             else json.dumps({'model_name': model})))
                con.commit()
                con.close()

            def ask(sid):
                # the exact expression the route uses, so the arm cannot drift from it
                bound = backend.profile_for_chat(user, sid)
                prof = bound or backend.USER_PREF.get(user) or 'Fast'
                if sid and not bound:
                    prof = backend.profile_for_session_model(user, sid, prof)
                return prof

            write_session('chatDeep', 'qwen3.8-27b')
            gateway.STATE['profiles'].pop('Twin')            # exactly one owner here
            backend.USER_PREF[user] = 'Fast'
            note('an unbound chat goes to the model it is actually on',
                 ask('chatDeep') == 'Deep', ask('chatDeep'))
            note('a chat on the default profile is not moved',
                 (write_session('chatFast', 'qwen4-35b-a3b') or ask('chatFast')) == 'Fast',
                 ask('chatFast'))
            gateway.STATE['profiles']['Twin'] = {
                'OPENAI_HOST': 'http://10.58.1.3:8000', 'GOOSE_MODEL': 'qwen3.8-27b'}
            write_session('chatAmbig', 'qwen3.8-27b')
            note('two profiles owning that model is NO correction (we do not guess)',
                 ask('chatAmbig') == 'Fast', ask('chatAmbig'))
            write_session('chatUnknown', 'qwen-nope')
            note('a model nobody owns keeps the answer we had', ask('chatUnknown') == 'Fast',
                 ask('chatUnknown'))
            write_session('chatNull', None)
            note('a chat with no recorded model keeps the answer we had',
                 ask('chatNull') == 'Fast', ask('chatNull'))
            write_session('chatOk', 'qwen3.8-27b')
            gateway.STATE['profiles'].pop('Twin')
            backend.SESSIONS_DB['chatOk'] = {'user': user, 'profile': 'Fast'}
            note('a BINDING is never overridden (it was a deliberate click)',
                 ask('chatOk') == 'Fast', ask('chatOk'))
            del backend.SESSIONS_DB['chatOk']
            note('and with no session id at all we ask nobody',
                 backend.profile_for_session_model(user, '', 'Fast') == 'Fast')
        finally:
            backend.SESSIONS_DB.pop('chatOk', None)
            gateway.STATE['profiles'] = saved_profiles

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
