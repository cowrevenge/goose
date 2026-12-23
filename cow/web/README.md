# goose team web (Linux) - what is here and what is proven

Read `BRIEF.md` first: it is the line-by-line comparison with the SG.GS brief (rev 2) and it says what
here is already right and what has to change (short version: the `/acp` proxy and ACP UI are a dev
harness; the product is a backend that owns ACP with a replayable job buffer, plus our own page).

Decided 2026-12-17: our web UI runs on **Linux**, sits on **sg.gs** servers, and the team signs in with
**SSO**. That rules out the one third-party product that looked like a shortcut -
`GhostNet117/Goose_Web_UI` (`goose-web` 1.30.0, Apache-2.0, active) - because
`goose-web serve` **refuses to start off Windows** (its per-user sandbox is MXC/AppContainer). Everything
else below is ours.

## LIVE on sggs-llm-webui (10.0.0.93) as of 2026-12-17

Not a demo in WSL any more - this is the box, the fleet, and the staff URL.

| what | where | how it was proven |
|---|---|---|
| backend + the product UI | `systemctl status goose-web`, listens `0.0.0.0:3280`, enabled at boot | `curl http://10.0.0.93/api/profiles` returns names/hints only: **no host, no model, no port, no vendor string** |
| staff URL | `http://10.0.0.93/` via nginx (`deploy/nginx-goose-web.conf`) | `GET /` 200 serving **`index-web.html` - the Goose Desktop browser build**, `GET /acp` **404 at the edge too** |
| Goose Desktop in the browser | `pnpm run build:web` → `/opt/goose-web/ui/desktop-dist` (91 files), staged by `deploy/install.sh` | `python cow/web/prove_desktop.py --url http://10.0.0.93/` -> **VERDICT DESKTOP OK** 56 arms: sidebar trimmed, Image chip says `Off` with the reason on hover, `sg.gs/<model>` chip listing Fast/Deep/Flash, a real turn on **each** profile served by that profile's own worker **and home**, a **tool card** `Ran a command echo TOOLPROOF-42` with its output, the Thinking chip reaching the worker and flipping `enable_thinking` on that prompt, the Loop control present, an Extensions switch that **removes the tool from the next turn**, the context counter reading the profile's own window, the Settings arms below, an attachment that really lands on the box and opens by path, a file the chat produced that appears in the right-hand panel and downloads, and a Delete chat that removes the chat from goose's store |
| Settings = our models | `src/web/TeamModelsPanel.tsx` ↔ `GET`/`POST /api/admin/profiles`, `/etc/goose-web/profiles.yaml` owned `goose-web:goose-web 660`, `/etc/goose-web` in the unit's `ReadWritePaths` | same control: `settings-nav` (no Agent/App), `settings-models-ours`, `settings-thinking-shown` (Fast on, Flash off), `settings-save-persisted` (edit a hint in the browser, Save, confirmed in the file, restored), `settings-auth-blank` |
| ACP socket (Desktop's own dial) | `systemctl status goose-web-gateway`, `ws://10.0.0.93:3281/acp`, one worker per `user+profile` | the control's transport evidence: the page opens **only** `ws://10.0.0.93:3281/acp?as=staff01&profile=<name>` and the gateway logs the worker it forwarded to, with the SSO cookie and our secret masked |
| per-user goose worker | `/opt/goose-web/bin/goose serve --host 127.0.0.1 --port <free>`, owner `goose-web` | `ps` shows loopback only; home `/srv/goose-web/homes/staff01/{config,data/sessions,state/logs}` |
| no fleet credentials in the agent | `HOME=/var/lib/goose-web/empty` | that dir has **no `.ssh`** |
| real model, real answer | profile Fast = `qwen4-35b-a3b` @ 10.58.1.2, Deep = `qwen3.8-27b` @ 10.58.1.1, Flash = `qwen3.8-flash-next` @ 10.24.1.1 | `python cow/web/prove_box_chat.py --base http://10.0.0.93:3280 --profile Fast` -> **VERDICT BOX CHAT WORKS** (11 arms, 22 events, marker `PINEAPPLE-REAL-731`, history restored from goose) |
| the earlier simple page (fallback) | `ui/index.html` + `ui/app.js`, still served when `desktop-dist` is absent | `python cow/web/prove_browser.py --mode ui` -> **VERDICT BROWSER CHAT WORKS** (7 arms, 0 console errors) |
| backend rules (Linux, stub model) | `bash cow/web/web_up.sh backend` in WSL with our own 1.63.0 linux goose | **VERDICT BACKEND OK** (12 arms, incl. `/acp` 404 on this server, no-identity 401, replay from seq 0, other-user 403, `['running','running','queued']` at the cap, and the two admin-catalogue arms) |
| box readiness | `bash cow/web/deploy/preflight.sh` (GOOSE=/opt/goose-web/bin/goose) | **VERDICT: this box can host goose-web**, rc=0, including the port row accepting our own running service |

Reproduce from a Windows box with the repo at `C:\goose-src`. These are the commands, one line each —
this is also the list to use after any change:

```
# 1. compile the web bundle from Goose Desktop's own renderer (writes cow/web/ui/desktop-dist)
python C:\goose-src\cow\web\tools\build_web_ui.py

# 2. ship one commit to the box (code + dist + install + restart + four content checks -> VERDICT SHIP OK)
python D:\Projects\Working\webapp\ship_round.py <sha>

# 3. prove the browser product end to end (real headless Chrome against the box; run detached, then poll)
python C:\goose-src\cow\web\run_ctl.py prove_desktop.py --url http://10.0.0.93/
python C:\goose-src\cow\web\run_ctl.py --poll

# 4. the offline/box-side controls (SSO, admin, files, chat folders, backend) in one command
python C:\goose-src\cow\web\tools\box_controls.py

# 5. is the JavaScript the browser gets actually the code I committed? (checks the SERVED bundle by content)
python C:\goose-src\cow\web\tools\verify_bundle.py

# 6. Desktop's own unit tests - the same components the web bundle renders
cd C:\goose-src\ui\desktop ; npx vitest run ; npx tsc --noEmit

# push, and prove the push landed
python D:\Projects\Working\webapp\push_webui.py            # prints MATCH=True
```

To use the product: **http://10.0.0.93/** (sign in with the SSO account; staff need the `llm-users` group).

Keycloak: realm `sggs` (access token 300 s, SSO idle 8 h, max 12 h), confidential client `goose-web`
(redirect `http://10.0.0.93/*`), group `llm-users`, mapper `groups-claim` - created and **read back** by
`python D:\Projects\Working\webapp\kc_admin.py` (10/10 PASS). Still to flip for SSO go-live: create staff
users in `llm-users`, uncomment the `auth_request` block in the nginx file, and clear
`GOOSE_WEB_DEV_USER` in `/etc/default/goose-web`.

## goose ships no Web UI (checked, not assumed)

| Where I looked | Result |
|---|---|
| `aaif-goose/goose` v1.63.0 release assets (47) | CLI tarballs (gnu/musl, x64/arm, cuda/vulkan), desktop installers (exe/zip/rpm/deb/flatpak), `goose-acp-*` launcher bundles, source. Grep for a web-shaped name returns only `mac-update-requirements.json`. |
| `documentation/docs/guides/remote-goose-server.md` | The official remote story is `goose serve --host 0.0.0.0 --port --tls` + `GOOSE_SERVER__SECRET_KEY` and the client is **goose Desktop**. No browser client. |
| `documentation/blog/2026-04-08-goose-acp-and-new-tui/` | goose unifies on **ACP**; official clients are the **TypeScript TUI** and a **Tauri** desktop. "a clear path for the community to build new client" - nobody has built the web one. |
| npm `@aaif` scope | `goose-acp` (resolves the binary), `goose-acp-client` (TS types), `goose-sdk`. Libraries, no UI. |
| our fork `ui/` | `desktop` (Electron), `goose-acp`, `goose-acp-client`, `goose-binary`, `text` = **deprecated TUI**. |

So the web front end is ours to build, on the one protocol goose standardised on.

## The files

| File | What it is |
|---|---|
| `gateway.py` | The whole idea: authenticate at the edge, map identity -> a private `GOOSE_PATH_ROOT`, start `goose serve` per user on loopback, inject that user's secret, strip the SSO cookie. Stdlib only (no framework) so it runs on any sg.gs box with distro python3. |
| `fake_llm.py` | A stub OpenAI-compatible model. It is an **instrument**, not a product: it answers with `COW-WEBAPP-OK` and echoes the prompt, so "the chat works" is a known answer instead of a model's mood. |
| `prove_goose_web.py` | The known-answer control (7 arms, below). |
| `test_chat_folders.py` | The gateway's per-chat folder, asked of the **shipping** relay functions on both ACP transports (30 arms): the browser's cwd is gone, the reply binds the id, an unowed reply binds nothing, a resume keeps its folder, and a strange frame is still forwarded byte-for-byte. |
| `test_files.py` | The per-user file rules as functions (34 arms): where an upload lands, name sanitising, the 25 MB cap and its sentence, what a download may reach, what the list hides, per-chat scoping, and delete (including a chat the **browser** created, which we never recorded). |
| `probe_titles.py` | Reads goose's `sessions` row for `name`/`working_dir` - copied **with** its `-wal` (opening `immutable=1` makes SQLite ignore goose's recent writes and the counts lie). Separates 'a chat with no title' from 'a title we caused'. |
| `prove_desktop.py` | The browser control: real headless Chrome against the box (62 arms, `VERDICT DESKTOP OK`). `probe_panel.py` (driver dir, not shipped) is its debugging twin - it opens the page, counts the toggle/panel/rows, clicks once and prints the server's own list beside it, which is how `panels=[]` turned out to be a control bug and a shared window event turned out to be a product one. The attach arms each MOUNT ONE composer and read the refusal off that file's own chip, never `document.body.innerText` (a stale toast is not an answer), and the watermark arm closes every drawer before it asks whether the button is reachable - the Chat-files panel is z-40 over a z-30 toggle, so an arm that left it open used to report the watermark as the coverer. |
| `web_up.sh` | Bring-up in one command: extracts **our own** linux artifact, starts the stub, starts the gateway, runs the control. `up` / `prove` / `down`. |
| `deploy/nginx-goose-web.conf` | The sg.gs edge: TLS here, `auth_request` to SSO, `/acp` proxied with WS upgrade and `client_max_body_size 64m` (a log file as a prompt must not 413). |
| `dist/` | The patched **ACP UI** web build (see `patches/`). Generated, not committed - rebuild with `build_ui.sh`. |
| `patches/acp-ui-goose-token.patch` | Our two changes to ACP UI: fold `X-Secret-Key` into `?token=` (a browser WS sends no headers) and stop offering `acp.v1` (goose does not echo a subprotocol; RFC 6455 then fails the handshake). |

