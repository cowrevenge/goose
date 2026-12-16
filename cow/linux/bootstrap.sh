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

# 4. skills we ship in the repo (page-reader style helpers), if any are present.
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
