# goose on Linux = what we run on Windows

Goal: a colleague on Linux installs **this build** (our patched desktop app, not upstream) and in
Settings points it at whatever model server they have. Two systems, as it already works on this box:
the app (CPU) talks OpenAI-compatible HTTP to the model server (GPU).

## Start here - upstream already solved the OS part

Two files in this repo are the source of truth, and our scripts follow them rather than reinventing:
[`BUILDING_LINUX.md`](../BUILDING_LINUX.md) (distro prerequisites: apt / pacman / dnf / zypper, plus the
Termux/musl note) and the [`justfile`](../justfile) (`just release-binary`, `just run-ui`, the per-platform
`copy-binary-*` recipes). If those change, `cow/linux/cow-goose.sh` should follow, not compete.

**Artifacts: <https://github.com/cowrevenge/goose/releases/tag/linux-build>**
(`goose-cow_1.63.0_amd64.deb` 125 MB, `goose-cow-1.63.0-linux-x64.tar.gz` 174 MB - built from this branch
(`cow/upgrade-1.63.0`, upstream v1.63.0) in WSL2 Ubuntu 24.04 by `GOOSE_BRANCH=cow/upgrade-1.63.0 cow/linux/cow-goose.sh build`, and the deb now carries the 162 MB backend at `opt/Goose/resources/bin/goose`:
`make-deb.sh` fails the build if it is missing, and if `Depends` loses `maim/scrot/grim`. Verified on
the published file - `grep -a -c screen_shot.py` on the bundled `goose` returns 3.)

Before building, run `cow/linux/check.sh` (add `--full` for tests and clippy): it runs the UI
lint/i18n/Prettier checks and `cargo fmt --check` and fails fast. `.nvmrc` pins Node 24.22.3, which the
conda `cow` env does not carry - both `check.sh` and `cow-goose.sh` put a portable Node 24 first on PATH
when one is unpacked under `~/tools`, so the build runs on the pinned version without touching the env:

```bash
mkdir -p ~/tools && cd ~/tools
curl -fsSL -o /tmp/node24.tar.xz https://nodejs.org/dist/v24.22.3/node-v24.22.3-linux-x64.tar.xz
tar -xf /tmp/node24.tar.xz -C ~/tools    # -> ~/tools/node-v24.22.3-linux-x64
```

## 1. Install the app on Linux

Our fork already carries the Linux packaging - it is not something to invent:

| piece | where it lives |
|---|---|
| deb + rpm makers | `ui/desktop/forge.config.ts:96-127` (`@electron-forge/maker-deb`, `maker-rpm`, with `forge.deb.desktop` / `forge.rpm.desktop` templates), plus `maker-zip` for linux (`:86`) |
| CI that builds it | `.github/workflows/build-cli-linux.yml` - matrix **x86_64 + aarch64**, **glibc and musl**; with `package_desktop=true` it also packages the desktop for `unknown-linux-gnu` and stages the Rust binary as `internal-goose-*` for the app to bundle (`:205-215`) |
| distro prereqs | `BUILDING_LINUX.md` (apt / pacman / dnf / zypper dependency lists, Termux/musl note) |

Two ways to get the artifacts:

```bash
# A. CI (preferred): needs Actions enabled on github.com/cowrevenge/goose - right now the dispatch
#    API 404s for this workflow, so the toggle is a one-time click on the repo settings.
gh workflow run build-cli-linux.yml -R cowrevenge/goose --ref cow/upgrade-1.63.0 -f package_desktop=true
gh run watch -R cowrevenge/goose

# B. locally (verified toolchain exists on this box: WSL2 Ubuntu, kernel 6.6.87.2)
wsl -d Ubuntu
sudo apt install -y dpkg fakeroot build-essential clang libxcb1-dev libxcb-util-dev \
    protobuf-compiler libvulkan-dev libvulkan1 glslc     # Fedora/RHEL: sudo dnf install dpkg-dev fakeroot ...
git clone -b cow/upgrade-1.63.0 https://github.com/cowrevenge/goose && cd goose
GOOSE_BRANCH=cow/upgrade-1.63.0 ./cow/linux/cow-goose.sh build   # does all of the above, verified
cd ui/desktop && npm ci && npm run package            # electron forge -> out/make/Goose_*.deb / .rpm
```

Ship the `.deb` (Ubuntu/Debian), `.rpm` (Fedora/RHEL - so Ben's "RPM packages, my man" is a real
answer), or the zip. Auto-update is off in our build via `GOOSE_DISABLE_AUTO_UPDATE=1`, which
`bootstrap.sh` sets for you.

## 2. Point it at their model server (the "in settings they point it towards whatever" part)

`cow/linux/bootstrap.sh` writes the provider file the app reads, honouring the same resolution goose
uses (`crates/goose/src/config/paths.rs`: `GOOSE_PATH_ROOT` → then `GOOSE_CONFIG_DIR` → then XDG):

```bash
./cow/linux/bootstrap.sh --gateway http://gpu01.internal:8080 \
    --model qwen3.8-flash-next-nvfp4-abliterated-qad \
    --control http://gpu01.internal:8081 --key sk-... --apply
```

