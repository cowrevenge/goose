#!/usr/bin/env bash
# Install goose-web on the GUI box (run as root on that box, from a checkout):
#   sudo bash cow/web/deploy/install.sh
#
# It stages files and the systemd unit and then runs preflight.sh. It does NOT start the service: the
# service needs backend.py, and starting something that cannot serve would just page someone.
# Config under /etc is never overwritten unless --force (so an operator's profiles.yaml survives an
# upgrade - the thing that bites people on re-runs).
#
# Two inputs the box cannot fetch by itself, both passed in rather than guessed:
#   GOOSE_TGZ=/path/goose-cow-<ver>-linux-x64.tar.gz   our own artifact, staged to $OPT/bin/goose.
#       The box has no GitHub credential, so we do not pretend it can download a release.
#   GOOSE_WEB_VENV=/home/<user>/webui-venv              a venv holding PyYAML. backend.py imports yaml,
#       and Ubuntu's system python has no pip by default, so we add PYTHONPATH to the environment file
#       instead of installing packages into the system interpreter under a system service.
set -uo pipefail

HERE=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
SRC=$(cd "$HERE/.." && pwd)          # cow/web
USER_NAME=goose-web
OPT=/opt/goose-web
STATE=/srv/goose-web
ETC=/etc/goose-web
FORCE=0
[ "${1:-}" = "--force" ] && FORCE=1

say() { printf '\n== %s\n' "$*"; }
fail() { echo "FATAL: $*"; exit 1; }

[ "$(id -u)" = 0 ] || fail 'run as root (sudo bash cow/web/deploy/install.sh)'
for f in gateway.py fake_llm.py prove_goose_web.py tools/ipaudit.py deploy/goose-web.service deploy/preflight.sh; do
  [ -f "$SRC/$f" ] || fail "missing $SRC/$f - run this from a cow/web checkout at the right commit"
done

say 'user and directories'
id -u "$USER_NAME" >/dev/null 2>&1 || useradd --system --home-dir /var/lib/goose-web --shell /usr/sbin/nologin "$USER_NAME"
install -d -o "$USER_NAME" -g "$USER_NAME" -m 0750 "$STATE" "$STATE/homes" /var/lib/goose-web /var/lib/goose-web/empty /var/lib/goose-web/cache
install -d -m 0755 "$OPT" "$OPT/tools" "$OPT/deploy" "$OPT/ui" "$ETC"

say 'staging code'
for f in gateway.py fake_llm.py prove_goose_web.py prove_browser.py backend.py oidc.py \
         prove_desktop.py prove_files_api.py prove_sso.py test_sso.py clear_sessions.py \
         probe_titles.py profiles.yaml ui/index.html ui/app.js \
         prove_admin.py test_admin.py test_files.py test_chat_folders.py test_oidc_retry.py \
         tools/box_controls.py tools/push_opt.py; do
  if [ -f "$SRC/$f" ]; then install -m 0644 "$SRC/$f" "$OPT/$(dirname "$f")/" 2>/dev/null \
      || install -m 0644 "$SRC/$f" "$OPT/$f"
  else echo "  (not built yet: $f)"; fi
done
install -m 0644 "$SRC/tools/ipaudit.py" "$OPT/tools/"
install -m 0755 "$SRC/deploy/preflight.sh" "$OPT/deploy/"
install -m 0644 "$SRC/README.md" "$OPT/" 2>/dev/null || true
install -m 0644 "$SRC/BRIEF.md" "$OPT/" 2>/dev/null || true

say 'Goose Desktop browser build (what staff actually see)'
# Built on the dev box by cow/web/build_web_ui.py (ui/desktop/vite.web.config.mts) and shipped beside the
# code; it is a build artifact, so it is not in git. backend.py serves index-web.html from here when the
# directory exists and GOOSE_WEB_UI points at it, and falls back to our simple page when it does not.
if [ -d "$SRC/ui/desktop-dist" ]; then
  rm -rf "$OPT/ui/desktop-dist"
  mkdir -p "$OPT/ui/desktop-dist"
  cp -a "$SRC/ui/desktop-dist/." "$OPT/ui/desktop-dist/"
  n=$(find "$OPT/ui/desktop-dist" -type f | wc -l)
  echo "  staged $n file(s) in $OPT/ui/desktop-dist (entry: $(ls "$OPT/ui/desktop-dist" | grep -E '^index' | head -1))"
  grep -q '^GOOSE_WEB_UI=' /etc/default/goose-web 2>/dev/null || \
    echo 'GOOSE_WEB_UI=/opt/goose-web/ui/desktop-dist' >> /etc/default/goose-web
  sed -i 's|^GOOSE_WEB_UI=.*|GOOSE_WEB_UI=/opt/goose-web/ui/desktop-dist|' /etc/default/goose-web
  echo "  GOOSE_WEB_UI=/opt/goose-web/ui/desktop-dist (backend.py --ui comes from the environment file)"
