#!/usr/bin/env python3
r"""Get real screen-capture binaries into WSL with NO root.

`apt-get download` works as a normal user, and `dpkg-deb -x` extracts anywhere, so we can install
grim (Wayland) / maim / scrot / xdotool (X11) into a private prefix and put them on PATH - no sudo,
no apt install, nothing of the distro's overwritten. Dependencies are resolved by reading each
.deb's own Depends field and recursing, which is what apt would do for us if we were root.

    python3 grab_get.py                 # install into $HOME/.local (bin/ + lib/)
    python3 grab_get.py --prefix DIR    # somewhere else
    python3 grab_get.py --check         # just report what is usable now
"""
import argparse
import gzip
import os
import re
import shutil
import subprocess
import sys

SEED = ['grim', 'maim', 'scrot', 'xdotool', 'x11-utils', 'imagemagick', 'imagemagick-6.q16',
        'libimlib2', 'xvfb', 'xkbcomp', 'xkb-data', 'libxfont2', 'xserver-common',
        'proot', 'libtalloc2']
# -dev/debug/python packages are noise for a runtime prefix and pull big trees
SKIP = re.compile(r'(-dev|-dbg|-dbgsym|^lib.*-dev$|^python3-)')
DEP = re.compile(r'^([a-z0-9][a-z0-9+.\-]*)')


def sh(argv, cwd=None):
    return subprocess.run(argv, cwd=cwd, capture_output=True, text=True)


def depends(deb):
    r = sh(['dpkg-deb', '-f', deb, 'Depends'])
    out = []
    if r.returncode != 0:
        return out
    for part in r.stdout.replace('\n', ',').split(','):
        part = part.strip()
        if not part:
            continue
        m = DEP.match(part)
        if m:
            out.append(m.group(1))
    return out


def find_deb(workdir, name):
    """apt-get download saves <name>_<version>_<arch>.deb, not <name>.deb."""
    for f in sorted(os.listdir(workdir)):
        if f.endswith('.deb') and (f == name + '.deb' or f.startswith(name + '_')):
            return os.path.join(workdir, f)
    return None


MIRROR = os.environ.get('COW_APT_MIRROR', 'http://archive.ubuntu.com/ubuntu')
SUITES = [os.environ.get('COW_APT_SUITE', 'noble'), 'noble-updates']
COMPONENTS = ['main', 'universe']
INDEX_DIR = '/tmp/cow-apt-index'


def _index():
    """apt's local lists are root-owned and may be stale, which makes `apt-get download` 404. So we
    pull the archive's own Packages.gz (a plain http fetch, no sudo) and use it as the index."""
    cache = {}
    os.makedirs(INDEX_DIR, exist_ok=True)
    for suite in SUITES:
        for comp in COMPONENTS:
            rel = f'dists/{suite}/{comp}/binary-amd64/Packages.gz'
            local = os.path.join(INDEX_DIR, f'{suite}-{comp}.Packages.gz')
            if not os.path.exists(local):
                r = sh(['curl', '-fsSL', '--max-time', '180', '-o', local, f'{MIRROR}/{rel}'])
                if r.returncode != 0:
                    print(f'  index fetch failed: {rel}')
                    continue
            try:
                with gzip.open(local, 'rt', encoding='utf-8', errors='replace') as fh:
                    name = fname = None
                    for line in fh:
                        if line == '\n':
                            if name and fname:
                                cache.setdefault(name, fname)
                            name = fname = None
                            continue
                        if line.startswith('Package: '):
                            name = line[9:].strip()
                        elif line.startswith('Filename: '):
                            fname = line[10:].strip()
                    if name and fname:
                        cache.setdefault(name, fname)
            except Exception as e:
                print(f'  index parse failed for {local}: {type(e).__name__}')
    return cache


def _download(name, workdir, index):
    deb = find_deb(workdir, name)
    if deb:
        return deb
    sh(['apt-get', 'download', name], cwd=workdir)
    deb = find_deb(workdir, name)
    if deb:
        return deb
    rel = index.get(name)
    if not rel:
        return None
    target = os.path.join(workdir, f'{name}.deb')
    r = sh(['curl', '-fsSL', '--max-time', '300', '-o', target, f'{MIRROR}/{rel}'])
    if r.returncode == 0 and os.path.getsize(target) > 1000:
        return target
    if os.path.exists(target):
        os.remove(target)
    return None


def _names(name):
    """Ubuntu 24.04 renamed the time_t transition packages; try the sane name and its t64 alias."""
    out = [name]
    if name.endswith('t64'):
        out.append(name[:-4])
    else:
        out.append(name + 't64')
    return out


