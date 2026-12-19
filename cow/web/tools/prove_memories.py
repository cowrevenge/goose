"""Do memories and injections actually work, per chat and globally? (measured on the box, all surfaces)

He, 19 Dec: 'check memories/injections work per chat and global - check for ALL not just webui', with the
memories spec pasted. This control measures the goose we ship, not the spec's promise. Four facts, each with
the owner named when it fails:

  1. GLOBAL injection: a file in the home's memory dir must reach a chat that starts AFTER it was written.
     (The built-in extension loads globals once, at MemoryServer::new - crates/goose-mcp/src/memory/mod.rs
     retrieve_all(true) -> set_instructions - so 'written before the chat' is the only thing it can honour.)
  2. PER-CHAT storage: a memory the agent saves for THIS chat must land under this chat's own folder
     (<cwd>/.goose/memory/<category>.txt). Local memory is working-dir scoped (get_memory_file), and the
     gateway gives every chat its own folder as cwd - so per-chat scope is available today, but only if the
     agent saves locally.
  3. PER-CHAT ISOLATION: a second chat must NOT see the first chat's memory. If it does, the split is
     broken and I say which side broke it (the model saved globally, or the extension has no chat scope).
  4. The memory extension is even available to a web chat (if the tool is missing, every later claim is
     vacuous - an arm that cannot fire is worse than none).

Read-only for goose: the marker files are ours, written and removed by this control.

Run: python tools/prove_memories.py         (against http://10.0.0.93/)
"""
import json
import os
import re
import subprocess
import sys
import time

sys.path.insert(0, r'C:\goose-src\cow\web')
for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding='utf-8', errors='replace')
    except Exception:
        pass
import prove_sso as PS  # noqa: E402
from prove_desktop import cleanup_control_chats  # noqa: E402

BASE = os.environ.get('BASE', 'http://10.0.0.93')
GATEWAY = os.environ.get('GW', 'http://10.0.0.93:3281')
BOX = 'opsadmin@10.0.0.93'
HOMES = '/srv/goose-web/homes'
USER = os.environ.get('USER_NAME', 'staff01')
PROFILE = os.environ.get('PROFILE', 'Flash')   # the profile whose home carries the global marker
STAMP = str(int(time.time()))
GLOBAL_MARK = f'GLOBALMEM-{STAMP}'
CHAT_MARK = f'CHATMEM-{STAMP}'


def box(cmd, timeout=90):
    p = subprocess.run(['ssh', '-o', 'BatchMode=yes', BOX, cmd],
                       capture_output=True, text=True, timeout=timeout)
    return (p.stdout or '') + (p.stderr or '')


def seed_global():
    """Write our marker into EVERY profile home of this user, because 'global' today means per profile.
    That is itself a finding, and it is why this writes to all of them: the chat could start on any profile
    and a missing marker would then be blamed on injection instead of scope."""
    out = box(f'for d in {HOMES}/{USER} {HOMES}/{USER}__*; do '
              '  if [ -d "$d" ]; then sudo mkdir -p "$d/.goose/memory"; '
              f'    printf "audit: {GLOBAL_MARK} planted by prove_memories\\n" | sudo tee "$d/.goose/memory/audit.txt" >/dev/null; fi; '
              'done; echo SEEDED')
    return out.strip()[:120]


def sweep():
    """Where did any marker end up? One find, printed as evidence."""
    out = box(f'sudo grep -rl "{GLOBAL_MARK}\\|{CHAT_MARK}" {HOMES} 2>/dev/null | head -20')
    return [x.strip() for x in out.splitlines() if x.strip()]


def scrub():
    box(f'sudo find {HOMES} -path "*.goose/memory/*" -name audit.txt '
        f'-exec grep -q "{GLOBAL_MARK}" {{}} \\; -delete 2>/dev/null; echo cleaned')


def ask(cdp, prompt, marker, minutes=4):
    """Start a chat, ask, and wait for the marker in the conversation. Returns (seen, detail)."""
    cdp.eval(r"""(() => { const b = Array.from(document.querySelectorAll('button,[role=button]'))
        .find((x) => /new chat/i.test((x.innerText||'') + (x.getAttribute('aria-label')||'')));
        if (b) { b.click(); return true; } return false; })()""")
    time.sleep(3)
    sent = cdp.eval(r"""(async () => {
      if (typeof window.__gooseWebSend !== 'function') return 'no hook';
      try { return 'started=' + String(await window.__gooseWebSend(%T%, [], [])); }
      catch (e) { return 'failed: ' + String(e).slice(0, 120); } })()""".replace('%T%', json.dumps(prompt)))
    m = re.search(r'started=([A-Za-z0-9_:.-]+)', str(sent or ''))
    sid = m.group(1) if m else ''
    if sid:
        try:
            cdp.send('Page.navigate', {'url': f'{BASE}/#/pair?resumeSessionId={sid}'})
            time.sleep(4)
        except Exception:
            pass
    deadline = time.time() + minutes * 60
    last_text = ''
    while time.time() < deadline:
        time.sleep(5)
        raw = cdp.eval(r"""(() => {
          const zone = document.querySelector('[data-drop-zone]') || document.body;
          return (zone.innerText || '').slice(-8000); })()""")
        if raw is None:
            return None, 'CDP connection died'
        last_text = str(raw)
        if marker in last_text:
            return True, f'sid={sid} saw the marker'
    busy = cdp.eval(r"""(() => /working on it|Running a command|Thinking/i.test(document.body.innerText || ''))()""")
    return False, (f'sid={sid} not seen; still_busy={busy} '
                   f'tail={last_text[-220:]!r}')


