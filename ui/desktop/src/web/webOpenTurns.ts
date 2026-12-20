/**
 * After an F5, a chat whose turn is still running must show that it is still running.
 *
 * Why this exists (measured, prove_desktop mid-turn-reload-reattaches-and-answers): reopened=True,
 * answer_landed=True, but waited_again=False / first_ind=None. The stream re-attaches and the answer does
 * arrive - the page just stops LOOKING like anything is happening, because chatState is only Streaming while
 * the store has an active prompt attempt (acp/chatSessionStore.ts:239) and a reload builds a NEW store. A
 * person who reloads mid-turn sees a dead chat and sends again; that is the failure his staff will hit.
 *
 * The gateway is the only thing that knows a prompt is outstanding, so it answers `open_turns` on
 * /gateway/debug-chats and we paint the waiting state from that. Two deliberate conservative rules:
 *  - we only mark a chat as running when the store says it is Idle (never fight a real streaming state), and
 *  - we STOP the moment the gateway stops reporting the turn or the transcript grows - a spinner stranded on
 *    a finished answer is worse than no spinner, which is why the gateway also expires entries by age.
 */
import { acpChatSessionStore, acpChatSessionActions } from '../acp/chatSessionStore';
import { ChatState } from '../types/chatState';

const WATCH_MS = 4000;
const MAX_WATCH_MS = 180000;
const running = new Map<string, number>();   // session id -> watch start time
const counts = new Map<string, number>();    // session id -> message count when we started watching
const unwatch = new Map<string, () => void>();  // session id -> store unsubscribe for our claim
// Every decision our OWN callers made, newest last. A control that calls syncWebOpenTurns to find out what
// the page did is a control that changes what the page did - this is read instead, so the arm's gate can
// stay on the DOM (a person seeing the spinner) and still tell me WHICH rule fired.
const decisions: Array<{ sid: string; at: number; decision: string }> = [];

function remember(sid: string, decision: string): string {
  decisions.push({ sid, at: Date.now(), decision });
  if (decisions.length > 40) decisions.shift();
  return decision;
}

/** Read-only view of the decisions above (test/diagnostic use). */
export function webOpenTurnsLog(): Array<{ sid: string; at: number; decision: string }> {
  return decisions.slice();
}

function apiBase(): string {
  try {
    return ((globalThis as Record<string, any>).__GOOSE_WEB_CONFIG__?.apiBase as string) || '';
  } catch {
    return '';
  }
}

/**
 * Which of this person's chats still have a prompt in flight.
 *
 * Ask OUR OWN ORIGIN, not the gateway's port. Measured on the box: the gateway answers
 * /gateway/debug-chats with no Access-Control-Allow-Origin, the page is served from http://10.0.0.93 and
 * the socket lives on :3281, so a direct fetch is cross-origin and the browser blocks it - the page's own
 * words were 'open-turn lookup failed: TypeError: Failed to fetch', and the F5 arm was flaky because of it
 * (the re-attached stream sometimes restores a waiting state, sometimes not, and this claim is the case
 * that covers). backend.py asks the gateway over loopback, where origin rules do not apply, and answers on
 * the origin this page is already allowed to talk to (it also keeps the answer to THIS person's chats).
 */
export async function fetchOpenTurns(sessionId?: string): Promise<Array<[string, string, number]>> {
  const url = `${apiBase()}/api/open-turns${sessionId ? `?session=${encodeURIComponent(sessionId)}` : ''}`;
  const res = await fetch(url, { credentials: 'same-origin' });
  if (!res.ok) throw new Error(`open turns ${res.status}`);
  const j = (await res.json()) as { open_turns?: Array<[string, string, number]> };
  return Array.isArray(j.open_turns) ? j.open_turns : [];
}

function messageCount(sid: string): number {
  try {
    const snap = acpChatSessionStore.getSnapshot(sid) as { messages?: unknown[] } | undefined;
    return Array.isArray(snap?.messages) ? (snap as { messages: unknown[] }).messages.length : 0;
  } catch {
    return 0;
  }
}

/**
 * Re-paint the waiting state for one chat if (and only if) the gateway says its turn is still running.
 * Returns a short string so a control can print what the page decided instead of guessing from the DOM.
 */
