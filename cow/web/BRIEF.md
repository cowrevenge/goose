# Against the SG.GS brief (rev 2, 17 Dec) — what matches, what has to change

Read on 2026-12-17 and compared line by line with what is in this directory. Not gospel, so each
agreement names the file that makes it true and each deviation says what I will build.

## Verdict in one line

The worker/isolation half is already right; the **front-end half is wrong for their rule** "the browser
NEVER talks to goose" — so `gateway.py`'s `/acp` proxy and the patched ACP UI become a dev harness, and
the product is a backend that owns the ACP connection and a page of our own.

## Matches (built, and proven)

| Brief | Where it is already true |
|---|---|
| Goose is the agent; backend attaches over ACP (JSON-RPC) | `gateway.py` spawns `goose serve` per user and speaks ACP to it (`worker_for`) |
| Per-user isolation, own working directory under a per-user root | `GOOSE_PATH_ROOT=<homes>/<user>`; control arm `isolation` shows two workers/two homes |
| Browser never sees the vLLM URLs or the goose secret | secret is generated per worker inside the gateway; control arms `cookie-stops-at-gateway` and `secret-injected-per-user` |
| Use `goose serve`, not the old `goosed` REST | `gateway.py` runs `serve`; nothing in `cow/web` mentions goosed |
| Model profiles from one server-side config, not UI code | `--env` per worker exists today (`GOOSE_PROVIDER=openai`, `GOOSE_MODEL`, `OPENAI_HOST`, `OPENAI_API_KEY=none`) — becomes `profiles.yaml` |
| Health = goose alive + `GET /v1/models` per profile | `/healthz` reports workers + pids; per-profile probe is the missing half |
| Tools execute on the GUI box only | workers run on the GUI box with their own home; nothing gives them fleet credentials |
| No DB beyond SQLite | no DB at all: sessions are listed by asking goose (ACP `session/list`), which persists them in that user's home |
| systemd / one container, LAN only | `deploy/nginx-goose-web.conf` + `--allowed-origin`; dev-mode LAN guard is the missing half |

Also settled from source rather than from the brief: `OPENAI_HOST` **is** honoured and is precedence
**1**, above `OPENAI_BASE_URL` (`crates/goose/src/providers/openai_def.rs:61-64`), so the stack now sets
`OPENAI_HOST=http://<guest-ip>:8000` + `OPENAI_API_KEY=none` exactly as they wrote it.

## Deviates (my current code vs their rule)

| Their rule | What I have | What changes |
|---|---|---|
| Browser must not reach ACP; the **backend** holds the ACP socket | `gateway.py` proxies `/acp` (HTTP + WS) to the browser, and ACP UI opens the WebSocket itself | `backend.py`: server-side ACP client per (user, session). Browser gets `/api/*` only. `/acp` is **removed** from the public router so it cannot be reached — asserted by the control, not trusted. |
| Generation is a server-side **job that records every delta**; a refresh or drop **re-attaches and replays** | streaming is a live passthrough; a dropped tab loses the turn | in-memory job buffer with per-event sequence numbers + `GET /api/jobs/<id>/stream?from=N` replay. Single instance, no Redis — as they specified. |
| Stop **really** cancels (`session/cancel`) | nothing wired | `POST /api/jobs/<id>/stop` → `session/cancel` on the live ACP connection |
| Permission prompts as approve/deny cards, no auto-approve | unhandled | surface `session/request_permission` as an SSE event; `POST /api/permissions/<id>` answers it |
| Reasoning arrives in `reasoning`, separate from `content`; a thinking model can spend all tokens on reasoning and return **empty content** | not handled; ACP UI would look broken | render collapsed reasoning above the answer; never fail on null/empty content |
| Thinking off per request via `chat_template_kwargs: {enable_thinking:false}` (Flash default) | not implemented | profile field, forwarded on the prompt |
| UI shows only profile names; users cannot see endpoints | ACP UI exposes an agent/settings page | our page lists `Fast / Deep / Flash` with one-line hints; grey out an endpoint whose `/v1/models` fails; **never** silently fall back |
| `ui/goose-acp-client` is the TS client to build on | we used a third-party Vue ACP client (acp-ui) | our page consumes our backend; acp-ui stays as the dev harness (it is still the fastest way to watch raw ACP traffic) |

## Missing entirely (to build)

`profiles.yaml` (Fast/Deep/Flash, contexts 655360 / 262144 / 262144) · job buffer + replay · stop +
retry · permission cards · reasoning block · model picker with health + grey-out · per-user and
per-profile concurrency caps with a visible "waiting" state · auto-titled sessions using Flash with
thinking off · OIDC against `auth.sg.gs` with a group claim (`llm-users`) and **no** local accounts ·
`--dev-user` that injects a test identity and **refuses to start if dev mode is combined with a non-LAN
bind** · httpOnly/Secure/SameSite session cookies checked on every route including the stream ·
explicit extension allowlist (nothing that can reach the fleet) · logs with who/profile/session/tokens
and **no prompt text** by default.

## Fleet rules I will not cross

Client of the fleet only — no installs or config changes on gpu001-003 or the vllm guests; no driver
packages; vLLM is the only engine; don't touch `vllm27b-stopped` on gpu002 (and treat vllm002 as
**shared, not ours** — its profile gets headroom under the 16-sequence cap); never touch network
config; if something needs any of that, **stop and ask**. Reach each endpoint by **IP** (the wildcard
SSH config sends `*.kenshin.sg` to 60022, so a hostname is not the same path). gpu003 is on
`10.24.1.x` while the others are `10.58.1.x`: verify both from the GUI box with
`curl http://<ip>:8000/v1/models` **before** building on Flash, and if it is unreachable ship two
profiles and say so.

## Not verified yet (no claims)

Nothing has talked to `10.58.1.1 / 10.58.1.2 / 10.24.1.1` from this box yet — every proof so far ran
our own goose against a stub model. The first thing done on the GUI box is the three `curl /v1/models`
checks, then `goose --version` / `goose --help` there to confirm `serve` and its flags on that build.
## Status after `backend.py` landed (17 Dec evening)

Built and proven against our own goose 1.63.0 + a stub model (`web_up.sh backend` -> `VERDICT BACKEND OK`,
10 arms; `prove_browser.py --mode ui` -> `VERDICT BROWSER CHAT WORKS` in headless Chrome): server-side ACP
with a replayable job buffer (re-attach `?from=0` reproduces the events and still reaches `done`), `/acp`
404 on the backend so the browser cannot speak ACP, `/api/profiles` leaking no host and no model id,
cross-user 403, and a real per-user concurrency queue (`['running','running','queued']`).

Two facts the brief got right that shaped the code: ACP answers most requests as **202 with the reply on
the SSE stream** (so the backend must own that stream, exactly as it says), and the model endpoints carry
**no API key**, which is why keeping their URLs server-side is a real control rather than decoration.

Still open from the tables above: permission/tool cards against a model that actually calls a tool,
markdown + copy buttons, the OIDC leg (dev mode exercised only), and the page re-subscribing after its own
reload.
