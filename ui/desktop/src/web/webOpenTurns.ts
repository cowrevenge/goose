/**
 * After an F5, a chat whose turn is still running must show that it is still running.
 *
 * Why this exists (measured, prove_desktop mid-turn-reload-reattaches-and-answers): reopened=True,
 * answer_landed=True, but waited_again=False / first_ind=None. The stream re-attaches and the answer does
 * arrive - the page just stops LOOKING like anything is happening, because chatState is only Streaming while
 * the store has an active prompt attempt (acp/chatSessionStore.ts:239) and a reload builds a NEW store. A
 * person who reloads mid-turn sees a dead chat and sends again; that is the failure his staff will hit.
 *
 * The gateway is the only thing that knows a prompt is outstanding, so we ask our OWN backend which chats
 * still have one in flight (GET /api/open-turns - the page may not ask the gateway directly: cross-origin,
 * no CORS headers, measured 'TypeError: Failed to fetch') and paint the waiting state from that.
 *
 * Two conservative rules, and one that the log forced on us:
 *  - we only mark a chat as running when the store says it is Idle (never fight a real streaming state);
 *  - we STOP the moment the gateway stops reporting the turn or the transcript grows - a spinner stranded on
 *    a finished answer is worse than no spinner, which is why the gateway also expires entries by age;
 *  - a REFUSAL is not an answer. Measured on the box with window.__gooseWebOpenTurnsLog: at the moment the
 *    chat opened the store was LoadingConversation (the replay), so rule 1 refused the claim - and nothing
 *    ever asked again, so the page stayed blank for the rest of the turn. So a refused chat is kept PENDING
 *    and retried: by timer, and immediately when the store reports Idle while the gateway still says the
 *    turn is open.
 */
import { acpChatSessionStore, acpChatSessionActions, acpChatStateLog } from '../acp/chatSessionStore';
import { ChatState } from '../types/chatState';

const WATCH_MS = 3000;
const MAX_WATCH_MS = 180000;
const running = new Map<string, number>();   // session id -> we claimed the waiting state at this time
const pending = new Map<string, number>();   // session id -> refused at this time, retrying while open
const unwatch = new Map<string, () => void>();  // session id -> store unsubscribe
const timers = new Map<string, ReturnType<typeof setTimeout>>();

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
 * words were 'open-turn lookup failed: TypeError: Failed to fetch', and the F5 arm was flaky because of it.
 * backend.py asks the gateway over loopback and answers on the origin this page may talk to, keeping the
 * answer to THIS person's chats.
 */
export async function fetchOpenTurns(sessionId?: string): Promise<Array<[string, string, number]>> {
  const url = `${apiBase()}/api/open-turns${sessionId ? `?session=${encodeURIComponent(sessionId)}` : ''}`;
  const res = await fetch(url, { credentials: 'same-origin' });
  if (!res.ok) throw new Error(`open turns ${res.status}`);
  const j = (await res.json()) as { open_turns?: Array<[string, string, number]> };
  return Array.isArray(j.open_turns) ? j.open_turns : [];
}

function stateOf(sid: string): ChatState | undefined {
  try {
    const snap = acpChatSessionStore.getSnapshot(sid) as { chatState?: ChatState } | undefined;
    return snap?.chatState;
  } catch {
    return undefined;
  }
}

/** Stop caring about a chat: no claim, no retry, no listener. Never stamps anything. */
function drop(sid: string): void {
  running.delete(sid);
  pending.delete(sid);
  const off = unwatch.get(sid);
  unwatch.delete(sid);
  try {
    off?.();
  } catch { /* already gone */ }
  const t = timers.get(sid);
  if (t !== undefined) {
    clearTimeout(t);
    timers.delete(sid);
  }
}

/**
 * Listen while we care about a chat (claimed OR pending).
 *
 * Two jobs, and the second one is the bug the box printed. (a) While we hold a claim, the store may stamp
 * Idle over it: finishSessionLoad (acp/chatSessionStore.ts:239) writes
 *   chatState = activePromptAttemptId ? Streaming : Idle
 * and after an F5 there is no active prompt attempt, so it writes Idle straight on top of our claim. That
 * notification is ANSWERED, not obeyed. (b) While we are PENDING (refused because the store was busy), the
 * instant it becomes Idle is the instant we must claim - a timer alone would leave a multi-second hole.
 * Bounded: we only write when the state is not already the one we want, and drop() unsubscribes.
 */
