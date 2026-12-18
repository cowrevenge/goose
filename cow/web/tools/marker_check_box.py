"""Is the folder a browser chat leaves behind marked? That decides who owns the delete bug.

My two-folder fix removes (a) what the index names, (b) what a MARKER inside a folder claims, and (c) the
predictable chats/<sid>. The browser arm still sees a leftover at homes/<user>/chats/chat-.../ so either
the gateway allocated that folder and never wrote a marker in it (its bind happens when the reply
arrives), or the index entry is keyed differently. Ask the box which it is, in one command.
"""
import subprocess
import sys

BOX = 'opsadmin@10.0.0.93'
USER = 'staff01'
for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding='utf-8', errors='replace')
    except Exception:
        pass


def sh(cmd):
    p = subprocess.run(['ssh', '-o', 'BatchMode=yes', BOX, cmd], capture_output=True,
                       text=True, encoding='utf-8', errors='replace', timeout=150)
    return ((p.stdout or '') + (p.stderr or '')).strip()


needle = sys.argv[1] if len(sys.argv) > 1 else 'chatfilesB'
# WILDCARDS ON BOTH SIDES. The stored name inside a chat folder is prefixed with the folder's own
# timestamp ('20261218-110000-chatfilesB-1797589940.txt'), so `-name "chatfilesB*"` matches NOTHING and
# this probe reported '(none)' for a file the browser arm could see. A find that cannot find is how a
# real leftover got declared gone; the upload side does NOT prefix, which is why the two trees disagree.
print('--- folders holding a leftover', needle)
print(sh(f'sudo find /srv/goose-web/homes/{USER}/chats -name "*{needle}*" -printf "%h|%f\n" | head -5')
     or '(none)')
print('--- and under uploads/ (an upload before a chat exists stays there by design)')
print(sh(f'sudo find /srv/goose-web/homes/{USER}/uploads -name "*{needle}*" -printf "%h|%f\n" | head -5')
     or '(none)')
print('--- do those folders carry a marker?')
print(sh(f'sudo find /srv/goose-web/homes/{USER}/chats -maxdepth 2 -name .goose-web-chat.json '
         f'-newermt "-2 hours" -printf "%h :: %p\n" | tail -5') or '(no markers in the last 2 hours)')
print('--- what the marker says (last one)')
print(sh(f'sudo sh -c "tail -1 <(ls -t /srv/goose-web/homes/{USER}/chats/*/.goose-web-chat.json '
         f'2>/dev/null)" ') or '(none)')
print('--- for each leftover: is it inside a folder, and does THAT folder carry a marker naming our session?')
leftovers = sh(f'sudo find /srv/goose-web/homes/{USER}/chats -name "*{needle}*" -printf "%h\\n" | sort -u | head -3')
for d in [x.strip() for x in leftovers.splitlines() if x.strip()]:
    print(f'  folder {d}')
    print('    ls:', sh(f'sudo ls -1 "{d}" | head -8').replace('\n', ' | ') or '(empty)')
    mk = sh(f'sudo cat "{d}/.goose-web-chat.json" 2>/dev/null')
    print('    marker:', mk.replace('\n', ' ') or '(NO MARKER - so a delete keyed on index/marker misses it)')
print('--- gateway allocation log (its own view of which folder is whose)')
print(sh('curl -s http://127.0.0.1:3281/gateway/debug-chats | head -c 700') or '(no endpoint)')
print('--- backend index for this user')
print(sh(f'sudo cat /srv/goose-web/homes/{USER}/{ "chats/.goose-web-chats.json" } 2>/dev/null | head -c 700')
     or '(no index file)')
