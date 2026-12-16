#!/usr/bin/env bash
# Linux parity for cow/cow-goose.ps1: build / test / install our fork the way CI does.
#
#   ./cow-goose.sh build      # cargo release goose-cli, then electron forge -> out/make/*.deb|*.rpm
#   ./cow-goose.sh test       # the same feature set CI uses (goose's default features are empty)
#   ./cow-goose.sh install    # sudo dpkg -i the deb (or dnf install the rpm) - asks, never surprises
#   ./cow-goose.sh artifacts  # just print what was produced
#
# Toolchain: with no sudo (WSL), source the user-local env built by webapp/wsl_setup.sh -
# conda-forge gives gcc/make/pkg-config/node, rustup gives cargo. With root, install the
# distro packages from BUILDING_LINUX.md instead.
set -uo pipefail
REPO="${GOOSE_REPO:-$HOME/cowgoose}"
TARGET=x86_64-unknown-linux-gnu
CARGO_TARGET_DIR="${CARGO_TARGET_DIR:-$HOME/cowgoose-target}"
FEATURES='rustls-tls,code-mode,tree-sitter,live-voice,scheduler,platform-apps,chat-recall,acp-http'
OUT_DIR="${ARTIFACT_DIR:-$HOME/cowgoose-artifacts}"

say() { printf '[%s] %s\n' "$(date +%H:%M:%S)" "$*"; }
die() { say "FAIL: $*"; exit 1; }

use_toolchain() {
  [ -d "$HOME/miniforge3" ] && { source "$HOME/miniforge3/etc/profile.d/conda.sh"; conda activate cow 2>/dev/null || true; }
  [ -d "$HOME/.cargo/bin" ] && export PATH="$HOME/.cargo/bin:$PATH"
  export CARGO_TARGET_DIR CC="${CC:-x86_64-conda-linux-gnu-gcc}" CXX="${CXX:-x86_64-conda-linux-gnu-g++}"
  # conda ships a prefixed gcc, and cargo asks for a linker literally named `cc`. Tell cargo which
  # one to use (and point C/C++ at the same compiler) or every build script dies with "linker cc not found".
  if ! command -v cc >/dev/null 2>&1; then
    for c in x86_64-conda-linux-gnu-gcc gcc; do
      if command -v "$c" >/dev/null 2>&1; then
        export CARGO_TARGET_X86_64_UNKNOWN_LINUX_GNU_LINKER="$c" CC="$c" CXX="${c%-gcc}-g++"
        say "linker: $c (no plain cc on PATH)"
        break
      fi
    done
  fi
  # bindgen (tree-sitter et al.) needs libclang; cmake and pkg-config show up for other build scripts.
  if [ -z "${LIBCLANG_PATH:-}" ]; then
    for d in "$CONDA_PREFIX/lib" /usr/lib/llvm-19/lib /usr/lib/llvm-18/lib /usr/lib/x86_64-linux-gnu; do
      if ls "$d"/libclang.so* >/dev/null 2>&1; then export LIBCLANG_PATH="$d"; say "LIBCLANG_PATH=$d"; break; fi
    done
  fi
  if [ -z "${LIBCLANG_PATH:-}" ] && command -v conda >/dev/null 2>&1; then
    say 'libclang missing - conda install libclang cmake (once)'
    conda install -y -n cow -c conda-forge libclang cmake libclang-version16 >/dev/null 2>&1 || \
      conda install -y -n cow -c conda-forge libclang cmake >/dev/null 2>&1 || true
    [ -f "$CONDA_PREFIX/lib/libclang.so" ] && export LIBCLANG_PATH="$CONDA_PREFIX/lib" && say "LIBCLANG_PATH=$CONDA_PREFIX/lib"
  fi
  command -v cmake >/dev/null 2>&1 || say 'note: no cmake on PATH - if a build script needs it, conda install -n cow -c conda-forge cmake'
  # clang (via bindgen) cannot see the conda gcc's own headers, so ggml.h dies on 'stdbool.h not found'.
  if [ -n "${CONDA_PREFIX:-}" ] && [ -d "$CONDA_PREFIX/include" ]; then
    export BINDGEN_EXTRA_CLANG_ARGS="${BINDGEN_EXTRA_CLANG_ARGS:-} -isystem $CONDA_PREFIX/include -isystem $CONDA_PREFIX/$HOST/include -isystem $CONDA_PREFIX/lib/gcc/$HOST/14"
    say "BINDGEN_EXTRA_CLANG_ARGS set for the conda sysroot"
  fi
  command -v cargo >/dev/null || die 'no cargo - run webapp/wsl_setup.sh (or apt install rustup)'
  command -v make  >/dev/null || die 'no make  - run webapp/wsl_setup.sh'
  command -v node  >/dev/null || die 'no node  - run webapp/wsl_setup.sh (careful: the Windows shim on PATH breaks in WSL)'
  say "cargo $(cargo -V)  node $(node -v)  npm $(npm -v)"
}