function watch(sid: string): void {
  if (unwatch.has(sid)) return;
  try {
    const subscribe = (acpChatSessionStore as unknown as {
      subscribe?: (id: string, listener: (snap: unknown) => void) => () => void;
    }).subscribe;
    if (typeof subscribe !== 'function') return;      // a store stub in a unit context
    const off = subscribe.call(acpChatSessionStore, sid, (snap) => {
      const caring = running.has(sid) || pending.has(sid);
      if (!caring) return;
      const state = (snap as { chatState?: ChatState } | undefined)?.chatState;
      if (running.has(sid)) {
        if (humanOwnsTheChat(state)) {
          // the card is the truth right now; stop painting over it
          drop(sid);
          return;
        }
        if (state === undefined || state === ChatState.Idle) {
          try {
            acpChatSessionActions.setChatState(sid, ChatState.Thinking);
          } catch { /* the store owns its own state; we only helped */ }
        }
        return;
      }
      // pending: only re-ask when there is a free moment to claim, so we do not hammer during the replay
      if (state === ChatState.Idle) void syncWebOpenTurns(sid);
    });
    unwatch.set(sid, off);
  } catch {
    /* never let the convenience break the chat */
  }
}

/**
 * A state the PERSON owns, not us. While the store says it is waiting for the user (an approval card is up),
 * a spinner we painted is the wrong thing on screen - the person owes an answer, not the model. Measured on
 * the box: the approval buttons sat in the DOM with a ZERO-SIZED BOX, which is what happens when `live` is
 * true (BaseChat gates isWaitingForUser on chatState === WaitingForUserInput, and MessageList turns that into
 * TurnRun's live). Our own timer is the one thing on this surface that writes Thinking every 3s, so it must
 * not be the thing that overwrites a question.
 */
function humanOwnsTheChat(state: ChatState | undefined): boolean {
  return state === ChatState.WaitingForUserInput;
}

/** Re-ask on a timer while we care, with a hard budget: a stranded spinner is the bad direction. */
function keepAlive(sid: string): void {
  if (typeof setTimeout !== 'function') return;
  if (timers.has(sid)) return;
  const started = running.get(sid) ?? pending.get(sid) ?? Date.now();
  const tick = () => {
    timers.delete(sid);
    if (!running.has(sid) && !pending.has(sid)) return;
    if (Date.now() - started > MAX_WATCH_MS) {
      const wasRunning = running.has(sid);
      drop(sid);
      if (wasRunning) {
        try {
          acpChatSessionActions.setChatState(sid, ChatState.Idle);
        } catch { /* as above */ }
      }
      return;
    }
    void syncWebOpenTurns(sid);
    timers.set(sid, setTimeout(tick, WATCH_MS));
  };
  timers.set(sid, setTimeout(tick, WATCH_MS));
}

/**
 * A turn the PAGE thinks is running but the GATEWAY denies. See the module header: this is the case that
 * left a spinner up for eight hours on a box whose worker had been restarted under the tab.
 */
const STALL_GRACE_MS = 120000;      // this long with NO chatState change before we believe the denial
const RECONCILE_MS = 20000;         // how often we ask, for chats we care about
const CARE_EXPIRY_MS = 30 * 60000;  // stop caring about a chat nobody looked at
const AT_WORK_STATES: ChatState[] = [ChatState.Thinking, ChatState.Streaming, ChatState.Compacting];
const cared = new Map<string, number>();        // sid -> we last showed/claimed this chat
const stalled = new Map<string, { at: number; why: string }>();
const stallListeners = new Set<() => void>();

/** Called by the router/composer when a chat becomes the one on screen, so the watchdog knows to ask. */
export function noteWebActiveSession(sessionId?: string): void {
  const sid = String(sessionId ?? '');
  if (!sid) return;
  cared.set(sid, Date.now());
}

function notifyStallListeners(): void {
  for (const fn of Array.from(stallListeners)) {
    try {
      fn();
    } catch {
      /* a banner that throws must not strand a chat */
    }
  }
}

/** The banner reads this; it is also the seam a control asserts on instead of inferring from the DOM. */
export function stalledTurnFor(sessionId: string): { at: number; why: string } | undefined {
  return stalled.get(String(sessionId ?? ''));
}

export function subscribeStalledTurns(listener: () => void): () => void {
  stallListeners.add(listener);
  return () => stallListeners.delete(listener);
}

export function dismissStalledTurn(sessionId: string): void {
  if (stalled.delete(String(sessionId ?? ''))) notifyStallListeners();
}

