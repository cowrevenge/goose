#!/usr/bin/env bash
# Why a file: PowerShell expands $(...) inside an ssh one-liner, and the standing rule on this box is
# "no inline $vars through PowerShell". This is read-only.
#
# It answers one question with facts instead of my reading of the code: when staff switch the model chip,
# does the goose worker that answers actually have THAT profile's host and model? A 404 like
#   "Resource not found at http://10.58.1.2:8000/v1/chat/completions: model qwen3.8-flash-next does not
#    exist"  means one process carried Fast's host and Flash's model, so I need to see both the per-process
# environment and the config goose reads from the user's home.
set -uo pipefail

echo '== gateway workers (key -> port, pid)'
curl -s http://127.0.0.1:3281/healthz | sed -n '1,80p'

echo
echo '== per-worker environment (the four variables that decide which model answers)'
found=0
for pid in $(ls /proc | grep -E '^[0-9]+$'); do
  cmd=$(tr '\0' ' ' < "/proc/$pid/cmdline" 2>/dev/null || true)
  case "$cmd" in
    *'goose serve'*)
      found=1
      echo "-- pid $pid"
      sudo tr '\0' '\n' < "/proc/$pid/environ" 2>/dev/null \
        | grep -E '^(OPENAI_HOST|OPENAI_BASE_URL|GOOSE_MODEL|GOOSE_PROVIDER|GOOSE_PATH_ROOT|GOOSE_CONTEXT_LIMIT)=' \
        | sed 's/^/     /'
      ;;
  esac
done
[ "$found" = 1 ] || echo '  (no goose serve workers running right now)'

echo
echo '== what goose itself has in each home (a model written here would outrank nothing, but it is what'
echo '   a worker sees when its own env does not say, and two profiles sharing one home share this file)'
for d in /srv/goose-web/homes/*/; do
  echo "-- $d"
  if [ -f "$d/config/config.yaml" ]; then
    sudo grep -nE 'model|provider|host|enabled|type' "$d/config/config.yaml" | head -30 | sed 's/^/     /'
  else
    echo '     (no config/config.yaml)'
  fi
done

echo
echo '== the server-side catalogue (host + model per profile, the pair that must travel together)'
sudo sed -n '1,80p' /etc/goose-web/profiles.yaml | grep -nE 'name:|host:|model:|thinking:|context:' | sed 's/^/   /'
