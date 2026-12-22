# Upgrade to upstream v1.63.0

Branch `cow/upgrade-1.63.0`, merging upstream tag `v1.63.0` (`b36eb94b2`) into our work. We were 100
commits ahead / 12 behind.

## Merge

**No conflicts.** `git merge v1.63.0` took everything: 53 files, +25,501/-27,441, including new
`crates/oi-kit-providers/build.rs` and changes to `anthropic.rs`, `openai_responses.rs`,
`declarative.rs`. That is a better outcome than the 1.62.0 merge (which needed one hand-merged file),
but a clean auto-merge is not proof that our patches survived, so they were checked by symbol rather
than trusted:

`D:\Projects\Working\webapp\merge_guard.py` walks `crates/`, `ui/desktop/src`, `ui/desktop/electron`
(1,989 files) and asserts each string that only our work introduces is still present - `ALL OURS
PRESENT`:

| our mod | still there |
|---|---|
| Strata Mode (`GOOSE_STRATA_MODE`, `image_switch_url`) | `developer/generate.rs` |
| no-console-window shell (`set_no_window`, `windows_shell_command`) | `developer/shell.rs`, `hooks/mod.rs` |
| `strata_rejected_tool_calls` passthrough | `oi-kit-provider-types/src/formats/openai.rs` |
| declared reasoning-effort (`qwen_levels`, `declared_reasoning_effort`) | `oi-kit-providers/src/openai.rs` |
| `find_declared_model` reasoning fallback | `providers/provider_registry.rs` |
| `model_switch_url` on declarative providers | `config/declarative_providers.rs` |
| no double-post (`hidden_user_content_stays_on_the_server`, `userVisible`) | `acp/server.rs`, `acp/server/message_meta.rs`, `session_manager.rs` |
| Linux screen-capture instructions | `goose-mcp/src/computercontroller/mod.rs` |
| `GOOSE_DISABLE_AUTO_UPDATE` | `ui/desktop/src/utils/autoUpdater.ts` |
| turn UI / long sessions / loop | `utils/turnGrouping.ts`, `components/settledRowContexts.ts`, `components/bottom_menu/LoopToggle.tsx` |

The first version of that guard pinned file paths and cried MISSING about files upstream had moved -
the instrument was wrong, not the merge, so it asks "is this anywhere" now.

## Tests, with a control

`.\cow\cow-goose.ps1 test` on this box (the CI feature set, rustls):

| run | result |
|---|---|
| before the merge (`cow/upgrade-1.62.0`) | 2243 passed, **58 failed** |
| after the merge (`cow/upgrade-1.63.0`) | 2238 passed, **59 failed** |

Compared by test name (`compare_testlogs.py`): **58 failing tests are identical on both branches**, so
they are pre-existing on this box, not merge damage. They are Windows-shaped or timing-shaped:
`assert skill.path.contains(".agents/skills")` cannot pass when the path separator is `\`
(`sources::tests`, 2), the `state_machine::tests::dummy_api` hook assertions (34 under `agents::`),
`providers::` (13), `plugins::` (6), and `scheduler::full::..._uses_recipe_model_settings` which fails
on `Elapsed(())`.

The one extra name, `session::session_manager::tests::test_import_session_uses_local_runtime_settings`,
**passes on its own**:

```
test session::session_manager::tests::test_import_session_uses_local_runtime_settings ... ok
test result: ok. 1 passed; 0 failed; 2205 filtered out
```

and the whole `crates/goose/src/session/` directory is byte-identical between the two branches
(`git diff cow/upgrade-1.62.0..HEAD -- crates/goose/src/session/` is empty). It reads
`Config::global()`, so it is sensitive to which other tests ran first in the same process: pollution,
not a regression.

## Fixed on the way (ours, not upstream's)

`cow/cow-goose.ps1`'s **test** step could not start: its LLVM check read `'LLVM<backspace>in'` - a
literal backspace where `\b` was meant, written by an old patch script that escaped inside a non-raw
string. It threw `libclang not found` on a box that has LLVM installed. The build step had the path
right, so only `test` was broken, which is how it survived this long. `d879226a1`.

## Still to do before this is called shipped

- [ ] Windows: `.\cow\cow-goose.ps1 build` green, then install (he runs installs).
- [x] Linux: `cow/linux/cow-goose.sh` defaults to `cow/upgrade-1.63.0`, and `sync_repo` refuses to
      discard dirty or unpushed work unless `COW_SYNC_FORCE=1` (2026-12-23).
- [ ] Re-publish the `linux-build` release assets from this branch, and move the README Downloads
      block to 1.63.0.
- [ ] `goose-binary` npm packages and the desktop `package.json` versions are upstream's 1.63.0.
