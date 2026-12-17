#!/usr/bin/env bash
# Why a file: PowerShell expands $(...) inside an ssh one-liner, and the standing rule on this box is
# "no inline $vars through PowerShell". This is read-only.
#
# It answers one question with facts instead of my reading of the code: when staff switch the model chip,
# does the goose worker that answers actually carry THAT profile's host AND model? A 404 like
#   "Resource not found at http://10.58.1.2:8000/v1/chat/completions: model qwen3.8-flash-next does not
#    exist"  means one process used Fast's host with Flash's model.
#
# Two traps this version fixes, both of which made the first attempt report "nothing" and nearly send me
# to fix the wrong thing:
#   1. `sudo tr ... < /proc/PID/environ` still opens the file as the UNPRIVILEGED shell (the redirection
#      is done by the shell before sudo runs) - it has to be `sudo cat /proc/PID/environ | tr`.
#   2. /srv/goose-web is mode 0750 owned by goose-web, so opsadmin's glob expands to the literal '*' and
#      the file test is simply false. Everything under that path needs sudo.
set -uo pipefail

echo '== gateway workers (key -> port, pid, home)'
curl -s http://127.0.0.1:3281/healthz | sed -n '1,80p'

echo
echo '== per-worker environment (the variables that decide which model answers)'
found=0
for pid in $(sudo ls /proc | grep -E '^[0-9]+$'); do
  cmd=$(sudo cat "/proc/$pid/cmdline" 2>/dev/null | tr '\0' ' ' || true)
  case "$cmd" in
    *'goose serve'*)
      found=1
      echo "-- pid $pid  ($cmd)"
      sudo cat "/proc/$pid/environ" 2>/dev/null | tr '\0' '\n' \
        | grep -E '^(OPENAI_HOST|OPENAI_BASE_URL|GOOSE_MODEL|GOOSE_PROVIDER|GOOSE_PATH_ROOT|GOOSE_CONTEXT_LIMIT)=' \
        | sed 's/^/     /'
      ;;
  esac
done
[ "$found" = 1 ] || echo '  (no goose serve workers running right now)'

echo
echo '== what goose itself has in each home. This is the file that can disagree with the process env:
   goose reads provider/model from GOOSE_PATH_ROOT, and two profiles for one user share that root.'
for d in $(sudo ls -d /srv/goose-web/homes/*/ 2>/dev/null); do
  echo "-- $d"
  sudo ls -l "$d" "$d/config" 2>/dev/null | sed 's/^/     /'
  if sudo test -f "$d/config/config.yaml"; then
    echo '     config/config.yaml:'
    sudo cat "$d/config/config.yaml" | sed 's/^/       /' | head -60
  else
    echo '     (no config/config.yaml)'
  fi
done

echo
echo '== the server-side catalogue (host + model per profile: the pair that must travel together)'
sudo grep -nE 'name:|host:|model:|thinking:|context:' /etc/goose-web/profiles.yaml | sed 's/^/   /'
