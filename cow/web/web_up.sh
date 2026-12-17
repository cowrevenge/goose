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
  if [ -x "$VENV/bin/python" ] && "$VENV/bin/python" -c 'import websockets' 2>/dev/null; then
    echo "venv ok ($("$VENV/bin/python" -V 2>&1))"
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
    "$UV" pip install --python "$VENV/bin/python" --quiet websockets >>"$LOGS/venv.log" 2>&1 \
      || { echo 'FATAL: uv pip install websockets failed'; tail -20 "$LOGS/venv.log"; return 1; }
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
  for f in "$RUN"/gateway.pid "$RUN"/fake_llm.pid; do
    [ -f "$f" ] || continue
    pid=$(cat "$f")
    if kill -0 "$pid" 2>/dev/null; then
      # Only kill something whose command line is still ours - a recycled pid must not cost someone
      # their process.
      if tr '\0' ' ' < /proc/$pid/cmdline 2>/dev/null | grep -qE 'gateway\.py|fake_llm\.py'; then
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
  nohup python3 "$SRC/fake_llm.py" "$LLM_PORT" >"$LOGS/fake_llm.log" 2>&1 &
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
      --env "OPENAI_BASE_URL=http://127.0.0.1:$LLM_PORT/v1" --env "OPENAI_API_KEY=dummy" \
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

case "${1:-up}" in
  up)    start_stack && prove ;;
  prove) prove ;;
  down)  stop_mine ;;
  *)     echo 'usage: web_up.sh [up|prove|down]'; exit 2 ;;
esac
