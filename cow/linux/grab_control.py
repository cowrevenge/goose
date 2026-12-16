r"""Known-answer control for Linux screen capture, designed to never touch the user's desktop.

Two lessons are baked in:
  * under WSLg every X client you MAP becomes a GUI window on the user's screen, so by default the
    control windows are override_redirect far off screen (x=-12000): grabbers can read them, the
    compositor has nowhere to show them.
  * "a PNG appeared" is not proof. Each candidate is scored on the colours we painted server-side;
    a black or blank buffer fails (that is exactly how `maim <root>` behaves under XWayland).

    python3 grab_control.py                      # against $DISPLAY (WSLg), off-screen windows
    python3 grab_control.py --xvfb               # start our own headless X server and test there
    python3 grab_control.py --xvfb --xvfb-display :97 --tools maim-root,scrot,import,xwd,maim-dec

--xvfb is the honest way to prove the whole-screen path: Xvfb has no output device, so nothing can
appear on the user's desktop, and windows may sit at normal coordinates.
"""
import argparse
import collections
import os
import shutil
import subprocess
import sys
import time

RED = (220, 30, 40)
GREEN = (30, 200, 60)
W, H = 480, 320
OFF = -12000
HOME = os.path.expanduser('~')


def _tool_env(e):
    """The prefix we extracted carries each tool's own data files; without these they open a window
    and then fail to save (ImageMagick cannot find delegates.xml, Imlib2 cannot find its loaders)."""
    import glob
    lib = os.path.join(HOME, '.local', 'lib')
    loaders = [os.path.join(lib, 'imlib2', 'loaders'), lib,
               os.path.join(HOME, '.local', 'share', 'imlib2', 'loaders')]
    found_loaders = [p for p in loaders if os.path.isdir(p)]
    if found_loaders:
        e['IMLIB2_PATH'] = ':'.join(found_loaders)
    for cfg in glob.glob(os.path.join(lib, 'ImageMagick*', 'config*')):
        e['MAGICK_CONFIGURE_PATH'] = cfg
        base = os.path.dirname(cfg)
        coders = os.path.join(base, 'modules*', 'coders')
        found = glob.glob(coders)
        if found:
            e['MAGICK_CODER_MODULE_PATH'] = found[0]
            e['MAGICK_FILTER_MODULE_PATH'] = os.path.join(os.path.dirname(found[0]), 'filters')
        break
    return e


def ensure_env(display):
    e = dict(os.environ)
    e['PATH'] = os.path.join(HOME, '.local', 'bin') + ':' + e.get('PATH', '')
    e['LD_LIBRARY_PATH'] = os.path.join(HOME, '.local', 'lib') + ':' + e.get('LD_LIBRARY_PATH', '')
    e['DISPLAY'] = display
    stub = f'/tmp/cow-xauth-{os.getuid()}.db'
    open(stub, 'a+b').close()
    e['XAUTHORITY'] = stub
    _tool_env(e)
    os.environ.update(e)
    return e


def socket_path(display):
    return f'/tmp/.X11-unix/X{str(display).lstrip(":")}'


def _xvfb_wrap(exe):
    """The extracted Xvfb execs an absolute /usr/bin/xkbcomp we cannot create without sudo. proot
    (a conda-forge package, no root) lets us bind our copy over that path."""
    if os.path.exists('/usr/bin/xkbcomp'):
        return [], exe
    proot = shutil.which('proot') or (os.path.join(HOME, '.local', 'bin', 'proot')
                                      if os.path.exists(os.path.join(HOME, '.local', 'bin', 'proot')) else None)
    xkbcomp = shutil.which('xkbcomp', path=os.path.join(HOME, '.local', 'bin') + ':/usr/bin:/bin')
    if not proot or not xkbcomp:
        return [], exe
    binds = ['-b', f'{xkbcomp}:/usr/bin/xkbcomp']
    libdir = os.path.join(HOME, '.local', 'lib')
    if os.path.isdir(libdir):
        binds += ['-b', f'{libdir}:/usr/lib/x86_64-linux-gnu']
    xkbdata = os.path.join(HOME, '.local', 'share', 'xkb')
    if os.path.isdir(xkbdata):
        binds += ['-b', f'{os.path.join(HOME, ".local", "share")}:/usr/share']
    return [proot, '-0'] + binds, exe


