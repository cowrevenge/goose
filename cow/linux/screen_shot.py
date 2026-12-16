#!/usr/bin/env python3
r"""Screen capture on Linux without root - the gap WSLg leaves us in.

There is no `scrot`/`maim`/`xdotool` in a no-sudo WSL and conda-forge has none either, but WSLg gives
us an X11 server (DISPLAY=:0) and python can talk X11 directly. So this grabs the root window with
python3-xlib and writes a PNG with Pillow - both pure pip installs, no apt, no sudo. It is what the
computercontroller guidance ("save a screen capture, then read the file") needs on Linux.

    python3 screen_shot.py                       # /tmp/screen.png
    python3 screen_shot.py out.png --window 0x1e # a specific window id
    python3 screen_shot.py --list                # windows on the screen

If the distro packages are available (a normal Ubuntu/Fedora box), prefer them: this script uses
maim/scrot when present and falls back to the X11 grab.
"""
import argparse
import os
import shutil
import subprocess
import sys
import time


def _ensure_xauth():
    """python-xlib insists on parsing an Xauthority file; WSLg has none (it allows local connects).
    Point XAUTHORITY at an empty file so the parse succeeds instead of FileNotFoundError."""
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


def which(*names):
    for n in names:
        p = shutil.which(n)
        if p:
            return p
    return None


def list_windows(display):
    try:
        from Xlib import display as xdisplay
    except ImportError:
        print('pip install --user python3-xlib pillow', file=sys.stderr)
        return 2
    d = xdisplay.Display(display)
    root = d.screen().root
    try:
        tree = root.query_tree()
    except Exception as e:
        print(f'query_tree failed: {e}', file=sys.stderr)
        return 3
    for w in tree.children:
        try:
            name = w.get_wm_name() or w.get_wm_class()
            g = w.get_geometry()
            print(f'  0x{w.id:x}  {g.width}x{g.height}+{g.x}+{g.y}  {name}')
        except Exception:
            continue
    d.close()
    return 0


def grab_with_tool(out):
    """Prefer the real tools when they exist (normal installs have them)."""
    for cmd in (['maim', out], ['scrot', out], ['import', '-window', 'root', out],
                ['gnome-screenshot', '-f', out], ['grim', out]):
        if which(cmd[0]):
            try:
                r = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
                if r.returncode == 0 and os.path.exists(out) and os.path.getsize(out) > 0:
                    print(f'captured with {cmd[0]}')
                    return True
                print(f'  {cmd[0]} failed: {(r.stderr or "").strip()[:120]}')
            except Exception as e:
                print(f'  {cmd[0]} error: {e}')
    return False


def grab_x11(out, window=None):
    from Xlib import display as xdisplay, X
    from PIL import Image

    d = xdisplay.Display()
    scr = d.screen()
    root = scr.root
    if window:
        root = d.create_resource_object('window', int(window, 16))
    geom = root.get_geometry()
    # WSLg's root geometry can be absurd (an 8192x8192 overlay); trust the screen's own size, and use
    # a plane mask the root's depth actually has - 0xFFFFFFFF on a 32-bit visual is what raises BadMatch.
    w = int(getattr(scr, 'width_in_pixels', 0) or geom.width)
    h = int(getattr(scr, 'height_in_pixels', 0) or geom.height)
    plane = (1 << scr.root_depth) - 1
    try:
        raw = root.get_image(0, 0, w, h, X.ZPixmap, plane)
    except Exception:
        raw = root.get_image(0, 0, w, h, X.XYPixmap, plane)
    data = raw.data if isinstance(raw.data, (bytes, bytearray)) else bytes(raw.data)
    img = Image.frombytes('RGB', (w, h), data, 'raw', 'BGRX', 0, 1)
    img.save(out)
    d.sync()
    print(f'captured with python-xlib: {out} {w}x{h} ({os.path.getsize(out):,} B)')
    return True


def main():
    ap = argparse.ArgumentParser(description='screenshot without root (X11/WSLg or maim/scrot/grim)')
    ap.add_argument('out', nargs='?', default='/tmp/screen.png')
    ap.add_argument('--window', help='window id like 0x1e (default: the root window)')
    ap.add_argument('--list', action='store_true', help='list windows and exit')
    ap.add_argument('--x11', action='store_true', help='skip maim/scrot and use the python grab')
    a = ap.parse_args()

    _ensure_xauth()
    if a.list:
        return list_windows(os.environ.get('DISPLAY'))
    out = a.out
    os.makedirs(os.path.dirname(os.path.abspath(out)) or '.', exist_ok=True)
    if not a.x11 and grab_with_tool(out):
        return 0
    try:
        return 0 if grab_x11(out, a.window) else 1
    except ImportError as e:
        print(f'missing dependency: {e}\ntry:  pip install --user python3-xlib pillow', file=sys.stderr)
        return 2
    except Exception as e:
        print(f'x11 grab failed: {type(e).__name__}: {e}', file=sys.stderr)
        return 3


if __name__ == '__main__':
    sys.exit(main())
