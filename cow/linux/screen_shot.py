#!/usr/bin/env python3
r"""Screen capture on Linux without root - the gap WSLg leaves us in.

What the measurement on this box (WSL2 + WSLg: Weston + XWayland) says, and what this tool does
about it:

  * `maim <out>` / `maim -i <winid> <out>`      works, and gives EXACT pixels - but maim 5.7.4 only
                                                parses a DECIMAL window id (pass 0x.. to it and X
                                                answers BadWindow, which is what fooled us first).
  * `grim` (Wayland)                             needs wlr-screencopy-unstable-v1; WSLg's weston does
                                                not advertise it, so grim fails here on a normal
                                                Ubuntu 24.04 build.
  * `scrot`                                      needs libImlib2.so.1, absent in a cloud WSL image.
  * XGetImage on the ROOT window                 raises BadMatch under XWayland (a compositor owns
                                                the pixels) - that is why a naive python-xlib root
                                                grab looked broken.
  * XComposite NameWindowPixmap per window        the documented answer to the BadMatch above.

So: prefer the real tools (install them without sudo with cow/linux/grab_get.py - apt-get download +
dpkg-deb -x into ~/.local), and fall back to python-xlib + Pillow, which are pip installs.

    python3 screen_shot.py                        # /tmp/screen.png
    python3 screen_shot.py shot.png --window 0x1e # one window (id may be hex or decimal)
    python3 screen_shot.py --list                 # windows on the screen
    python3 screen_shot.py --selftest             # paint off-screen known colours, grab them back

Nothing here ever maps a window on the user's desktop except the capture itself: the self-test parks
its windows at x=-12000 so WSLg has nowhere to show them.
"""
import argparse
import os
import shutil
import subprocess
import sys
import time

HOME = os.path.expanduser('~')
PREFIX_BIN = os.path.join(HOME, '.local', 'bin')
PREFIX_LIB = os.path.join(HOME, '.local', 'lib')
OFF = -12000
RED = (220, 30, 40)
GREEN = (30, 200, 60)
TEST_W, TEST_H = 480, 320


def _private_prefix():
    """grab_get.py installs real tools here without sudo; make sure we can see them - and point them
    at the data files they need (Imlib2 loaders, ImageMagick delegates) or they grab and then fail."""
    import glob
    e = dict(os.environ)
    e['PATH'] = PREFIX_BIN + ':' + e.get('PATH', '')
    e['LD_LIBRARY_PATH'] = PREFIX_LIB + ':' + e.get('LD_LIBRARY_PATH', '')
    loaders = [os.path.join(PREFIX_LIB, 'imlib2', 'loaders'), PREFIX_LIB,
               os.path.join(HOME, '.local', 'share', 'imlib2', 'loaders')]
    have = [p for p in loaders if os.path.isdir(p)]
    if have:
        e['IMLIB2_PATH'] = ':'.join(have)
    for cfg in glob.glob(os.path.join(PREFIX_LIB, 'ImageMagick*', 'config*')):
        e['MAGICK_CONFIGURE_PATH'] = cfg
        base = os.path.dirname(cfg)
        found = glob.glob(os.path.join(base, 'modules*', 'coders'))
        if found:
            e['MAGICK_CODER_MODULE_PATH'] = found[0]
            e['MAGICK_FILTER_MODULE_PATH'] = os.path.join(os.path.dirname(found[0]), 'filters')
        break
    os.environ.update(e)


def _ensure_xauth():
    """python-xlib insists on parsing an Xauthority file; WSLg has none (it allows local connects)."""
    cur = os.environ.get('XAUTHORITY')
    if cur and os.path.exists(cur):
        return
    home = os.path.expanduser('~/.Xauthority')
    if os.path.exists(home):
        os.environ['XAUTHORITY'] = home
        return
    stub = os.path.join(os.environ.get('TMPDIR', '/tmp'), f'cow-xauth-{os.getuid()}.db')
    try:
        open(stub, 'a+b').close()
        os.environ['XAUTHORITY'] = stub
    except OSError:
        pass


def _to_id(value):
    """maim wants decimal, humans type hex - accept both."""
    return int(str(value), 0)


def _xdisplay():
    from Xlib import display as xdisplay
    return xdisplay.Display()


