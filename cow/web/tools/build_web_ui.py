"""Build Goose Desktop's own renderer for the browser and stage it for backend.py.

  python build_web_ui.py            # build + copy to cow/web/ui/desktop-dist
  python build_web_ui.py --dev      # vite dev server on :5273 (for iterating, prints the URL)

Run detached under start_cmd.py so the child owns its log (a vite build of this size takes minutes and
the shell tool caps at ~300s).
"""
import json
import os
import re
import shutil
import subprocess
import sys

REPO = r'C:\goose-src'
DESKTOP = os.path.join(REPO, 'ui', 'desktop')
# vite.web.config.mts writes straight into the tree backend.py serves (--ui /opt/goose-web/ui), so the
# build IS the staging step; we only verify it and drop a provenance file next to it.
STAGE = os.path.join(REPO, 'cow', 'web', 'ui', 'desktop-dist')


def run(cmd, cwd, timeout=1500):
    print('+', ' '.join(cmd), flush=True)
    # shell=True because pnpm on Windows is pnpm.CMD and subprocess does not resolve .cmd shims -
    # without this the build "fails" in 0s with no output at all.
    p = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, errors='replace',
                       timeout=timeout, shell=True)
    out = (p.stdout or '') + '\n' + (p.stderr or '')
    print(out[-6000:], flush=True)
    return p.returncode, out


def main():
    dev = '--dev' in sys.argv
    if dev:
        run(['pnpm', 'exec', 'vite', '--config', 'vite.web.config.mts', '--port', '5273'], DESKTOP, timeout=60)
        return

    rc, out = run(['pnpm', 'run', 'build:web'], DESKTOP)
    # 'error TS' / 'Could not resolve' are the two ways this fails; name them instead of dying silently
    errs = [l for l in out.splitlines() if re.search(r'error|Could not resolve|Unexpected|failed', l, re.I)]
    if rc != 0:
        print(f'\nBUILD FAILED rc={rc}; first 25 error lines:')
        for l in errs[:25]:
            print('  ', l[:200])
        sys.exit(rc)

    if not os.path.isdir(STAGE):
        print('FATAL: build claimed success but', STAGE, 'is missing'); sys.exit(4)
    files = [os.path.join(dp, f) for dp, _, fn in os.walk(STAGE) for f in fn]
    html = [f for f in files if f.endswith('.html')]
    if not html:
        print('FATAL: no html in the build output'); sys.exit(5)
    print(f'\nstaged {len(files)} file(s) in {STAGE}')
    print('index:', os.path.relpath(html[0], STAGE))
    with open(os.path.join(STAGE, 'BUILD_INFO.json'), 'w', encoding='utf-8') as fh:
        json.dump({'builtFrom': DESKTOP, 'entry': os.path.basename(html[0]), 'files': len(files)}, fh, indent=2)
    print('VERDICT WEB BUILD OK')


if __name__ == '__main__':
    main()