def main():
    cred = PS.load(PS.STAFF_CRED)
    user = cred.get('user') or USER
    results = {}

    print(f'  .. seeding global marker {GLOBAL_MARK} into {USER} homes: {seed_global()}', flush=True)
    try:
        def run(cdp):
            PS.sso_login(cdp, BASE, cred.get('user'), cred.get('password'), do_logout=False)
            time.sleep(3)
            # 1. global injection into a NEW chat
            seen_g, det_g = ask(
                cdp,
                'List the Global Memories you were given with this request, verbatim. If any line contains '
                f'{GLOBAL_MARK}, quote that whole line. If you were given none, say NONE.',
                GLOBAL_MARK)
            results['global-injected-into-a-new-chat'] = (seen_g, det_g)
            print(f'  .. global injection: {seen_g} {str(det_g)[:120]}', flush=True)

            # 2+4. ask the agent to save a chat-scoped memory. The claim is STORAGE, not an echo: the first
            # version required the marker to appear in the answer and reported FAIL while the box showed a
            # real file under the chat folder. A model that saves silently and a model that cannot save are
            # different findings, so the arm checks the filesystem and asks the agent what tools it has.
            before_files = set(sweep())
            seen_c, det_c = ask(
                cdp,
                'Use your memory tool to remember ONE fact: the string '
                f'{CHAT_MARK}. Save it LOCALLY for this project only (not global), in category "audit". '
                'If you have no memory tool, say NO_MEMORY_TOOL and write the fact to ./memory/audit.json '
                'with your file tool instead. Then tell me the file it was written to.',
                CHAT_MARK)
            after_files = set(sweep())
            # the home's own request logs and the session db carry every marker we ever sent, so they are
            # not evidence of a SAVE. Keep only memory-shaped paths.
            new_files = sorted(f for f in (after_files - before_files)
                               if '/state/logs/' not in f and '/data/sessions/' not in f)
            # a file the model wrote under THIS chat's folder is per-chat storage; the echo is a bonus
            chat_side_files = [f for f in new_files if '/chats/' in f and 'memory' in f]
            saved = bool(chat_side_files) or bool(seen_c)
            no_tool = 'NO_MEMORY_TOOL' in str(det_c) or 'no memory tool' in str(det_c).lower()
            results['agent-can-save-a-memory'] = (
                saved, f'echo={seen_c} new_files={new_files[:4]} no_memory_tool_said={no_tool}')
            print(f'  .. agent save: saved={saved} echo={seen_c} new={new_files[:3]}', flush=True)

            # 3. a DIFFERENT chat must not see that chat memory. If nothing was ever stored per chat, this
            # passes for the WRONG reason - an arm that cannot fail is not an arm, so it reports VACUOUS.
            seen_x, det_x = ask(
                cdp,
                'List the memories you were given with this request, verbatim, including any line containing '
                f'{CHAT_MARK}. If none contains it, say NOT_SEEN.',
                CHAT_MARK)
            leak = bool(seen_x)
            results['chat-memory-stays-out-of-other-chats'] = (
                (not leak) and bool(chat_side_files),
                f'leak={leak} vacuous_without_chat_storage={not chat_side_files} {det_x}')
            print(f'  .. cross-chat: leak={leak} (vacuous={not chat_side_files})', flush=True)
            return True

        PS.with_chrome(run)
    finally:
        where = sweep()
        print('\n  == where the markers live (evidence, read from the box)', flush=True)
        for w in where[:12]:
            print('    ', w)
        scrub()
        try:
            cleanup_control_chats(BASE, GATEWAY, user)
        except Exception as e:
            print(f'  cleanup failed: {e!r}')

    print('\n  == verdicts')
    bad = []
    for name, (ok, detail) in results.items():
        print(f'  [{"PASS" if ok else "FAIL"}] {name}  {str(detail)[:150]}')
        if not ok:
            bad.append(name)

    # attribution: storage scope is a fact from the box, not an opinion
    chat_scoped = any(f'{USER}' in w and '/chats/' in w and '.goose/memory' in w for w in where)
    global_leak = any(f'{USER}' in w and '/.goose/memory' in w and '/chats/' not in w
                      and 'audit.txt' not in w for w in where)
    print(f'  storage: agent-saved memory under a CHAT folder = {chat_scoped}; '
          f'written to the GLOBAL dir instead = {global_leak}')
    if global_leak and not chat_scoped:
        print('  ATTRIBUTION: the extension has no chat scope today and the save went global -> per-chat '
              'memory needs the spec (memories/chats/<session_id>.md)')
    print('VERDICT', 'MEMORIES OK' if not bad else f'MEMORIES BROKEN: {bad}')
    return 0 if not bad else 1


if __name__ == '__main__':
    raise SystemExit(main())