def list_windows(_unused=None):
    try:
        d = _xdisplay()
    except ImportError:
        print('pip install --user python3-xlib pillow', file=sys.stderr)
        return 2
    except Exception as e:
        print(f'cannot open display: {e}', file=sys.stderr)
        print('  (GUI capture needs WSLg or a desktop session; DISPLAY should be set)', file=sys.stderr)
        return 3
    root = d.screen().root
    try:
        tree = root.query_tree()
    except Exception as e:
        print(f'query_tree failed: {e}', file=sys.stderr)
        return 3
    n = 0
    for w in tree.children:
        try:
            name = w.get_wm_name() or w.get_wm_class() or ''
            g = w.get_geometry()
            a = w.get_attributes()
            if a.map_state != 2:  # IsViewable
                continue
            print(f'  {w.id}  0x{w.id:x}  {g.width}x{g.height}+{g.x}+{g.y}  {name}')
            n += 1
        except Exception:
            continue
    print(f'{n} viewable windows on {os.environ.get("DISPLAY")}')
    d.close()
    return 0


def _sub(argv, timeout=90):
    try:
        r = subprocess.run(argv, capture_output=True, text=True, timeout=timeout)
        return r.returncode, (r.stderr or '') + (r.stdout or '')
    except Exception as e:
        return 127, f'{type(e).__name__}: {e}'


def _ok(png):
    return os.path.exists(png) and os.path.getsize(png) > 0


def grab_tool(out, window=None):
    """Try the real grabbers. maim first: it is the one measured good on WSLg."""
    tries = []
    if window is not None:
        wid = _to_id(window)
        if shutil.which('maim'):
            tries.append(['maim', '-i', str(wid), out])          # decimal: hex makes maim lie
        if shutil.which('import'):
            tries.append(['import', '-window', str(wid), out])
        if shutil.which('xwd'):
            tries.append(['bash', '-c', f'xwd -id {hex(wid)} | convert xwd:- png:{out}'])
    else:
        if shutil.which('maim'):
            tries.append(['maim', out])
        if shutil.which('scrot'):
            tries.append(['scrot', '--overwrite', out])
        if shutil.which('import'):
            tries.append(['import', '-window', 'root', out])
        if shutil.which('gnome-screenshot'):
            tries.append(['gnome-screenshot', '-f', out])
        if shutil.which('grim') and os.environ.get('WAYLAND_DISPLAY'):
            tries.append(['grim', out])
    notes = []
    for cmd in tries:
        rc, log = _sub(cmd)
        if rc == 0 and _ok(out):
            if _blank(out):
                notes.append(f'{cmd[0]}: black frame (compositor owns the pixels)')
                continue
            print(f'captured with {cmd[0]} -> {out} ({os.path.getsize(out):,} B)')
            return True
        notes.append(f'{cmd[0]}: rc={rc} {log.strip()[:100]}')
    for n in notes:
        print('  ' + n)
    return False


def _pixmap_image(pm, w, h):
    from Xlib import X
    from PIL import Image
    raw = pm.get_image(0, 0, w, h, X.ZPixmap, (1 << 24) - 1)
    data = bytes(raw.data)
    if not data:
        return None
    four = len(data) >= w * h * 4
    return Image.frombytes('RGB', (w, h), data, 'raw', 'BGRX' if four else 'BGR', 0, 1)


def _call_variants(fn, args):
    """python-xlib changed its composite call signatures between releases - try the shapes."""
    last = None
    for a in (tuple(args), tuple(args[1:])):
        try:
            return fn(*a)
        except TypeError as e:
            last = e
            continue
    raise last if last else RuntimeError('no call shape worked')


def _stats(img):
    small = img.convert('RGB').resize((48, 48))
    px = [tuple(p) for p in list(small.get_flattened_data())]
    if not px:
        return True, 0, 0
    dark = sum(1 for c in px if max(c) < 12)
    distinct = len(set(px))
    bright = sum(sum(c) for c in px) / (3 * len(px))
    # blank means BLACK-and-flat. A solid red window is legitimately one distinct colour, so
    # distinct alone must not condemn a grab - that false positive cost a debugging round.
    return (dark >= len(px) * 0.98 and bright < 24), dark, distinct


def _blank(png, threshold=0.98):
    """A grabber that returns a black frame is not working - and under XWayland `maim <root>` does
    exactly that (rc=0, real size, all pixels 0). Catch it instead of shipping a black screenshot."""
    try:
        from PIL import Image
        with Image.open(png) as im:
            return _blank_image(im.convert('RGB'))
    except Exception:
        return False


def _blank_image(img):
    return _stats(img)[0]