else
  echo "  not present: $SRC/ui/desktop-dist - staff get the simple page until it is shipped."
  echo "  on the dev box: python cow/web/build_web_ui.py, then ship cow/web (the dist directory)."
fi

say 'goose binary (the one the workers run)'
install -d -m 0755 "$OPT/bin"
if [ -n "${GOOSE_TGZ:-}" ] && [ -f "${GOOSE_TGZ}" ]; then
  tmp=$(mktemp -d)
  tar -xzf "$GOOSE_TGZ" -C "$tmp" || fail "could not unpack $GOOSE_TGZ"
  found=$(find "$tmp" -type f -name goose | head -1)
  [ -n "$found" ] || fail "$GOOSE_TGZ has no goose binary in it"
  install -m 0755 "$found" "$OPT/bin/goose"
  rm -rf "$tmp"
  echo "  staged $OPT/bin/goose from ${GOOSE_TGZ}"
elif [ -x "$OPT/bin/goose" ]; then
  echo "  kept the existing $OPT/bin/goose"
else
  echo "  NOT PRESENT: pass GOOSE_TGZ=/path/goose-cow-<ver>-linux-x64.tar.gz and re-run,"
  echo "  or put a goose on PATH. Workers cannot start without it (preflight will say so)."
fi

say 'config (never clobbered without --force)'
# The web build's Settings > Models panel WRITES this file through backend.py, which runs as $USER_NAME,
# so the service needs to own it and its directory (write_profiles writes profiles.yaml.new and keeps
# profiles.yaml.bak beside it). /etc is root-owned by convention; a 0770 directory owned by the service
# user is the smallest change that lets a config surface edit its own config, and root still edits by
# hand. Nothing here widens the file beyond the service account, and the box is LAN-only.
if [ -f "$ETC/profiles.yaml" ] && [ $FORCE -eq 0 ]; then
  echo "  kept $ETC/profiles.yaml (use --force to replace)"
  chown "$USER_NAME:$USER_NAME" "$ETC/profiles.yaml" 2>/dev/null || \
    echo "  WARNING: could not chown $ETC/profiles.yaml to $USER_NAME - the panel will not be able to save"
  chmod 0660 "$ETC/profiles.yaml" 2>/dev/null || true
elif [ -f "$SRC/profiles.yaml" ]; then
  install -m 0660 -o "$USER_NAME" -g "$USER_NAME" "$SRC/profiles.yaml" "$ETC/profiles.yaml"
  echo "  installed $ETC/profiles.yaml owner=$USER_NAME mode=0660 (the Settings panel writes it)"
else
  echo "  no profiles.yaml in the checkout yet - write $ETC/profiles.yaml before starting"
fi
chown "$USER_NAME:$USER_NAME" "$ETC" 2>/dev/null || true
chmod 0770 "$ETC" 2>/dev/null || true
echo "  $ETC owner=$(stat -c '%U:%G %a' "$ETC" 2>/dev/null) " \
     "profiles=$(stat -c '%U:%G %a' "$ETC/profiles.yaml" 2>/dev/null || echo absent)"
if [ ! -f /etc/default/goose-web ]; then
  cat > /etc/default/goose-web <<'ENV'
# LAN-only by default. backend.py REFUSES --dev-user with a non-LAN bind.
GOOSE_WEB_BIND=10.0.0.0/24
GOOSE_WEB_PORT=3280
# The goose binary the per-user workers run (staged by this script from GOOSE_TGZ).
GOOSE_BIN=/opt/goose-web/bin/goose
# OIDC (Keycloak on the devops cluster). Leave DEV_USER set to stay in dev mode without SSO.
#GOOSE_WEB_OIDC=http://10.0.0.90:32080/realms/sggs/.well-known/openid-configuration
#GOOSE_WEB_ISSUER=http://10.0.0.90:32080/realms/sggs
#GOOSE_WEB_CLIENT=goose-web
#GOOSE_WEB_CLIENT_SECRET=
GOOSE_WEB_DEV_USER=
ENV
  echo "  wrote /etc/default/goose-web"
