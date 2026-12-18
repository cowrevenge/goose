#!/usr/bin/env bash
# Turn on real SSO for the goose team web app on this box (item 4: 'fix keycloak to work').
#
#   sudo bash cow/web/deploy/enable-sso.sh --cred /tmp/goose-web-cred.txt [--issuer URL] [--public URL]
#
# What it does, and why it is a file and not a one-liner:
#   * the app's own client secret (the goose-test key - see item 5: the ADMIN key is for Keycloak
#     administration only, never for the app) goes into /etc/goose-web/oidc-secret mode 0600 root,
#     and /etc/default/goose-web references it as '@path'. Measured before this existed, the secret sat
#     in plaintext in the EnvironmentFile, which systemd exposes to any root-adjacent reader and which
#     every `ps`/support screenshot reproduces.
#   * GOOSE_WEB_DEV_USER is commented out. Left set, it would have been the quiet back door: the login
#     page would work AND every anonymous visitor would still be handed the dev identity.
#   * it does NOT restart anything (standing rule on this box: install/enable stages, restart_services
#     restarts). Run restart_services.py afterwards.
set -euo pipefail

CRED=''
WEB_USER="${WEB_USER:-goose-web}"      # the service account in goose-web.service; it must read the secret
ISSUER="${ISSUER:-http://10.0.0.90:32080/realms/sggs}"
PUBLIC="${PUBLIC_URL:-http://10.0.0.93}"
CLIENT="${CLIENT_ID:-goose-test}"
ENV_FILE=/etc/default/goose-web
SECRET_FILE=/etc/goose-web/oidc-secret

while [[ $# -gt 0 ]]; do
  case "$1" in
    --cred) CRED="$2"; shift 2 ;;
    --issuer) ISSUER="$2"; shift 2 ;;
    --public) PUBLIC="$2"; shift 2 ;;
    --client) CLIENT="$2"; shift 2 ;;
    *) echo "unknown arg $1" >&2; exit 2 ;;
  esac
done

[[ -n "$CRED" && -f "$CRED" ]] || { echo "FATAL: --cred <file> with client_id:/client_secret: lines" >&2; exit 2; }
[[ "$ISSUER" == */realms/* ]] || { echo "FATAL: issuer $ISSUER must be a realm URL (no .well-known)" >&2; exit 2; }

SECRET="$(sed -n 's/^client_secret:[[:space:]]*//p' "$CRED" | head -1 | tr -d '\r')"
[[ -n "$SECRET" ]] || { echo "FATAL: no client_secret line in the credential file" >&2; exit 2; }

install -d -m 755 -o root -g root /etc/goose-web
umask 077
printf '%s\n' "$SECRET" > "$SECRET_FILE"
# 0640 root:goose-web, not 0600 root:root: the BACKEND reads this file, and it runs as the goose-web
# service account. 0600 root would have 'fixed' the plaintext leak by making login fail.
chmod 640 "$SECRET_FILE"; chown root:"$WEB_USER" "$SECRET_FILE"
echo "secret staged at $SECRET_FILE ($(stat -c '%a %U:%G' "$SECRET_FILE"), ${#SECRET} chars, not printed)"

# Rewrite the identity settings, leave everything else (GOOSE_BIN, UI, ACP_URL, profiles) alone.
TMP="$(mktemp)"
grep -vE '^[[:space:]]*(#)?GOOSE_WEB_(OIDC|ISSUER|CLIENT|CLIENT_SECRET|DEV_USER|PUBLIC_URL|PUBLIC_HOST|REQUIRE_GROUP|ADMIN_GROUP|COOKIE_SECURE)=' "$ENV_FILE" > "$TMP" || true
cat >> "$TMP" <<EOF

# ---- SSO (enable-sso.sh). The login lives in cow/web/oidc.py; /login -> Keycloak -> /oidc/callback.
GOOSE_WEB_OIDC=${ISSUER}
GOOSE_WEB_ISSUER=${ISSUER}
GOOSE_WEB_CLIENT=${CLIENT}
GOOSE_WEB_CLIENT_SECRET=@${SECRET_FILE}
GOOSE_WEB_PUBLIC_URL=${PUBLIC}
GOOSE_WEB_REQUIRE_GROUP=${GOOSE_WEB_REQUIRE_GROUP:-llm-users}
GOOSE_WEB_ADMIN_GROUP=${GOOSE_WEB_ADMIN_GROUP:-goose-admins}
# GOOSE_WEB_DEV_USER=staff01   # commented on purpose: with SSO on it is ignored, and leaving it set
                               # invites the question 'who is staff01?' in every incident.
EOF
install -m 644 -o root -g root "$TMP" "$ENV_FILE"
rm -f "$TMP" "$CRED"
echo "identity settings written to $ENV_FILE:"
grep -E '^GOOSE_WEB_' "$ENV_FILE" | sed 's/^\(GOOSE_WEB_CLIENT_SECRET=\).*/\1<file>/'
echo "NOW RUN: python restart_services.py   (this script does not restart, by design)"