def _grab_composited(d, scr, only_id=None):
    """XComposite per-window grab: the documented answer when GetImage on root raises BadMatch."""
    from Xlib import X
    from Xlib.ext import composite
    if not d.has_extension('Composite'):
        return None
    try:
        kids = scr.root.query_tree().children
    except Exception:
        return None
    cands = []
    for w in kids:
        if only_id is not None and w.id != only_id:
            continue
        try:
            if w.get_attributes().map_state != X.IsViewable:
                continue
            g = w.get_geometry()
        except Exception:
            continue
        if only_id is None and (g.width < 200 or g.height < 150):
            continue
        cands.append((g.width * g.height, w, g))
    cands.sort(key=lambda t: -t[0])
    for _area, w, g in cands[:6]:
        try:
            _call_variants(composite.redirect_window, (d, w, composite.RedirectManual))
            d.sync()
        except Exception:
            pass
        for how in ('name_window_pixmap', 'get_name_window_pixmap'):
            fn = getattr(composite, how, None)
            if not fn:
                continue
            try:
                pm = _call_variants(fn, (d, w))
                pm = getattr(pm, 'pixmap', pm)
                d.sync()
                img = _pixmap_image(pm, g.width, g.height)
                if img is not None:
                    if os.environ.get('COW_SHOT_DEBUG'):
                        print(f'  composite {how} on 0x{w.id:x} ({g.width}x{g.height})')
                    return img
            except Exception as e:
                if os.environ.get('COW_SHOT_DEBUG'):
                    print(f'  {how} 0x{w.id:x}: {type(e).__name__}: {e}')
                continue
    return None


def _desktop_canvas(d, scr):
    """WSLg/XWayland owns the pixels, so there is no readable root image: rebuild the desktop from
    the per-window XComposite pixmaps, pasted at each window's own geometry, in stacking order."""
    from Xlib import X
    from PIL import Image
    try:
        kids = scr.root.query_tree().children
    except Exception:
        return None
    w = int(getattr(scr, 'width_in_pixels', 0) or scr.root.get_geometry().width)
    h = int(getattr(scr, 'height_in_pixels', 0) or scr.root.get_geometry().height)
    if not (200 <= w <= 8192 and 150 <= h <= 8192):
        return None
    canvas = Image.new('RGB', (w, h), (0, 0, 0))
    pasted = 0
    for xw in reversed(kids):                      # bottom of the stack first
        try:
            if xw.get_attributes().map_state != X.IsViewable:
                continue
            g = xw.get_geometry()
            if g.width < 4 or g.height < 4 or g.x < 0 or g.y < 0:
                continue
            # WSLg hangs an 8192x8192 XWayland overlay off the root; clamp any grab to the screen
            gw, gh = min(g.width, w - g.x), min(g.height, h - g.y)
            if gw < 4 or gh < 4:
                continue
            img = _grab_composited(d, scr, only_id=xw.id)
            if img is None:
                continue
            if img.size != (gw, gh):
                img = img.crop((0, 0, min(img.width, gw), min(img.height, gh)))
                if img.size != (gw, gh):
                    img = img.resize((gw, gh))
            canvas.paste(img, (g.x, g.y))
            pasted += 1
        except Exception:
            continue
    if os.environ.get('COW_SHOT_DEBUG'):
        print(f'  canvas: pasted {pasted} window pixmaps onto {w}x{h}')
    if pasted and not _blank_image(canvas):
        return canvas
    return None


def grab_x11(out, window=None):
    from Xlib import X
    d = _xdisplay()
    scr = d.screen()
    if window:
        w = d.create_resource_object('window', _to_id(window))
        g = w.get_geometry()
        img = _grab_composited(d, scr, only_id=w.id)
        if img is None:
            raw = w.get_image(0, 0, g.width, g.height, X.ZPixmap, (1 << scr.root_depth) - 1)
            img = _pixmap_image_from_raw(raw, g.width, g.height)
        img.save(out)
        print(f'captured window 0x{w.id:x} with python-xlib -> {out} ({os.path.getsize(out):,} B)')
        return True
    img = _desktop_canvas(d, scr)
    if img is None:
        w = int(getattr(scr, 'width_in_pixels', 0) or scr.root.get_geometry().width)
        h = int(getattr(scr, 'height_in_pixels', 0) or scr.root.get_geometry().height)
        try:
            raw = scr.root.get_image(0, 0, w, h, X.ZPixmap, (1 << scr.root_depth) - 1)
            img = _pixmap_image_from_raw(raw, w, h)
        except Exception as e:
            print(f'  root grab failed ({type(e).__name__}) and no window had readable content',
                  file=sys.stderr)
            print('  on WSLg that usually means no X/GUI apps are running - the XWayland root is '
                  'owned by the compositor and is black. Use --window <id> (see --list), or run on a '
                  'real desktop where maim works.', file=sys.stderr)
            d.sync()
            return False
    if _blank_image(img.convert('RGB') if hasattr(img, 'convert') else img):
        print('  the image came back black - not saving a blank screenshot', file=sys.stderr)
        return False
    img.save(out)
    print(f'captured with python-xlib -> {out} {img.size[0]}x{img.size[1]} '
          f'({os.path.getsize(out):,} B)')
    return True


