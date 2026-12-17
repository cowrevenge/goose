/**
 * Web build only: deleting a chat has to remove it from the SERVER, not just this tab.
 *
 * Desktop deletes a chat by asking goose over ACP (`acpDeleteSession`), and that is right on a desktop,
 * where goose owns everything. On the web our backend keeps its own record of the session too - the job
 * buffer, the profile it runs on, the chat's folder - and none of that is reachable from goose's delete.
 * Measured on the box before this existed (cow/web/probe_delete.py): ACP `session/delete` answered OK, the
 * chat came back on reload, and its uploaded files sat under the user's home forever. Shane, 2026-12-18:
 * 'the delete chat button clears the user chat.. but the chats stay on server/history... fix that.'
 *
 * So delete is two calls and neither is optional: goose first (it owns the live session), then our backend,
 * which drops its record, purges the stored row that goose's delete leaves behind, and removes the chat's
 * folder. A failed cleanup is logged, not thrown at the user - the chat is already gone from their side and
 * a scary error for a housekeeping step is worse than a quiet retry on next load.
 */
import { WEB } from './webFlags';

export async function deleteChatEverywhere(sessionId: string): Promise<void> {
  if (!sessionId || !WEB.serverSideDelete) return;
  try {
    await fetch(`/api/sessions/${encodeURIComponent(sessionId)}`, {
      method: 'DELETE',
      credentials: 'same-origin',
    });
  } catch (e) {
    console.warn('[web] server-side chat delete did not confirm', e);
  }
}

/** Tell the page this chat's files are gone, so an open panel stops offering them. */
export function announceFilesChanged(): void {
  try {
    window.dispatchEvent(new CustomEvent('cow:files-changed'));
  } catch {
    /* nothing listening, nothing broken */
  }
}
