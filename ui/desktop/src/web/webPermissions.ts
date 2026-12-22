/**
 * The permission card, drivable by a control - and the thing the control could not do without.
 *
 * Why this file exists: the approval card (ToolApprovalButtons) only appears when the WORKER decides to ask,
 * and that decision comes from goose's PermissionManager (crates/goose/src/config/permission.rs), which the
 * desktop sets through Settings > Permissions. A browser control that wants to prove the three buttons
 * against a REAL model needs to put a tool into ask_before first - and the faithful way to do that is the
 * product's own ACP calls (src/acp/permissions.ts), not writing permission.yaml on the box by hand. A file
 * edited behind the app proves the card; it does not prove the app.
 *
 * So web.tsx installs one documented entry point, the same shape as __gooseWebSend: a control asks for it by
 * name, and the page answers with a short string a note() can print. Fail closed: a level outside the three
 * goose recognises is REJECTED here rather than sent and silently ignored by the worker, because the failure
 * we are trying to catch is 'the card never appeared' and the cheapest way to lose that signal is to send
 * something the backend drops.
 *
 * THE MODE IS NOT A CONFIG KEY - measured on the box 20 Dec. Writing GOOSE_MODE (what Settings > Chat does,
 * and what this hook first did) lands in the worker's config.yaml, and the card STILL never appeared:
 * crates/goose/src/acp/server/tools.rs:15 reads the mode off the SESSION record
 * (`session_manager.get_session(..).goose_mode`), and it is only honoured by session/set_mode
 * (server.rs:2540 on_set_mode -> update_goose_mode). The desktop gets this for free because its Rust provider
 * passes the mode when the session is created (acp/provider.rs initial_mode_candidates / update_mode); the
 * browser's session/new carries no mode, so every web session was born 'auto' and auto answers its own
 * permission request (provider.rs:2374) - the tool ran unasked and there was nothing to click.
 * So setMode does BOTH: the config write (what sessions started later inherit) and session/set_mode on the
 * live session, which is the only call the worker obeys now. ensureWebSessionMode() is what webSubmit calls
 * before each turn, so a chat you just opened is on the mode you chose instead of the one it was born with.
 *
 * Desktop does not need this (it has the Settings surface), so it lives under src/web and is only installed
 * by the web bundle - but the card, the ACP methods and the permission file are the same code on all three
 * surfaces, which is what makes the proof portable.
 */
import { methods } from '@agentclientprotocol/sdk/unstable';
import { listTools, setToolPermissions } from '../acp/permissions';
import type { ToolListItem, ToolPermissionLevel } from '../acp/permissions';
import { acpUpsertConfig } from '../acp/config';
import { getAcpClient } from '../acp/acpConnection';
import { currentChatSessionId } from './preloadShim';

const LEVELS: ToolPermissionLevel[] = ['always_allow', 'ask_before', 'never_allow'];
/** What goose's own mode enum accepts, and the ids the agent advertises
 *  (crates/goose/src/acp/response_builder.rs:640-661 builds available_modes from exactly these three).
 *  'auto' answers its OWN permission requests, so no card is ever sent - a control that wants to prove the
 *  approval card has to be able to leave auto. Same key Settings > Chat writes. */
export const GOOSE_MODES = ['auto', 'approve', 'smart_approve'] as const;
const MODE_STORAGE_KEY = 'cowweb:gooseMode';

export interface PermissionHook {
  /** Ask the worker to require approval for one tool (or stop asking). */
  set: (toolName: string, level: string) => Promise<string>;
  /** What the worker thinks the tools' levels are, for the arm to assert against. */
  list: (sessionId: string, extensionName?: string) => Promise<string>;
  /** Settings > Chat writes GOOSE_MODE through this exact call; the worker only sends an approval request
   *  when the session's mode defers to the client, so a control has to be able to set it the same way -
   *  PLUS session/set_mode, which is the half it was missing. */
  setMode: (mode: string, sessionId?: string) => Promise<string>;
  /** Read-only diagnostic: what the page believes about this chat's mode. webSubmit swallows the string
   *  ensureWebSessionMode returns, so without this 'the page thought it was already auto' is
   *  indistinguishable from 'we sent session/set_mode and the worker ignored it' - and those are bugs in
   *  different files. */
  modeState: (sessionId?: string) => string;
}

/** The mode the person last chose, as remembered by THIS browser. Kept locally because the config write is
 *  the worker's and a page reload must not silently drop the chat back to auto. */