## Proven on this box's WSL Ubuntu, with our own 1.63.0 linux goose

`bash cow/web/web_up.sh up` (artifacts `goose-cow-1.63.0-linux-x64.tar.gz`, extracted `goose: 1.63.0`):

```
================ GATEWAY CONTROL ================
  [PASS] chat:alice                 init ok, session ok, text = "COW-WEBAPP-OK gateway-echo='...PINEAPPLE-731...'"
  [PASS] chat:bob                   same, in its own worker
  [PASS] no-identity                POST /acp with nothing -> 401 + a hint (never a silent shared user)
  [PASS] isolation                  workers: {'alice': 40871, 'bob': 44415}
                                   homes: .../homes/alice, .../homes/bob
  [PASS] cookie-stops-at-gateway    ws_upgrades: 2, cookie_leaked_to_worker: []
  [PASS] secret-injected-per-user   missing_secret_on: []   kinds: ['ws:upgrade']
  [PASS] model-was-asked            the stub saw both turns
VERDICT WEB STACK WORKS
```

Then the browser, headless Chrome against `http://127.0.0.1:3280/`: the app boots with
**`goose (websocket)` already selected** (injected by `/cow-config.js`, schema from
`acp-ui/src/lib/host/index.ts` = localStorage `acp-ui:agents`) - staff get a chat box, not a settings
page. Screenshot: `page-reader/gooseweb.png`.

Two arms were **my** bugs, not the product's, and both are worth remembering:
the first `cookie` arm asked the **gateway** for the stub's `/calls` (404, "no static dir"), and
`secret-injected-per-user` looked for an `X-Secret-Key` header on a **WebSocket** upgrade, where the
secret rides `?token=` by design. An arm that cannot fire is an arm that did not run.

## The trust shape

```
browser --HTTPS/SSO--> nginx --auth_request--> SSO verifier
                    \--/acp, /-------------> gateway.py :3280
                                                 \--per user--> goose serve (127.0.0.1, GOOSE_PATH_ROOT=homes/<user>)
```

* Workers bind loopback only: there is no port for the team (or an attacker) to reach directly.
* `GOOSE_SERVER__SECRET_KEY` is generated per user and known only to the gateway; the browser holds an
  SSO cookie, not a goose key. Verified both directions above (cookie stripped outbound, secret added).
* goose still enforces Origin (`crates/goose/src/acp/transport/mod.rs` `enforce_websocket_origin`), so
  the gateway runs workers with `--allowed-origin <public origin>`.

## The job it exists for: `tools/ipaudit.py`

flare's team does this constantly and LibreChat can't (broken code exec, no geoip DB), so the
deterministic half is code and the agent only chooses options and interprets the table.

```
python3 cow/web/tools/ipaudit.py /var/log/mail.log --geo file --db ~/geo/geo.csv --country SG --out md
```

- Auto-detects **dovecot / exim / postfix / nginx per line** (mixed files are the normal case), extracts
  IPs, counts, **first/last seen**, the `user=`/`sasl_username=` behind each IP, and excludes private
  ranges by default.
- Geo three ways: `--geo file` (a `prefix,country` CSV - deterministic and offline, what the control
  uses), `--geo api` (batched `ip-api.com`, cached in `--cache`), or `--geo none`. An unresolved IP is
  **`??` and kept**, never dropped - dropping is how "no SG hits" lies.
- `--country SG` (repeatable), `--top N`, `--out md|csv|json`, `--write file`,
  `--include-private`, `--ipv6`, and `--split-under 262000` to print how a big file must be chunked for
  the caps flare named (262k on the 3.8s, 1m on the 4).
- `--selftest` is the known-answer control: 11 claims (dedupe, counts, SG filter, most-specific prefix
  wins, private excluded, users attributed, timestamps captured) - **PASS 11/11 on Windows and 11/11 on
  Linux/WSL**. That cross-OS run is not ceremony: syslog carries no year, `strptime` fills **1900**, and
  Windows `.timestamp()` **raises** for pre-1970 - so every dovecot/postfix first/last seen was silently
  `-` on Windows and looked fine on Linux.
- Shipped to the agent as a skill: `cow/linux/assets/skills/ip-audit/SKILL.md` (installed by
  `cow/linux/bootstrap.sh`), whose whole point is "do not hand-roll regexes over a log".

## Proven, second pass: `backend.py` + our own page (17 Dec evening)

`bash cow/web/web_up.sh backend` (our linux goose, stub model, no GPU) -> `VERDICT BACKEND OK`, 10 arms in
`prove_backend.py`:

```
[PASS] profiles-hide-endpoints        names ['Fast','Deep','Flash']; leaked [] (no host, no model, no :8000)
[PASS] acp-not-reachable-from-browser GET /acp 404, POST /acp 404   <- the brief's rule, enforced by code
[PASS] no-identity-401                (run WITHOUT --dev-user: dev mode authenticates everyone, by design)
[PASS] session-created / prompt-accepted / stream-to-done   14 events, text carries COW-WEBAPP-OK + echo
[PASS] replay-after-drop + replay-reattaches-from-zero      drop the tab mid-stream, re-attach ?from=0,
                                                            same events, still reaches done
[PASS] other-user-cannot-read         bob streaming alice's job -> 403
[PASS] concurrency-queues             states ['running','running','queued'] at per_user_concurrency=2
```

and the browser proof, `python cow/web/prove_browser.py --mode ui` (real headless Chrome):
`VERDICT BROWSER CHAT WORKS` - page boots, `Fast - default - big context, agents` preselected, nothing to
configure, session created, **the reply renders in the agent's own node**, 0 console errors. Screenshot has
the user bubble on the right and the streamed agent answer on the left, with two auto-titled sessions in
the sidebar. A later arm reloads the page and re-opens the chat: **content survives a page reload**, and
the transcript comes from goose via `session/load`, not from a table of ours.

### Transport facts, measured against our own goose (these shaped backend.py)

* `POST /acp initialize` -> **200 with the answer in the body**, and the server returns
  `acp-connection-id`.
* Every later request -> **202 Accepted with an empty body**; the JSON-RPC reply arrives on the
  `GET /acp` **SSE** stream. A client that waits on the POST response hangs - which is how the first
  version of my ACP client timed out.
* The stream must be (re-)opened **carrying `Acp-Session-Id`**: opened before a session existed, it never
  received the turn even though the model had answered. `Acp.set_session()` restarts it.
* First `session/new` on a fresh `GOOSE_PATH_ROOT` is slow (goose fetches its model catalog) - hence
  240 s timeouts and a visible queued/waiting state rather than a frozen spinner.
* No WebSocket client is needed server-side, so the whole backend stays stdlib + PyYAML.

### Arms that lied, and how they were caught

* The browser check asserted `body.innerText` contains the marker - it passed while the only text on
  screen was our **own user bubble** (which contains the marker). Scoping it to
  `#log .agent pre.content` is what made it mean something; the tell was the session title still reading
  "Untitled".
* The concurrency arm reported "nothing queued" because the stub answers in 0.7 ms - it could never
  fail. It now asks the stub to be slow (`SLOW-9`, 6 s) and shows `['running','running','queued']`.
* The first queued implementation returned `state` after the worker thread had already overwritten it to
  `running`; the state is now decided at accept time and returned from there.
* `stop_mine` did not match `backend.py`, and the "backend up" check was answered by a **stale server on
  the same port** while the new one died on `Address already in use` - it now kills by path across all
  three tools, refuses to start behind a stranger, and verifies its own pid is alive.

