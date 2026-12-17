#!/usr/bin/env bash
# Bring up the goose team web stack in this Linux box and run the known-answer control.
#
#   web_up.sh up        start goose workers on demand + fake model + gateway, then prove it
#   web_up.sh prove     re-run the control against a stack already up
#   web_up.sh down      stop only what this script started (pids in $RUN)
#
# Nothing here needs sudo, and nothing outside $BASE is written except the extracted goose binary.
# The goose binary comes from OUR OWN linux artifact, not a system package, so what we prove is what
# we ship: artifacts/goose-cow-1.63.0-linux-x64.tar.gz.
set -uo pipefail

BASE=${COWWEB_BASE:-$HOME/cowweb}
ART=${COWWEB_ARTIFACTS:-$HOME/cowgoose-artifacts}
TARBALL="$ART/goose-cow-1.63.0-linux-x64.tar.gz"
SRC=${COWWEB_SRC:-$HOME/cowweb-src}          # where cow/web/*.py was copied by the harness
RUN=$BASE/run
LOGS=$BASE/logs
GW_PORT=${GW_PORT:-3280}
LLM_PORT=${LLM_PORT:-9099}
GOOSE_BIN=$BASE/bin/goose
VENV=$BASE/venv

mkdir -p "$BASE" "$RUN" "$LOGS" "$BASE/bin" "$BASE/homes"

say() { printf '\n== %s\n' "$*"; }

need_goose() {
  if [ -x "$GOOSE_BIN" ]; then
    echo "goose present: $("$GOOSE_BIN" --version 2>&1 | head -1)"
    return 0
  fi
  [ -f "$TARBALL" ] || { echo "FATAL: no goose and no tarball ($TARBALL)"; return 1; }
  say "extracting our own linux goose from $TARBALL"
  tmp=$BASE/exTRACT
  rm -rf "$tmp"; mkdir -p "$tmp"
  tar -xzf "$TARBALL" -C "$tmp" || { echo 'FATAL: extract failed'; return 1; }
  found=$(find "$tmp" -type f -name goose | head -1)
  [ -n "$found" ] || { echo 'FATAL: tarball has no goose binary'; find "$tmp" | head -20; return 1; }
  cp -f "$found" "$GOOSE_BIN"; chmod +x "$GOOSE_BIN"
  rm -rf "$tmp"
  echo "goose: $("$GOOSE_BIN" --version 2>&1 | head -1)"
}

need_venv() {
  # Check EVERY module the tools import. An early return that tests only one of them silently skips
  # the install of the rest (that is how 'venv ok' shipped a backend that died on import yaml).
  if [ -x "$VENV/bin/python" ] && "$VENV/bin/python" -c 'import websockets, yaml' 2>/dev/null; then
    echo "venv ok ($("$VENV/bin/python" -V 2>&1))"
    echo "$VENV/bin/python" > "$RUN/py.path"
    return 0
  fi
  say 'making a venv for the control (websockets only)'
  rm -rf "$VENV"
  # This Ubuntu image has no ensurepip (python3-venv absent) and we have no sudo, so use the uv we
  # installed with bootstrap.sh; python3 -m venv would die with 'ensurepip is not available'.
  UV=$(command -v uv || echo "$HOME/.local/bin/uv")
  if [ -x "$UV" ] || command -v uv >/dev/null 2>&1; then
    [ -x "$UV" ] || UV=uv
    "$UV" venv "$VENV" >>"$LOGS/venv.log" 2>&1 \
      || { echo 'FATAL: uv venv failed'; tail -20 "$LOGS/venv.log"; return 1; }
    "$UV" pip install --python "$VENV/bin/python" --quiet websockets pyyaml >>"$LOGS/venv.log" 2>&1 \
      || { echo 'FATAL: uv pip install websockets/pyyaml failed'; tail -20 "$LOGS/venv.log"; return 1; }
  else
    # Fallback: the only other sudo-free route on a PEP 668 image.
    python3 -m pip install --user --break-system-packages --quiet websockets >>"$LOGS/venv.log" 2>&1 \
      || { echo 'FATAL: no uv and pip --user failed'; tail -20 "$LOGS/venv.log"; return 1; }
    VENV=""   # use system python3
  fi
  PY="$VENV/bin/python"; [ -n "$VENV" ] || PY=python3
  "$PY" -c 'import websockets,sys; print("websockets", websockets.__version__, sys.version.split()[0])' \
    || { echo 'FATAL: websockets still not importable'; return 1; }
  echo "$PY" > "$RUN/py.path"
}

