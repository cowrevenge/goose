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
| backend + our page | `systemctl status goose-web`, listens `0.0.0.0:3280`, enabled at boot | `curl http://10.0.0.93/api/profiles` returns names/hints only: **no host, no model, no port, no vendor string** |
| staff URL | `http://10.0.0.93/` via nginx (`deploy/nginx-goose-web.conf`) | `GET /` 200 (our 4,345 B page), `GET /acp` **404 at the edge too** |
| per-user goose worker | `/opt/goose-web/bin/goose serve --host 127.0.0.1 --port <free>`, owner `goose-web` | `ps` shows loopback only; home `/srv/goose-web/homes/staff01/{config,data/sessions,state/logs}` |
| no fleet credentials in the agent | `HOME=/var/lib/goose-web/empty` | that dir has **no `.ssh`** |
| real model, real answer | profile Fast = `qwen4-35b-a3b` @ 10.58.1.2, Deep = `qwen3.8-27b` @ 10.58.1.1, Flash = `qwen3.8-flash-next` @ 10.24.1.1 | `python cow/web/prove_box_chat.py --base http://10.0.0.93:3280 --profile Fast` -> **VERDICT BOX CHAT WORKS** (11 arms, 22 events, marker `PINEAPPLE-REAL-731`, history restored from goose) |
| staff page in a real browser | `python cow/web/prove_browser.py --mode ui --url http://10.0.0.93/ --user staff01` | **VERDICT BROWSER CHAT WORKS** (7 arms, 0 console errors) - screenshot shows real **tool cards** (`apps: list apps`, `extensionmanager: search available extensions`), a collapsed **Reasoning** block, markdown + fenced code + **copy** button, two auto-titled sessions |
| box readiness | `bash cow/web/deploy/preflight.sh` (GOOSE=/opt/goose-web/bin/goose) | **VERDICT: this box can host goose-web**, rc=0, including the port row accepting our own running service |

Reproduce from a Windows box with the repo at `C:\goose-src`:

```
python D:\Projects\Working\webapp\ship_box.py --sha <sha> --run 'sudo bash /home/opsadmin/goose-webui/cow/web/deploy/install.sh --force'
python D:\Projects\Working\webapp\configure_box.py restart
python cow\web\prove_box_chat.py --base http://10.0.0.93:3280 --profile Fast
python cow\web\prove_browser.py --mode ui --url http://10.0.0.93/ --user staff01
```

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

## Not done yet (do not quote as done)

- **Permission and tool cards with a real model.** The stub never calls a tool, so the tool card and
  `session/request_permission` renderers are wired (and "Ask before tools" now really sends
  `session/set_mode: approve`), but no model has exercised them end to end yet.
- **Real provider.** Everything above ran against the stub so the proof does not depend on a GPU. The first
  thing on the GUI box is `preflight.sh` (the three `/v1/models` checks prove routing), then point
  `profiles.yaml` at the real hosts.
- **OIDC.** Only `--dev-user` and the nginx `X-Auth-Request-User` path have been exercised; the
  `auth.sg.gs` discovery + group-claim leg is wired but untested until the realm and client exist.
- `dist/` is gitignored; `build_ui.sh` (clone `formulahendry/acp-ui` @ cd9c3cb464a4, apply
  `patches/acp-ui-goose-token.patch`, `npm run build:web`) is still to be written. ACP UI is now only the
  dev harness - the product is `ui/`.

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