function storedMode(): string {
  try {
    const m = globalThis.localStorage?.getItem(MODE_STORAGE_KEY);
    return GOOSE_MODES.includes((m ?? '') as (typeof GOOSE_MODES)[number]) ? String(m) : 'auto';
  } catch {
    return 'auto';
  }
}

// One request per session: a mode the worker already has does not need to be re-sent on every keystroke,
// and the map makes the arm's claim checkable ('did the page actually tell the worker, for THIS chat').
const applied = new Map<string, string>();

async function sendSessionMode(sessionId: string, mode: string): Promise<string> {
  try {
    const client = await getAcpClient();
    await client.connection.agent.request(methods.agent.session.setMode, {
      sessionId,
      modeId: mode,
    });
    applied.set(sessionId, mode);
    return `session/set_mode ${mode}`;
  } catch (e) {
    return `set_mode failed: ${String(e).slice(0, 140)}`;
  }
}

/** webSubmit calls this before the prompt goes out, so the chat you are typing in is running the mode you
 *  picked rather than the 'auto' it was born with. Returns what it did, for the log/arm. */
export async function ensureWebSessionMode(sessionId?: string): Promise<string> {
  const sid = String(sessionId ?? currentChatSessionId() ?? '');
  if (!sid) return 'skipped: no session yet';
  const want = storedMode();
  if (applied.get(sid) === want) return `already ${want}`;
  if (want === 'auto' && !applied.has(sid)) {
    applied.set(sid, want); // the worker's own default - do not spend a round trip on it
    return 'default auto';
  }
  return sendSessionMode(sid, want);
}

export function makePermissionHook(): PermissionHook {
  return {
    async set(toolName: string, level: string): Promise<string> {
      const name = String(toolName ?? '').trim();
      if (!name) return 'rejected: empty tool name';
      const want = LEVELS.find((l) => l === String(level ?? '').trim());
      if (!want) return `rejected: ${String(level)} is not one of ${LEVELS.join(', ')}`;
      try {
        await setToolPermissions([{ toolName: name, permission: want }]);
        return `ok: ${name}=${want}`;
      } catch (e) {
        return `failed: ${String(e).slice(0, 160)}`;
      }
    },
    async list(sessionId: string, extensionName?: string): Promise<string> {
      try {
        const tools: ToolListItem[] = await listTools(String(sessionId ?? ''), extensionName);
        return JSON.stringify(
          tools.map((t) => ({ name: t.name, permission: t.permission ?? null }))
        );
      } catch (e) {
        return `failed: ${String(e).slice(0, 160)}`;
      }
    },
    async setMode(mode: string, sessionId?: string): Promise<string> {
      const want = GOOSE_MODES.find((m) => m === String(mode ?? '').trim());
      if (!want) return `rejected: ${String(mode)} is not one of ${GOOSE_MODES.join(', ')}`;
      try {
        // The config write is what the NEXT session inherits (Settings > Chat does the same thing).
        await acpUpsertConfig('GOOSE_MODE', want, false);
      } catch (e) {
        return `failed: ${String(e).slice(0, 160)}`;
      }
      try {
        globalThis.localStorage?.setItem(MODE_STORAGE_KEY, want);
      } catch {
        /* private mode / no storage: the worker is the authority, this is only our memory of the choice */
      }
      const sid = String(sessionId ?? currentChatSessionId() ?? '');
      // And the live session has to be told, because session/set_mode is the only call the worker honours now.
      const live = sid ? await sendSessionMode(sid, want) : 'no session to tell';
      return `ok: GOOSE_MODE=${want}; ${live}`;
    },
    modeState(sessionId?: string): string {
      try {
        const sid = String(sessionId ?? currentChatSessionId() ?? '');
        return JSON.stringify({
          sid: sid || null,
          stored: storedMode(),
          applied: sid ? (applied.get(sid) ?? null) : null,
          sessions: [...applied.keys()].slice(-5),
        });
      } catch (e) {
        return `modeState failed: ${String(e).slice(0, 120)}`;
      }
    },
  };
}

/** Installed by web.tsx next to __gooseWebSend, so a control has one named way in. */
export function installWebPermissions() {
  (globalThis as Record<string, unknown>).__gooseWebPermissions = makePermissionHook();
}

/** test seam: forget which sessions we have told */
export function resetWebPermissionsForTests(): void {
  applied.clear();
}
