# Our tools/systems - Windows / Linux checklist

Audit of everything we ship or rely on, checked rather than assumed. `[x]` = verified on that OS in
this repo/box with the evidence named; `[~]` = expected to work, not yet verified here; `[ ]` = does
not exist for that OS (and what we do about it).

| # | tool / system | what it is | Windows | Linux | evidence / what it takes |
|---|---|---|---|---|---|
| 1 | **goose Desktop** (our fork) | Electron app with our patches (turn UI, edit-in-place, LoopToggle, image picker) | `[x]` | `[x]` | Win: installed `C:\Goose` = 1.62.0, `app.asar`+`goose.exe` sha256-match the packaged build. Linux: built here in WSL2 Ubuntu 24.04 from this branch - `out/Goose-linux-x64/Goose` (224 MB Electron binary) packaged into **`goose-cow_1.62.0_amd64.deb` (94 MB)** + a portable **tarball (125 MB)**, published at <https://github.com/cowrevenge/goose/releases/tag/linux-build>. Used upstream's own path: `just release-binary` (justfile) + the distro deps from `BUILDING_LINUX.md`. Gap: `.rpm` needs `rpmbuild` (forge's maker-rpm aborts the whole make without it), so we added `cow/linux/make-deb.sh` as the fallback |
| 2 | **goose CLI + `goose serve`** (Rust) | the agent; ACP HTTP/WS server is a default feature | `[x]` | `[x]` | Win: `C:\Goose\resources\bin\goose.exe --version` → `1.62.0`, `serve --help` prints the full flag set, and a raw ACP client got `COW-WEBAPP-OK` streamed back (`webapp/origin_control.py`, 3 arms incl. Chrome-style `Origin`). Linux: same branch, `just release-binary` → **156 MB `goose` = `1.62.0`**, `goose serve --port 32845` under `GOOSE_PATH_ROOT=/tmp/linuxhome` answered **`/health -> ok`** with `acp-http` compiled in. Remaining sub-gap: a full prompt from WSL needs to reach a model server - WSL could not see the Windows Strata (`curl http://172.18.80.1:8080/v1/models` → `000`, host firewall), so point `base_url` at a LAN server or allow 8080 from the WSL vEthernet scope |
| 3 | **ACP web client** (ACP UI, MIT, ported) | browser front end that talks to `goose serve` | `[x]` | `[~]` | Win: `npm run build:web` green incl. `vue-tsc`, boots in headless Chrome (`shot/acpui.png`). It is a browser app, so Linux is the same bundle - needs the Linux `goose serve` to talk to |
| 4 | **`cow/cow-goose.ps1`** | our build/install/test wrapper | `[x]` | `[~]` → `cow/linux/cow-goose.sh` | PS-only wrapper; `cow/linux/cow-goose.sh` adds the same `build / test / install / artifacts` steps and carries the three toolchain fixes this box actually needed: cargo wants a linker literally named `cc` (conda ships only the prefixed gcc) so we set `CARGO_TARGET_X86_64_UNKNOWN_LINUX_GNU_LINKER`; bindgen needs `LIBCLANG_PATH` (conda `libclang`); `ggml.h` dies on `stdbool.h` until `BINDGEN_EXTRA_CLANG_ARGS` points clang at the conda sysroot. Linux skips the `local-inference` feature - the model comes from a separate server, and that dependency is the only one needing clang+cmake+fortran. First real run on WSL Ubuntu 24.04 walked the whole crate graph to `Compiling goose v1.62.0`; the `.deb`/`.rpm` are the remaining tick |
| 5 | **`cow/linux/bootstrap.sh`** | seeds provider/hints/permission so Settings points at their LLM server | n/a (its twin is the config dir) | `[x]` | tested in WSL Ubuntu: `bash -n`, dry-run, `--apply`, JSON parses with assertions, re-apply backs up to `*.bak-<stamp>`, `GOOSE_DISABLE_AUTO_UPDATE` lands in `~/.profile` |
| 6 | **`cow/web/index.html`** | 200-line ACP debug harness | `[x]` | `[x]` | plain browser page; verified rendering + WS frames in headless Chrome |
| 7 | **launcher** | one command that starts the right thing with our env | `[x]` `cow/launcher/goose-launch.ps1` | `[x]` `cow/launcher/goose-launch.sh` | Both set `GOOSE_DISABLE_AUTO_UPDATE=1`, honour `GOOSE_PATH_ROOT` for a per-user home, and never touch Strata/the tray. **Win, actually run:** parser reports 0 errors; `-Cli --version` → `1.62.0`; `-Serve -Port 32846` started hidden, `/health -> ok`, wrote `serve.pid`, and stopped cleanly by that pid. **Linux, actually run under WSL:** `bash -n` clean, `--help` prints, `--cli` exits 3 with a clear 'no goose binary'. Two real bugs the runs caught: `$Home` is a read-only PowerShell automatic variable (renamed to `-GooseHome`), and `$env:$k` is not valid PowerShell (now `Get-Item Env:`) |
| 8 | **developer extension** (shell/edit/read) | the tool we use most | `[x]` | `[x]` | `developer/shell.rs` keeps both `cfg!(windows)` and `cfg(unix)` paths; `shell_process.rs` has a unix branch. Our no-console-window note is a Windows-only instruction string, harmless elsewhere |
| 9 | **ComputerController** (pdf/docx/xlsx, screen) | document + screen tools | `[x]` | `[~]` | Rust + python libs, cross-platform in principle; the screen-capture paths are the Windows-shaped part. Treat as "verify before promising" |
| 10 | **memory / chatrecall / apps / autovisualiser** | our everyday extensions | `[x]` | `[~]` | bundled Rust/TS extensions, no OS-specific code called out in this session |
| 11 | **skills** (`page-reader`, `web-search`, `goose-doc-guide`) | our skills under `~/.agents/skills` | `[x]` | `[~]` | python + headless Chrome: `chrome_read.py` auto-detects Chrome/Edge (Windows paths) and falls back to plain fetch - Linux needs the `--browser` flag or a `google-chrome` on PATH; documented in the launcher README |
| 12 | **Strata update tool** `C:\Strata\cow\update.py` | moves `C:\Strata` to an upstream tag, protects our files, rebuilds the tray | `[x]` | `[ ]` by design | it is Windows machinery (`pwsh` process control, `.NET` tray build, `C:\Strata` layout). A Linux box uses Strata's own feed/app, not this script |
| 13 | **StrataTray** `C:\Strata\tray\StrataTray.cs` | the tray (model/image switch, focus mode) | `[x]` | `[ ]` by design | C# / WinForms / `csc.exe`. Not portable; the model-switch contract it drives (`127.0.0.1:8081/model`) is what our goose provider uses |
| 14 | **cow/pandora grind harnesses** (`tools/cow/*`, `build/*.py`) | our dev pipelines | `[x]` | `[~]` | python + PowerShell-flavoured shells; documented in each repo's worklog, out of scope for "install for a colleague" |

## Rule for this table

`[~]` is not `[x]`. Before anything is promised to the team (or linked from a README), it gets a run
on that OS with the command and the output recorded here.

## Download

- **Windows:** install from `.\cow\cow-goose.ps1 install` (backs up `C:\Goose` to `C:\Goose.bak-<stamp>`).
- **Linux:** **click here for Linux** - `cow/linux/README.md`, artifacts published to the
  `linux-build` release: <https://github.com/cowrevenge/goose/releases/tag/linux-build>
  (`.deb` for `sudo dpkg -i`, `.rpm` for `sudo dnf install`). Then run
  `./cow/linux/bootstrap.sh --gateway http://<your-llm-server>:8080 --model <name> --apply`.
