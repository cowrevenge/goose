# goose team web (Linux) - what is here and what is proven

Read `BRIEF.md` first: it is the line-by-line comparison with the SG.GS brief (rev 2) and it says what
here is already right and what has to change (short version: the `/acp` proxy and ACP UI are a dev
harness; the product is a backend that owns ACP with a replayable job buffer, plus our own page).

Decided 2026-12-17: our web UI runs on **Linux**, sits on **sg.gs** servers, and the team signs in with
**SSO**. That rules out the one third-party product that looked like a shortcut -
`GhostNet117/Goose_Web_UI` (`goose-web` 1.30.0, Apache-2.0, active) - because
`goose-web serve` **refuses to start off Windows** (its per-user sandbox is MXC/AppContainer). Everything
else below is ours.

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

## Not done yet (do not quote as done)

- **Click-through chat in the browser.** The transport is proven from a browser-shaped client and the UI
  boots preconfigured; the last mile - script `New Session`, type, see the reply render - is next.
- **Real provider.** The proof used the stub so it does not depend on a GPU. Point it at the sg.gs vLLM
  (`--env OPENAI_BASE_URL=... GOOSE_MODEL=...`) once flare's boxes are reachable.
- **SSO wiring.** `deploy/nginx-goose-web.conf` needs their verifier endpoint. Needs to know: which IdP
  (Authelia/Authentik/Keycloak/Cloudflare Access/LDAP?) and which host this lands on.
- **The job itself:** the dovecot/exim -> unique IPs -> GeoIP -> "is it SG?" capability, and splitting
  big files under the model context caps flare named (262k on the 3.8s, 1m on 4).
- `dist/` is gitignored; `build_ui.sh` (clone `formulahendry/acp-ui` @ cd9c3cb464a4, apply the patch,
  `npm run build:web`) is still to be written before this is reproducible on a fresh box.

## Needs from Shane (blocking, one line each)

- **Which SSO** sits at sg.gs (Authelia / Authentik / Keycloak / Cloudflare Access / LDAP)? nginx needs a
  verify endpoint that returns `X-Auth-Request-User`.
- **Which box** runs this (there is proxmox at sg1/sg2 and `gitlab.sg.gs`; flare is adding SSH keys to the
  vllm boxes gpu001-003.kenshin.sg).
- **The sample log** he pasted in Discord ("that text file just can't be used on a public AI") - the
  parser set is proven against synthetic lines with pinned answers; the real formats are the next test.
- **A MaxMind license key** (free) if we want offline GeoLite2 on the server; otherwise `--geo api` runs
  on ip-api.com with a cache.
