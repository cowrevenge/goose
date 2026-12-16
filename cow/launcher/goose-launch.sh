#!/usr/bin/env bash
# Launch our goose on Linux - one entry point, our env, no surprises.
#
#   goose-launch.sh                      # desktop app if installed, else tell you what to install
#   goose-launch.sh --serve [--port 3284] [--home DIR]   # headless ACP backend for the web client
#   goose-launch.sh --cli -- run -t "hi" # use the CLI
#
# Sets GOOSE_DISABLE_AUTO_UPDATE=1 (our build must not replace itself with an upstream release) and
# honours GOOSE_PATH_ROOT for a per-user home (crates/goose/src/config/paths.rs).
set -uo pipefail

MODE=desktop
PORT=3284
HOME_DIR="${GOOSE_PATH_ROOT:-$HOME/.goose-cow}"
while [ $# -gt 0 ]; do
  case "$1" in
    --serve) MODE=serve; shift ;;
    --cli) MODE=cli; shift ;;
    --port) PORT="$2"; shift 2 ;;
    --home) HOME_DIR="$2"; shift 2 ;;
    -h|--help) sed -n '2,10p' "$0"; exit 0 ;;
    --) shift; break ;;
    *) break ;;
  esac
done

find_bin() { # $1 = basename
  for c in "$HOME/.local/bin/$1" /usr/local/bin/"$1" /usr/bin/"$1" \
           "$HOME/cowgoose-target/x86_64-unknown-linux-gnu/release/$1" \
           "/opt/Goose/resources/bin/$1"; do
    [ -x "$c" ] && { printf '%s\n' "$c"; return 0; }
  done
  command -v "$1" 2>/dev/null && return 0
  return 1
}

export GOOSE_DISABLE_AUTO_UPDATE=1
export GOOSE_PATH_ROOT="$HOME_DIR"
mkdir -p "$HOME_DIR" 2>/dev/null || true
echo "goose-launch: mode=$MODE GOOSE_PATH_ROOT=$HOME_DIR GOOSE_DISABLE_AUTO_UPDATE=$GOOSE_DISABLE_AUTO_UPDATE"

case "$MODE" in
  serve)
    BIN=$(find_bin goose) || { echo 'no goose binary - run cow/linux/cow-goose.sh build, or install the .deb'; exit 3; }
    [ -n "${GOOSE_SERVER__SECRET_KEY:-}" ] || echo '  note: GOOSE_SERVER__SECRET_KEY is unset, so the endpoint is unauthenticated'
    echo "  $BIN serve --host 127.0.0.1 --port $PORT"
    exec "$BIN" serve --host 127.0.0.1 --port "$PORT" "$@"
    ;;
  cli)
    BIN=$(find_bin goose) || { echo 'no goose binary'; exit 3; }
    exec "$BIN" "$@"
    ;;
  desktop)
    APP=$(find_bin goose-desktop) || APP=$(command -v goose-desktop || true)
    [ -n "${APP:-}" ] || {
      for c in /opt/Goose/goose /usr/bin/goose-desktop "$HOME/.local/bin/goose-desktop"; do
        [ -x "$c" ] && APP="$c" && break
      done
    }
    if [ -n "${APP:-}" ]; then echo "  $APP"; exec "$APP" "$@"; fi
    for c in "$HOME"/cowgoose-artifacts/Goose*.deb "$HOME"/cowgoose-artifacts/Goose*.rpm; do
      [ -e "$c" ] && { echo "not installed yet - built artifact ready: $c"; echo "sudo dpkg -i \"$c\"   (or: cow/linux/cow-goose.sh install)"; exit 0; }
    done
    echo 'no desktop app installed and no artifact built - see cow/linux/README.md'
    exit 4
    ;;
esac
