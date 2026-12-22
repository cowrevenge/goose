# cow patches for Goose Desktop

Local changes on top of an upstream Goose release, on **Windows and Linux**.

## Downloads

| | |
|---|---|
| Windows | build + install here: `.\cow\cow-goose.ps1 build` then `install` (backs up `C:\Goose` first). Start it with `cow\launcher\goose-launch.ps1`. |
| **Linux** | **[click here for Linux](https://github.com/cowrevenge/goose/releases/tag/linux-build)** (currently upstream **v1.63.0** + our mods) - `.deb` (`sudo dpkg -i`) and a portable `.tar.gz`, both built from this branch by `cow/linux/cow-goose.sh build` (the deb carries the backend and pulls `maim/scrot/grim/xdotool/imagemagick/x11-utils` as `Depends`). `.rpm` needs `rpmbuild`, which the CI workflow produces - until that job is green we do not claim it. After installing, point it at your model server with `cow/linux/bootstrap.sh --gateway http://<llm-server>:8080 --model <name> --apply`, and start it with `cow/launcher/goose-launch.sh`. Details: [`cow/linux/README.md`](linux/README.md). |
| Web | run `goose serve` and open the ported ACP UI - see [`cow/WEBAPP.md`](WEBAPP.md). |
| What is verified where | [`cow/TOOLS.md`](TOOLS.md) - the Windows/Linux checklist, with the evidence behind every tick. |

## What's in here

- **Turn layout** (`ui/desktop/src`): an agent turn is laid out the way Claude's own transcript
  is. What the model writes stays in view as plain text, with no box around it in either theme
  (upstream's dark theme draws one). Each run of tool calls between two pieces of text is one row
  that says what it did (`Ran 3 commands, edited a file ›`); a single call is named with its
  target (`Read a file  src/main.rs ›`). A row opens to its steps one line each, and each step
  opens to its card. A short note on the way to a call ("Now the tests.") folds into the row with
  the call; text before the first call and anything longer stays in view. While the turn works,
  its last row says what it is doing (`Running a command… cargo build · 1m 12s`). A call that asks
  for approval is drawn as its card, in view, until it is answered. Generated pictures stay in
  view under their row. The switch at the top, shown when a call failed, leaves only the failed
  calls. Thinking follows the Show Thinking setting (Settings > Chat): Collapsed keeps it as a step
  inside the rows, Always puts the text in view, Never leaves it out. The rules are in
  `utils/turnGrouping.ts`, the rows in `components/Turn*.tsx`.
- **Long sessions** (`ui/desktop/src/acp`, `components/settledRowContexts.ts`): what a streamed
  chunk costs does not grow with the conversation, so the window keeps up with the model in a
  session that has run for hours. The session store copies the one message a chunk changed (it
  copied the whole conversation three times per chunk) and lets go of a command's live output once
  its result is in. The view draws streamed content at most every 50 ms, and the per-row
  bookkeeping is kept while only text streams in. Loading a long session back no longer walks the
  whole conversation for every tool result.
- **`cow/cow-goose.ps1`**: build the desktop app from this checkout and install it over `C:\Goose`.

## Build and install (Windows)

Needs git, **Node 24** (what `ui/desktop/package.json` pins; Node 26 hangs the packager while it
unpacks Electron) and pnpm 10 (the script installs pnpm if missing).

The build finds Node 24 by itself: unpack a portable one under `C:\tools` (or pass `-NodeDir`) and
`cow-goose.ps1 build` puts it first on PATH for that build only, leaving the installed Node alone.
To fetch it once (nodejs.org rejects `irm`, so use `curl.exe`):

```powershell
curl.exe -L -o "$env:TEMP\node24.zip" https://nodejs.org/dist/v24.22.3/node-v24.22.3-win-x64.zip; Expand-Archive "$env:TEMP\node24.zip" C:\tools -Force
```

`.nvmrc` pins the same version (`24.22.3`). Before building, run the preflight (`.\cow\check.ps1`);
it fails fast on UI typecheck/ESLint/i18n, Prettier formatting and `cargo fmt` drift. Add `-Full`
to also run the UI tests and clippy. Linux has the matching `cow/linux/check.sh` (`--full`).

1. `Unblock-File .\cow\cow-goose.ps1` (only needed if the script came from a download)
2. `.\cow\cow-goose.ps1 build` compiles the backend (`goose.exe`) from this checkout and builds the
   desktop UI. Same toolchain as upstream's Windows bundle
   (`x86_64-pc-windows-msvc`): rustup, the Visual Studio C++ build tools, LLVM (libclang, for the
   bundled llama.cpp bindings) and CMake. The script checks these first and prints the `winget`
   command for anything missing. `-ReuseBackend` skips the backend build and copies
   `C:\Goose\resources\bin` instead (only when it is the same release).
3. `.\cow\cow-goose.ps1 install` (backs up the current `C:\Goose` first)

Goose.exe checks the hash of `resources\app.asar` (Electron asar integrity fuse), so the whole
app folder is replaced, never just the asar. The backend is built from this checkout unless `-ReuseBackend` is passed.

## Notes for local models (Strata / OpenAI-compatible)

Set in `%APPDATA%\Block\goose\config\config.yaml`:

- `GOOSE_AUTO_COMPACT_TOKEN_LIMIT: 524288` and `GOOSE_AUTO_COMPACT_THRESHOLD: 0.9`
  (Goose otherwise caps auto-compaction at a hardcoded 225k tokens).
- `GOOSE_SHELL: pwsh` (PowerShell 7). `powershell` is Windows PowerShell 5.1, which has no `&&`/`||`;
  cmd truncates commands at the first newline.
- Per-model `context_limit` in `custom_providers/*.json`; `null` means Goose's 128k default.

## Switching the model from the picker (`model_switch_url`)

Strata serves one model per server process: it ignores the `model` name in a request and answers
with whatever config it was started on. So picking another model in Goose would change the label
and the context limit while the weights stayed put, and nothing would say so.

Setting `model_switch_url` on a custom provider fixes that. Before each request Goose POSTs
`{"model": "<name>"}` there and waits for a success, then sends the completion:

```json
"model_switch_url": "http://127.0.0.1:8081/model"
```

That address is StrataTray v13 or later, which listens on loopback and restarts Strata on the
config whose `model_name` matches. Strata starts lazily, so the switcher only has to get the right
server listening; the weights then load inside Goose's own first request, as they always did.

It is a separate request, so a restart cannot eat the completion's timeout. A switcher that is not
running is ignored, since that leaves the behaviour this had before. A switcher that *refuses*,
because no config has that model, fails the request instead, which is the point: the alternative is
an answer from a different model with nothing to show for it.
