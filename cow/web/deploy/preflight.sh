#!/usr/bin/env bash
# preflight: what the goose-web box must satisfy, checked without changing anything.
#
# Run it ON the candidate box:  bash preflight.sh
# It is read-only by design (the fleet rules say we are a client, and "read-only checks only"), and it
# prints a table with a verdict per row so a failure names the thing to fix instead of failing silently.
#
# Why each row exists:
#   - the three /v1/models checks are the brief's own health check; the GUI box must ROUTE to
#     10.58.1.x AND 10.24.1.x (gpu003 is on a different subnet and that is the likely breakage)
#   - goose serve must exist in the build we install (the brief says check --help, not assume)
#   - Keycloak is our OIDC provider: discovery document + realm must answer
#   - disk: per-user homes + a 7 MB model catalog each + logs
set -uo pipefail

LLM=(
  "Fast|http://10.58.1.2:8000"
  "Deep|http://10.58.1.1:8000"
  "Flash|http://10.24.1.1:8000"
)
KEYCLOAK=${KEYCLOAK:-http://10.0.0.90:32080}
REALM=${REALM:-sggs}
GOOSE=${GOOSE:-goose}
NEED_DISK_GB=${NEED_DISK_GB:-20}
PY_MIN=3.11

fails=0
row() { printf '  %-46s %s\n' "$1" "$2"; }
want() {  # want <label> <cmd...> : PASS/FAIL with the command's own output snippet
  local label=$1; shift
  local out rc
  out=$("$@" 2>&1 | head -3); rc=$?
  if [ $rc -eq 0 ]; then row "$label" "PASS ${out:0:70}"
  else row "$label" "FAIL ${out:0:70}"; fails=$((fails+1)); fi
}

echo "== OS / runtime"
row "os" "$(grep -o 'PRETTY_NAME="[^"]*"' /etc/os-release 2>/dev/null | cut -d'"' -f2)"
want "python3 >= $PY_MIN" python3 -c "import sys;assert sys.version_info[:2]>=($PY_MIN//1, $PY_MIN%1);print(sys.version.split()[0])"
# Port 3280: on a box where goose-web is INSTALLED this is held by our own service, so "in use" is not
# a failure - it is proof the service is up. Failing here would make preflight unusable after install
# (measured on sggs-llm-webui: VERDICT 1 failed, and the only failure was this row while the service ran).
if ss -ltn 2>/dev/null | grep -q ':3280 '; then
  if systemctl is-active --quiet goose-web 2>/dev/null; then
    row "port 3280" "PASS held by goose-web (service is running)"
  else
    row "port 3280" "FAIL in use by something that is not goose-web"
    fails=$((fails+1))
    ss -ltnp 2>/dev/null | grep ':3280 ' | head -1 | sed 's/^/       /'
  fi
else
  row "port 3280 free" "PASS"
fi
avail=$(df -P / | awk 'NR==2{print int($4/1024/1024)}')
row "free GB on / (need >= $NEED_DISK_GB)" "$([ "$avail" -ge "$NEED_DISK_GB" ] && echo "PASS $avail GB" || echo "FAIL $avail GB")"
[ "$avail" -ge "$NEED_DISK_GB" ] || fails=$((fails+1))

echo
echo "== goose (the binary we will run, not the app)"
if command -v "$GOOSE" >/dev/null 2>&1 || [ -x "$GOOSE" ]; then
  want "goose --version" "$GOOSE" --version
  want "goose serve exists in --help" bash -c "$GOOSE --help 2>&1 | grep -qi 'serve'"
else
  row "goose binary" "FAIL not found (pass GOOSE=/opt/goose-web/bin/goose)"
  fails=$((fails+1))
fi

echo
echo "== vLLM endpoints (the brief's own health check; also proves ROUTING from this box)"
for e in "${LLM[@]}"; do
  name=${e%%|*}; url=${e##*|}
  want "$name $url/v1/models" curl -sf --max-time 8 "$url/v1/models"
done
echo "  (if Flash fails, that is the 10.24.1.x subnet: ship two profiles and report it - the brief says"
echo "   do not go fixing routing, and never touch network config)"

echo
echo "== SSO (Keycloak on the devops cluster)"
want "keycloak reachable $KEYCLOAK" curl -sf --max-time 8 "$KEYCLOAK/realms/$REALM/.well-known/openid-configuration"
echo "  (realm '$REALM' must exist; if not, create it or set REALM=<name>)"

echo
if [ "$fails" -eq 0 ]; then echo "VERDICT: this box can host goose-web"; else
  echo "VERDICT: $fails check(s) failed - fix those or pick another box"; fi
exit $([ "$fails" -eq 0 ] && echo 0 || echo 1)
