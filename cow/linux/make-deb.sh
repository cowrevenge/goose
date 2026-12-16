#!/usr/bin/env bash
# Turn electron-forge's packaged Linux app folder into a real .deb - and a portable tarball - without
# needing rpmbuild (absent on this no-sudo WSL). dpkg-deb ships with Ubuntu, so this works everywhere
# the packager works. Written to be re-runnable and to fail loudly.
set -uo pipefail
export PATH=$(printf '%s' "$PATH" | tr ':' '\n' | grep -v '^/mnt/' | paste -sd:)
APPDIR="${APPDIR:-$HOME/cowgoose/ui/desktop/out/Goose-linux-x64}"
VERSION="${VERSION:-1.62.0}"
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

say 'artifacts:'
ls -lh "$OUT"
say 'install with:  sudo dpkg -i '"$OUT/${PKG}_${VERSION}_amd64.deb"'  (or copy the tarball and run /opt/Goose/Goose)'
