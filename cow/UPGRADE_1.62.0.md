# Upgrade to upstream v1.62.0 (and the chat double-post fix)

Branch `cow/upgrade-1.62.0` off `cow/upgrade-1.61.1`. Built and verified on this machine; not yet installed.

| | |
|---|---|
| Merged | tag `v1.62.0` (published 12/04/2026) as `00b00f6af` - merge, not rebase, with rename detection |
| Upstream delta | 45 commits, 157 files |
| Our conflict surface | 15 files (files both sides changed since v1.61.1); 13 were mechanical |
| Installed build today | `C:\Goose` = 1.61.1. This build is **1.62.0**: `Goose.exe` 238.5 MB, backend `resources\bin\goose.exe` reports `1.62.0` |

## The bug this pass also fixed: chats and loops posting the same message twice

**Symptom.** A `/grind` (and any loop) posted the prompt twice in a row; plain chats did it too.

**It was never stored twice.** Across all 34 sessions / 128k messages there is **not one** duplicated
user submission: each send is exactly one visible row. The twin is a render-side duplicate.

**Cause.** The loop writes user-role messages *to the agent* and marks them
`user_visible=false, agent_visible=true`:

- the kickoff, `Start working toward this goal now: **Goal:** <the prompt you typed>`
  (`crates/goose/src/agents/state_machine/ops_retry.rs:150`)
- the per-turn nudge, `Keep working. The grind goal is not yet complete: **Goal:** <your prompt>`
  (`ops_retry.rs:232`) - 13,500+ of them in the Cow session alone

Session **replay** filters them (`acp/server/load_session.rs:28`, `.filter(is_user_visible)`), so
reopening a chat hid them. The **live** path - `AcpAgent::forward_agent_stream` - never checked
visibility at all, and the desktop adapter stamped every incoming chunk
`DEFAULT_VISIBLE_MESSAGE_METADATA = { userVisible: true }` (`acp/adapter/shared.ts:50`) because the
ACP chunk carried no visibility on the wire. So while a chat ran, the agent-only echo was painted
under the user's own message. MoIM and chatrecall inject hidden user messages the same way, which is
why non-loop chats doubled too.

**Fix, two layers.**

