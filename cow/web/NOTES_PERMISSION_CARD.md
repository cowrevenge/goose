# The permission card on the web: what is proven, and the one line left

Measured on the sg.gs box 2026-12-20, staff01, profile Fast, real model (qwen4-35b-a3b).

## What is in place (each line is a measurement, not an inference)

| Link | How it was measured | Result |
|---|---|---|
| tool rule reaches the worker | `sudo cat /srv/goose-web/homes/staff01__Fast/config/permission.yaml` | `ask_before: [developer__shell]` |
| mode write reaches the worker's config | same dir, `config.yaml` | `GOOSE_MODE: approve` |
| the page tells the worker the mode | shipped hook `modeState(sid)` | `{"sid":"...","stored":"approve","applied":"approve"}` |
| the worker AGREES the session is approve | `goose.toolsList_unstable` via the shipped ACP client | **7/7 tools report `ask_before`** |
| a fresh worker was tried | `sudo pkill -f "goose serve"` before the run; new pid observed | still `RAN UNASKED` |
| no env shadowing | `sudo cat /proc/<pid>/environ` | no `GOOSE_MODE` in the worker env |

## What still fails

The approval card never appears, so `Allow once / Always allow / Deny` cannot be pressed end-to-end.
`permission_probe` prints `RAN UNASKED - the worker auto-allowed` with `gateway_methods=['session/prompt',
'session/set_config_option']`.

## The named cause (Rust, goose core - deliberately NOT changed in this chat)

The gate is `crates/goose/src/permission/permission_inspector.rs:159-161`:

    let action = match goose_mode {
        GooseMode::Auto => InspectionAction::Allow,          // <-- we land here
        GooseMode::Approve | GooseMode::SmartApprove => ...  // ask_before, the card

The `goose_mode` passed in comes from `crates/goose/src/agents/state_machine/tool_approval.rs:49`
(`session.goose_mode`), i.e. the **Session record the state machine holds**.

`session/set_mode` is handled at `crates/goose/src/acp/server.rs:2540 on_set_mode` ->
`update_goose_mode(mode, session_id)` (:2552), and `crates/goose/src/acp/server/tools.rs:15` reads the
SESSION's mode - which is why `tools/list` shows approve. The row that the agent's Session is built from is
loaded in `crates/goose/src/session/session_manager.rs:1034`:

    goose_mode: row.try_get::<String, _>("goose_mode").ok().and_then(|s| s.parse().ok()).unwrap_or_default()

`unwrap_or_default()` is `GooseMode::Auto`. So the two readers disagree: the ACP tools surface sees our
`set_mode`, the execution gate sees the row, and the row still says auto.

## The two candidate fixes (needs the owner's call, because it is goose core and serves desktop too)

1. Make `update_goose_mode` persist the `goose_mode` column (or make the state machine read the same store
   the ACP handlers use). One place, fixes web and any other client that sets the mode mid-session.
2. Seed the row at creation: `crates/goose/src/acp/server/new_session.rs:55` already reads
   `config.get_goose_mode()` - persist THAT into the row instead of the column default, so a session is born
   with the person's chosen mode.

Neither is a shim-only change, and per the standing rule a half-validated edit to goose core that also
changes desktop behaviour is not shipped without a decision. Web-side work continues meanwhile; the card's
own component is already unit-proven by testid (`ToolApprovalButtons.test.tsx`, 9 arms) including
`Allow once / Always allow / Deny` dispatch.

## Controls to re-run once the Rust question is settled

    python C:\goose-src\cow\web\tools\permission_probe.py      # ~5 min, real model, prints VERDICT PERMISSION ARMS OK
    python C:\goose-src\cow\web\prove_desktop.py               # full desktop control incl. these arms
