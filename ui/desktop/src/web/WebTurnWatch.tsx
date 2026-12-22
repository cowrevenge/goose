/**
 * The web-only banner that replaces an eternal spinner.
 *
 * Why this exists (measured on the staff box while he was looking at it): the chat said
 * 'no answer yet (467m 11s) - still waiting on the model' for EIGHT HOURS after the gateway had stopped
 * owing that chat an answer. The page kept painting a wait the server had already disowned, because the
 * prompt attempt that owned the wait belonged to a worker that had been restarted underneath the tab.
 * His standing rule is 'errors must show instead of an eternal spinner', so when reconcileStalledTurn()
 * clears such a turn this says why, in words a person who is not an AI engineer can act on.
 *
 * Deliberately not a Desktop component: Desktop owns its own connection lifecycle and has never needed
 * this. It mounts from web.tsx only, and it renders ONLY for the chat currently on screen.
 */
import React, { useEffect, useState } from 'react';
import { currentChatSessionId } from './preloadShim';
import { dismissStalledTurn, stalledTurnFor, subscribeStalledTurns } from './webOpenTurns';

function sessionNow(): string {
  try {
    return currentChatSessionId() || '';
  } catch {
    return '';
  }
}

export function WebTurnWatch(): React.ReactElement | null {
  const [, setTick] = useState(0);
  const [sessionId, setSessionId] = useState<string>(sessionNow());

  useEffect(() => {
    const bump = () => setTick((t) => t + 1);
    const off = subscribeStalledTurns(bump);
    const onHash = () => {
      setSessionId(sessionNow());
      bump();
    };
    try {
      window.addEventListener('hashchange', onHash);
      window.addEventListener('focus', onHash);
    } catch {
      /* no window (unit context) */
    }
    return () => {
      off();
      try {
        window.removeEventListener('hashchange', onHash);
        window.removeEventListener('focus', onHash);
      } catch {
        /* as above */
      }
    };
  }, []);

  const notice = sessionId ? stalledTurnFor(sessionId) : undefined;
  if (!notice) return null;
  return (
    <div
      data-testid="web-turn-watch"
      role="alert"
      className="fixed bottom-2 left-1/2 z-50 w-[calc(100%-2rem)] max-w-2xl -translate-x-1/2 rounded-lg border border-red-400/40 bg-red-400/10 px-3 py-2 text-sm text-red-200 shadow-lg"
    >
      <span data-testid="web-turn-watch-why">{notice.why}</span>
      <button
        type="button"
        data-testid="web-turn-watch-dismiss"
        className="ml-3 underline"
        onClick={() => dismissStalledTurn(sessionId)}
      >
        dismiss
      </button>
    </div>
  );
}

export default WebTurnWatch;
