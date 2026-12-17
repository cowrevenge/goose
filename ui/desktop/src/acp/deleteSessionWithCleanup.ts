import { acpDeleteSession } from './sessions';
import { acpChatSessionActions } from './chatSessionStore';
import { cancelAcpPermissionRequestsForSession } from './permissionRequests';
import { cancelAcpElicitationRequestsForSession } from './elicitationRequests';
import { AppEvents } from '../constants/events';
import { WEB } from '../web/webFlags';
import { deleteChatEverywhere, announceFilesChanged } from '../web/webDelete';

/**
 * Deletes one session and drops everything the app still holds for it. The sessions view and the
 * sidebar both call this, so a delete does the same thing wherever it is started from. The
 * SESSION_DELETED event is what refreshes the lists and closes the chat when it is open.
 */
export async function deleteSessionWithCleanup(sessionId: string): Promise<void> {
  await acpDeleteSession(sessionId);
  // Web: goose is not the only keeper of a chat here. Our backend holds the job buffer, the profile
  // binding and the chat's OWN folder, and on this box ACP session/delete was measured answering OK while
  // the stored session came back on reload (Shane, 2026-12-18: 'the delete chat button clears the user
  // chat.. but the chats stay on server/history'). So ask us too - after goose, never instead of it, and
  // never let a cleanup failure look like the delete itself failed.
  if (WEB.serverSideDelete) {
    await deleteChatEverywhere(sessionId);
    announceFilesChanged();
  }
  window.dispatchEvent(new CustomEvent(AppEvents.SESSION_DELETED, { detail: { sessionId } }));
  cancelAcpPermissionRequestsForSession(sessionId);
  cancelAcpElicitationRequestsForSession(sessionId);
  acpChatSessionActions.deleteSnapshot(sessionId);
}