def _pixmap_image_from_raw(raw, w, h):
    from PIL import Image
    data = bytes(raw.data)
    four = len(data) >= w * h * 4
    return Image.frombytes('RGB', (w, h), data, 'raw', 'BGRX' if four else 'BGR', 0, 1)


def selftest():
    """Paint two windows off screen and grab them back; only the known colours count as a pass.

    This is the control that has to be green before we promise screen capture to anyone: a grabber
    that returns a black buffer is not working. The windows are override_redirect at x=-12000, so
    WSLg never shows them on the desktop.
    """
    from Xlib import X, display as xdisplay
    d = xdisplay.Display()
    scr = d.screen()
    cm = scr.default_colormap
    wins = {}
    for i, (name, col) in enumerate((('red', RED), ('green', GREEN))):
        pix = cm.alloc_color(col[0] * 257, col[1] * 257, col[2] * 257)
        w = scr.root.create_window(OFF + i * (TEST_W + 40), OFF, TEST_W, TEST_H, 0, scr.root_depth,
                                   X.InputOutput, X.CopyFromParent, background_pixel=pix.pixel,
                                   override_redirect=True)
        w.map()
        wins[name] = (w.id, col)
    d.sync()
    time.sleep(0.6)
    print(f'painted off-screen control windows: ' +
          ', '.join(f'{n}=0x{i:x}' for n, (i, _c) in wins.items()))

    def judge(img, want, label):
        good = tot = 0
        sample = None
        for fx in (0.1, 0.5, 0.9):
            for fy in (0.1, 0.5, 0.9):
                q = img.convert('RGB').getpixel((int(img.width * fx), int(img.height * fy)))[:3]
                sample = sample or q
                tot += 1
                if all(abs(q[k] - want[k]) < 60 for k in range(3)):
                    good += 1
        ok = good >= tot - 1
        print(f'  {label:22} {"PASS" if ok else "FAIL"} match={good}/{tot} sample={sample} '
              f'size={img.size}')
        return ok

    passed = []
    for name, (wid, col) in wins.items():
        out = f'/tmp/cow_selftest_{name}.png'
        if os.path.exists(out):
            os.remove(out)
        if grab_tool(out, window=wid):
            from PIL import Image
            passed.append(judge(Image.open(out), col, f'maim {name}'))
        img = _grab_composited(d, scr, only_id=wid)
        if img is not None:
            passed.append(judge(img, col, f'xlib-composite {name}'))
    for w, _c in wins.values():
        try:
            d.create_resource_object('window', w).destroy()
        except Exception:
            pass
    d.sync()
    if passed and all(passed):
        print('PASS  screen capture returns the pixels we painted (no user-visible windows were made)')
        return 0
    print('CHECK  capture incomplete - run `python3 cow/linux/grab_get.py` for the real tools, '
          'or COW_SHOT_DEBUG=1 to see why')
    return 2


def main():
    ap = argparse.ArgumentParser(description='Linux screen capture without root (maim/scrot/grim, '
                                             'or python-xlib + XComposite)')
    ap.add_argument('out', nargs='?', default='/tmp/screen.png')
    ap.add_argument('--window', help='window id (hex 0x.. or decimal) - default: whole screen')
    ap.add_argument('--list', action='store_true', help='list viewable windows and exit')
    ap.add_argument('--x11', action='store_true', help='skip the external tools, use python-xlib')
    ap.add_argument('--selftest', action='store_true', help='prove the capture path with known pixels')
    a = ap.parse_args()

    _private_prefix()
    _ensure_xauth()
    os.environ.setdefault('DISPLAY', ':0')
    if a.list:
        return list_windows()
    if a.selftest:
        return selftest()
    out = a.out
    os.makedirs(os.path.dirname(os.path.abspath(out)) or '.', exist_ok=True)
    if not a.x11 and grab_tool(out, a.window):
        return 0
    try:
        return 0 if grab_x11(out, a.window) else 1
    except ImportError as e:
        print(f'missing dependency: {e}\ntry:  pip install --user python3-xlib pillow', file=sys.stderr)
        return 2
    except Exception as e:
        print(f'x11 grab failed: {type(e).__name__}: {e}', file=sys.stderr)
        print('  fix: python3 cow/linux/grab_get.py   (installs maim/scrot/xdotool, no sudo)',
              file=sys.stderr)
        return 3


if __name__ == '__main__':
    sys.exit(main())