export async function syncWebOpenTurns(sessionId?: string): Promise<string> {
  const sid = String(sessionId ?? '');
  if (!sid) return remember('', 'skipped: no session');
  try {
    const open = await fetchOpenTurns(sid);
    const mine = open.filter(([, s]) => s === sid);
    const snap = acpChatSessionStore.getSnapshot(sid) as { chatState?: ChatState } | undefined;
    const state = snap?.chatState;
    // OUR claim is checked FIRST. If we asked for the waiting state and then bailed out at 'already
    // running' because the store now reports the state we set, the borrowed spinner would strand for the
    // whole TTL - minutes after the answer arrived. (My own arm caught this: it asked for the transcript-
    // grew release and got 'already running (streaming)' instead.)
    if (running.has(sid)) {
      if (!mine.length) {
        releaseClaim(sid);
        try {
          acpChatSessionActions.setChatState(sid, ChatState.Idle);
        } catch { /* the store owns its own state; we only helped */ }
        return remember(sid, `cleared ${sid}`);
      }
      if (messageCount(sid) !== (counts.get(sid) ?? 0)) {
        // the transcript grew: the answer is arriving under the re-attached stream, so our borrowed state
        // has done its job - hand it back rather than sit on it.
        releaseClaim(sid);
        return remember(sid, 'answer arriving, stopped claiming');
      }
      return remember(sid, `still open (age ${mine[0][2]}s)`);
    }
    if (!mine.length) return remember(sid, `no open turn for ${sid}`);
    if (state !== undefined && state !== ChatState.Idle) {
      return remember(sid, `already running (${String(state)})`);
    }
    running.set(sid, Date.now());
    counts.set(sid, messageCount(sid));
    // Listen BEFORE the set so the first notification after it cannot be the last one we see.
    watchClaim(sid);
    // the state a live turn uses, which is what makes BaseChat draw LoadingGoose
    acpChatSessionActions.setChatState(sid, ChatState.Thinking);
    scheduleWatch(sid);
    return remember(sid, `marked streaming (age ${mine[0][2]}s)`);
  } catch (e) {
    // Never let a lookup break a chat view: this is a convenience on top of a stream that already works.
    return remember(sid, `open-turn lookup failed: ${String(e).slice(0, 120)}`);
  }
}

/**
 * Hold the claim while we own it.
 *
 * Measured with the shipped diagnostic: the page claimed the waiting state ('marked streaming (age 25s)')
 * and the spinner still was not there, because when the replayed conversation finishes loading the store
 * runs finishSessionLoad (acp/chatSessionStore.ts:239), which writes
 *   chatState = activePromptAttemptId ? Streaming : Idle
 * - and after an F5 there is no active prompt attempt, so it writes Idle right over our claim. The store is
 * right about itself and wrong about the world: the gateway still owes this chat an answer. So a
 * notification that reports Idle while we claim is ANSWERED, not obeyed. Bounded: we only write when the
 * state is not already Thinking, and releaseClaim unsubscribes.
 */
function watchClaim(sid: string): void {
  if (unwatch.has(sid)) return;
  try {
    const subscribe = (acpChatSessionStore as unknown as {
      subscribe?: (id: string, listener: (snap: unknown) => void) => () => void;
    }).subscribe;
    if (typeof subscribe !== 'function') return;      // a store stub in a unit context: claim as before
    const off = subscribe.call(acpChatSessionStore, sid, (snap) => {
      if (!running.has(sid)) return;
      const state = (snap as { chatState?: ChatState } | undefined)?.chatState;
      if (state === undefined || state === ChatState.Idle) {
        try {
          acpChatSessionActions.setChatState(sid, ChatState.Thinking);
        } catch { /* the store owns its own state; we only helped */ }
      }
    });
    unwatch.set(sid, off);
  } catch {
    /* never let the convenience break the chat */
  }
}

function releaseClaim(sid: string): void {
  running.delete(sid);
  counts.delete(sid);
  const off = unwatch.get(sid);
  unwatch.delete(sid);
  try {
    off?.();
  } catch { /* already gone */ }
}

function scheduleWatch(sid: string): void {
  if (typeof setInterval !== 'function') return;
  const started = running.get(sid) ?? Date.now();
  const tick = () => {
    if (!running.has(sid)) return;
    if (Date.now() - started > MAX_WATCH_MS) {
      releaseClaim(sid);
      try {
        acpChatSessionActions.setChatState(sid, ChatState.Idle);
      } catch { /* as above */ }
      return;
    }
    void syncWebOpenTurns(sid);
    setTimeout(tick, WATCH_MS);
  };
  setTimeout(tick, WATCH_MS);
}

/**
 * Diagnostic seam, the same shape as window.__gooseWebPermissions and window.__gooseWebSend: a control can
 * ask the page WHAT IT DECIDED about the waiting state instead of inferring it from the DOM. Read-only with
 * respect to app state - it just calls the sync that already runs on install and on a chat change.
 */
export function installWebOpenTurns(): void {
  try {
    (globalThis as Record<string, any>).__gooseWebOpenTurns = (sessionId?: string) =>
      syncWebOpenTurns(sessionId);
    // Read-only: what our own callers decided. The arm needs this because asking the sync to find out what
    // the sync did would make it happen.
    (globalThis as Record<string, any>).__gooseWebOpenTurnsLog = () => webOpenTurnsLog();
  } catch {
    /* no globalThis (unit contexts) */
  }
}

/** test seam */
export function resetWebOpenTurnsForTests(): void {
  running.clear();
  counts.clear();
  decisions.length = 0;
  for (const off of unwatch.values()) {
    try {
      off();
    } catch { /* stub */ }
  }
  unwatch.clear();
}