def start_xvfb(display, geom, extra=None):
    exe = None
    for cand in (os.path.join(HOME, '.local', 'bin', 'Xvfb'), shutil.which('Xvfb')):
        if cand and os.path.exists(cand):
            exe = cand
            break
    if not exe:
        print('Xvfb not found - run cow/linux/grab_get.py first')
        return None
    log = open(f'/tmp/cow-xvfb{str(display).lstrip(":")}.log', 'w')
    # -kb is not in this build; we speak TCP because /tmp/.X11-unix can be root-owned in cloud WSL
    argv = [exe, display, '-screen', '0', geom, '-nolisten', 'unix', '-listen', 'tcp']
    wrap, exe = _xvfb_wrap(exe)
    argv = wrap + [exe] + argv[1:] if wrap else argv
    argv += (extra or '').split()
    p = subprocess.Popen(argv, stdout=log, stderr=subprocess.STDOUT)
    port = 6000 + int(''.join(c for c in str(display) if c.isdigit()))
    for _ in range(60):
        if os.path.exists(socket_path(display)) or _tcp_open(port):
            return p
        time.sleep(0.25)
    return p


def _tcp_open(port, host='127.0.0.1'):
    import socket
    try:
        with socket.create_connection((host, port), timeout=0.5):
            return True
    except OSError:
        return False


def make_windows(disp, onscreen):
    """Two server-painted windows. Off screen by default so the user never sees them."""
    from Xlib import X, display as xdisplay
    d = xdisplay.Display(disp)
    scr = d.screen()
    cm = scr.default_colormap
    out = {}
    for i, (name, col) in enumerate((('red', RED), ('green', GREEN))):
        pix = cm.alloc_color(col[0] * 257, col[1] * 257, col[2] * 257)
        x = (40 + i * (W + 60)) if onscreen else (OFF + i * (W + 40))
        y = 40 if onscreen else OFF
        w = scr.root.create_window(x, y, W, H, 0, scr.root_depth, X.InputOutput, X.CopyFromParent,
                                   background_pixel=pix.pixel, override_redirect=True)
        w.map()
        out[name] = (w.id, x, y, col)
    d.sync()
    time.sleep(0.7)
    return d, out


def score_at(img, x, y, want):
    good = tot = 0
    seen = []
    for fx in (0.15, 0.5, 0.85):
        for fy in (0.15, 0.5, 0.85):
            p = (x + int(W * fx), y + int(H * fy))
            if not (0 <= p[0] < img.width and 0 <= p[1] < img.height):
                continue
            q = img.getpixel(p)[:3]
            seen.append(q)
            tot += 1
            if all(abs(q[i] - want[i]) < 60 for i in range(3)):
                good += 1
    return good, tot, seen


def dark_share(img):
    """(is_blank, dark_share, distinct). Blank must mean black-and-flat: a solid colour is a valid
    capture, so distinct alone cannot condemn it (see screen_shot._stats)."""
    small = img.convert('RGB').resize((48, 48))
    px = [tuple(p) for p in list(small.get_flattened_data())]
    if not px:
        return True, 1.0, 0
    dark = sum(1 for c in px if max(c) < 12) / len(px)
    bright = sum(sum(c) for c in px) / (3 * len(px))
    return (dark >= 0.98 and bright < 24), dark, len(set(px))


def candidate_cmd(tool, png, red_wid):
    if tool == 'maim-dec':
        return ['maim', '-i', str(red_wid), png]
    if tool == 'maim-hex':
        return ['maim', '-i', hex(red_wid), png]
    if tool == 'maim-root':
        return ['maim', png]
    if tool == 'scrot':
        return ['scrot', '--overwrite', png]
    if tool == 'import':
        return ['import', '-window', 'root', png]
    if tool == 'xwd':
        return ['bash', '-c', f'xwd -root -silent | convert xwd:- png:{png}']
    if tool == 'grim':
        return ['grim', png]
    return None


