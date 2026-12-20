/**
 * The permission card, drivable by a control.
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
 * Desktop does not need this (it has the Settings surface), so it lives under src/web and is only installed
 * by the web bundle - but the card, the ACP methods and the permission file are the same code on all three
 * surfaces, which is what makes the proof portable.
 */
import { listTools, setToolPermissions } from '../acp/permissions';
import type { ToolListItem, ToolPermissionLevel } from '../acp/permissions';

const LEVELS: ToolPermissionLevel[] = ['always_allow', 'ask_before', 'never_allow'];

export interface PermissionHook {
  /** Ask the worker to require approval for one tool (or stop asking). */
  set: (toolName: string, level: string) => Promise<string>;
  /** What the worker thinks the tools' levels are, for the arm to assert against. */
  list: (sessionId: string, extensionName?: string) => Promise<string>;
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
  };
}

/** Installed by web.tsx next to __gooseWebSend, so a control has one named way in. */
export function installWebPermissions() {
  (globalThis as Record<string, unknown>).__gooseWebPermissions = makePermissionHook();
}