It produces `.../config/custom_providers/cow_gateway.json` (`engine: openai`, `base_url: <gateway>/v1`,
`headers.Authorization`, `model_switch_url` for our fork's in-UI model switch), a `.goosehints`, and a
`permission.yaml` - each existing file is copied to `*.bak-<stamp>` first. **Tested in WSL Ubuntu**
(`bash -n` clean, dry-run then apply, the JSON parses with assertions on `base_url` /
`model_switch_url` / `Authorization`, a second apply backs up instead of clobbering, and the
`GOOSE_DISABLE_AUTO_UPDATE` line lands in `~/.profile`).

Nothing forces a localhost server: the only `localhost` strings in `crates/goose/src/providers/` are
defaults (Ollama `11434`, LM Studio `1337`) and OAuth callback ports.

## 3. What is identical, and what is not

Same as this box because it's the same branch: the chat/turn UI, sidebar rename + row click,
edit-in-place, LoopToggle/grind, image picker, **the no-double-post fix** (`hidden_user_content_stays_on_the_server`
in `crates/goose/src/acp/server.rs` - it is server-side, so a web or Linux client inherits it), the
`goose serve` ACP HTTP/WS endpoint (`acp-http` is a default feature of `crates/goose-cli`), reasoning
token accounting for local servers, and the Strata/OpenAI-compatible tool-call fixes.

Different on Linux, say it up front:
- the **shell tool** runs bash/sh, not PowerShell - our `Start-Process -NoNewWindow` guidance and the
  console-window fixes are Windows branches (`cfg!(windows)` / `cfg(unix)` both exist in
  `developer/shell.rs`), so that instruction text is simply unused there;
- **ComputerController / image generation** are Windows-shaped on this box (pycuda + sd-cli on the
  5090); on Linux the document tools (pdf/docx/xlsx) are verified through the agent
  (`cow/linux/verify_extensions.sh`) and **screen capture is `cow/linux/screen_shot.py`** - see below.
- **extensions run on the app host**, not the GPU host: the app ships `uvx` / `npx` / `node` / `jbang`
  launchers, so the Linux box needs `uv`, `node`, `java` and network to bootstrap MCP extensions
  (`bootstrap.sh` installs `uv` user-local if missing, which is what the `web-search` skill's
  `uvx ddgs` needs);
- our skills live in `~/.agents/skills` (this box has `page-reader`); drop yours under
  `cow/linux/assets/skills/` and `bootstrap.sh` copies them in - `web-search` ships there now.

### Screen capture on Linux (the part that is genuinely different)

A cloud WSL image has no `scrot`/`maim`/`grim`, conda-forge has none either, and there is no sudo. So:

```bash
python3 cow/linux/grab_get.py                       # real tools, no sudo: apt-get download + dpkg-deb -x
python3 cow/linux/screen_shot.py /tmp/shot.png      # whole screen
python3 cow/linux/screen_shot.py --list             # what is on screen (window ids)
python3 cow/linux/screen_shot.py /tmp/w.png --window 0x1e
python3 cow/linux/screen_shot.py --selftest         # known-answer control, paints OFF screen
python3 cow/linux/grab_control.py --xvfb            # headless proof of the whole-screen path
```

`grab_get.py` resolves the dependency tree itself (it reads each `.deb`'s `Depends` and walks it, and
falls back to the archive's own `Packages.gz` because a cloud image's apt lists are stale enough to
404). What the measurements on this box said, and what the tool does about it:

| measured | so |
|---|---|
| `maim -i 6291456 out.png` returns the exact pixels; `maim -i 0x600000` fails with `BadWindow` | pass **decimal** ids (the tool converts for you) |
| `maim out.png` (root) under XWayland exits 0 with a **3640x2003 all-black** frame | a blank frame is detected and rejected instead of saved |
| `root.get_image` raises `BadMatch` (a compositor owns the pixels) | per-window **XComposite `NameWindowPixmap`** grabs, then a window canvas |
| `grim` needs `wlr-screencopy-unstable-v1`, which WSLg's weston does not advertise | grim is tried but is not the Linux answer here |
| `scrot` needs `libImlib2.so.1`, absent from the image | `grab_get.py` ships it with its data dirs (`IMLIB2_PATH`) |
| the extracted `Xvfb` execs `/usr/bin/xkbcomp`, which we cannot create without root | run it under `proot -0 -b` (also from `grab_get.py`) |

Nothing in the control puts a window on the user's desktop: the test windows are `override_redirect`
at `x=-12000`, which WSLg has nowhere to show - that matters, because the first version mapped them
and painted them on the screen.

## 4. Multi-user, one sentence

There is no in-process tenancy: run **one `goose serve` per user home** (`GOOSE_PATH_ROOT`, proven to
separate `config/`, `data/sessions/sessions.db`, `data/model_catalog/`, `state/logs/`) behind a
gateway that maps identity → upstream port. Details in `cow/WEBAPP.md`.
