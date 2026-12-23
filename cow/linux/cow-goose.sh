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
# Which branch of our fork this builds. It used to be baked to cow/upgrade-1.62.0 in three places, so
# upgrading the fork silently kept building the old branch (and `git reset --hard` in sync_repo would
# undo whatever you had checked out). Override for another branch: GOOSE_BRANCH=<branch> ./cow-goose.sh build
BRANCH="${GOOSE_BRANCH:-cow/upgrade-1.63.0}"
CARGO_TARGET_DIR="${CARGO_TARGET_DIR:-$HOME/cowgoose-target}"
FEATURES='rustls-tls,code-mode,tree-sitter,live-voice,scheduler,platform-apps,chat-recall,acp-http'
OUT_DIR="${ARTIFACT_DIR:-$HOME/cowgoose-artifacts}"

say() { printf '[%s] %s\n' "$(date +%H:%M:%S)" "$*"; }
die() { say "FAIL: $*"; exit 1; }

use_toolchain() {
  [ -d "$HOME/miniforge3" ] && { source "$HOME/miniforge3/etc/profile.d/conda.sh"; conda activate cow 2>/dev/null || true; }
  [ -d "$HOME/.cargo/bin" ] && export PATH="$HOME/.cargo/bin:$PATH"
  # The desktop build pins Node 24 (ui/desktop/package.json engines, .nvmrc). conda's cow env ships 22.x,
  # so prefer a portable node-v24*-linux-x64 unpacked under ~/tools - the same rule cow-goose.ps1 applies
  # to C:\tools on Windows. Nothing installed changes; PATH moves for this run only.
  portable_node=$(ls -d "$HOME"/tools/node-v24*-linux-x64 2>/dev/null | sort | tail -1)
  if [ -n "$portable_node" ] && [ -x "$portable_node/bin/node" ]; then
    export PATH="$portable_node/bin:$PATH"
    say "portable Node: $portable_node ($(node -v))"
  fi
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
  # Bash reads a script lazily by byte offset. Re-syncing partway through this file lets
  # `git reset --hard` rewrite the very script we are executing, and the remaining lines get skipped -
  # which is how a committed `cp` into ui/desktop/src/bin silently never ran. Sync once per process.
  [ "${COW_SYNCED:-}" = '1' ] && return 0
  if [ ! -d "$REPO/.git" ]; then
    say "cloning $BRANCH into $REPO"
    git clone --depth 50 -b "$BRANCH" https://github.com/cowrevenge/goose "$REPO" || die 'clone failed'
  else
    # FETCH_HEAD, not origin/$BRANCH: on a clone that never had this branch, `git fetch origin <branch>`
    # updates FETCH_HEAD but not the remote-tracking ref, so the reset dies with "ambiguous argument"
    # and a version upgrade silently never builds (it did exactly that for cow/upgrade-1.63.0).
    (
      cd "$REPO" || exit 1
      git fetch origin "$BRANCH" || exit 1
      # Never throw local work away silently: a dirty checkout or commits that are not on the fetched
      # branch is how an hour of fixes disappears. COW_SYNC_FORCE=1 restores the old reset --hard.
      if [ "${COW_SYNC_FORCE:-}" != 1 ]; then
        if [ -n "$(git status --porcelain --untracked-files=no)" ]; then
          say "refusing to reset $REPO: tracked files have uncommitted changes (commit/stash them, or set COW_SYNC_FORCE=1)"
          exit 1
        fi
        if ! git merge-base --is-ancestor HEAD FETCH_HEAD; then
          say "refusing to reset $REPO: local commits are not on origin/$BRANCH (push them, or set COW_SYNC_FORCE=1 to discard)"
          exit 1
        fi
      fi
      git reset --hard FETCH_HEAD
    ) || die 'update failed'
  fi
  ( cd "$REPO" && say "HEAD $(git log -1 --oneline)" )
  export COW_SYNCED=1
}

