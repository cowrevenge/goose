"""Offline control for the memories layer in cow/web/gateway.py.

His spec (pasted 20 Dec): memories/user.md is the PERSON's memory, memories/chats/<session_id>.md is one
chat's, BOTH are read from disk EVERY TURN and put in front of the model as <user_memory> / <chat_memory>,
memory_rules.md says when to write, and the caps are 8 KB / 4 KB with an error when full and never a silent
cut. This control asks the shipping functions with known answers on a temp homes tree - no box, no browser,
no model - because the failure modes here are all bookkeeping: a stale section left behind after a delete,
an injection that leaks into another chat, or a truncation nobody can see.

Run: python test_memories.py
"""
import os
import shutil
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding='utf-8', errors='replace')
    except Exception:
        pass

import gateway as G  # noqa: E402

checks = []


def note(label, ok, detail=''):
    checks.append((label, bool(ok), str(detail)[:200]))
    print(f"  {'PASS' if ok else 'FAIL':4s} {label:42s} {str(detail)[:120]}", flush=True)


def write(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, 'w', encoding='utf-8') as fh:
        fh.write(text)


def read(path):
    try:
        with open(path, encoding='utf-8', errors='replace') as fh:
            return fh.read()
    except OSError:
        return ''


def main():
    homes = tempfile.mkdtemp(prefix='cowweb-mem')
    try:
        G.STATE['homes'] = homes
        G.STATE['chat_folders'] = True
        user = 'staff01'
        folder = os.path.join(homes, user, 'chats', '20261220_aa')
        os.makedirs(folder, exist_ok=True)
        sid = '20261220-aa'

        # ---- the tree, seeded once
        info = G.ensure_memory_files(user)
        rules = read(G.memory_rules_path(user))
        note('memory-tree-is-created-for-the-person',
             os.path.isdir(G.memories_root(user)) and os.path.isdir(G.chat_memory_dir(user, sid)),
             G.memories_root(user))
        note('memory-rules-file-is-seeded-when-absent',
             info.get('rules_seeded') is True and 'user.md' in rules and 'chats/' in rules,
             f'{len(rules)} bytes, marker present={G.MEMORY_FILE_MARKER in rules}')
        info2 = G.ensure_memory_files(user)
        note('a-second-start-changes-nothing', info2.get('rules_seeded') is False, str(info2)[:80])
        write(G.memory_rules_path(user), '# hand written\nleave me alone\n')
        G.ensure_memory_files(user)
        note('a-human-written-rules-file-is-left-alone',
             read(G.memory_rules_path(user)).startswith('# hand written'), 'no marker, so no rewrite')
        write(G.memory_rules_path(user), G.MEMORY_FILE_MARKER + '\n# when to write\n')

        # ---- injection: the two blocks come from disk, per chat
        write(G.user_memory_path(user), '- drives a white Hilux\n- hates re-typing commands\n')
        write(G.chat_memory_path(user, sid), '- task: rotate the nginx cert on the box\n')
        got = G.inject_memories(user, folder, sid)
        md = read(os.path.join(folder, 'AGENTS.md'))
        note('injection-carries-the-person-block',
             '<user_memory>' in md and 'white Hilux' in md, f'{got}')
        note('injection-carries-this-chats-block',
             '<chat_memory>' in md and 'nginx cert' in md, f"{got.get('chat_bytes')} bytes")
        note('injection-carries-the-rules-so-goose-knows-when-to-write',
             '## Memory rules' in md, 'the rules file rides along')
        note('injection-is-idempotent',
             G.inject_memories(user, folder, sid).get('file') == 'same',
             'a second identical turn must not grow the file')

        # ---- isolation: a SECOND chat must not see the first chat's memory
        folder2 = os.path.join(homes, user, 'chats', '20261220_bb')
        os.makedirs(folder2, exist_ok=True)
        got2 = G.inject_memories(user, folder2, '20261220-bb')
        md2 = read(os.path.join(folder2, 'AGENTS.md'))
        note('another-chat-gets-the-person-but-not-this-chats-memory',
             'white Hilux' in md2 and 'nginx cert' not in md2, f'{got2}')

        # ---- delete must stop the injection on the NEXT turn (a stale section is a memory that will not die)
        os.remove(G.chat_memory_path(user, sid))
        got3 = G.inject_memories(user, folder, sid)
        md_after = read(os.path.join(folder, 'AGENTS.md'))
        note('a-deleted-memory-stops-being-injected',
             'nginx cert' not in md_after and got3.get('chat_bytes') == 0, f'{got3} len={len(md_after)}')

        # ---- caps: over-size is SAID, never cut silently
        big = ('x' * 5000 + '\n')            # chat cap is 4096
        write(G.chat_memory_path(user, sid), big)
        G.inject_memories(user, folder, sid)
        md_big = read(os.path.join(folder, 'AGENTS.md'))
        note('an-oversize-memory-says-it-was-truncated',
             'truncated' in md_big and str(G.MEMORY_CHAT_CAP) in md_big,
             f'{len(big)} bytes into a {G.MEMORY_CHAT_CAP} cap')

        # ---- a human's AGENTS.md in the chat folder is not ours to overwrite
        # (done AFTER the marker check below: this arm deliberately leaves OUR text out of that file, so
        # anything asserting our section must run before it)
        write(os.path.join(folder, 'AGENTS.md'), '# my own notes\nkeep this person a coffee\n')
        res = G._write_memory_md(os.path.join(folder, 'AGENTS.md'), 'anything')
        note('a-human-owned-agents.md-is-left-alone',
             res == 'human-owned' and 'keep this person a coffee' in read(os.path.join(folder, 'AGENTS.md')),
             str(res))

        # ---- the commands rule and the memory rule must not eat each other
        # Use a FRESH chat folder: the arm above deliberately left `folder` owned by a human, and an
        # injection into it correctly does nothing - asserting our section is present there would be a
        # statement about the wrong file.
        home = G.profile_home(user, 'Fast')
        os.makedirs(os.path.join(home, 'config'), exist_ok=True)
        G.ensure_agents_rules(home)
        before = read(os.path.join(home, 'config', 'AGENTS.md'))
        folder3 = os.path.join(homes, user, 'chats', '20261220_cc')
        os.makedirs(folder3, exist_ok=True)
        write(G.chat_memory_path(user, '20261220-cc'), '- this chat is about the nginx cert\n')
        G.inject_memories(user, folder3, '20261220-cc')
        after = read(os.path.join(home, 'config', 'AGENTS.md'))
        note('memory-injection-does-not-touch-the-commands-rule',
             before == after and G.MEMORY_SECTION_MARKER not in after,
             f'{len(before)} bytes unchanged')
        note('the-memory-section-lives-in-the-CHAT-folder',
             G.MEMORY_SECTION_MARKER in read(os.path.join(folder3, 'AGENTS.md')),
             'one file per chat, read by goose on every prompt')
        note('the-chat-file-carries-both-blocks-and-the-rules',
             all(k in read(os.path.join(folder3, 'AGENTS.md'))
                 for k in ('## Memory rules', '<user_memory>', '<chat_memory>')),
             read(os.path.join(folder3, 'AGENTS.md'))[:60].replace('\n', ' | '))
        # ---- the model has to be told WHERE to write, or it guesses a path nobody can find again
        folder4 = os.path.join(homes, user, 'chats', '20261220_ee')
        os.makedirs(folder4, exist_ok=True)
        G.inject_memories(user, folder4, '20261220-ee')
        hints = read(os.path.join(folder4, 'AGENTS.md'))
        note('the-mirror-names-the-memory-paths-and-caps',
             '## Where to write a memory' in hints
             and G.user_memory_path(user).replace('\\', '/') in hints.replace('\\', '/')
             and str(G.MEMORY_CHAT_CAP) in hints,
             f'{len(hints)} bytes; user path named={G.user_memory_path(user) in hints}')
        note('it-also-says-what-the-auto-lines-are',
             '[auto]' in hints, 'so the model does not rewrite the systems lines')

        # ---- auto-capture: the answer to 'how do memories get saved without being asked'
        folder_ac = os.path.join(homes, user, 'chats', '20261220_dd')
        os.makedirs(folder_ac, exist_ok=True)
        sid_ac = '20261220-dd'
        ac1 = G.note_turn_memory(user, sid_ac, 'please rotate the nginx cert on the box today')
        chat_md = read(G.chat_memory_path(user, sid_ac))
        note('auto-capture-writes-a-line-without-being-asked',
             ac1.get('auto') == 'kept' and '- [auto]' in chat_md
             and 'nginx cert' in chat_md, f'{ac1} lines={chat_md.count(chr(10))}')
        ac2 = G.note_turn_memory(user, sid_ac, 'please rotate the nginx cert on the box today')
        note('a-retry-of-the-same-turn-is-not-a-new-memory',
             ac2.get('auto') == 'same'
             and read(G.chat_memory_path(user, sid_ac)).count('- [auto] ') == 1, str(ac2))
        # the person's own lines outrank ours when the cap bites
        write(G.chat_memory_path(user, sid_ac), '- THEIR line: the runbook is on the share\n'
              + ('x' * 60 + '\n') * 60)
        ac3 = G.note_turn_memory(user, sid_ac, 'a brand new thing happened this turn, remember it')
        after_ac = read(G.chat_memory_path(user, sid_ac))
        note('when-the-cap-bites-their-lines-survive-and-ours-do-not-squeeze-them',
             'THEIR line' in after_ac and len(after_ac.encode('utf-8')) <= G.MEMORY_CHAT_CAP,
             f'{ac3} bytes={len(after_ac.encode("utf-8"))} of {G.MEMORY_CHAT_CAP}')
        note('auto-capture-is-bounded-in-lines-not-silently-cut',
             after_ac.count('- [auto] ') <= G.MEMORY_AUTOCAPTURE_LINES,
             f'{after_ac.count("- [auto] ")} auto lines')
        os.environ['COWWEB_MEMORY_AUTOCAPTURE'] = 'off'
        try:
            ac_off = G.note_turn_memory(user, sid_ac, 'this must not be stored while switched off please')
            note('auto-capture-has-a-real-off-switch',
                 ac_off.get('auto') == 'off'
                 and 'must not be stored' not in read(G.chat_memory_path(user, sid_ac)), str(ac_off))
        finally:
            os.environ.pop('COWWEB_MEMORY_AUTOCAPTURE', None)
        ac_short = G.note_turn_memory(user, sid_ac, 'hi')
        note('a-two-word-turn-is-not-a-memory', ac_short.get('auto') == 'nothing worth keeping',
             str(ac_short))

        # ---- fail-safe: a memory read that raises must not stop a prompt reaching the model
        _real_read = G.read_memory_file

        def boom(path, cap=0):
            raise OSError(13, 'permission denied', path)

        G.read_memory_file = boom
        try:
            got_err = G.inject_memories(user, folder3, '20261220-cc')
        finally:
            G.read_memory_file = _real_read
        note('a-failing-memory-read-does-not-raise-out-of-a-turn',
             isinstance(got_err, dict) and got_err.get('error'), str(got_err)[:120])
        note('and-the-next-turn-works-again',
             'nginx cert' in read(os.path.join(folder3, 'AGENTS.md')),
             'the failure is per-turn, not sticky')
        got_none = G.inject_memories(user, None, sid)
        note('no-folder-is-a-skip-not-a-crash', got_none.get('skipped') == 'no chat folder', str(got_none))

        # ---- the worker start must link the person's tree into a profile home (posix only)
        if os.name != 'nt':
            linked = G.link_person_memories(home, user)
            note('a-profile-home-shares-the-persons-memories',
                 os.path.islink(os.path.join(home, 'memories')) and linked is True,
                 os.path.realpath(os.path.join(home, 'memories')))
        else:
            print('  SKIP the symlink arm (os.symlink needs privileges on Windows) - it runs on the box '
                  'in tools/memories_box.py', flush=True)
    finally:
        shutil.rmtree(homes, ignore_errors=True)

    # ---- the blank files a new chat is TOLD about must already exist when it reads them
    mem_home = tempfile.mkdtemp(prefix='cowweb-mem-blank-')
    saved_state = dict(G.STATE)
    try:
        G.STATE['homes'] = mem_home
        note('a-new-chat-creates-the-user-file-it-was-reading',
             G.ensure_memory_files('staff01', 'chatBlank')['created'] and
             os.path.isfile(os.path.join(mem_home, 'staff01', 'memories', 'user.md')),
             str(G.ensure_memory_files('staff01', 'chatBlank')))
        G.ensure_memory_files('staff01', 'chatBlank2')
        chat_md = os.path.join(mem_home, 'staff01', 'memories', 'chats', 'chatBlank2.md')
        note('and-the-chat-file-for-THIS-chat', os.path.isfile(chat_md), chat_md)
        note('the-chat-file-is-blank-not-templated',
             os.path.getsize(chat_md) == 0, f'bytes={os.path.getsize(chat_md)}')
        user_md = os.path.join(mem_home, 'staff01', 'memories', 'user.md')
        with open(user_md, 'w', encoding='utf-8') as fh:
            fh.write('- keep this')
        again = G.ensure_memory_files('staff01', 'chatBlank')
        note('it-never-truncates-somebody-s-memory',
             open(user_md, encoding='utf-8').read() == '- keep this' and again['created'] == [],
             f'second_created={again["created"]}')
        note('the-one-argument-form-still-works-for-its-other-callers',
             isinstance(G.ensure_memory_files('staff01'), dict)
             and 'root' in G.ensure_memory_files('staff01'))
        note('memory_files_expected-names-both-when-a-chat-is-named',
             len(G.memory_files_expected('staff01', 'abc')) == 2
             and len(G.memory_files_expected('staff01')) == 1)
        G.STATE['homes'] = os.path.join(mem_home, 'no', 'such', 'root')
        try:
            survived = isinstance(G.ensure_memory_files('staff01', 'chatX'), dict)
            why = ''
        except Exception as e:
            survived, why = False, repr(e)[:90]
        note('a-bad-root-is-an-error-in-the-dict-not-a-crash-out-of-a-turn', survived, why)
    finally:
        G.STATE.clear()
        G.STATE.update(saved_state)
        shutil.rmtree(mem_home, ignore_errors=True)

    # ---- the relay must not hang up while the model is still thinking
    G.TURN_OPEN.clear()
    saved_break, saved_max, saved_sel = G.WS_IDLE_BREAK_S, G.WS_IDLE_MAX_S, G.WS_SELECT_S
    try:
        G.WS_IDLE_BREAK_S, G.WS_IDLE_MAX_S, G.WS_SELECT_S = 300, 1800, 30
        note('a-34-second-pause-with-no-live-turn-keeps-the-pipe',
             G.ws_pump_should_break(34, 'staff01') is False, 'the measured Deep delay')
        G.mark_turn_open('staff01', {'sessionId': 'chatSlow'})
        note('a-live-turn-extends-the-idle-budget',
             G.ws_pump_should_break(600, 'staff01') is False, 'idle 600 < WS_IDLE_MAX_S')
        note('a-live-turn-still-dies-eventually',
             G.ws_pump_should_break(G.WS_IDLE_MAX_S + 1, 'staff01') is True)
        G.TURN_OPEN.clear()
        note('no-live-turn-breaks-at-the-short-budget',
             G.ws_pump_should_break(301, 'staff01') is True
             and G.ws_pump_should_break(120, 'staff01') is False)
        orig = G.turn_is_open
        try:
            def boom(u):
                raise RuntimeError('bookkeeping said no')
            G.turn_is_open = boom
            safe, why = G.ws_pump_should_break(99999, 'staff01'), ''
        except Exception as e:
            safe, why = True, repr(e)[:90]
        finally:
            G.turn_is_open = orig
        note('a-reading-exception-never-kills-a-live-pipe', safe is False, f'answer={safe} {why}')
    finally:
        G.WS_IDLE_BREAK_S, G.WS_IDLE_MAX_S, G.WS_SELECT_S = saved_break, saved_max, saved_sel
        G.TURN_OPEN.clear()

    bad = [c for c in checks if not c[1]]
    print('=' * 60)
    print('VERDICT MEMORIES OK' if not bad else f'VERDICT MEMORIES BROKEN ({len(bad)}): {[b[0] for b in bad]}')
    return 0 if not bad else 1


if __name__ == '__main__':
    raise SystemExit(main())
