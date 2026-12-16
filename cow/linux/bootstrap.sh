#!/usr/bin/env bash
# cow bootstrap: give a Linux user the goose setup we run on Windows.
#
# Writes the provider file that points the app at YOUR model server, plus the hints/permission/skills
# files our build expects. It never clobbers silently: every existing file it would replace gets a
# timestamped .bak first. Default is --dry-run; pass --apply to write.
#
#   ./bootstrap.sh --gateway http://gpu01.internal:8080 --model qwen3.8-flash-next-nvfp4-abliterated-qad
#   ./bootstrap.sh --gateway https://litellm.internal --key sk-... --control http://gpu01.internal:8081 --apply
#
# Where it writes follows goose itself: crates/goose/src/config/paths.rs - GOOSE_PATH_ROOT wins
# (then $ROOT/config), then GOOSE_CONFIG_DIR, then the XDG config dir.
#
# It also sets up the two things a Linux box is missing for our skills/tools: uv (for the web-search
# skill's `uvx ddgs`) and screen grabbers via grab_get.py - skip either with --no-uv / --no-grab.
set -euo pipefail

DRY=1
GATEWAY=''
CONTROL=''
MODEL=''
KEY=''
NAME='cow_gateway'
STAMP="$(date +%Y%m%d-%H%M%S)"
REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

while [[ $# -gt 0 ]]; do
  case "$1" in
    --gateway) GATEWAY="$2"; shift 2 ;;
    --control) CONTROL="$2"; shift 2 ;;
    --model) MODEL="$2"; shift 2 ;;
    --key) KEY="$2"; shift 2 ;;
    --name) NAME="$2"; shift 2 ;;
    --apply) DRY=0; shift ;;
    --no-uv) NO_UV=1; shift ;;
    --no-grab) NO_GRAB=1; shift ;;
    --dry-run) DRY=1; shift ;;
    -h|--help) sed -n '2,12p' "${BASH_SOURCE[0]}"; exit 0 ;;
    *) echo "unknown argument: $1" >&2; exit 2 ;;
  esac
done

if [[ -z "$GATEWAY" ]]; then
  echo 'need --gateway http(s)://host:port of your OpenAI-compatible model server' >&2
  exit 2
fi

CFG="${GOOSE_CONFIG_DIR:-}"
if [[ -n "${GOOSE_PATH_ROOT:-}" ]]; then CFG="$GOOSE_PATH_ROOT/config"; fi
if [[ -z "$CFG" ]]; then CFG="${XDG_CONFIG_HOME:-$HOME/.config}/goose"; fi
if [[ ! -d "$CFG" && $DRY -eq 0 ]]; then mkdir -p "$CFG"; fi

say() { printf '%s\n' "$*"; }
backup() { # $1 = path we are about to write
  if [[ -f "$1" ]]; then
    if [[ $DRY -eq 0 ]]; then cp -p "$1" "$1.bak-$STAMP"; say "  backed up  $1 -> $(basename "$1").bak-$STAMP"; fi
  fi
}
write() { # $1 = path, $2 = content
  if [[ $DRY -eq 0 ]]; then mkdir -p "$(dirname "$1")"; printf '%s\n' "$2" > "$1"; fi
  say "  ${DRY_LABEL} $1"
}

DRY_LABEL='would write'
[[ $DRY -eq 0 ]] && DRY_LABEL='wrote'

say "cow bootstrap  target config dir: $CFG"
[[ $DRY -eq 1 ]] && say '(dry run - pass --apply to write)'

# 1. the provider that points the app at your LLM server. Same shape as the file this repo's author
#    uses on Windows (custom_providers/custom_strata.json), which is why model_switch_url is here:
#    it is our fork's patch for switching models from the UI without restarting the server.
MODEL_JSON=''
if [[ -n "$MODEL" ]]; then
  MODEL_JSON='{"name":"'"$MODEL"'","context_limit":262144,"supports_vision":true,"reasoning":true,"reasoning_efforts":["none","low","medium","xhigh"]}'
fi
HEADERS='{}'
if [[ -n "$KEY" ]]; then HEADERS='{"Authorization": "Bearer '"$KEY"'"}'; fi
SWITCH='null'
if [[ -n "$CONTROL" ]]; then SWITCH='"'${CONTROL%/}'/model"'; fi

PROVIDER=$(cat <<JSON
{
  "name": "$NAME",
  "engine": "openai",
  "display_name": "Cow gateway",
  "api_key_env": "",
  "base_url": "${GATEWAY%/}/v1",
  "models": [$MODEL_JSON],
  "headers": $HEADERS,
  "supports_streaming": true,
  "requires_auth": false,
  "skip_canonical_filtering": false,
  "preserves_thinking": true,
  "model_switch_url": $SWITCH
}
JSON
)
backup "$CFG/custom_providers/$NAME.json"
write "$CFG/custom_providers/$NAME.json" "$PROVIDER"

# 2. hints: the file goose reads for standing instructions. Only create it if absent.
if [[ ! -f "$CFG/.goosehints" ]]; then
  write "$CFG/.goosehints" '# goose hints (cow bootstrap)
