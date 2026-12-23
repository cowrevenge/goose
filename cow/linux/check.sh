#!/usr/bin/env bash
# Linux/WSL parity for cow/check.ps1: fast preflight before a build.
#   cow/linux/check.sh         -> UI typecheck + ESLint (0 warnings) + i18n, Prettier check, and cargo fmt
#   cow/linux/check.sh --full  -> also runs the UI test suite and clippy with CI's feature set
set -uo pipefail

FULL=0
[ "${1:-}" = '--full' ] && FULL=1
REPO="${GOOSE_REPO:-$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)}"
DESKTOP="$REPO/ui/desktop"
FEATURES='rustls-tls,code-mode,tree-sitter,live-voice,scheduler,platform-apps,chat-recall,acp-http'
FAILED=()

# Use the same user-local toolchain as cow/linux/cow-goose.sh when it is present.
if [ -d "$HOME/miniforge3" ] && [ -f "$HOME/miniforge3/etc/profile.d/conda.sh" ]; then
  # shellcheck disable=SC1091
  source "$HOME/miniforge3/etc/profile.d/conda.sh"
  conda activate cow 2>/dev/null || true
fi
[ -d "$HOME/.cargo/bin" ] && export PATH="$HOME/.cargo/bin:$PATH"
export PATH=$(printf '%s' "$PATH" | tr ':' '\n' | grep -v '^/mnt/' | paste -sd:)

for tool in node pnpm cargo; do
  command -v "$tool" >/dev/null 2>&1 || { echo "ERROR: $tool not found on PATH"; exit 1; }
done
# Same portable-Node rule as cow/check.ps1: when PATH has another major, put a node-v24*-linux-x64
# unpacked under ~/tools first for this run (the conda cow env here ships Node 22.x). Nothing installed changes.
case "$(node -v 2>/dev/null || echo none)" in
  v24.*) ;;
  *)
    portable_node=$(ls -d "$HOME"/tools/node-v24*-linux-x64 2>/dev/null | sort | tail -1)
    if [ -n "${portable_node:-}" ] && [ -x "$portable_node/bin/node" ]; then
      export PATH="$portable_node/bin:$PATH"
      echo "Using the portable Node at $portable_node ($(node -v))"
    fi
    ;;
esac
NODE_VERSION=$(node -v 2>/dev/null || echo none)
case "$NODE_VERSION" in
  v24.*) ;;
  *)
    echo "NOTE: .nvmrc pins Node 24.22.3 (ui/desktop engines ^24.22.3); found $NODE_VERSION. Unpack one under ~/tools:"
    echo '  curl -fsSL -o /tmp/node24.tar.xz https://nodejs.org/dist/v24.22.3/node-v24.22.3-linux-x64.tar.xz; tar -xf /tmp/node24.tar.xz -C ~/tools'
    ;;
esac

run_check() {
  local name="$1"
  shift
  local start=$SECONDS
  echo "=== $name ==="
  if "$@"; then
    echo "PASS  $name  ($((SECONDS - start))s)"
  else
    echo "FAIL  $name  ($((SECONDS - start))s)"
    FAILED+=("$name")
  fi
}

ui_lint() { ( cd "$DESKTOP" && pnpm run lint:check ); }
ui_format() { ( cd "$DESKTOP" && pnpm run format:check ); }
rust_fmt() { ( cd "$REPO" && cargo fmt --all -- --check ); }
ui_tests() { ( cd "$DESKTOP" && CI=1 pnpm run test:run ); }
rust_clippy() { ( cd "$REPO" && cargo clippy -p goose -p oi-kit-provider-types -p oi-kit-providers --all-targets --no-default-features --features "$FEATURES" -- -D warnings ); }

if [ ! -d "$DESKTOP/node_modules" ]; then
  ( cd "$REPO/ui" && pnpm install --frozen-lockfile ) || { echo 'ERROR: pnpm install failed'; exit 1; }
fi

run_check 'UI lint:check (typecheck + ESLint + i18n)' ui_lint
run_check 'UI format:check (Prettier)' ui_format
run_check 'Rust cargo fmt --check' rust_fmt

if [ "$FULL" = 1 ]; then
  run_check 'UI tests (vitest)' ui_tests
  # Same linker/libclang setup cow-goose.sh needs on a no-sudo WSL conda toolchain.
  if [ -n "${CONDA_PREFIX:-}" ]; then
    export CC="${CC:-x86_64-conda-linux-gnu-gcc}"
    export CXX="${CXX:-x86_64-conda-linux-gnu-g++}"
    if ! command -v cc >/dev/null 2>&1; then
      export CARGO_TARGET_X86_64_UNKNOWN_LINUX_GNU_LINKER="$CC"
    fi
    [ -d "$CONDA_PREFIX/lib" ] && export LIBCLANG_PATH="${LIBCLANG_PATH:-$CONDA_PREFIX/lib}"
    export BINDGEN_EXTRA_CLANG_ARGS="${BINDGEN_EXTRA_CLANG_ARGS:-} -isystem $CONDA_PREFIX/include -isystem $CONDA_PREFIX/$HOST/include -isystem $CONDA_PREFIX/lib/gcc/$HOST/14"
  fi
  run_check 'Rust clippy (CI feature set, warnings denied)' rust_clippy
fi

echo
if [ "${#FAILED[@]}" -gt 0 ]; then
  echo "PREFLIGHT FAILED: ${FAILED[*]}"
  exit 1
fi
echo 'PREFLIGHT OK'