def resolve(pkgs, workdir, seen, depth=0, index=None):
    """BFS the Depends tree, downloading each .deb once. Missing packages are just skipped."""
    index = index if index is not None else _index()
    queue = [(p, 'seed') for p in pkgs]
    failed = []
    while queue:
        name, why = queue.pop(0)
        if name in seen or SKIP.match(name):
            continue
        seen.add(name)
        deb = None
        for cand in _names(name):
            deb = _download(cand, workdir, index)
            if deb:
                break
        if deb is None:
            failed.append(name)
            continue
        for d in depends(deb):
            if d not in seen:
                queue.append((d, name))
    if failed:
        print(f'  (not downloadable: {", ".join(sorted(failed)[:8])}'
              f'{" ..." if len(failed) > 8 else ""})')
    return seen


def extract(workdir, prefix):
    """dpkg-deb -x every downloaded .deb into one private prefix."""
    os.makedirs(os.path.join(prefix, 'bin'), exist_ok=True)
    os.makedirs(os.path.join(prefix, 'lib'), exist_ok=True)
    for f in sorted(os.listdir(workdir)):
        if not f.endswith('.deb'):
            continue
        stage = os.path.join(workdir, 'x_' + f[:-4])
        shutil.rmtree(stage, ignore_errors=True)
        r = sh(['dpkg-deb', '-x', os.path.join(workdir, f), stage])
        if r.returncode != 0:
            continue
        for sub, dest in (('usr/bin', 'bin'), ('usr/sbin', 'bin'), ('bin', 'bin'),
                          ('usr/lib/x86_64-linux-gnu', 'lib'), ('lib/x86_64-linux-gnu', 'lib'),
                          ('usr/share/X11/xkb', 'share/X11/xkb'),
                          ('usr/share/imlib2', 'share/imlib2')):
            src = os.path.join(stage, sub)
            if not os.path.isdir(src):
                continue
            # keep the directory shape: Imlib2 loads loaders/png.so and ImageMagick reads
            # ImageMagick-<ver>/config-*/delegates.xml by relative path, so a flat copy is useless
            dest_dir = os.path.join(prefix, dest)
            try:
                shutil.copytree(src, dest_dir, dirs_exist_ok=True, symlinks=True)
            except Exception:
                for root, _dirs, files in os.walk(src):
                    for fn in files:
                        try:
                            shutil.copy2(os.path.join(root, fn), os.path.join(dest_dir, fn))
                        except (OSError, shutil.SameFileError):
                            pass
    return prefix


def _aliases(prefix):
    """Ubuntu ships `import-im6.q16` / `convert-im6.q16` and wires the plain names through
    alternatives, which dpkg-deb -x does not replay. Make the names our tools ask for."""
    bindir = os.path.join(prefix, 'bin')
    made = []
    if not os.path.isdir(bindir):
        return made
    for f in sorted(os.listdir(bindir)):
        base = f.replace('-im6.q16', '').replace('-im6', '')
        if base == f or f.startswith('.'):
            continue
        target = os.path.join(bindir, base)
        if not os.path.exists(target):
            shutil.copy2(os.path.join(bindir, f), target)
            made.append(base)
    if made:
        print(f'  aliased: {", ".join(sorted(set(made)))}')
    return made


def usable(prefix):
    """Report each candidate and whether it actually starts (ldd-complete)."""
    report = []
    for tool in ('grim', 'maim', 'scrot', 'import', 'xdotool'):
        path = shutil.which(tool, path=os.path.join(prefix, 'bin') + ':' + os.environ.get('PATH', ''))
        if not path:
            report.append((tool, 'absent', ''))
            continue
        r = sh(['ldd', path])
        missing = sorted({m.strip().split()[0] for m in r.stdout.splitlines() if 'not found' in m}) \
            if r.returncode == 0 else []
        if missing:
            report.append((tool, 'missing-libs', ', '.join(missing[:4])))
            continue
        v = sh([path, '--version'])
        report.append((tool, 'ok', (v.stdout or v.stderr or '').strip().splitlines()[:1]))
    return report


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--prefix', default=os.path.expanduser('~/.local'))
    ap.add_argument('--workdir', default='/tmp/cow-grab-pkgs')
    ap.add_argument('--check', action='store_true')
    a = ap.parse_args()
    os.makedirs(a.workdir, exist_ok=True)

    if not a.check:
        seen = set()
        index = _index()
        got = resolve(SEED, a.workdir, seen, index=index)
        print(f'resolved {len(got)} candidate packages '
              f'({sum(1 for f in os.listdir(a.workdir) if f.endswith(".deb"))} .deb downloaded)')
        extract(a.workdir, a.prefix)
        _aliases(a.prefix)

    env = dict(os.environ)
    env['PATH'] = os.path.join(a.prefix, 'bin') + ':' + env.get('PATH', '')
    env['LD_LIBRARY_PATH'] = os.path.join(a.prefix, 'lib') + ':' + env.get('LD_LIBRARY_PATH', '')
    os.environ.update(env)
    print(f'prefix {a.prefix} (bin + lib on PATH/LD_LIBRARY_PATH)')
    for tool, state, extra in usable(a.prefix):
        print(f'  {tool:9} {state:12} {extra}')
    return 0


if __name__ == '__main__':
    sys.exit(main())