/** Seconds since the store last CHANGED this chat's state - the silence the reconciler requires. */
function lastStateChangeAge(sid: string): number {
  try {
    const log = acpChatStateLog(sid);
    if (!log.length) return 0;                     // no history: treat as active, never clear
    return Date.now() - log[log.length - 1].at;
  } catch {
    return 0;                                      // fail closed: an unknown history is not silence
  }
}

/**
 * Clear a turn the gateway denies. Returns a short string for the control / diagnostic log.
 * Every guard fails CLOSED (keeps the spinner): this can only ever remove a lie the page is telling, and
 * must never delete a wait that is real.
 */
export async function reconcileStalledTurn(sessionId?: string): Promise<string> {
  const sid = String(sessionId ?? '');
  if (!sid) return remember('', 'reconcile skipped: no session');
  if (running.has(sid)) return remember(sid, 'our own claim is watching it');
  const state = stateOf(sid);
  if (state === undefined || AT_WORK_STATES.indexOf(state) < 0) return remember(sid, `not at work (${String(state)})`);
  let attempt: unknown = null;
  try {
    attempt = (acpChatSessionStore.getSnapshot(sid) as { activePromptAttemptId?: unknown } | undefined)
      ?.activePromptAttemptId;
  } catch {
    return remember(sid, 'store unreadable, kept the spinner');
  }
  if (!attempt) return remember(sid, 'no live attempt here, nothing of ours to clear');
  const quiet = lastStateChangeAge(sid);
  if (quiet < STALL_GRACE_MS) return remember(sid, `quiet ${Math.round(quiet / 1000)}s < grace`);
  let mine: Array<[string, string, number]> = [];
  try {
    mine = (await fetchOpenTurns(sid)).filter(([, s]) => s === sid);
  } catch (e) {
    // A gateway we cannot reach is NOT a gateway that says the turn is over.
    return remember(sid, `kept the spinner, lookup failed: ${String(e).slice(0, 90)}`);
  }
  if (mine.length) return remember(sid, `gateway still owes it (age ${mine[0][2]}s)`);
  const why = 'goose stopped answering this turn - the worker was restarted or gave up. '
    + 'Nothing was lost: press send again.';
  try {
    acpChatSessionActions.clearActivePromptAttempt(sid);
    acpChatSessionActions.setChatState(sid, ChatState.Idle);
  } catch {
    /* the store owns its own state; the banner still tells the truth */
  }
  stalled.set(sid, { at: Date.now(), why });
  notifyStallListeners();
  return remember(sid, 'cleared a turn the gateway denied');
}

let reconcileTimer: ReturnType<typeof setInterval> | null = null;

/** The watchdog: asks about every chat we care about, on a slow tick. Idempotent. */
export function startStalledTurnWatch(): void {
  if (typeof setInterval !== 'function') return;
  if (reconcileTimer !== null) return;
  reconcileTimer = setInterval(() => {
    const now = Date.now();
    for (const [sid, seen] of Array.from(cared.entries())) {
      if (now - seen > CARE_EXPIRY_MS) {
        cared.delete(sid);
        stalled.delete(sid);
        continue;
      }
      void reconcileStalledTurn(sid);
    }
    notifyStallListeners();
  }, RECONCILE_MS);
  // A browser that was asleep does not owe us a stale banner.
  if (typeof window !== 'undefined' && typeof window.addEventListener === 'function') {
    window.addEventListener('online', () => {
      for (const sid of Array.from(cared.keys())) void reconcileStalledTurn(sid);
    });
  }
}

/**
 * Re-paint the waiting state for one chat if (and only if) the gateway says its turn is still running.
 * Returns a short string so a control can print what the page decided instead of guessing from the DOM.
 */