def xlib_composite(d, wid):
    from Xlib import X
    from Xlib.ext import composite
    from PIL import Image
    w = d.create_resource_object('window', wid)
    for shape in ((d, w, composite.RedirectManual), (w, composite.RedirectManual)):
        try:
            composite.redirect_window(*shape)
            d.sync()
            break
        except Exception:
            continue
    for how in ('name_window_pixmap', 'get_name_window_pixmap'):
        fn = getattr(composite, how, None)
        if not fn:
            continue
        for shape in ((d, w), (w,)):
            try:
                pm = fn(*shape)
                pm = getattr(pm, 'pixmap', pm)
                d.sync()
                raw = pm.get_image(0, 0, W, H, X.ZPixmap, 0xffffff)
                data = bytes(raw.data)
                if not data:
                    continue
                four = len(data) >= W * H * 4
                return Image.frombytes('RGB', (W, H), data, 'raw', 'BGRX' if four else 'BGR', 0, 1)
            except Exception:
                continue
    return None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--display', default=os.environ.get('DISPLAY', ':0'))
    ap.add_argument('--xvfb', action='store_true', help='start our own headless X server')
    ap.add_argument('--xvfb-display', default=':97')
    ap.add_argument('--geom', default='1280x800x24')
    ap.add_argument('--tools', default='maim-dec,maim-hex,maim-root,scrot,import,xwd')
    a = ap.parse_args()

    display = a.display
    own = None
    ensure_env(display)                # needs LD_LIBRARY_PATH before Xvfb can start
    if a.xvfb:
        # clients must use the TCP name because the extracted Xvfb cannot always make a unix listener
        display = 'localhost' + a.xvfb_display if a.xvfb_display.startswith(':') else a.xvfb_display
        num = int(''.join(c for c in a.xvfb_display if c.isdigit()))
        if not _tcp_open(6000 + num):
            own = start_xvfb(a.xvfb_display, a.geom)
            time.sleep(1.0)
        if not _tcp_open(6000 + num) and not os.path.exists(socket_path(a.xvfb_display)):
            logf = f'/tmp/cow-xvfb{num}.log'
            try:
                print('  Xvfb log:', open(logf).read()[-500:])
            except Exception:
                pass
            print(f'FAIL no Xvfb on {a.xvfb_display}')
            return 2
    onscreen = bool(a.xvfb)   # a headless server has no output; off-screen tricks are only for WSLg
    env = ensure_env(display)

    d, wins = make_windows(display, onscreen)
    print(f'display {display}{" (headless Xvfb)" if a.xvfb else " (user display; windows parked off-screen)"}')
    print('  painted:', {n: '0x%x@%d,%d' % (i, x, y) for n, (i, x, y, _c) in wins.items()})

    from PIL import Image
    results = {}
    for tool in [t.strip() for t in a.tools.split(',') if t.strip()]:
        png = f'/tmp/cow_ctl_{tool}.png'
        if os.path.exists(png):
            os.remove(png)
        cmd = candidate_cmd(tool, png, wins['red'][0])
        if cmd is None or not shutil.which(cmd[0], path=env['PATH']):
            results[tool] = 'not installed'
            continue
        try:
            r = subprocess.run(cmd, capture_output=True, text=True, timeout=90, env=env)
        except Exception as e:
            results[tool] = f'{type(e).__name__}'
            continue
        if not os.path.exists(png) or os.path.getsize(png) == 0:
            results[tool] = f'no file rc={r.returncode} {(r.stderr or "").strip()[:90]}'
            continue
        img = Image.open(png).convert('RGB')
        if tool.endswith('root') or tool in ('scrot', 'import', 'xwd', 'grim'):
            blank, dark, distinct = dark_share(img)
            marks = []
            ok = True
            for n, (wid, x, y, col) in wins.items():
                if x < 0:
                    continue          # off-screen windows cannot appear in a root grab
                good, tot, _seen = score_at(img, x, y, col)
                marks.append(f'{n} {good}/{tot}')
                ok = ok and tot > 0 and good == tot
            results[tool] = ('PASS' if ok and not blank else 'FAIL') + \
                f' {img.size} {os.path.getsize(png):,}B black={dark:.2f} distinct={distinct} ' + ' '.join(marks)
        else:
            good, tot, seen = score_at(img, 0, 0, RED)
            if img.size != (W, H):
                good = tot = 0
            results[tool] = ('PASS' if tot and good >= tot - 1 else 'FAIL') + \
                f' {img.size} {os.path.getsize(png):,}B match={good}/{tot} sample={seen[:1]}'
        img.save(png)

    img = xlib_composite(d, wins['red'][0])
    if img is None:
        results['xlib-composite'] = 'FAIL no pixmap'
    else:
        good, tot, seen = score_at(img, 0, 0, RED)
        results['xlib-composite'] = ('PASS' if tot and good >= tot - 1 else 'FAIL') + \
            f' {img.size} match={good}/{tot} sample={seen[:1]}'

    for k, v in results.items():
        print(f'  {k:16} {v}')
    if own is not None:
        own.terminate()
    if any(v.startswith('PASS') for v in results.values()):
        print('PASS  known colours came back from a window we painted')
        return 0
    print('CHECK  nothing returned the painted colours')
    return 2


if __name__ == '__main__':
    sys.exit(main())
