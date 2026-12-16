# goose on the web, and multi-user

Measured on this box 2026-12-16 against our fork at `v1.62.0` (`cow/upgrade-1.62.0`). Nothing here was
assumed: every claim names the file it came from or the run that produced it.

## The short version for the team

> goose already speaks HTTP. `goose serve` (cargo feature `acp-http`, **on by default** in
> `crates/goose-cli/Cargo.toml`) exposes the agent as an **ACP server over HTTP + WebSocket** on
> `127.0.0.1:32845` with `--tls`, key auth, and a CORS origin allowlist. It runs natively on Linux
> (x86_64 + aarch64, glibc **and** musl static builds) and ships DEB, **RPM**, Homebrew and a Docker
> image (`ghcr.io/.../goose`, amd64/arm64). The browser UI does not have to be ours: we run
> **ACP UI** (MIT, 527 stars, Vue/Vite) against it, with a 2-line patch for goose's auth style.
> Multi-user is one `goose serve` process per user home via `GOOSE_PATH_ROOT` - already proven,
> sessions/config/logs/catalog are all per-root.

## 1. The backend works (with a known-answer control)

`D:\Projects\Working\webapp\start_serve.py` launches OUR OWN `C:\Goose\resources\bin\goose.exe serve`
hidden (`CREATE_NO_WINDOW | DETACHED_PROCESS`), on its own port, under a private `GOOSE_PATH_ROOT`,
and remembers the pid so only it is ever stopped - the desktop app and Strata were never touched.

`D:\Projects\Working\webapp\origin_control.py` is the control. It is a raw ACP client that runs the
same three calls a browser would and prints each result. Three arms, each on a fresh server:

| client `Origin` header | initialize | session/new | session/prompt | agent text |
|---|---|---|---|---|
| none (python) | ok | ok `20261216_17` | ok | `COW-WEBAPP-OK` |
| `http://127.0.0.1:8765` (what Chrome sends) | ok | ok `20261216_18` | ok | `COW-WEBAPP-OK` |
| `http://localhost:8765` | ok | ok `20261216_19` | ok | `COW-WEBAPP-OK` |

Transport facts, from source: routes are `POST/GET/DELETE /acp`, plus `/health` and `/status`
(`crates/goose/src/acp/transport/mod.rs:101-108, 219-247`). Auth is `X-Secret-Key` **or** `?token=`
(`transport/auth.rs:20-31`, constant-time compare via `subtle::ct_eq`) - the query form exists
precisely because a browser cannot set headers on a WebSocket handshake, which is what makes a web
front end viable without a proxy. `--allowed-origin` switches the policy from "loopback + file/null"
to an exact allowlist (`transport/mod.rs:228-237`).

## 2. The front end is not ours to write - ACP UI

`webapp/acp-ui` = `https://github.com/formulahendry/acp-ui` @ `cd9c3cb464a4` (**MIT**), Vue 3 + Vite +
pinia, with a first-class **web target** that connects to a remote ACP agent over WebSocket
(chat, sessions, permission prompts, traffic monitor). Build is green here:

```
npm install            # 122 packages, then: npm install-scripts approve esbuild && npm rebuild esbuild
npm run build:web      # vue-tsc --noEmit && vite build --mode web   -> dist-web/ (346 kB js, 129 kB gz)
```

and it boots in headless Chrome at `http://127.0.0.1:8766/` (`shot/acpui.png`), prompting for a
remote agent in Settings.

Two things had to be ported for goose, kept as `cow/web/patches/acp-ui-goose-token.patch`:

1. **token** - the settings UI collects headers, but a browser WebSocket sends none. The patch folds
   `X-Secret-Key` / `X-Goose-Token` / `Authorization: Bearer x` into `?token=` on the URL.
2. **subprotocol** - it offers `acp.v1`; goose does not echo a subprotocol back, and per RFC 6455 §1.3
   the browser then fails the handshake. Setting `X-No-Subprotocol: 1` on the agent stops offering it.

To use it: `goose serve --port 32845` (key in `GOOSE_SERVER__SECRET_KEY`), serve `dist-web`, then in
ACP UI Settings add a **remote WebSocket** agent `ws://127.0.0.1:32845/acp` with headers
`X-Secret-Key: <key>` and `X-No-Subprotocol: 1`, pick a working directory, and chat.

`cow/web/index.html` is my 200-line fallback/debug client (renders `session/update`, tool calls with
status, plans, usage, and permission option buttons). Keep it as the traffic harness, not the product.

## 3. Multi-user: what is actually true today

`GOOSE_PATH_ROOT` (absolute) relocates **everything** (`crates/goose/src/config/paths.rs:8-46`):
`config/`, `data/`, `state/`, `.agents/`. Proven by running two homes side by side:

```
home-alice/config/{config.yaml,permission.yaml,.goosehints,custom_providers/*.json}
home-alice/data/sessions/sessions.db (+-wal)      <- holds the probe sessions
home-alice/data/model_catalog/models_dev_api.json  7.0 MB  (per-user copy)
home-alice/state/logs/llm_request.0.jsonl          385 KB
home-bob/...                                        <- its own fresh sessions.db
```

So the supported unit of isolation is **one `goose serve` process per user home** (i.e. per container
with `GOOSE_PATH_ROOT=/root/.goose`, exactly like `documentation/docs/docker/docker-compose.yml:18`),
behind a gateway that maps identity to a port/upstream. There is **no** in-process multi-tenancy: a
single `goose serve` has one path root, one provider set, one `permission.yaml`. Do not sell "one
server, many users" without that gateway.

Worth knowing before they ask: a trivial prompt through this stack cost **119,247 input tokens**
(system prompt + builtin extensions + hints), and the model catalog cache is 7 MB per home.

## 4. Open items (do not quote these as done)

- **Linux**: the packaging story is real in-tree (`build-cli-linux.yml` matrix, DEB/RPM in the install
  docs, `forge.deb.desktop` / `forge.rpm.desktop`, ghcr multi-arch Dockerfile), but **our** branch has
  never been built there. Dispatch that workflow on `cow/upgrade-1.62.0` before saying "yes on Linux".
- **Bug to file**: my hand-rolled page reproduced `session/new` going permanently unanswered (4
  requests, no reply) while the identical bytes from a python client got answers; the server log stayed
  clean. ACP UI has not been click-through tested yet. Needs a targeted repro before we call it a
  goose bug rather than a client bug.
- Elicitations / `fs/*` file permissions from the web build (acp-ui omits host filesystem in a browser).
- TLS + `wss://` for anything not loopback (browser mixed-content rule; their HTTPS page cannot open
  a `ws://` endpoint).
