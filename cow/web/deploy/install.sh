#!/usr/bin/env bash
# Install goose-web on the GUI box (run as root on that box, from a checkout):
#   sudo bash cow/web/deploy/install.sh
#
# It stages files and the systemd unit and then runs preflight.sh. It does NOT start the service: the
# service needs backend.py, and starting something that cannot serve would just page someone.
# Config under /etc is never overwritten unless --force (so an operator's profiles.yaml survives an
# upgrade - the thing that bites people on re-runs).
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
for f in gateway.py fake_llm.py prove_goose_web.py prove_browser.py backend.py profiles.yaml ui/index.html ui/app.js; do
  if [ -f "$SRC/$f" ]; then install -m 0644 "$SRC/$f" "$OPT/$(dirname "$f")/" 2>/dev/null \
      || install -m 0644 "$SRC/$f" "$OPT/$f"
  else echo "  (not built yet: $f)"; fi
done
install -m 0644 "$SRC/tools/ipaudit.py" "$OPT/tools/"
install -m 0755 "$SRC/deploy/preflight.sh" "$OPT/deploy/"

say 'config (never clobbered without --force)'
if [ -f "$ETC/profiles.yaml" ] && [ $FORCE -eq 0 ]; then
  echo "  kept $ETC/profiles.yaml (use --force to replace)"
elif [ -f "$SRC/profiles.yaml" ]; then
  install -m 0640 "$SRC/profiles.yaml" "$ETC/profiles.yaml"
else
  echo "  no profiles.yaml in the checkout yet - write $ETC/profiles.yaml before starting"
fi
if [ ! -f /etc/default/goose-web ]; then
  cat > /etc/default/goose-web <<'ENV'
# LAN-only by default. backend.py REFUSES --dev-user with a non-LAN bind.
GOOSE_WEB_BIND=10.0.0.0/24
GOOSE_WEB_PORT=3280
# OIDC (Keycloak on the devops cluster). Leave DEV_USER set to stay in dev mode without SSO.
#GOOSE_WEB_OIDC=https://auth.sg.gs/realms/sggs/.well-known/openid-configuration
#GOOSE_WEB_ISSUER=https://auth.sg.gs/realms/sggs
#GOOSE_WEB_CLIENT=goose-web
#GOOSE_WEB_CLIENT_SECRET=
GOOSE_WEB_DEV_USER=
ENV
  echo "  wrote /etc/default/goose-web"
else
  echo "  kept /etc/default/goose-web"
fi

say 'systemd unit'
install -m 0644 "$SRC/deploy/goose-web.service" /etc/systemd/system/goose-web.service
systemctl daemon-reload
systemctl enable goose-web >/dev/null 2>&1 && echo '  enabled (not started)'

say 'ownership'
chown -R "$USER_NAME:$USER_NAME" "$STATE" /var/lib/goose-web
chown -R root:"$USER_NAME" "$ETC" && chmod 0640 "$ETC"/* 2>/dev/null || true

say 'preflight on this box'
bash "$OPT/deploy/preflight.sh"
rc=$?
echo
echo "installed to $OPT (preflight rc=$rc)"
echo "next: write $ETC/profiles.yaml + OIDC env in /etc/default/goose-web, then:"
echo "  systemctl start goose-web && systemctl status goose-web"
exit $rc