export async function syncWebOpenTurns(sessionId?: string): Promise<string> {
  const sid = String(sessionId ?? '');
  if (!sid) return remember('', 'skipped: no session');
  // The watchdog asks about the chats the page already asks about - one list, no second listener to forget.
  cared.set(sid, Date.now());
  try {
    const open = await fetchOpenTurns(sid);
    const mine = open.filter(([, s]) => s === sid);
    const state = stateOf(sid);
    // OUR claim is checked FIRST. If we asked for the waiting state and then bailed out at 'already
    // running' because the store now reports the state we set, the borrowed spinner would strand for the
    // whole TTL - minutes after the answer arrived.
    if (running.has(sid)) {
      if (!mine.length) {
        drop(sid);
        try {
          acpChatSessionActions.setChatState(sid, ChatState.Idle);
        } catch { /* the store owns its own state; we only helped */ }
        return remember(sid, 'cleared');
      }
      let attempt: unknown = null;
      try {
        attempt = (acpChatSessionStore.getSnapshot(sid) as { activePromptAttemptId?: unknown } | undefined)
          ?.activePromptAttemptId;
      } catch { /* the store owns its own state */ }
      if (attempt) {
        // a LIVE prompt attempt in this page owns the waiting state and paints it properly, so stand down.
        // This - NOT 'the transcript grew' - is the honest hand-back: after an F5 there is no attempt here,
        // and releasing on growth deleted the only spinner while the answer was still arriving (measured:
        // 'marked streaming (age 4s)' then 'answer arriving, stopped claiming' three seconds later, and the
        // control saw no waiting state at all). Text appearing is not a reason to say 'nothing is running'.
        drop(sid);
        return remember(sid, 'a live attempt owns it, stood down');
      }
      if (humanOwnsTheChat(state)) {
        // The store says a card is up and the human owes an answer. Our claim is a spinner for a model that is
        // not working - hand the screen over, and stop the timer that would otherwise paint over it.
        drop(sid);
        return remember(sid, 'the person owes an answer, stood down');
      }
      if (state === undefined || state === ChatState.Idle) {
        // RE-ASSERT. This is the second half of the bug: finishSessionLoad (acp/chatSessionStore.ts:239)
        // writes chatState = activePromptAttemptId ? Streaming : Idle when the replayed conversation lands,
        // which lands AFTER our claim and wipes it. The old code only ever cleared in this branch, so we
        // kept saying 'still open' while the page showed nothing - measured as page_says='marked streaming
        // (age 25s)' with waited_again=False, and the arm passed on one run and failed the next purely on
        // that race. If the gateway still owes an answer and the store has gone Idle under us, claim again.
        try {
          acpChatSessionActions.setChatState(sid, ChatState.Thinking);
        } catch { /* as above */ }
      }
      return remember(sid, `still open (age ${mine[0][2]}s)`);
    }
    if (!mine.length) {
      // the turn is not outstanding (finished, or never ours): anything pending dies quietly
      if (pending.has(sid)) drop(sid);
      return remember(sid, `no open turn for ${sid}`);
    }
    if (state !== undefined && state !== ChatState.Idle) {
      // They sent again (or the stream restarted): the chat is visibly at work, so the old 'it stopped
      // answering' notice is stale. Clearing it here is what keeps the banner from hanging over a turn that
      // is actually going - the person already moved on, and a red bar under a live stream is a lie too.
      if (stalled.delete(sid)) notifyStallListeners();
      // REFUSED, not answered. While the conversation replays the store is LoadingConversation, and a chat
      // opened in that window would otherwise never be asked again - the exact hole the log showed.
      const first = !pending.has(sid);
      pending.set(sid, Date.now());
      watch(sid);
      if (first) keepAlive(sid);
      return remember(sid, `already running (${String(state)}), will retry while open`);
    }
    running.set(sid, Date.now());
    pending.delete(sid);
    cared.set(sid, Date.now());
    stalled.delete(sid);
    notifyStallListeners();
    // Listen BEFORE the set so the first notification after it cannot be the last one we see.
    watch(sid);
    // the state a live turn uses, which is what makes BaseChat draw LoadingGoose
    acpChatSessionActions.setChatState(sid, ChatState.Thinking);
    keepAlive(sid);
    return remember(sid, `marked streaming (age ${mine[0][2]}s)`);
  } catch (e) {
    // Never let a lookup break a chat view: this is a convenience on top of a stream that already works.
    if (pending.has(sid)) keepAlive(sid);       // a transient failure must not end the retry
    return remember(sid, `open-turn lookup failed: ${String(e).slice(0, 120)}`);
  }
}

/**
 * Diagnostic seam, the same shape as window.__gooseWebPermissions and window.__gooseWebSend: a control can
 * ask the page WHAT IT DECIDED about the waiting state instead of inferring it from the DOM.
 */
export function installWebOpenTurns(): void {
  startStalledTurnWatch();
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
  pending.clear();
  if (reconcileTimer !== null && typeof clearInterval === 'function') clearInterval(reconcileTimer);
  reconcileTimer = null;
  cared.clear();
  stalled.clear();
  stallListeners.clear();
  for (const off of unwatch.values()) {
    try {
      off();
    } catch { /* stub */ }
  }
  unwatch.clear();
  for (const t of timers.values()) {
    try {
      clearTimeout(t);
    } catch { /* stub */ }
  }
  timers.clear();
  decisions.length = 0;
}