do_desktop() {
  use_toolchain; sync_repo
  # The Windows box's npm/pnpm shim sits on PATH inside WSL (/mnt/c/Users/.../npm/pnpm) and cannot
  # execute there. Drop every /mnt path so node/npm/pnpm resolve to the conda ones.
  export PATH=$(printf '%s' "$PATH" | tr ':' '\n' | grep -v '^/mnt/' | paste -sd:)
  command -v node >/dev/null || die 'no linux node'
  if ! command -v pnpm >/dev/null 2>&1; then
    say 'installing pnpm into the conda env (this repo is a pnpm workspace - npm ci has no lockfile)'
    npm i -g pnpm@10 >/dev/null || die 'pnpm install failed'
  fi
  say "pnpm $(pnpm -v)  node $(node -v)"

  BIN="${BIN:-}"
  for c in "$CARGO_TARGET_DIR/$TARGET/release/goose" "$REPO/target/release/goose"; do
    [ -x "$c" ] && BIN="$c" && break
  done
  [ -n "${BIN:-}" ] || die "backend not built yet - run: $0 build"
  mkdir -p "$REPO/ui/desktop/artifacts"
  cp -f "$BIN" "$REPO/ui/desktop/artifacts/internal-goose-$TARGET"
  say "staged backend for the app: ui/desktop/artifacts/internal-goose-$TARGET ($(du -h "$BIN" | cut -f1))"

  # The packaged app resolves the CLI as resources/bin/goose on non-Windows
  # (ui/desktop/src/.../gooseServe.ts binaryName), and forge bundles only extraResource ['src/bin', ...] -
  # which is exactly why upstream's justfile has a `copy-binary` recipe. Without that copy the .deb
  # ships an app with NO backend inside (measured: resources/bin held just the jbang/node/npx/uvx
  # launchers) and a Linux user would have to install goose separately, silently breaking the "same
  # thing I have on Windows" promise.
  #
  # It has to happen AFTER `pnpm install`: the ui workspace's postinstall rebuilds src/bin from the
  # @aaif/goose-binary-* packages (it logs "Failed to create bin ... goose-binary-linux-x64" when they
  # are not published), so a copy made before it is simply overwritten by the launcher set.
  stage_into_app() {
    mkdir -p "$REPO/ui/desktop/src/bin"
    cp -f "$BIN" "$REPO/ui/desktop/src/bin/goose"
    [ -x "$REPO/ui/desktop/src/bin/goose" ] || die "src/bin/goose missing after staging"
    say "staged backend into ui/desktop/src/bin/goose ($(du -h "$REPO/ui/desktop/src/bin/goose" | cut -f1))"
  }

  say '=== desktop: pnpm install + electron forge make (deb + rpm + zip)'
  ( cd "$REPO/ui" && pnpm install ) || die 'pnpm install failed'
  stage_into_app
  if ! ( cd "$REPO/ui/desktop" && pnpm run make ); then
    # forge's maker-rpm hard-fails the whole make when `rpmbuild` is missing (it is, on a no-sudo WSL).
    # Fall back to packaging + our own dpkg-deb builder so a Linux user still gets an installable .deb.
    say 'make failed (usually: no rpmbuild) - falling back to package + cow/linux/make-deb.sh'
    ( cd "$REPO/ui/desktop" && pnpm run package ) || die 'desktop package failed'
    # MAKE_DEB lets a caller point at a known-good copy: sync_repo's `git reset --hard` can rewrite the
    # repo's own scripts mid-run, and a stale make-deb.sh silently labels the deb with an old version.
    bash "${MAKE_DEB:-$REPO/cow/linux/make-deb.sh}" || die 'make-deb.sh failed'
    mkdir -p "$OUT_DIR"
    say "artifacts in $OUT_DIR:"; ls -1 "$OUT_DIR" 2>/dev/null || true
    return 0
  fi
  mkdir -p "$OUT_DIR"
  find "$REPO/ui/desktop/out" -maxdepth 4 \( -name '*.deb' -o -name '*.rpm' -o -name '*.zip' \) -print -exec cp -f {} "$OUT_DIR"/ \; 2>/dev/null || true
  say "artifacts in $OUT_DIR:"; ls -1 "$OUT_DIR" 2>/dev/null || say '  (none - check the forge output above)'
}

do_build() {
  use_toolchain; sync_repo
  # Linux builds skip `local-inference`: on this side the model always comes from a separate server
  # (Strata / vLLM / LiteLLM over OpenAI-compatible HTTP), so llama.cpp is dead weight - and it is the
  # one dependency that needs clang+cmake+fortran to build. Same shape as the CI feature set.
  local feats="${GOOSE_FEATURES:-rustls-tls,code-mode,tree-sitter,live-voice,scheduler,platform-apps,chat-recall,acp-http,system-keyring,bundled-mcp}"
  say '=== backend: cargo build --release -p goose-cli'
  say "    features: $feats"
  # Upstream's own recipe is `just release-binary` (justfile) and the distro deps are in
  # BUILDING_LINUX.md - prefer them when present so we stay on the road upstream maintains.
  if command -v just >/dev/null 2>&1 && ! [[ "${GOOSE_NO_JUST:-}" == '1' ]]; then
    ( cd "$REPO" && just release-binary ) || die 'just release-binary failed'
    BIN="$REPO/target/release/goose"
  else
    ( cd "$REPO" && cargo build --release -p goose-cli --target "$TARGET" --no-default-features --features "$feats" ) || die 'cargo build failed'
    BIN="$CARGO_TARGET_DIR/$TARGET/release/goose"
  fi
  [ -x "$BIN" ] || die "no binary at $BIN"
  say "backend built: $(du -h "$BIN" | cut -f1)"

  do_desktop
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
  desktop) do_desktop ;;
  test) do_test ;;
  install) do_install ;;
  artifacts) ls -l "$OUT_DIR" 2>/dev/null || say "nothing in $OUT_DIR yet" ;;
  *) echo "usage: $0 {build|test|install|artifacts}"; exit 2 ;;
esac