## The product UI is Goose Desktop itself, built for a browser (17 Dec night)

`The web GUI does not look like Goose. Staff should feel like they are in Goose Desktop.` So we do not
hand-draw a lookalike: `ui/desktop` is built for a browser and only the transport is swapped. Apache-2.0
notice and Desktop's components, theme, CSS and icons stay theirs.

| Piece | File | What it does |
|---|---|---|
| browser entry | `ui/desktop/index-web.html` + `src/web/web.tsx` | clones `renderer.tsx` (IntlProvider, ConfigProvider, ErrorBoundary, `applyThemeTokens()` before first paint, lazy `App`). The HTML sets `window.__GOOSE_WEB__ = true` **before any module**, because ES imports evaluate before the importing module's body. |
| web build | `ui/desktop/vite.web.config.mts` | same `@tailwindcss/vite` plugin as Desktop's own renderer config, `outDir ../../cow/web/ui/desktop-dist`. `pnpm run build:web`. `deploy/install.sh` stages it and writes `GOOSE_WEB_UI=` into `/etc/default/goose-web`; backend serves `index-web.html` when it is present. |
| transport | `src/web/preloadShim.ts` | replaces the Electron preload: the 35 `window.electron.*` methods the chat path uses (enumerated, not guessed - see `preload_contract.py`). `getAcpConnectionInfo()` returns **our gateway's** `/acp` URL for this user + profile; `createChatWindow()` routes to Desktop's own `#/pair` with the initial message. |
| submit seam | `src/web/webSubmit.ts` | one documented entry (`window.__gooseWebSend`) that calls Desktop's own `createSession` + `AppEvents.ADD_ACTIVE_SESSION`, so the automation and the human drive the same code path. |
| what a browser cannot use | `src/web/webFlags.ts` | the single list: Recipes, Skills, Apps, Scheduler, Extensions manager, working dir, git branch, voice/dictation, image **generation**, the provider model menu, plus the Settings gates and `singleExtensionList` below. **Attachments are NOT in it** - the file picker works in a browser (the bytes travel), so it is kept and the per-file decision moved into `useFileDrop`; see the attach section. Every consumer is `!WEB.x && ...` or an explicit `WEB.x` branch, so **Desktop is unchanged**. |
| model chip | `src/web/WebModelChip.tsx` | Desktop's own DropdownMenu, showing the server-composed `sg.gs/<model>` and listing what `/api/profiles` says is available (greyed with the reason when a host is down). Selecting POSTs `/api/profile`, drops the cached ACP info and re-dials, so the NEXT message uses that profile. |
| thinking chip | `src/web/WebThinkingChip.tsx` | the control the web build lost when `ModelsBottomBar` (which owns Desktop's thinking picker) was replaced by our chip: same Brain icon, same classes, `Off/Low/Medium/High`, and it applies the level with Desktop's own `acpSetSessionThinkingEffort` (`session/set_config_option`, configId `thinking_effort`). Remembers **per profile**, because Desktop's single global preference is what let Flash show High while its hint said thinking off. |
| context number | `src/web/webContextLimit.ts` | the composer's denominator and the worker's `GOOSE_CONTEXT_LIMIT` both come from `profiles.yaml` (30 s cache, invalidated on a profile change) instead of Desktop's 128k fallback. |

### Settings, web build

`App` and `Agent` are gone (they configure this machine's Electron and a local `goosed`; staff have
neither). `Auth` is blank with a `TODO(shane)` where the decision lives - that tab is where staff will see
who they are signed in as once the sggs Keycloak realm is the login, so it is emptied, not deleted.
`Models` is **our** catalogue: `src/web/TeamModelsPanel.tsx` edits name / hint / server / model id /
context / thinking / max-concurrent, with **Add**, Remove and a Default choice, and it is the only surface
that may show a host - the staff endpoint never does. It writes through the backend
(`GET`/`POST /api/admin/profiles`), which validates fail-closed (`errors` name the offending row and
nothing is written), keeps `profiles.yaml.bak`, preserves keys the panel never rendered, and drops the
live workers of any profile that changed - a worker's `OPENAI_HOST`/`GOOSE_MODEL` are fixed at `exec`.
`gateway.py` re-reads the file by mtime, so an edit needs no restart.

Gate: `GOOSE_WEB_ADMIN_MODELS=1` (box default while the app is LAN-only) + a signed-in user.
TODO: swap that for a Keycloak group once SSO is the login.

### One goose home per profile (why a model switch used to 404)

Staff saw `Resource not found (404) at http://10.58.1.2:8000/v1/chat/completions: The model
qwen3.8-flash-next does not exist. Valid aliases: qwen4-35b-a3b` while the chip said
`sg.gs/qwen3.8-flash-next`. The two workers were started with the **correct** pairs (measured with
`deploy/probe-workers.sh`: Fast `OPENAI_HOST=10.58.1.2` + `GOOSE_MODEL=qwen4-35b-a3b`, Flash
`10.24.1.1` + `qwen3.8-flash-next`) but both had `GOOSE_PATH_ROOT=/srv/goose-web/homes/staff01`, and
goose persists the provider *and* the model it last used **in that home's config**. A Flash turn rewrote
the model the Fast worker then read: host from one profile, model from the other.

So a profile is now a home, not just an environment:

| | |
|---|---|
| `gateway.profile_home(user, profile)` | `homes/<user>__<profile>`; sanitised, because the profile label arrives from the query string |
| `gateway.link_shared_sessions(home, user)` | `data/sessions` is a **symlink** to `homes/<user>/data/sessions` - 'my conversations' is a person, not a model. An existing real dir is moved aside as `sessions.was-a-dir`, never deleted |
| `gateway.provision_home(home, spec, user, profile)` | a fresh profile home copies an existing sibling config, so goose starts with a provider instead of a setup wizard |
| both spawn sites | `worker_for_profile()` for the ACP/browser path **and** `backend.ensure_session()` for `/api/sessions` + jobs. The second one was missed in the first fix and still used the shared root with no `GOOSE_CONTEXT_LIMIT` - two sources of truth for one profile, the older one silently winning. Note they are **two processes**: `backend.py` imports `gateway.py` as a library, so each service keeps its own `WORKERS` cache |
| worker replacement on edit | `backend.apply_profiles_edit` + `POST /gateway/internal/drop?profile=` | a worker freezes provider, model **and context window** at `exec`, so an edit must replace it. The first version asked only "did host or model change", so editing `context` wrote the file and left every worker on the old window. Now the backend snapshots what the gateway **would** bake (`gateway.env_snapshot`, `refresh_profiles(force=True)` so our own write can't read as "nothing moved") and drops on any difference - and then calls the gateway's loopback route, because dropping in the backend process only ever freed the workers **that process** started. Loopback + optional `GOOSE_WEB_INTERNAL_TOKEN`; a named profile only, never `*` |
| `GET /gateway/debug-homes?user=` | the proof: home path, the few config keys that decide the model, and the sessions symlink per profile |

Also fixed here: a cached worker whose process had **died** was handed out forever (`Connection refused`
on every turn, and the page stuck on `Retry`). `worker_for` now checks `proc.poll()` and reaps it.

### Thinking and effort: per profile, and it must be sent with the token

Desktop persists **one** `gooseThinkingEffort` per home, so a level picked on Fast lit up Flash too -
which is how the hint could read `quick answers (thinking off)` while the chip said `High`. The web build
now keeps the level **per profile** (`src/web/WebThinkingChip.tsx`, localStorage `goose.web.thinking`,
seeded from the profile's own `effort`/`thinking`) and the gateway's memory of a manual choice is keyed
`(user, profile)` too, not user alone. `profiles.yaml`'s `effort: off|low|medium|high` is what the chip
starts on, and the Settings panel shows Effort beside the Thinking switch so the two cannot be set apart.
The choice outranks the profile default: `enable_thinking` is stamped on the `session/prompt` frame from
the chosen level, and `/gateway/debug-thinking` shows the decision the gateway actually made
(`{'profile': 'Flash', 'enable_thinking': True, 'effort': 'high'}`).

### Extensions: what staff may change, and what a switch really does

The page stays (choosing tools is the job), `Add custom extension` and `Browse extensions` are gone
(`WEB.hideExtensionCatalog`), and the composer's extension picker is hidden. A switch writes
`enabled` into **that profile's** home via ACP `_goose/unstable/config/extensions/set-enabled` - so the
control reads the file the worker uses (`GET /gateway/debug-extensions?user=&profile=`), not what the
screen shows, and with one home per profile there is no single file to read any more.

Bug the browser control caught, and it was ours: `ExtensionsView` passed
`disableConfiguration={WEB.hideExtensionCatalog}` into `ExtensionsSection`. That prop is the **recipe
editor's** mode - there, `enabled` stops meaning 'this extension is on' and starts meaning 'this extension
is selected for this recipe' (`ExtensionsSection.tsx:99`), so with no selection every card rendered off,
`Default Extensions` never appeared, and the toggle computed its direction from that fake off and only
ever wrote `enabled: true`. `ExtensionItem` never reads the prop for the gear (`ExtensionList` drops it),
so hiding the catalogue needed `hideButtons` alone. `extensions-change-the-agent` now proves the
behaviour, not the pixel: with Developer off, a fresh chat asked to run `echo <mark>` produces no tool
card.

**One list, not two.** Staff asked: `default and available is weord.. just put them all in same place..
dont move them around. and turn the on off with the toggle.` Desktop splits the page into `Default
Extensions` / `Available Extensions` and sorts each half, so **flipping a switch moves the card** and you
lose your place. `WEB.singleExtensionList` renders one `Extensions (N)` section in the order the caller
already gave (that sort is builtin/bundled/alphabetical and does not look at `enabled`), with the dot green
when anything is on. `extensions-single-list`, `-count-matches` and `-stay-in-place` prove it from the DOM
(card ids `extension-<name>` before and after a real switch), and the switch still writes `enabled` to the
profile's own home.

**Attach puts the file ON THE BOX, and files the chat makes are clickable.** `WEB.hideAttachments` was
`IS_WEB` on the theory that a file picker is a machine-local surface; it isn't - `ChatInput` uses a plain
`<input type=file>` and the bytes travel. What took three rounds to get right is that bytes travelling is
not enough, because the agent runs on this server and opens a **path**:

- Desktop's own `rejectUnsupportedFiles` gate fired first. `web.tsx` sets `GOOSE_EXTERNAL_BACKEND` from
  `/api/web-config` (measured `true`), and that gate threw away **every** non-image with a toast no staff
  member would parse - `Only images can be attached when connected to an external backend`. That was the
  `it errors when try to attach text or doc` complaint. `WEB.attachNeedsBytes` skips the blanket rejection
  and the decision is made **per file**.
- Then the file still did not arrive. Shane's screenshot (18 Dec 01:29): goose answered *'The attachment
  tag came through as an empty reference (`<attachment name="clean.txt" />`) without the file content being
  materialized on disk'*, with the note **'attaching something to chat, should upload it to the box'**. So
  `src/web/webUpload.ts` POSTs the pick to **`POST /api/attachments`**, which writes it under
  `homes/<user>/uploads/<stamp>-<name>` and returns the absolute path; `useFileDrop` keeps that path on the
  dropped file, so Desktop's own `serializeForModel` emits `<attachment name="x" path="/srv/.../x" />` and
  goose opens it with its real tools. A `.doc` is no longer refused - it lands as a path. Submit waits for
  the upload (`boxUploadPending`) or Enter would send the empty reference again.
- **'If chat makes something, the user should be able to click it and download it.'**
  `GET /api/files` lists files inside this user's homes (base + one per profile), newest first, and
  `GET /api/files/download?path=` streams one back with `Content-Disposition: attachment`.
  `src/web/WebFileStrip.tsx` renders them as chips over the composer (web only). Both are scoped by
  `realpath` to the user's own homes: `/etc/passwd` and another user's file answer 404, they do not read.
  The list **skips goose's own state** - measured, because a real home is full of
  `state/logs/llm_request.*.jsonl` and 90 of those buried the file the chat had actually written. The
  timestamp we must store (two picks in a minute must not overwrite) is stripped from the displayed name.
- **The upload limit he asked for: 25 MB, and the user is told.** One number, published by the server
  (`/api/web-config` → `maxUploadMb`, `GOOSE_WEB_MAX_UPLOAD_MB` to change it) and quoted identically by the
  browser before it base64s anything and by the server to a client that did not check:
  `27 MB is too big to upload - the limit is 25 MB. Attach a smaller file, or paste the part you need.`
  The server refuses on the **declared** `Content-Length` first, then on the decoded bytes, and a refusal
  drains the body (`_drain_body`) before answering - measured: answering a keep-alive request without
  consuming its body left the client unable to read our message. Uploads also self-prune (newest 300 files /
  2 GiB) because that folder is the one place a browser can grow our disk.
- A **text file over the inline cap is still sent** as its head with the truncation said inside the
  attachment: refusing a 40 MB dovecot log because it is big would break the job this GUI exists for.

Proved by `attach-button-present`, `attach-text-shows-a-chip` (a chip that is **not** the toast - the first
version of that arm passed on the toast listing files Desktop had thrown away),
`attach-text-content-reaches-the-model`, `attach-binary-lands-on-the-box`,
`attach-uploads-the-file-to-the-box`, `uploaded-file-downloads-from-the-box`,
`uploaded-file-is-openable-by-the-agent` (the marker exists **only** in the file on disk, so an echo proves
goose opened the path), `chat-produced-file-appears-as-a-download`,
`chat-produced-file-downloads-with-its-bytes`, `attach-too-big-tells-the-user` and
`server-refuses-an-oversized-upload`. Server-side the same rules are proven as functions by
`test_files.py` (34 arms, VERDICT FILES OK) and against the live box by `prove_files_api.py` (VERDICT FILE
API OK, run as root so it can check the bytes on disk). `probe_attach.py` is the instrument that found the
original gate: it prints `appConfig`, every `input[type=file]`, the toast text and the row.
Image **generation** stays off (that one really is a local StrataTray feature); attaching a picture works
because it arrives as bytes.

### One folder per chat, and a files panel on the right (18 Dec morning)

His next screenshot: **'Files from this chat (12)' ... 'there is only on file'** and *'that line in the chat
box should only be about THE file you are sending now (claude uses a third window to the right to show ALL
chat files if they click a thing at the top)'*. So the label was lying - the list was **user-wide** - and a
user-wide list does not belong over a composer anyway.

| what | where | why it is done this way |
|---|---|---|
| the chat's folder | **the gateway** allocates it for every chat: `gateway.chat_new_session` rewrites `session/new`'s `cwd` to `homes/<user>/chats/<token>` on both ACP transports (`ws_stamp_stream` for the websocket, `chat_stamp_http` + `chat_scan_sse` for POST + the SSE stream), and `backend.ensure_session` does the same for `POST /api/sessions` | 'the harness should take care of this (if it can already do per user, it should be able to have chat folders)'. The browser never chooses a path: uploads carry `session` and we resolve the folder. Because it is the cwd, files the agent writes with **relative** names land there too, which is the only way 'files from this chat' can be true. |
| sid → folder map | `homes/<user>/chats/.goose-web-chats.json`, written by `remember_chat_folder` (backend) and `chat_remember` (gateway), **plus a `.goose-web-chat.json` marker inside the folder** | `session/new` names the session, so we cannot name the folder after the id up front; and a backend restart (which empties the in-memory `SESSIONS_DB`) must not orphan a chat's files. The marker exists because two processes write one index and a lost entry would silently hide a chat's files. |
| scoped list | `GET /api/files?session=<id>` | one chat's folder only. Without `session` it stays user-wide, which is now an explicit choice at the bottom of the panel ('All my files on this box'), not the default thing in front of someone typing. |
| the panel | `ui/desktop/src/web/WebFilesPanel.tsx`, opened by a button at the top of the chat (`WEB.filePanel`) | Desktop's own `Button`, `defineMessages/useIntl`, lucide icons - same rule as everywhere: it should feel like Goose Desktop. |
| the composer | the strip is **gone** (`WebFileStrip.tsx` deleted) | the attachment row above the composer already names the one file you are sending now. |

Proved by `two-chats-were-created`, `chat-files-panel-shows-only-this-chats-files` (A's panel has A's file
and **not** B's, and the reverse), `composer-no-longer-lists-all-my-files`, and on the box by
`files-list-is-scoped-to-one-chat` + `upload-lands-in-the-chat-folder`.

**The event has to carry the session id.** `WebFilesPanel` opens on a window event, and the first version
used a bare `cow:files-panel-toggle` with no filter - but the pair view keeps **several chats mounted**
(measured three sets of `web-files-toggle` in the DOM), so one click flipped every chat's panel: opening
chat A's files also revealed chat B's. It also ate my own control, which clicks every toggle and so closed
all the panels whenever the mounted count was even - `panels=[]` on a working feature. Opening is now
matched by session id; closing stays permissive (hiding a panel reveals nothing). Arm:
`one-click-opens-exactly-one-panel` (requires **two or more** chats mounted, or it would pass trivially).

**Which process owns the folder is the part that was wrong first.** The per-chat folder began life in
`backend.ensure_session`, which only runs for `POST /api/sessions`. The browser never calls that route:
`/api/acp-info` hands it the **gateway's** socket (`backend.py:1421` → `ws://<box>:3281/acp`) and Desktop
creates the chat with `acpNewSession(cwd, …)` (`ui/desktop/src/acp/sessions.ts:254-276`), sending
`session/new` with a cwd **the browser chose**, straight through the relay to the worker. So chats staff
actually opened never had a folder and the panel was right to look empty. Control
`cow/web/test_chat_folders.py` (30 arms, `VERDICT CHAT FOLDERS OK`) asks the shipping relay functions on
both transports, and it caught two bugs before the box ever saw the code: the reply direction was parsed
only for masked text frames (a WS **ping or pong would have been stranded in the leftover buffer and the
tab would have died blaming the model), and the binding for POST + SSE had no place to happen because
`POST /acp` answers `202` with an empty body — the reply arrives later on `GET /acp`.

**Known edge, stated rather than hidden:** a chat created *before* this change has its cwd in the profile
home, so files that chat's agent wrote with relative paths live there and show up under 'All my files on
this box', not in the panel. Its uploads still go to `chats/<sid>` because the folder is resolved from the
session id. No migration is attempted - moving files under an old chat whose agent may still be running is
a worse surprise than a slightly incomplete panel.

### Delete a chat: it has to go

**'the delete chat button clears the user chat.. but the chats stay on server/history... fix that.'**
The arm that first 'proved' this was lying, and it is worth naming because it is the trap in every arm
here: it asserted `chat not in /api/sessions`, which is **always empty for browser-created chats** - the
browser speaks ACP to the worker and never touches our in-memory `SESSIONS_DB`. An arm that cannot be
non-empty cannot fail. It now requires the chat to **have a file before** the click, then asserts the
folder is empty **and that the chat does not come back after a real page reload** (the sidebar reloads
from goose's store, which is the thing he was complaining about). `prove_files_api.py`, which runs as root
on the box, adds the third question - the sqlite row and its `messages` children, read from a copy made
**with** the `-wal`.
Measured first with `cow/web/probe_delete.py`, which speaks ACP to the worker the way the browser does:
`session/delete` is **answered OK**, `session/list` **still returns the chat**, and the row is still in
`homes/<user>/data/sessions/sessions.db`. (Read that store with its `-wal`; my first probe opened it
`immutable=1`, SQLite ignored goose's recent writes, and the counts lied.) goose 1.63 declares the delete
capability (`acp/server.rs:1833`) and `on_delete_session` calls `session_manager.delete_session`
(`acp/server/manage_sessions.rs:96`), so the call is real - it is just not enough for us, because our
backend keeps its own record, jobs, and the chat's folder.

`DELETE /api/sessions/<id>` therefore does all of it: asks goose, **purges the stored row and its
`messages` / `usage_ledger` children itself**, drops our session record and jobs, and removes the chat
folder (`?files=keep` keeps the folder as an audit trail). Ownership comes from our record **or** from the
row existing in *this user's* store - so a restart does not make a chat undeletable. The web app calls it
after the ACP delete (`web/webDelete.ts` from `acp/deleteSessionWithCleanup.ts`), never instead of it.

**Ownership had to grow a third source, found by an arm that failed honestly.** The first version accepted
a chat only if we had a record of it (`SESSIONS_DB`) or a row existed in goose's store - but a chat opened
from the UI has **neither**: the tab speaks ACP to the worker through the gateway, and `backend.py` only
records the chats it created itself. So our `DELETE` answered 403, the folder was never removed, and the
sidebar had already dropped the row (measured: `files_before=['chatfilesB-…']`, `files_left=['chatfilesB-…']`).
`chat_index_has()` is the third evidence: the harness allocated a folder for that session id, which only
happens for this user's chat. The response and the log now say which evidence it used (`record=`/`folder_known=`).

**And `session_row_exists` was lying on any host without `/tmp`.** It copied `sessions.db` to a hardcoded
`/tmp/...`; that path exists on the Linux box and not on Windows, so `shutil.copy` raised into an `except`
that logs and returns **False** - so every Windows-side control asking 'is this chat in the store' got a
polite no, and the delete path treated that as 'not theirs'. Fixed with `tempfile.gettempdir()` plus the
thread id in the name (concurrent handlers must not overwrite each other's copy). The rule it teaches: a
helper that swallows an exception into a boolean must be tested on the platform that runs the test.

Proved by `delete-chat-removes-it-server-side` (browser: clicks the sidebar row's real **Delete chat**
button and its confirmation modal, then asks the server what is left) and on the box by
`delete-answered`, `delete-removed-the-chat-folder`, `delete-left-the-other-chat-alone`,
`delete-removed-it-from-the-list`.

**A delete is not one folder (18 Dec).** After the above shipped, the browser arm still saw the chat's
file listed for 25 s after the click. Two things were wrong and both are now fixed:

| what | the fact |
| --- | --- |
| product | a browser chat can have **two** folders: the backend's index names one, and the gateway allocated another whose `.goose-web-chat.json` marker claims the same session. `forget_chat_folder` removed only the folder its own index named, yet reported `files_removed=True`. It now removes **every** folder that claims the session (index value, marker value, the predictable `chats/<sid>`), each constrained under `homes/<user>/chats`. `test_files.py` case **7d** plants exactly that split and asserts both go. |
| instrument | `cow/web/tools/marker_check_box.py` was reporting '(none)' for a file that was there, because the stored name is prefixed with the folder's own timestamp (`20261218-105243-DELPROBE-...txt`) and the `find` used `-name "NAME*"` - no **leading** wildcard. Both box probes now wildcard both sides, and the arm prints the DELETE URLs the page actually sent (a fetch wrapper installed before the click), because 'the delete does not remove files' and 'the delete was never asked' look identical in the listing. |
| the arm | it clicked `btns[0]` when no row matched the marker. With 25 delete buttons mounted that deletes some **other** chat while the target's files stay - and the arm then blamed the product. There is no fallback now: if no row carries the marker it reports `no_row_for_marker` plus the row titles it could see. |

Voice/dictation is gone from the page **and** Settings (`WEB.hideDictation`, `WEB.hideVoiceSettings`);
the Image chip renders just `Off` in Desktop's greyed style with `Disabled by admin` in the hover tooltip
and no upload path.

### The context number, and compaction

`context:` in `profiles.yaml` is the single source: it is what the composer's counter divides by
(`src/web/webContextLimit.ts` -> `ChatInput.loadProviderDetails`, replacing Desktop's
`TOKEN_LIMIT_DEFAULT = 128000` fallback, which is what made the bar read `6.2k / 655k`-looking numbers
that belonged to no model) **and** it is handed to the worker as `GOOSE_CONTEXT_LIMIT`, the variable goose
itself reads (`crates/goose/src/config/base.rs:1377`). Measured in the worker environment on the box:
Fast `655360`, Deep and Flash `262144`.

Compaction is goose-side against that number, so per-profile context also decides *when* it fires
(`crates/goose/src/context_mgmt/mod.rs`, `agents/services.rs:958`):
`threshold = min(GOOSE_AUTO_COMPACT_THRESHOLD or 0.8, GOOSE_AUTO_COMPACT_TOKEN_LIMIT(225000)/context)`
and the effective window is `context * threshold`, with the tool-call summarisation cutoff
`(3*effective/20000).clamp(10,500)`. For Deep/Flash that is 0.8 x 262144 = **~210k tokens**; for Fast the
token limit caps it at **225,000** (deliberate headroom under the long-context price tier). The session
then carries a summary message followed by `Your context was compacted. ...`
(`crates/oi-kit-agent/src/compaction/layout.rs`).

**Observed, not inferred** - `sudo python3 cow/web/prove_compaction.py` on the box ->
**VERDICT COMPACTION WORKS** (8 arms). It drives the product's own path (`POST /api/sessions`,
`POST .../prompt`, follow the job's SSE stream), takes a baseline, asserts **no** new marker over two
turns at the real 262144, then shrinks that profile's window to 12000 through the Settings API, confirms
the live `goose serve` in `/proc` carries `GOOSE_CONTEXT_LIMIT=12000`, runs three more turns and counts
**+8** of goose's own markers in `sessions.db`; the turns still reach `done`, and the profile is restored
(backup at `/etc/goose-web/profiles.yaml.prove-bak`, deleted only after the file is verified). Three
things it caught that a reading of the source would not have: goose stores sessions in **SQLite**
(`sessions.db` + `-wal`), not per-session `.jsonl`; a worker is started **lazily**, so the environment
check must come after a turn; and `changed` is derived from the file, so a stale worker can keep answering
at the old window - which is why an edit now drops workers in **both** processes and a session re-dials
with one forced retry.

### Prove the Desktop build (box, real fleet)

```
python cow/web/prove_desktop.py --url http://10.0.0.93/ --timeout 300    # 56 arms
python cow/web/prove_backend.py                                          # 12 arms (WSL: bash cow/web/web_up.sh backend)
python cow/web/test_reaper.py                                            # 5 arms, incl. a sabotage arm
python cow/web/deploy/preflight.sh                                        # box readiness
bash   cow/web/deploy/probe-workers.sh                                    # what each worker REALLY has in /proc
bash   cow/web/deploy/probe-extensions.sh                                 # page vs file vs worker, for a switch
sudo python3 cow/web/prove_compaction.py                             # compaction, observed (8 arms)
```
The two probe scripts exist because three instruments disagreed about one switch and only asking the
fourth party (the goose process, over `/gateway/debug-extensions-live`, which speaks ACP itself) could
say which was lying. Two traps they encode: `/proc/<pid>/environ` must be read as `sudo cat | tr` (a
redirected `<` opens it as the unprivileged shell), and everything under `/srv/goose-web` needs `sudo`
because the tree is `0750`, so a shell glob there silently expands to a literal `*`.
`prove_desktop.py` drives real headless Chrome and asserts, among others: the sidebar offers none of
Recipes/Skills/Apps/Scheduler (Extensions **is** kept - see above); the Image chip is inert and reads
exactly `Off`, with the reason only in the hover tooltip; the chip reads `sg.gs/...` and lists
Fast/Deep/Flash (Radix answers **pointer events**, not `.click()`); the agent answers with a token the
prompt never contains; a **tool row** appears and the command's own output is on the page; the gateway
reports what it stamped (`enable_thinking: false` for Flash, `true` after the human picks High); Settings
has no Agent/App, Auth shows none of Desktop's `Provider Credentials` text, and Models lists our profiles
with the thinking switch state per row - then a hint is edited, **Save** clicked, and the change is
confirmed server-side before it is restored.

Measurement rules the arms had to learn (each was a false failure, not a product defect):
**every composer fact is taken on the hub, at rest** - the Extensions page has no composer and Desktop
collapses the bar's left cluster mid-turn (`ChatInput.tsx` ~380), so anything clicked in those places
measures `no good box {x:0,y:0,w:0,h:0}`; an `input`'s value is not `innerText`, so host/label checks read
the value; a fact must come from the process that made the decision (the gateway's debug routes), not from
my reading of a component; and an arm that **cannot fire** is an arm that did not run - which is why the
switch arms assert the state *before* them, so a toggle that only animates fails instead of passing.

### Three things staff noticed, fixed in the Desktop components (18 Dec afternoon)

The web bundle renders Desktop's components, so all three are fixes to the shared tree and Desktop gets
them too. Each ships with a test that can say NO.

| he said | root cause | the rule that fixes it | the test |
| --- | --- | --- | --- |
| 'you are double posting again' (his own message twice in one bubble) | the store held it **once** (`tools/doublepost_query.py`), so it was the client: the composer paints a local echo, then the worker's `user_message_chunk` - which carries the same text under its own id - was **appended** to it | the adapter recognises its own echo before matching (`pendingUserEcho`) and ADOPTS it instead of appending; a repeated user chunk that only names a message we already painted is dropped. The rule is **user-only**, so agent chunks still concatenate, and `metadata.localUserEcho` marks the message so a chunk arriving in pieces stays deduped after the id is adopted | `ui/desktop/src/acp/__tests__/userEchoOnce.test.ts` (7 arms, known-answer text is his own sentence) + the browser arm `user-message-paints-exactly-once`, which fails only if the marker appears **twice inside one bubble** |
| 'loop goals. should be PER CHAT' | every save wrote a per-chat key **and** an unkeyed `goose.loop.lastGoal`, and any chat that had never saved one fell back to that global - so one project's grind seeded every other chat | per-chat only; the stale global is deleted on sight; and if the session's own grind arrives while the card is open and untouched, the card shows the **session's** goal, so the card can no longer contradict the loop it controls | `LoopToggle.test.tsx` (10 arms, incl. 'chat A saves, chat B opens empty' and 'a stale global does not seed a new chat') + the browser arm `loop-goal-is-per-chat` |
| 'Thinking appear be under TWO collapses for no real reasons ... it should be long / short / short so the user can collapse the whole thing' | `TurnRun` wrapped the run in a **'Thought'** group and `ThinkingStepRow` put its **own** 'Thinking' header around the same text | a thinking-only run renders **bare** into the open group (`bare={run.steps.every((s) => s.kind !== 'tool')}`): one click folds everything, and the text keeps arriving in short blocks as it streams. A run with tool calls keeps its per-step header, where the extra level carries meaning | `TurnRun.test.tsx` asserts NO 'Thinking' button inside a 'Thought' group and that folding sets `aria-expanded=false`; the browser arm `reasoning-folds-once` asserts the invariant across every mounted chat |

### Where the output of a run lives: an Outputs rail and a per-run summary (19 Dec)

He sent a screenshot of the target UI (Claude) and said **'we want the bottom summary of produced files in
that run, and a right side collapse of all files in the chat ... (do not cover the admin button... so put
admin left of if slighly)'**. Two different asks, so two components - both web-only, both reading the **same**
endpoint (`GET /api/files?session=`) as the chat-files overlay, so the three views cannot disagree.

| surface | component | what it promises | the measured proof |
| --- | --- | --- | --- |
| right rail, all files in this chat | `ui/desktop/src/web/WebOutputsRail.tsx` | lists the chat's files with name + uppercase type + a download that carries the session; collapses to an edge strip; footer count and bytes; refreshes every 8s and says **why** it is empty via `data-last-status` / `data-last-error` | docked `x=1122 w=260 h=854`, `rows=['testymctest.txt TXT']`, `data-session` names the chat it answered, telemetry `{count:'1', status:'200'}` |
| bottom strip, files THIS run produced | `ui/desktop/src/web/WebTurnOutputs.tsx` | only files whose mtime is at or after the **last user message's `created`** - 'this run' is the turn's own boundary, never 'files that happen to exist'; renders **nothing** when the turn produced none, because an empty box with a confident title teaches people to ignore it | `'THIS RUN PRODUCED testymctest.txt TXT'` at `x=539 y=640`, `above_composer=True` |
| the button that must not be covered | `ui/desktop/src/web/WebAdminLauncher.tsx` | Team sits off the rail's own CSS variable (`[right:calc(var(--web-outputs-w,0px)+96px)]`), so one source of truth moves it in both rail states | Team `x=996`, Chat files `x=1076`, rail `x=1122`: all clickable, `admin_over_files=False`, `admin_over_rail=False` |

`BaseChat`'s chat view became a flex **row** with the rail as a sibling so the rail takes layout space
instead of stacking over the transcript. Tests: `WebOutputsRail.test.tsx` (5 arms) +
`WebTurnOutputs.test.tsx` (3 arms) - both set `__GOOSE_WEB__` **before** a dynamic `await import` of the
component, or `WEB.filePanel` is false and every arm passes vacuously.

The instrument is `cow/web/tools/admin_button_where.py`: it drives a **real** turn that writes a file
(`seq 1 100 > testymctest.txt`), opens the chat it just created (`/#/pair?resumeSessionId=`), then requires
the rail to name the file **and** the bottom strip to name it, with no overlaps - `VERDICT MATCHES THE
REFERENCE`. Two traps it now avoids: `querySelector` returns the **hidden duplicate mounts** (one `BaseChat`
per open chat, under `absolute inset-0 hidden`, reported `0x0`), so every selector picks the **largest
laid-out** match; and the rail mounts **before** the turn writes anything, so breaking the wait loop on
'the answer text mentions the file' read an empty rail as a product bug - it waits for the file in the
**rail rows** with a 40s floor. It also deletes the chat it created (`cleanup_control_chats`), because a
control that litters gets turned off.

### A refused sign-in must not be a dead end (18 Dec 22:25)

He screenshotted `10.0.0.93/oidc/callback?state=...` saying **'Sign-in did not complete'**. The journal
named it, which is what the page was supposed to make easy to get:

```
/oidc/callback refused: login expired or state unknown - go through /login again    x4
/oidc/callback refused: Keycloak said error=temporarily_unavailable authentication_expired
```

Five refusals in thirteen seconds: a man pressing **Back** on a page whose only advice was 'go back and
try again' - and that URL is spent, so Back can never work. Two real defects:

| defect | the fix |
| --- | --- |
| `oidc.py` spent the PKCE state (`self._states.pop(state)`) **before** the token exchange. When Keycloak shrugged (`temporarily_unavailable` - the code was never consumed) the verifier was already gone, so no retry could ever succeed. | `callback()` now **peeks**: a retryable failure (`retryable_token_error`, or an IdP `..._expired`) leaves the state until its own expiry so the same callback can complete; `invalid_grant` still spends it, because there the code really is consumed and keeping it alive would only invite replays. A completed attempt always spends it (no double-spend). |
| the refusal was a dead-end HTML page. | `oidc_refusal_plan()` (module level, so a control can ask it) bounces a recoverable refusal through `/login` **once** - a 60-second `cowweb_login_bounce` cookie is the loop guard - and `/login` now remembers where he was going in `cowweb_login_next`, so the retry lands him on the page he wanted. A second failure shows a page that says so and offers a fresh attempt instead of telling him to go back. |

Supporting detail: `_send`/`_redirect` now take a **list** of `(name, value)` headers as well as a dict,
because a successful login has to set the session cookie **and** clear the two flow cookies - as a dict,
only the last `Set-Cookie` survived.

`python C:\goose-src\cow\web\test_oidc_retry.py` -> **VERDICT OIDC RETRY OK (21 arms)**. It stubs only the
transport (`exchange`, `verify_id_token`, `user_of`) so `begin()`/`callback()` are the shipping code, and it
can say NO: the state-survival arm fails if the pop goes back before the exchange, and
`classifier: invalid_grant is NOT` is the known answer that stops the rule meaning "always keep it".
`prove_sso.py` 27/27 and `test_sso.py` 45/45 still pass over the change.

## Not done yet (do not quote as done)

- **ACP sessions surviving a replaced worker is CLOSED** (it used to be a caveat here): `redial_session`
  re-attaches with `session/load` and `start_prompt` retries once over a forced re-dial, so the user no
  longer has to start a new chat after an admin edit kills their goose. Measured by the compaction proof,
  which kills workers on every profile edit.
- **Permission cards with a real model.** Tool cards now are (see the `tools-ran` arm above: a real
  `qwen3.8-flash-next` turn ran `echo TOOLPROOF-42` through the developer extension and the card plus the
  output rendered). What is still unexercised is `session/request_permission` reaching the browser with a
  model that wants to write - the answer path (`/api/sessions/:id/permission`) is wired and proven against
  the stub only.
- **Real provider.** The box runs against the real fleet (Fast/Deep/Flash above). The WSL controls still
  use the stub so they never depend on a GPU.
- **OIDC.** Only `--dev-user` and the nginx `X-Auth-Request-User` path have been exercised; the
  `auth.sg.gs` discovery + group-claim leg is wired but untested until the realm and client exist.
- `dist/` (the ACP UI dev harness) is gitignored; `build_ui.sh` (clone `formulahendry/acp-ui` @
  cd9c3cb464a4, apply `patches/acp-ui-goose-token.patch`, `npm run build:web`) is still to be written.
  ACP UI is only the dev harness now - the product is the Desktop browser build above
  (`pnpm run build:web` in `ui/desktop`, staged by `deploy/install.sh`).
- **SSO.** Staff are still identified by nginx/`--dev-user`; the Keycloak `sggs` realm and the
  `goose-web` client exist (created and read back 10/10) but the login leg is not switched on. Until it
  is, the Settings > Models panel is gated by the server-side switch, not by a group.

## Needs from Shane (one line each)

- **The GUI box**: IP/hostname + my key authorised. `preflight.sh` then answers "can this box host it"
  before anything is installed.
- **Keycloak realm + client** for `goose-web` with a `llm-users` group claim - or a realm-management token
  so I create it and show you what I did. (Decision taken: stay on Keycloak, so devops-01/02/03 stay.)
- **The sample log** he pasted in Discord ("that text file just can't be used on a public AI") -
  `tools/ipaudit.py` is proven against synthetic lines with pinned answers (11/11 on Windows and Linux);
  the real formats are the next test.
- **A MaxMind license key** (free) if we want offline GeoLite2 on the server; otherwise `--geo api` runs on
  ip-api.com with a cache.

## SSO (the login is ours)

Staff sign in with the team's Keycloak. There is no shared password and no "trust the header" mode:
`cow/web/oidc.py` runs the authorization-code + PKCE(S256) flow against
`http://10.0.0.90:32080/realms/sggs` as the confidential client **goose-test**, verifies the id_token
itself (RS256 against the realm's JWKS, plus iss / exp / nbf / nonce / azp / aud), requires the
**llm-users** entitlement, and only then mints our own `cowweb_session` cookie. `/logout` ends both
sessions (ours and Keycloak's, via the end_session endpoint).

| who | what they get |
|---|---|
| anyone | `/` redirects to `/login`; every `/api/*` answers 401 |
| a team member (llm-users) | the app |
| a member with goose-admins | the app **plus** the Team drawer on the left: all users, their chat names, a read-only transcript, and counts |
| anyone outside the group | a page that says they are not in the goose team group, and a 403 on the admin routes |
| a stranger typing `X-Auth-Request-User: boss` | 401 - that header is believed only from a peer in `--trusted-lb`, and nginx clears `X-Forwarded-User`, `X-Auth-Request-Email`, `X-Auth-Request-Groups` |

### Who signs in with what (18 Dec evening)

| account | who it is | realm roles (`sggs`) | what it gets |
| --- | --- | --- | --- |
| `cowrevenge` | **Shane's own account** - first-party, not a fixture | `llm-users`, `goose-admins` | the app + the Team drawer. Proven by using it: `GET /whoami` -> `{"user":"cowrevenge","admin":true,"sso":true}` and `GET /api/admin/users` -> 200 with rows |
| `goose-test` | **the control's** identity (`prove_admin` logs in as it) | `llm-users`, `goose-admins` | the same, but it is a test fixture - not to be handed out as if it were his |
| `staff01` | a staff member | `llm-users` | the app; `GET /api/admin/users` -> 403 `{"need": "goose-admins"}` |
| `goose-noentitle` | nobody on the team | none | the 'not in the goose team group' page |

Provision or re-check one account in a command (`cow/web/tools/kc_user.py`). It reads the realm's password
policy and the role **ids** from the server, sets a **non-temporary** password (so the first login is not
hijacked by an update-password screen), writes the credential file the controls read, and then verifies by
**signing in** and asking the app who it thinks you are:

```
python C:\goose-src\cow\web\tools\kc_user.py cowrevenge --admin --email sthintel@gmail.com --first Shane --last Hodge
python C:\goose-src\cow\web\tools\kc_user.py cowrevenge --admin --verify-only    # -> VERDICT USER READY
python C:\goose-src\cow\web\tools\kc_user.py staff01 --admin --verify-only       # -> VERDICT USER INCOMPLETE  (the control that can say NO)
```

Two Keycloak-26 facts that each cost a run and are now encoded there: `POST /users/{id}/reset-password`
**404s** on this build, so the password is set by creating the user with `credentials` in the body; and
`PUT /users/{id}` needs the verb stated, because my `req()` defaults to POST whenever a body is present -
that 404 was my verb, not a missing endpoint.

Facts measured against the real realm. Each one cost a run, and none of them were visible from an
offline control:

- the id_token is `typ: "ID"`, not `"JWT"`; a verifier that only accepts JWT refuses every real login.
- `roles` and `groups` are **not** scopes in this realm - asking for them bounces the whole auth
  request with `invalid_scope`. The group claim comes from the client's mapper, so the scope we send is
  `openid profile email`.
- this realm has groups switched OFF, so the entitlement is a realm **role** named `llm-users`.
- Keycloak 26.3.3 takes ONE `CredentialRepresentation` at `PUT /users/{id}/reset-password`; the array
  form answers `Cannot parse the JSON`.
- writing `GOOSE_WEB_OIDC` as a discovery URL is tolerated (we strip `/.well-known/...`), because the
  box's own environment file shipped exactly that spelling.
- `post_logout_redirect_uri` is honoured only for URIs registered on the client, or the browser stays
  on Keycloak's own "Logout successful" page (which is how a logout arm reported 404).

Box setup is `sudo bash cow/web/deploy/enable-sso.sh --cred <file>`: it stages the client secret at
`/etc/goose-web/oidc-secret` (0640 root:goose-web) and references it as `@path` instead of leaving the
secret in plaintext in the EnvironmentFile, then comments `GOOSE_WEB_DEV_USER` - because with SSO on a
dev user left set is a back door that still lets the login page look real. (`GOOSE_WEB_DEV_USER` is
ignored whenever SSO is configured, and the journal says so.)

Controls, in the order to run them:

| control | what it proves |
|---|---|
| `test_sso.py` | 45 arms offline: a fake IdP, a key generated at import, so tampered / forged / expired / `alg=none` / replayed-nonce tokens are all refused, and the cookie + trusted-peer rules are asked of the real functions |
| `prove_sso.py` | 27 arms against the real IdP: the HTTP half (redirects, 401s, forged cookie/token) and a real headless-Chrome login for three people - admin, staff, outsider |
| `test_admin.py` | 27 arms on the admin routes and their stats, offline, against a planted homes tree |
| `prove_admin.py` | 13 arms: the Team drawer lists every person with real counts, a chat opens to its transcript, the banner names whose conversation it is AND says the view is logged, and a staff member is not offered the drawer (and gets 403 anyway). `tools/box_controls.py` runs it and the four offline controls ON the box over ssh and then greps the journal for `ADMIN-VIEW`, because the banner's promise is only true if the box writes that line. |
| `tools/kc_gate.py` | provisioning with the ADMIN key (item 5: the admin key touches Keycloak REST only; the app uses goose-test) |

## Team panel (item 6)

`ui/desktop/src/web/WebAdminLauncher.tsx` + `WebAdminPanel.tsx`, mounted ONCE in `App.tsx` behind
`WEB.adminPanel`. It is a left drawer, not a page, so the admin still sees the app they administer.
Its button renders only when `/whoami` says the verified token carried `goose-admins`, and the three
routes it calls (`/api/admin/users`, `/api/admin/sessions`, `/api/admin/messages`) refuse anybody else
server-side.

**Opening a chat is read-only, deliberately.** Loading another person's session into your own worker
would run their agent under your browser and blur whose actions are whose; the transcript answers what
an admin wants ("what did staff ask, and did it work") and the banner says whose conversation you are
reading. Live handoff is its own feature with its own audit trail.

**The drawer sits ABOVE the header chrome (18 Dec).** It was `z-40`, and `AppLayout` paints the
navigation-collapse button in that same top-left corner at `zIndex: Z_INDEX.HEADER` (**100**, see
`components/Layout/constants.ts`) - so that little button painted over the drawer's title, its totals and
the Refresh/Close buttons. It is now `z-[101]`: above the header, still below POPOVER (9999), OVERLAY
(10000) and DROPDOWN_ABOVE_OVERLAY (10001). `prove_admin` proves it with a **hit test**, not by reading
CSS: `document.elementFromPoint` at the title, the Refresh button and the Close button must each resolve
inside `[data-testid=web-admin-panel]`, and the arm prints the panel box, its computed z-index and the
toggle's box (`panel_z: '101'`). An arm that greps a class list cannot fail on a stacking bug; one that
asks the browser what is actually on top can.

**Controls clean up after themselves (18 Dec).** The drawer had reached **489 chats** and he said
*'you were supposed to clear all these sessions'* - and they were mine: measured with `clear_sessions.py`
before the wipe, staff01 alone had **rows=479, chat folders=468, files=495 (141 KB)**, because every run of
`prove_desktop` creates a dozen chats and left them there. `sudo python3 cow/web/clear_sessions.py --run`
archives everything to `/var/backups/goose-web/clear-<stamp>` (never a bare `rm`) and verifies 0 rows / 0
folders / 0 files per user. The durable fix is in the control: `cleanup_control_chats()` now runs at the end
of every `prove_desktop` and deletes what that run created - taken from the **gateway's own allocations**
plus our session list - through the product's `DELETE /api/sessions/<id>`, so the same run also
re-exercises the delete path. It is an arm (`controls-clean-up-after-themselves`), not a courtesy: if it
quietly stops working, the drawer fills up again and the next person blames the app instead of the control.

## Two decisions, written down instead of argued later

**The Team drawer stays READ-ONLY (item 9, Shane asked 'live or read-only? just do it').** An admin
opening a staff chat reads the transcript and the counts; every open writes an `ADMIN-VIEW
viewer=… user=… session=…` line in the journal (never the text - their chats are their data, and the
journal is readable by anyone with sudo), and the banner tells the admin so in words. A **live takeover**
- the admin driving another person's worker - is a different privilege: it needs its own audited route
that names who took over, which home it ran in, and which tools were allowed to touch anything, plus a
visible banner for the staff member whose agent is being driven. Shipping that without those three is
how an admin panel becomes a way to run commands in someone else's account quietly. Reopen it when the
staff-side notice exists too.

**A file attached before the chat exists lands in `homes/<user>/uploads/`, and that is right.** The
composer has no session id yet on the hub, so the backend cannot file it under a chat that has not been
created; the attachment still carries the absolute path we returned, so the agent opens it on that first
turn. We deliberately do **not** move the file when the chat appears: the agent was handed that path
mid-turn, and moving it under the agent's feet to make a panel look tidy is the worse trade. The panel's
`All my files on this box` switch shows those files; `Files from this chat` shows exactly the chat's
folder (the complaint that started this: 'Files from this chat (12)' in a chat with one file).

Controls for this round: `prove_desktop.py` (56+ arms; the four attach arms now mount **one** composer
and read the refusal off the chip, because nine chats stay mounted in the pair view and a stale input
runs no React handler), `prove_admin.py` (13 arms), `test_admin.py` (27), `test_sso.py` (45),
`prove_sso.py` (27), `test_files.py` (34), `test_chat_folders.py` (30), `prove_backend.py` (10).


## Which model a chat is on belongs to the CHAT (20 Dec)

Staff hit `The model qwen3.8-27b does not exist` in a chat they had never switched. The journal said why:

```
15:31:13  chat folder allocated user=cowrevenge profile=Deep    (session/new + session/prompt on Deep)
15:56:27  rpc seen          user=cowrevenge profile=Fast        (the SAME chat, minutes later)
```

Nothing in the UI had changed the model. Two things made it possible, and they had to be fixed together:

| defect | where it lived | the fix |
| --- | --- | --- |
| the person's model choice lived in a dict, so **a deploy moved everyone to the default** | `backend.USER_PREF` | persisted to `goose-web-user-prefs.json` beside the homes and restored at startup |
| the choice was per **person**, so the last click decided every chat | `preloadShim` cached `/api/acp-info` once per tab; `/api/profiles` marked `active` per user | the socket URL and the profile list are both asked **per chat** (`?session=`), and the chat's profile is stored in its own marker (`gateway.chat_profile` / `chat_set_profile`) |

A third defect was visible only after those two were right: the model chip still showed the account's last
pick. The routing was correct and the page disagreed with it, which is exactly how a working backend gets
reported as a broken switcher. So `WebModelChip` asks `/api/profiles?session=<chat>`, and
`webChatScope.ts` turns a hash route change into one event that drops the cached profile context and tells
the composer, the context counter and the thinking chip to re-read. The thinking chip had the same
per-user defect: the gateway keeps the human's thinking level per (user, profile), so a chat on another
profile stamped one level while the composer showed another (caught by `thinking-stamped`).

Controls, all on the box:

```
python cow/web/tools/switcher_box.py        # VERDICT SWITCHER OK ON BOX
python cow/web/test_profile_routing.py      # VERDICT PROFILE ROUTING OK
python cow/web/run_ctl.py prove_desktop.py  # switch-mid-chat-* arms
```

`switcher_box.py` is the one that proves it without a browser: two chats on two profiles answer two
different profiles, moving one leaves the other, moving the user **default** leaves both bound chats alone,
and the journal lines are the attribution ('acp-info session=... served profile=X (user default is Y)',
'chat profile moved', 'chat folder bound'). It deliberately failed before the chip fix
(`['the-bars-source-answers-per-chat']`) so the arm is known to be able to say no.

## Edit in place stops the run; the spinner counts (20 Dec; the stall counter reverted 23 Dec)

`ui/desktop/src/acp/chatSessionController.ts` refused an edit while a turn was running with 'stop the reply
and try again' — a command the person has to remember, with Send sitting next to the mouse. Any live prompt
is now cancelled (retried, because a socket mid-chunk is not a hung prompt) and the edit runs. Past the
retry bound nothing is destroyed: the cancellation is rolled back, nothing is truncated, and the message
says 'Your edit is still here'. When the chat is not idle and has no prompt of ours to stop (a load in
flight), it still refuses, and says so.

`ui/desktop/src/components/LoadingGoose.tsx` briefly admitted when it had been waiting: after 45s in
Thinking/Streaming with nothing to show, the same line read 'no answer yet (2m 03s) - still waiting on the
model. Press Stop to end this turn and send it again.' Deep answers with `reasoning_content` and no
`content`, so staff were staring at an animation with no way to tell thinking from dead. REVERTED 23 Dec:
`data-stalled` / `data-elapsed-seconds` were our attributes bolted onto an upstream component, so the arms
were testing our own instrumentation rather than what a person sees. `prove_desktop.py` and
`approval_arms.py` now snapshot that wait line by its TEXT and assert only that the shipped bundle mounts
`[data-testid=loading-indicator]` while a turn is in flight.

Both are shared components, so Desktop (Windows/Linux) and the web bundle carry them.


### A mid-chat model switch now keeps the chat (20 Dec)

The arm that caught the last defect, `switch-mid-chat-moves-THIS-chat`, passes, and the evidence line is the
thing we wanted staff to be able to rely on:

```
chatA backend says 'Flash'   (the click moved this chat's binding)
chatB backend says 'Deep'    (the other chat did not move)
rows 1 -> 2                  (our prompt reached the gateway; not a stale row)
prompt_landed_in=20261219_33 (the SAME chat - the conversation was not abandoned)
gateway forwarded Flash      (the model we chose served the next message)
```

Two fixes were needed to get there, and the first one alone did not do it:

1. `WebModelChip` re-attaches the chat after re-dialling (`restoreSession(sid)`), because the goose session
   id belongs to the worker we just left. Measured effect on its own: the transcript re-loaded, but the next
   prompt still opened a fresh chat.
2. The real blocker was my own instrument's only tool: `window.__gooseWebSend` always called
   `createSession`, because it was built to be the hub's 'start a chat' step. So the control's next prompt
   DID open a new chat, and the arm read that as the switch abandoning the conversation - a claim about the
   seam, not the app. `webSendPrompt` now takes an optional session id and, with one, submits through the
   same controller the composer uses (`acpChatSessionController.submitMessage`) with no new session and no
   navigation; an id nobody has open in the tab RAISES instead of quietly starting a chat, because a control
   that believes it continued a chat while it opened a new one is exactly the lie that produced this hunt.
   The hub path (no id) is unchanged, asserted by its own arm.

`thinking-stamped` also went green with the per-chat context (the chip and the gateway's stamp now agree),
and the fenced-command arm passes with the profile named in the evidence (`graded_on=Fast`, pres=1 copy=1).
Box totals for the record: prove_desktop 68 PASS / 0 FAIL (VERDICT DESKTOP OK), Desktop suite 147 files /
1257 tests, `VERDICT SWITCHER OK ON BOX`, `VERDICT BUNDLE CONTENT OK`.

### Still open, measured, on Deep only

The fenced-commands requirement passes on Fast and fails on Deep: two attempts, both
`MODEL IGNORED THE RULE (numbered prose, no fences)`. The rule is in every home's `config/AGENTS.md`
(`agents_rules_box.py` proves that on the box), so this is the model, not the UI - and his own note is the
fallback: if it has to be right every time, have the model return the steps as JSON (title, lang, command).