stop_mine() {
  for f in "$RUN"/gateway.pid "$RUN"/fake_llm.pid "$RUN"/backend.pid; do
    [ -f "$f" ] || continue
    pid=$(cat "$f")
    if kill -0 "$pid" 2>/dev/null; then
      # Only kill something whose command line is still ours - a recycled pid must not cost someone
      # their process.
      if tr '\0' ' ' < /proc/$pid/cmdline 2>/dev/null | grep -qE 'gateway\.py|fake_llm\.py|backend\.py'; then
        kill "$pid" 2>/dev/null; echo "stopped $(basename "$f" .pid) pid=$pid"
      fi
    fi
    rm -f "$f"
  done
}

start_stack() {
  stop_mine
  need_goose || return 1
  need_venv || return 1

  say 'starting the stub model (so the proof does not depend on a GPU)'
  # STUB_SLOW_SECS is the concurrency arm's lever: each SLOW-9 request sleeps this long, so the three
  # POSTs (milliseconds apart) cannot all be accepted as 'running' unless the cap itself is broken.
  # The control flaked with the 6s default; 12s is comfortably longer than the arm's own runtime.
  STUB_SLOW_SECS="${STUB_SLOW_SECS:-12}" nohup python3 "$SRC/fake_llm.py" "$LLM_PORT" >"$LOGS/fake_llm.log" 2>&1 &
  echo $! > "$RUN/fake_llm.pid"
  for _ in $(seq 40); do
    curl -sf "http://127.0.0.1:$LLM_PORT/v1/models" >/dev/null && { echo "stub model up on $LLM_PORT"; break; }
    sleep 0.25
  done
  curl -sf "http://127.0.0.1:$LLM_PORT/v1/models" >/dev/null || { echo 'FATAL: stub model never came up'; tail -20 "$LOGS/fake_llm.log"; return 1; }

  say 'starting the gateway (workers are started per user on first use)'
  nohup python3 "$SRC/gateway.py" --port "$GW_PORT" --goose "$GOOSE_BIN" \
      --homes "$BASE/homes" --static "$SRC/dist" \
      --env "GOOSE_PROVIDER=openai" --env "GOOSE_MODEL=cowtest" \
      --env "OPENAI_HOST=http://127.0.0.1:$LLM_PORT" --env "OPENAI_API_KEY=none" \
      >"$LOGS/gateway.log" 2>&1 &
  echo $! > "$RUN/gateway.pid"
  for _ in $(seq 40); do
    curl -sf "http://127.0.0.1:$GW_PORT/healthz" >/dev/null && { echo "gateway up on $GW_PORT"; break; }
    sleep 0.25
  done
  curl -sf "http://127.0.0.1:$GW_PORT/healthz" >/dev/null || {
    echo 'FATAL: gateway never came up'; tail -30 "$LOGS/gateway.log"; return 1; }
}

prove() {
  say 'running the known-answer control'
  PY=$(cat "$RUN/py.path" 2>/dev/null || echo "$VENV/bin/python")
  GW_PORT="$GW_PORT" LLM_PORT="$LLM_PORT" PROOF_CWD=/tmp "$PY" "$SRC/prove_goose_web.py"
  rc=$?
  say 'gateway log (last 30 lines)'
  tail -30 "$LOGS/gateway.log"
  return $rc
}

