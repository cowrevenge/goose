"""Push goose-webui and prove the remote has it: print MATCH=True only when ls-remote == HEAD.

Why a file: an inline PowerShell one-liner with $vars and quotes has burned this session twice, and the
rule is 'push everything and verify'.
"""
import subprocess
import sys

REPO = r'C:\goose-src'
BRANCH = 'goose-webui'


def git(*args):
    p = subprocess.run(['git', '-C', REPO, *args], capture_output=True, text=True)
    if p.returncode != 0:
        print(f'git {" ".join(args)} failed: {p.stderr.strip()[:400]}')
        sys.exit(1)
    return p.stdout.strip()


def main():
    local = git('rev-parse', 'HEAD')
    print('local HEAD  :', local)
    print('status      :', git('status', '--porcelain').count('\n') + 1, 'dirty path(s)')
    out = subprocess.run(['git', '-C', REPO, 'push', 'origin', BRANCH],
                         capture_output=True, text=True)
    print('push rc     :', out.returncode)
    print((out.stderr or out.stdout).strip()[-400:])
    remote_line = git('ls-remote', 'origin', BRANCH)
    remote = remote_line.split()[0] if remote_line else ''
    print('remote HEAD :', remote)
    print('MATCH=%s' % (remote == local))
    return 0 if remote == local else 1


if __name__ == '__main__':
    sys.exit(main())
