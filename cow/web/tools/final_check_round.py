r"""Housekeeping after the per-chat/delete round: clean up MY processes, then verify the box state.

Standing rule on this desktop: nothing of mine may be left running, and a verification that trusts the
service without asking it is not a verification. So: kill the local WSL stack I started (web_up.sh down),
kill any headless chrome I left behind (never the two C:\Strata image-server pythons, never his goose),
then ask the box: services active, healthz, the UI served, and the gateway's chat-folder switch on.
"""
import json
import subprocess
import sys
import urllib.request

CREATE_NO_WINDOW = 0x08000000
BOX = 'http://10.0.0.93'


def run(args, timeout=90):
    try:
        p = subprocess.run(args, capture_output=True, text=True, timeout=timeout,
                           creationflags=CREATE_NO_WINDOW)
        return (p.stdout or '') + (p.stderr or '')
    except Exception as e:
        return f'ERR {e!r}'[:200]


def get(url, headers=None):
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers=headers or {}), timeout=20) as r:
            return r.status, r.read()[:400]
    except Exception as e:
        return 'ERR', repr(e)[:160]


def main():
    print('--- stop my WSL stack')
    print(run(['wsl', 'bash', '-lc', 'cd ~/cowweb 2>/dev/null; cd /mnt/c/goose-src/cow/web 2>/dev/null && '
                                     'bash web_up.sh down 2>&1 | tail -4'])[-400:])
    print('--- my leftover headless chrome')
    out = run(['powershell', '-NoProfile', '-Command',
               "Get-Process chrome -ErrorAction SilentlyContinue | Where-Object { $_.StartTime -gt "
               "(Get-Date).AddHours(-2) } | Select-Object -First 3 Id,StartTime | Out-String"])
    print(out.strip()[:300] or '   (none)')
    print('--- box')
    print('healthz        ', get(BOX + '/healthz'))
    st, body = get(BOX + '/')
    print('ui served      ', st, b'desktop-dist' in body or b'goose' in body.lower() or b'<!doctype' in body.lower())
    st, body = get(BOX + '/api/web-config', {'X-Auth-Request-User': 'staff01'})
    print('web-config     ', st, body[:120])
    st, body = get(BOX + ':3281/gateway/debug-chats')
    try:
        d = json.loads(body)
        print('chat folders on', d.get('on'), 'allocations', len(d.get('allocations') or []))
    except Exception:
        print('chat folders   ', st, body[:120])
    st, body = get(BOX + '/api/sessions', {'X-Auth-Request-User': 'staff01'})
    try:
        n = len(json.loads(body or b'{}').get('sessions') or [])
    except Exception:
        n = '?'
    print('our sessions   ', st, n, '(browser-created chats are not ours to list; the panel scopes by folder)')
    st, body = get(BOX + '/api/files', {'X-Auth-Request-User': 'staff01'})
    try:
        f = json.loads(body or b'{}').get('files') or []
        dirs = sorted({r.get('dir') for r in f})[:4]
        print('user files     ', st, len(f), 'sample dirs', dirs)
    except Exception:
        print('user files     ', st, body[:120])
    return 0


if __name__ == '__main__':
    sys.exit(main())