start_backend() {
  stop_mine
  need_goose || return 1
  need_venv || return 1
  PY=$(cat "$RUN/py.path" 2>/dev/null || echo "$VENV/bin/python")
  for f in backend.py profiles.yaml ui/index.html ui/app.js prove_backend.py; do
    [ -f "$SRC/$f" ] || { echo "FATAL: $SRC/$f missing (ship it)"; return 1; }
  done

  say 'starting the stub model'
  STUB_SLOW_SECS="${STUB_SLOW_SECS:-12}" nohup python3 "$SRC/fake_llm.py" "$LLM_PORT" >"$LOGS/fake_llm.log" 2>&1 &
  echo $! > "$RUN/fake_llm.pid"
  for _ in $(seq 40); do
    curl -sf "http://127.0.0.1:$LLM_PORT/v1/models" >/dev/null && break; sleep 0.25
  done

  say 'starting the BACKEND (browser talks only to /api/*; it owns the ACP socket)'
  # Never start a server behind a stranger: an old instance on the same port would answer the control.
  if ss -ltn 2>/dev/null | grep -q ":$GW_PORT "; then
    echo "  port $GW_PORT busy; stopping our own tools by path"
    pkill -f "$SRC/backend.py" 2>/dev/null
    pkill -f "$SRC/gateway.py" 2>/dev/null
    sleep 1
  fi
  if ss -ltn 2>/dev/null | grep -q ":$GW_PORT "; then
    echo "FATAL: something we do not own is listening on $GW_PORT"; ss -ltnp 2>/dev/null | grep ":$GW_PORT "
    return 1
  fi
  # profiles.yaml points at the stub for this proof run: copy it and rewrite the three hosts, so the
  # arms below test the real code path (health probe, grey-out, OPENAI_HOST) without the fleet.
  mkdir -p "$BASE/conf"
  sed -e "s#http://10.58.1.2:8000#http://127.0.0.1:$LLM_PORT#" \
      -e "s#http://10.58.1.1:8000#http://127.0.0.1:$LLM_PORT#" \
      -e "s#http://10.24.1.1:8000#http://127.0.0.1:$LLM_PORT#" \
      "$SRC/profiles.yaml" > "$BASE/conf/profiles.yaml"
  nohup "$PY" "$SRC/backend.py" --port "$GW_PORT" --goose "$GOOSE_BIN" \
      --homes "$BASE/homes" --profiles "$BASE/conf/profiles.yaml" --ui "$SRC/ui" \
      --bind 10.0.0.0/24 ${DEV_USER:+--dev-user "$DEV_USER"} \
      >"$LOGS/backend.log" 2>&1 &
  BPID=$!
  echo $BPID > "$RUN/backend.pid"
  # Verify OUR process is the one answering. A stale server on the same port answers /healthz happily,
  # and then 'backend up' means nothing (it did exactly that, while a dead-but-not-really-old instance
  # served the previous build's error text).
  for _ in $(seq 60); do
    if ! kill -0 $BPID 2>/dev/null; then
      echo 'FATAL: backend exited immediately'; tail -30 "$LOGS/backend.log"; return 1
    fi
    curl -sf "http://127.0.0.1:$GW_PORT/healthz" >/dev/null && { echo "backend up on $GW_PORT (pid $BPID)"; return 0; }
    sleep 0.5
  done
  echo 'FATAL: backend never became healthy'; tail -30 "$LOGS/backend.log"; return 1
}

prove_backend() {
  say 'running the BACKEND control'
  PY=$(cat "$RUN/py.path" 2>/dev/null || echo "$VENV/bin/python")
  # PROFILES lets the Settings-panel arms write the real fixture and restore it; without it they fail
  # loudly instead of being skipped (an arm that cannot fire is an arm that did not run).
  GW_PORT="$GW_PORT" LLM_PORT="$LLM_PORT" PROFILES="$BASE/conf/profiles.yaml" \
      "$PY" "$SRC/prove_backend.py"
  rc=$?
  say 'backend log (last 25)'
  tail -25 "$LOGS/backend.log"
  return $rc
}

case "${1:-up}" in
  up)        start_stack && prove ;;
  backend)   start_backend && prove_backend ;;
  prove)     prove ;;
  prove-backend) prove_backend ;;
  down)      stop_mine; [ -f "$RUN/backend.pid" ] && { kill "$(cat "$RUN/backend.pid")" 2>/dev/null; rm -f "$RUN/backend.pid"; } ;;
  *)         echo 'usage: web_up.sh [up|backend|prove|prove-backend|down]'; exit 2 ;;
esac
