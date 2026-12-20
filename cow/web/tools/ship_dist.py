"""Ship the Goose Desktop browser build (cow/web/ui/desktop-dist) to the GUI box.

It is a build artifact (not in git), so ship_box.py's `git archive` cannot carry it. This tars the
working-tree directory into the checkout on the box, where install.sh stages it into /opt/goose-web and
sets GOOSE_WEB_UI - so the box ends up with the code and the UI from one install run.
"""
import os
import re
import subprocess
import sys
import tarfile
import tempfile

BOX = 'opsadmin@10.0.0.93'
REPO = r'C:\goose-src'
DIST = os.path.join(REPO, 'cow', 'web', 'ui', 'desktop-dist')
DEST_TREE = 'goose-webui/cow/web/ui'


def run(cmd, timeout=240):
    print('+', ' '.join(str(c)[:70] for c in cmd[:5]), flush=True)
    p = subprocess.run(cmd, capture_output=True, text=True, errors='replace', timeout=timeout)
    if p.stdout:
        print(p.stdout.rstrip()[-2500:], flush=True)
    if p.returncode != 0 and p.stderr:
        print('STDERR:', p.stderr.rstrip()[-1200:], flush=True)
    return p


def main():
    if not os.path.isdir(DIST):
        sys.exit(f'FATAL: {DIST} missing - run python cow/web/build_web_ui.py first')
    files = [os.path.join(dp, f) for dp, _, fn in os.walk(DIST) for f in fn]
    size = sum(os.path.getsize(f) for f in files)
    print(f'dist: {len(files)} files, {size/1e6:.1f} MB')
    if not any(f.endswith('index-web.html') for f in files):
        sys.exit('FATAL: index-web.html missing from the dist - the build is wrong')

    tmp = os.path.join(tempfile.gettempdir(), 'desktop-dist.tar')
    with tarfile.open(tmp, 'w') as tf:
        for f in files:
            tf.add(f, arcname=os.path.relpath(f, os.path.dirname(DIST)).replace('\\', '/'))

    run(['ssh', '-o', 'BatchMode=yes', BOX, f'mkdir -p ~/{DEST_TREE} && rm -rf ~/{DEST_TREE}/desktop-dist'])
    r = run(['scp', '-o', 'BatchMode=yes', '-q', tmp, f'{BOX}:{DEST_TREE}/desktop-dist.tar'])
    if r.returncode != 0:
        sys.exit(3)
    run(['ssh', '-o', 'BatchMode=yes', BOX,
         f'cd ~/{DEST_TREE} && tar -xf desktop-dist.tar && rm desktop-dist.tar && '
         'ls desktop-dist | head -5 && echo COUNT=$(find desktop-dist -type f | wc -l)'])
    # The staging tree is not what the browser loads. Copy it into the served location and then compare the
    # SERVED index against the local build - a 'VERDICT OK' that only proves the upload is how a stale deploy
    # masquerades as a shipped one (measured: two probe runs lost to exactly that).
    run(['ssh', '-o', 'BatchMode=yes', BOX,
         f'sudo mkdir -p /opt/goose-web/ui && sudo cp -a ~/{DEST_TREE}/desktop-dist /opt/goose-web/ui/'])
    served = run(['ssh', '-o', 'BatchMode=yes', BOX,
                  'grep -oE "(index-web|App)-[A-Za-z0-9_-]+\\.js" /opt/goose-web/ui/desktop-dist/index-web.html '
                  '| sort | uniq']).stdout
    local_index = os.path.join(DIST, 'index-web.html')
    with open(local_index, encoding='utf-8', errors='replace') as fh:
        local = sorted(set(re.findall(r'(?:index-web|App)-[A-Za-z0-9_-]+\.js', fh.read())))
    served_names = sorted({ln.strip() for ln in served.splitlines() if ln.strip()})
    if not local:
        sys.exit('FATAL: the LOCAL index-web.html references no built assets - nothing to compare')
    if served_names != local:
        print('served: %s' % served_names)
        print('local : %s' % local)
        sys.exit('VERDICT DIST BROKEN: the browser is still loading the previous bundle')
    print('served bundle matches the build: %s' % ', '.join(served_names))
    print('VERDICT DIST ON BOX OK')


if __name__ == '__main__':
    main()