sync_repo() {
  if [ ! -d "$REPO/.git" ]; then
    say "cloning cow/upgrade-1.62.0 into $REPO"
    git clone --depth 50 -b cow/upgrade-1.62.0 https://github.com/cowrevenge/goose "$REPO" || die 'clone failed'
  else
    ( cd "$REPO" && git fetch origin cow/upgrade-1.62.0 && git reset --hard origin/cow/upgrade-1.62.0 ) || die 'update failed'
  fi
  ( cd "$REPO" && say "HEAD $(git log -1 --oneline)" )
}

do_build() {
  use_toolchain; sync_repo
  # Linux builds skip `local-inference`: on this side the model always comes from a separate server
  # (Strata / vLLM / LiteLLM over OpenAI-compatible HTTP), so llama.cpp is dead weight - and it is the
  # one dependency that needs clang+cmake+fortran to build. Same shape as the CI feature set.
  local feats="${GOOSE_FEATURES:-rustls-tls,code-mode,tree-sitter,live-voice,scheduler,platform-apps,chat-recall,acp-http,system-keyring,bundled-mcp}"
  say '=== backend: cargo build --release -p goose-cli'
  say "    features: $feats"
  ( cd "$REPO" && cargo build --release -p goose-cli --target "$TARGET" --no-default-features --features "$feats" ) || die 'cargo build failed'
  BIN="$CARGO_TARGET_DIR/$TARGET/release/goose"
  [ -x "$BIN" ] || die "no binary at $BIN"
  say "backend built: $(du -h "$BIN" | cut -f1)"

  say '=== desktop: electron forge (deb + rpm + zip)'
  ( cd "$REPO/ui/desktop" && npm ci && npm run package ) || die 'desktop package failed'
  mkdir -p "$OUT_DIR"
  find "$REPO/ui/desktop/out" -maxdepth 3 \( -name '*.deb' -o -name '*.rpm' -o -name '*.zip' \) -print \
    -exec cp -f {} "$OUT_DIR"/ \; 2>/dev/null || true
  say "artifacts in $OUT_DIR:"; ls -1 "$OUT_DIR" 2>/dev/null || say '  (none - check the forge output above)'
}

do_test() {
  use_toolchain; sync_repo
  say '=== cargo test -p goose -p goose-cli (CI feature set)'
  ( cd "$REPO" && for p in goose goose-cli; do
      cargo test -p "$p" --no-default-features --features "$FEATURES" --target "$TARGET" --all-targets
    done )
}

do_install() {
  local deb rpm
  deb=$(ls -1t "$OUT_DIR"/*.deb 2>/dev/null | head -1)
  rpm=$(ls -1t "$OUT_DIR"/*.rpm 2>/dev/null | head -1)
  if [ -n "$deb" ]; then
    say "sudo dpkg -i $deb"
    sudo dpkg -i "$deb" || die 'dpkg failed (try: sudo apt -f install)'
  elif [ -n "$rpm" ]; then
    say "sudo dnf install $rpm"
    sudo dnf install -y "$rpm" || die 'dnf failed'
  else
    say 'no deb/rpm built yet - run: ./cow-goose.sh build'
    exit 2
  fi
  say 'now seed the provider:  ~/cowgoose/cow/linux/bootstrap.sh --gateway http://<llm-server>:8080 --model <name> --apply'
}

case "${1:-build}" in
  build) do_build ;;
  test) do_test ;;
  install) do_install ;;
  artifacts) ls -l "$OUT_DIR" 2>/dev/null || say "nothing in $OUT_DIR yet" ;;
  *) echo "usage: $0 {build|test|install|artifacts}"; exit 2 ;;
esac