else
  echo "  kept /etc/default/goose-web"
fi
# Make sure GOOSE_BIN is present even in a file written by an earlier version of this script, and record
# the venv we were given so backend.py can import PyYAML without touching the system interpreter.
grep -q '^GOOSE_BIN=' /etc/default/goose-web || echo 'GOOSE_BIN=/opt/goose-web/bin/goose' >> /etc/default/goose-web
if [ -n "${GOOSE_WEB_VENV:-}" ]; then
  SP=$(ls -d "$GOOSE_WEB_VENV"/lib/python3.*/site-packages 2>/dev/null | head -1)
  [ -n "$SP" ] || fail "GOOSE_WEB_VENV=$GOOSE_WEB_VENV has no lib/python3.*/site-packages"
  grep -q '^PYTHONPATH=' /etc/default/goose-web || echo "PYTHONPATH=$SP" >> /etc/default/goose-web
  echo "  PYTHONPATH=$SP (so the service imports PyYAML from the venv, not the system python)"
fi

say 'python deps for the service'
if [ -n "${GOOSE_WEB_VENV:-}" ]; then
  SP=$(ls -d "$GOOSE_WEB_VENV"/lib/python3.*/site-packages 2>/dev/null | head -1)
  PYTHONPATH="$SP" python3 -c 'import yaml' 2>/dev/null \
    && echo "  yaml: OK from $SP" \
    || echo "  yaml: MISSING in that venv - $GOOSE_WEB_VENV/bin/pip install pyyaml before starting"
else
  python3 -c 'import yaml' 2>/dev/null \
    && echo '  yaml: OK from the system python' \
    || echo '  yaml: MISSING from the system python - sudo apt-get install -y python3-yaml, or pass GOOSE_WEB_VENV=<venv>'
fi

say 'systemd unit'
install -m 0644 "$SRC/deploy/goose-web.service" /etc/systemd/system/goose-web.service
systemctl daemon-reload
systemctl enable goose-web >/dev/null 2>&1 && echo '  enabled (not started)'
# The ACP gateway only matters when staff get the Desktop build (that build dials a WebSocket); with the
# simple page there is no socket to serve, so an uninstalled unit cannot confuse anyone.
if [ -d "$OPT/ui/desktop-dist" ] && [ -f "$SRC/deploy/goose-web-gateway.service" ]; then
  install -m 0644 "$SRC/deploy/goose-web-gateway.service" /etc/systemd/system/goose-web-gateway.service
  systemctl daemon-reload
  systemctl enable goose-web-gateway >/dev/null 2>&1 && echo '  goose-web-gateway enabled (not started)'
  grep -q '^GOOSE_WEB_ACP_URL=' /etc/default/goose-web 2>/dev/null || \
    echo 'GOOSE_WEB_ACP_URL=ws://10.0.0.93:3281/acp' >> /etc/default/goose-web
fi

say 'ownership'
chown -R "$USER_NAME:$USER_NAME" "$STATE" /var/lib/goose-web
# $ETC holds profiles.yaml, which the web build's Settings > Models panel WRITES through backend.py
# (running as $USER_NAME). The earlier version here did 'chown -R root:group + chmod 0640', which looked
# tidy and made Save fail with EACCES - measured on the box: the file came back root:goose-web 0640 even
# though the config section above had just set goose-web:goose-web 0660. The service owns its catalogue.
chown -R "$USER_NAME:$USER_NAME" "$ETC" 2>/dev/null || true
chmod 0770 "$ETC" 2>/dev/null || true
chmod 0660 "$ETC"/* 2>/dev/null || true
echo "  $ETC $(stat -c '%U:%G %a' "$ETC" 2>/dev/null); " \
     "profiles.yaml $(stat -c '%U:%G %a' "$ETC/profiles.yaml" 2>/dev/null || echo absent)"

say 'preflight on this box'
GOOSE="$OPT/bin/goose" bash "$OPT/deploy/preflight.sh"
rc=$?
echo
echo "installed to $OPT (preflight rc=$rc)"
echo "next: write $ETC/profiles.yaml + OIDC env in /etc/default/goose-web, then:"
echo "  systemctl start goose-web && systemctl status goose-web"
exit $rc
