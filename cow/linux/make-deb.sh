#!/usr/bin/env bash
# Turn electron-forge's packaged Linux app folder into a real .deb - and a portable tarball - without
# needing rpmbuild (absent on this no-sudo WSL). dpkg-deb ships with Ubuntu, so this works everywhere
# the packager works. Written to be re-runnable and to fail loudly.
set -uo pipefail
export PATH=$(printf '%s' "$PATH" | tr ':' '\n' | grep -v '^/mnt/' | paste -sd:)
APPDIR="${APPDIR:-$HOME/cowgoose/ui/desktop/out/Goose-linux-x64}"
# Never let the package name carry a stale version: read it from the checkout that produced APPDIR
# (APPDIR is <repo>/ui/desktop/out/Goose-linux-x64), then fall back to the app's own package.json.
# Hardcoding 1.62.0 here meant a 1.63.0 build would have shipped a deb labelled goose-cow_1.62.0.
_repo="$(cd "$(dirname "$APPDIR")/../../.." 2>/dev/null && pwd || true)"
if [ -z "${VERSION:-}" ]; then
  if [ -n "$_repo" ] && [ -f "$_repo/Cargo.toml" ]; then
    VERSION="$(sed -n 's/^version = "\([^"]*\)".*/\1/p' "$_repo/Cargo.toml" | head -1)"
  fi
  if [ -z "${VERSION:-}" ] && [ -f "$APPDIR/resources/app/package.json" ]; then
    VERSION="$(grep -m1 '"version"' "$APPDIR/resources/app/package.json" | tr -d ' ",' | cut -d: -f2)"
  fi
  VERSION="${VERSION:-1.62.0}"
fi
say "packaging version $VERSION${_repo:+ (from $_repo)}"
PKG="${PKG:-goose-cow}"
OUT="${OUT:-$HOME/cowgoose-artifacts}"
STAGE=/tmp/${PKG}_${VERSION}_amd64

say() { printf '[%s] %s\n' "$(date +%H:%M:%S)" "$*"; }
[ -d "$APPDIR" ] || { echo "no packaged app at $APPDIR - run: cow/linux/cow-goose.sh build"; exit 2; }
command -v dpkg-deb >/dev/null || { echo 'dpkg-deb missing'; exit 3; }
mkdir -p "$OUT"

say 'staging the tree'
rm -rf "$STAGE"; mkdir -p "$STAGE/opt/Goose" "$STAGE/DEBIAN" "$STAGE/usr/share/applications"
cp -a "$APPDIR"/. "$STAGE/opt/Goose/"
cat > "$STAGE/DEBIAN/control" <<CTL
Package: $PKG
Version: $VERSION
Section: utils
Priority: optional
Architecture: amd64
Maintainer: cow <cow@sg.gs>
Depends: libgtk-3-0, libnss3, libgbm1, libasound2t64, libatk1.0-0, libatk-bridge2.0-0, libcups2, libdrm2, libxkbcommon0, libxcomposite1, libxdamage1, libxfixes3, libxrandr2, libpango-1.0-0, libcairo2, maim, scrot, grim, xdotool, imagemagick, x11-utils
Description: goose (cow build) - AI agent with our patches
 Our fork of Goose Desktop: turn layout, edit-in-place, LoopToggle, the no-double-post fix,
 and goose serve as an ACP HTTP/WebSocket backend. Build this branch with cow/linux/cow-goose.sh.
CTL
cat > "$STAGE/usr/share/applications/goose-cow.desktop" <<DTE
[Desktop Entry]
Name=Goose (cow)
Exec=/opt/Goose/Goose %U
Terminal=false
Type=Application
Icon=goose
Categories=Development;
DTE
# electron's chrome-sandbox needs setuid root, which only a root install can do; run unsandboxed
# from the launcher instead of shipping a half-set-up sandbox.
chmod 4755 "$STAGE/opt/Goose/chrome-sandbox" 2>/dev/null || true

say 'building the deb'
dpkg-deb --root-owner-group -Zxz -b "$STAGE" "$OUT/${PKG}_${VERSION}_amd64.deb" || exit 4
say 'building the portable tarball'
tar -C "$(dirname "$APPDIR")" -czf "$OUT/${PKG}-${VERSION}-linux-x64.tar.gz" "$(basename "$APPDIR")" || exit 5

DEB="$OUT/${PKG}_${VERSION}_amd64.deb"
say 'checking the package is actually complete'
# Two silent-way-to-ship-a-brick cases we have now measured, so they are assertions:
#  1. the .deb without the Rust backend (forge only bundles src/bin, so a missing copy-binary step
#     produces an app with no resources/bin/goose and no error), and
#  2. the Depends line losing the grab tools, which is how screen capture would go uninstalled.
# Capture the listing first: `dpkg-deb -c | grep -q` under pipefail dies with SIGPIPE (141) the
# moment grep stops reading, which reads as "no backend" on a package that has one.
LIST="$(dpkg-deb -c "$DEB")"
if ! printf '%s\n' "$LIST" | grep -q 'opt/Goose/resources/bin/goose'; then
  say 'FAIL: the deb has no backend at opt/Goose/resources/bin/goose'
  say '      fix: run cow-goose.sh desktop (it stages ui/desktop/src/bin/goose before packaging)'
  printf '%s\n' "$LIST" | grep 'resources/bin' | head -8
  exit 6
fi
DEPS="$(dpkg-deb -f "$DEB" Depends)"
for t in maim scrot grim; do
  if ! printf '%s\n' "$DEPS" | grep -qw "$t"; then
    say "FAIL: Depends is missing $t - screen capture would not be installed"
    exit 7
  fi
done
say "  backend present, grab tools in Depends ($(printf '%s\n' "$LIST" | grep -c '^') files listed)"

say 'artifacts:'
ls -lh "$OUT"
say 'install with:  sudo dpkg -i '"$OUT/${PKG}_${VERSION}_amd64.deb"'  (or copy the tarball and run /opt/Goose/Goose)'