1. `crates/goose/src/acp/server.rs` - the live stream now applies the same audience rule replay does,
   in a named, tested function: `hidden_user_content_stays_on_the_server()`. A hidden user message
   still streams its **tool** traffic (the client tracks the calls) but not its **text**.
   `crates/goose/src/acp/server/message_meta.rs` also puts `userVisible: false` on the chunk
   (`Some(false)` only when hidden, so every other message's wire shape is unchanged).
2. `ui/desktop/src/acp/adapter/{shared,messages}.ts` - the adapter reads that flag and drops a
   `user_message_chunk` marked hidden, so an older backend or another emitter cannot double it.

Tests: `hiddenUserChunk.test.ts` (5), Rust `message_meta` (8) +
`a_user_message_hidden_from_the_user_streams_no_text_but_still_streams_tool_traffic`.
Committed as `036b5fe2e fix(acp): an agent-only user message no longer posts a second time`.

Note: the loop still announces itself - `SystemNotificationType::InlineMessage` (`Grind: <goal>`)
becomes a `StatusMessage::Notice` - so loop activity stays visible without the duplicate bubble.

## Conflicts and how each was resolved

**Hand-merged (1):** `crates/oi-kit-providers/src/openai.rs` - both sides appended tests to the same
`mod tests` block: ours the declared reasoning-effort mapping (`qwen_levels`, `config_with_effort`,
`declared_reasoning_effort_*`), theirs the Perplexity Agent API + `responses` effort scoping
(`perplexity_config`, `perplexity_requests_agent_api_responses_endpoint`,
`responses_reasoning_effort_mapping_is_scoped_to_perplexity`). No function names collided, so **both
sets are kept**; our last test got its own closing brace and the brace after the marker closes theirs.
Resolved by `D:\Projects\Working\resolve_openai_providers.py` (asserts exactly one conflict, asserts
both sides' signature tests, asserts the trailing brace).

**Took upstream (12):** `Cargo.toml` (workspace version 1.62.0), `Cargo.lock`,
`crates/oi-kit-provider-types/src/canonical/data/canonical_models.json` +
`provider_metadata.json` (generated catalogs - `git log v1.61.1..HEAD` shows we never touched them),
`ui/desktop/package.json`, `ui/goose-acp{,-client}/package.json`, and the five
`ui/goose-binary/*/package.json` - all of those conflicted on the version line alone.

**Auto-merged and verified, not trusted:** the two files where our patches and upstream's fixes share
neighbourhood came out with **both** sides intact:

- `developer/shell.rs` - our `windows_shell_command` + `set_no_window` (the console-window fix) **and**
  upstream's capture memory cap (`DEFAULT_CAPTURE_LIMIT_BYTES`, `capture_dropped_bytes`, the drain
  timeout from #11795).
- `oi-kit-provider-types/src/formats/openai.rs` - our `strata_rejected_tool_calls` passthrough **and**
  upstream's `first_token_at` TTFT fix, side by side in the same stream loop.
- `providers/provider_registry.rs` - upstream's `with_declared_vision_support` /
  `with_provider_vision_support` plus our `find_declared_model` reasoning fallback.

Also confirmed present after the merge: `hooks/mod.rs` POSIX-shell/`configure_subprocess`, `cursor_agent.rs`
`configure_subprocess`, `declarative.rs` `model_switch_url`, `autoUpdater.ts` `GOOSE_DISABLE_AUTO_UPDATE`,
the sidebar pencil + instant row click, and the edit-in-place store gate.

## What came in that we wanted

- `fix(openai): emit buffered tool call on [DONE]` (#13788) - local OpenAI-compatible backends
  (Strata) dropping the last tool call.
- `fix(openai): include reasoning tokens reported outside completion_tokens` (#13974) and
  `Warn when reasoning consumes the output-token budget` (#11551) - reasoning usage on Strata models.
- `fix(providers): preserve tool errors across session reloads` (#13946).
- `fix(shell): cap capture memory in real-time` (#11795) - long Cow runs.
- `fix(desktop): prevent startup crash from invalid saved themes` (#13925).
- `fix(acp): compare mcp_app_proxy secrets in constant time` (#13778); `cookie` 0.18.3
  (RUSTSEC-2026-0594); curve25519-dalek / pin-project-lite cargo-deny pins.

Dependencies moved: `@agentclientprotocol/sdk` 2.8.0 -> **2.9.1**, **TypeScript 5.9.3 -> 6.0.3** in `/ui`,
`@mcp-ui/client` 6 -> 7, `@testing-library/jest-dom` 7 -> 8, `knip` 5 -> 6, oi-kit crates ->
`0.1.0-alpha.16`. No Node/Electron/Forge change from our 1.61.1 build, so `cow-goose.ps1` needed no edits;
the ACP client was regenerated by `pnpm install`'s postinstall (`goose-acp-client@1.62.0 generate`)
rather than hand-merged.

## Verification (with a control, because grader changes lie)

| Gate | Result |
|---|---|
| `cargo check -p goose -p goose-cli --target x86_64-pc-windows-msvc` | clean |
| `cargo test -p goose --lib` | 2133 pass / 61 fail - **control at `036b5fe2e` (pre-merge): 68 fail**; diffed by name: **0 new, 7 fixed** |
| `cargo test -p goose-cli --lib` | 313 pass / 3 fail - identical set before and after (Windows path/home assertions) |
| `cargo test -p goose --lib acp::` | 316 pass / 0 fail (includes the new audience test) |
| ACP integration: `acp_server_test`, `acp_custom_requests_test`, `mcp_integration_test` | 66+26+8 pass; only the two **pre-existing** failures (`test_permission_persistence`, `test_app_tool_call_applies_extension_mutation`), both re-proved failing on clean HEAD |
| `pnpm run typecheck` (ui/desktop, TS 6.0.3) | clean |
| `pnpm run test:run` (ui/desktop) | **135 files / 1172 tests pass**, 19 skipped |
| `.\cow\cow-goose.ps1 build` | BUILD OK - backend release 4m26s, packaged `out\Goose-win32-x64` |

Those two ACP failures are environment-dependent and fail without our changes - proved by
`git stash push` on the two files and re-running, not assumed.

## Windows test prerequisite found on the way

Upstream's `Cargo.lock` bumps `aws-lc-sys` to 0.47, and `aws-lc-rs` is a **dev-dependency** of
`crates/goose` (`Cargo.toml:290`), so `cargo test -p goose` needs **NASM** to build it (the
`rustls-tls` feature path). Nothing in the repo or upstream CI installs it. Fix used here, no system
change:

```powershell
curl.exe -L -s -o $env:TEMP\nasm.zip https://www.nasm.us/pub/nasm/releasebuilds/3.02/win64/nasm-3.02-win64.zip
Expand-Archive $env:TEMP\nasm.zip C:\tools -Force          # -> C:\tools\nasm-3.02\nasm.exe
$env:Path = "C:\tools\nasm-3.02;$env:Path"
$env:AWS_LC_SYS_PREBUILT_NASM = '1'                        # uses the shipped prebuilt asm where it can
```

`cargo check` / the release build do **not** need it (dev-deps only), which is why the build passed
before the test run got stuck.

## Install

```powershell
Get-Process Goose -ErrorAction SilentlyContinue | Stop-Process -Force
cd C:\goose-src
.\cow\cow-goose.ps1 install
```

It backs up `C:\Goose` to `C:\Goose.bak-<timestamp>`, robocopies the build with verification, and
prints the undo line. Close Goose first: an instance left running holds Electron's single-instance
lock, and the new build then hands off and exits. `GOOSE_DISABLE_AUTO_UPDATE=1` is set in your user
environment, so this custom build will not replace itself with an upstream release.

## Still open

- `C:\Goose.bak-*` (three, ~2.4 GB) can be pruned once 1.62.0 has been used for a day.
- Upstream's baked catalog still has **Qwen4 Max only** - no `qwen4-35b-a3b` (open weights, released
  12/03-04). Local use is a `custom_strata.json` entry plus weights; refreshing the catalog is
  `cargo run --bin build_canonical_models -- --no-check`.
