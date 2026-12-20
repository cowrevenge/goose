/**
 * The web app routes chats by hash (/#/pair?resumeSessionId=...), and a chat carries its own model. So
 * every per-chat surface has to be re-read when the route changes - otherwise the bar and the thinking
 * chip keep showing whatever the account last picked in a DIFFERENT chat.
 *
 * Measured 20 Dec: the socket URL was already asked per chat (preloadShim.getAcpConnectionInfo keys its
 * cache on the session) and /api/profiles?session= answers per chat, but nothing told the composer that
 * the chat had changed. The result is the worst kind of bug for a non-technical user: the routing is
 * right, the page says something else, and the only signal they get is a model error.
 *
 * One installer, two things it does on a real chat change: drop the cached profile context (so the
 * counter and the thinking defaults are re-fetched for the new chat) and announce it, on the event the
 * composer and the chips already listen for.
 */
import { currentChatSessionId } from './preloadShim';
import { invalidateWebProfileContext } from './webContextLimit';
import { syncWebOpenTurns } from './webOpenTurns';

export const WEB_CHAT_CHANGED_EVENT = 'cowweb:chat-changed';

let lastSession: string | null = null;
let installed = false;

function snapshot(): string {
  try {
    return currentChatSessionId() || '';
  } catch {
    return '';
  }
}

/** Returns true when this call represented a REAL change (a different chat), so callers - and tests -
 *  can tell 'nothing happened' from 'the surfaces were told to refresh'. */
export function syncWebChatScope(): boolean {
  const now = snapshot();
  if (installed && now === lastSession) return false;
  lastSession = now;
  // The profile context is per chat: the context window and the thinking defaults must belong to the
  // model this chat is talking to, not to the last one the person opened.
  invalidateWebProfileContext();
  // A reload mid-turn leaves the page looking idle while the worker is still answering (the chat store is
  // per page load, so its Streaming state died with the old page). Ask the gateway - it is the one thing
  // that knows a prompt is still outstanding - and re-paint the waiting state from that.
  void syncWebOpenTurns(now || undefined);
  try {
    window.dispatchEvent(new CustomEvent(WEB_CHAT_CHANGED_EVENT, { detail: { session: now } }));
    // The composer (provider details, context counter) and the thinking chip already refresh on this one
    // and neither knows about chats. Re-announcing it here is honest - the EFFECTIVE profile really may
    // have changed, because the chat carries it - and it keeps the fix in one place instead of teaching
    // three components about routing.
    window.dispatchEvent(new CustomEvent('cowweb:profile-changed', { detail: { session: now } }));
  } catch {
    /* no window (unit contexts that import this for the pure helpers) */
  }
  return true;
}

/** Install once, from the web entry. Hash routing means a chat switch IS a hashchange. */
export function installWebChatScope(): void {
  if (installed) return;
  installed = true;
  lastSession = snapshot();
  // An F5 fires NO hashchange, and the reload mid-turn is exactly the case this exists for - so the first
  // check has to happen here, not only on a change.
  void syncWebOpenTurns(lastSession || undefined);
  try {
    window.addEventListener('hashchange', syncWebChatScope);
  } catch {
    /* no window */
  }
}

/** test seam: forget the installed state so each arm starts clean */
export function resetWebChatScopeForTests(): void {
  installed = false;
  lastSession = null;
}