- PowerShell is not available; this is Linux. Use bash/sh and write .py files rather than
  python -c with nested quotes.
- Report results in a compact table with file:line references. Do not narrate.'
fi

# 3. permission presets, so the tool-approval prompts behave like our box.
if [[ ! -f "$CFG/permission.yaml" ]]; then
  write "$CFG/permission.yaml" 'permissions:
  developer:
    shell: confirm_once_per_session
    edit: confirm
    read: allow'
fi

# 4. uv: upstream's own web-search skill (crates/goose/src/skills/builtins/web_search.md) runs
#    `uvx ddgs`, and nothing else in this stack installs uv. User-local install, no root.
if command -v uv >/dev/null 2>&1; then
  say "  uv present: $(command -v uv) ($(uv --version 2>/dev/null | head -1))"
elif [[ $DRY -eq 1 ]]; then
  say '  would install uv (user-local, no root) for the web-search skill'
elif [[ "${NO_UV:-0}" == '1' ]]; then
  say '  uv skipped (--no-uv); the web-search skill will need it later'
else
  say '  installing uv (user-local, no root)'
  if curl -LsSf https://astral.sh/uv/install.sh | sh >/dev/null 2>&1; then
    export PATH="$HOME/.local/bin:$PATH"
    if command -v uv >/dev/null 2>&1; then
      say "    uv installed: $(uv --version 2>/dev/null | head -1)"
      grep -qs 'HOME/.local/bin' "$HOME/.profile" || printf '\nexport PATH="$HOME/.local/bin:$PATH"\n' >> "$HOME/.profile"
    else
      say '    installer ran but uv is not on PATH - add $HOME/.local/bin to PATH'
    fi
  else
    say '    uv install failed (no network?) - later: curl -LsSf https://astral.sh/uv/install.sh | sh'
  fi
fi

# 4b. screen capture. ComputerController on Linux is "save a screen capture, then read the file", but
#     a cloud WSL image ships no grabber and conda-forge has none either. grab_get.py gets the real
#     tools with no sudo (apt-get download + dpkg-deb -x into ~/.local); screen_shot.py is the tool
#     the extension instructions name, and --selftest proves the path with known colours.
have_grab=0
for t in maim scrot grim import; do
  if command -v "$t" >/dev/null 2>&1 || [[ -x "$HOME/.local/bin/$t" ]]; then have_grab=1; fi
done
if [[ $have_grab -eq 1 ]]; then
  say '  screen capture tools present (maim/scrot/grim/import on PATH or in ~/.local/bin)'
elif [[ $DRY -eq 1 ]]; then
  say '  would install screen grabbers (maim/scrot/grim/xdotool) via cow/linux/grab_get.py - no sudo'
elif [[ "${NO_GRAB:-0}" == '1' ]]; then
  say '  grabbers skipped (--no-grab); screen capture will fall back to python-xlib'
else
  say '  installing screen grabbers (no sudo: apt-get download + dpkg-deb -x into ~/.local)'
  if python3 "$REPO_DIR/linux/grab_get.py" >/dev/null 2>&1; then
    say "    done - check with: python3 $REPO_DIR/linux/screen_shot.py --selftest"
  else
    say "    grab_get.py failed (no network?) - later: python3 $REPO_DIR/linux/grab_get.py"
  fi
fi

# python-xlib + Pillow are the no-tool fallback inside screen_shot.py (both are pip installs).
if [[ $DRY -eq 0 ]] && ! python3 -c 'import Xlib, PIL' >/dev/null 2>&1; then
  say '  installing python3-xlib + Pillow (the fallback grabber)'
  python3 -m pip install --user --quiet python3-xlib pillow >/dev/null 2>&1 \
    || say '    pip install failed - run: python3 -m pip install --user python3-xlib pillow'
fi

# 5. skills we ship in the repo (page-reader style helpers), if any are present.
if [[ -d "$REPO_DIR/linux/assets/skills" ]]; then
  mkdir -p "$HOME/.agents/skills"
  for s in "$REPO_DIR"/linux/assets/skills/*/; do
    [[ -d "$s" ]] || continue
    if [[ $DRY -eq 0 ]]; then cp -r "$s" "$HOME/.agents/skills/"; fi
    say "  ${DRY_LABEL} $HOME/.agents/skills/$(basename "$s")"
  done
fi

# 5. our build must not replace itself with an upstream release.
if [[ $DRY -eq 0 ]] && ! grep -qs GOOSE_DISABLE_AUTO_UPDATE "$HOME/.profile"; then
  printf '\nexport GOOSE_DISABLE_AUTO_UPDATE=1\n' >> "$HOME/.profile"
  say '  added GOOSE_DISABLE_AUTO_UPDATE=1 to ~/.profile'
fi

say 'done.'
say "next: start the app and pick provider '$NAME' / model '${MODEL:-<none set>}' in Settings."
say "or headless: goose serve --host 0.0.0.0 --port 32845   (then point a browser ACP client at /acp)"
