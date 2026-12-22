/**
 * Arms for the after-reload waiting state.
 *
 * The behaviour being protected is small but user-visible: hit F5 while goose is answering, and the page must
 * still say 'goose is working on it' (measured otherwise: reopened=True, answer_landed=True, waited_again=False).
 * The claims worth testing are the conservative ones - that we only borrow the Streaming state when the store
 * is Idle, that we hand it back when the gateway stops reporting the turn or a LIVE prompt attempt appears in
 * this page (not merely when text arrives: after an F5 nothing else owns the state), and that a broken lookup
 * degrades to a string instead of throwing into a chat view that otherwise works.
 */
import { beforeEach, describe, expect, it, vi } from 'vitest';

const setChatState = vi.fn();
const getSnapshot = vi.fn();
const subscribe = vi.fn();
const claimListeners: Array<(snap: unknown) => void> = [];
// declared with the others, BEFORE vi.mock: the factory first runs while '../webOpenTurns' is being
// imported, and a const declared below the imports would not exist yet.
const clearActivePromptAttempt = vi.fn();
const stateLog = vi.fn();

vi.mock('../../acp/chatSessionStore', () => ({
  acpChatSessionStore: {
    getSnapshot: (sid: string) => getSnapshot(sid),
    // The claim has to survive what the store does to itself, so the mock must offer the same
    // subscribe/unsubscribe the real store does (chatSessionStore.ts:127) - and a control that cannot fire
    // a listener cannot test that at all.
    subscribe: (sid: string, listener: (snap: unknown) => void) => {
      subscribe(sid, listener);
      claimListeners.push(listener);
      return () => {
        const i = claimListeners.indexOf(listener);
        if (i >= 0) claimListeners.splice(i, 1);
      };
    },
  },
  // setChatState is on the ACTIONS (chatSessionStore.ts:592) - tsc caught me reaching for it on the store.
  acpChatSessionActions: {
    setChatState: (sid: string, st: unknown) => setChatState(sid, st),
    clearActivePromptAttempt: (sid: string) => clearActivePromptAttempt(sid),
  },
  // The reconciler needs the store's OWN history to prove silence. If the mock omits this export the
  // module's try/catch turns 'no arms' into 'all arms pass', the failure this file has been burned by before.
  acpChatStateLog: (sid: string) => stateLog(sid),
}));

import { ChatState } from '../../types/chatState';
import {
  dismissStalledTurn,
  fetchOpenTurns,
  reconcileStalledTurn,
  resetWebOpenTurnsForTests,
  stalledTurnFor,
  syncWebOpenTurns,
} from '../webOpenTurns';

/**
 * One call, one origin: the page asks ITS OWN backend, which asks the gateway over loopback.
 * The URL matters as much as the answer here - the bug that shipped was asking the gateway's port directly
 * (ws://...:3281 -> http://...:3281), a cross-origin call the browser blocks because the gateway sends no
 * Access-Control-Allow-Origin. So `calls()` below is the arm that would have caught it.
 */
const OPEN_CALL = '/api/open-turns';

function route({ openTurns, failOpen = false, missing = false }:
  { openTurns?: Array<[string, string, number]>; failOpen?: boolean; missing?: boolean } = {}) {
  const fetchMock = vi.fn(async (url: string) => {
    const u = String(url);
    if (u.includes(OPEN_CALL)) {
      if (missing) return { ok: false, status: 404 } as Response;
      if (failOpen) return { ok: false, status: 500 } as Response;
      return { ok: true, status: 200, json: async () => ({ open_turns: openTurns ?? [] }) } as Response;
    }
    return { ok: false, status: 404 } as Response;
  });
  globalThis.fetch = fetchMock as unknown as typeof fetch;
  return fetchMock;
}

describe('web open turns (the F5 mid-turn state)', () => {
  beforeEach(() => {
    setChatState.mockReset();
    getSnapshot.mockReset();
    getSnapshot.mockReturnValue({ chatState: ChatState.Idle, messages: [] });
    subscribe.mockReset();
    claimListeners.length = 0;
    clearActivePromptAttempt.mockReset();
    stateLog.mockReset();
    // default: a chat whose state moved a moment ago, so an arm must be DELIBERATE about silence
    stateLog.mockReturnValue([{ at: Date.now(), state: 'Idle', why: 'test' }]);
    getSnapshot.mockReturnValue({ chatState: ChatState.Idle, messages: [] });
    resetWebOpenTurnsForTests();
  });

  it('holds the claim when the store stamps Idle under it (finishSessionLoad after an F5)', async () => {
    // This is the bug the box printed: page_says='marked streaming' and still no spinner, because the
    // replay completing writes chatState = activePromptAttemptId ? Streaming : Idle with no attempt.
    route({ openTurns: [['staff01', 'chatA', 2]] });
    await syncWebOpenTurns('chatA');
    expect(subscribe).toHaveBeenCalledWith('chatA', expect.any(Function));
    setChatState.mockClear();
    for (const l of [...claimListeners]) l({ chatState: ChatState.Idle, messages: [] });
    expect(setChatState).toHaveBeenLastCalledWith('chatA', ChatState.Thinking);
  });

  it('does NOT stamp over a real state the store chose while we claim', async () => {
    route({ openTurns: [['staff01', 'chatA', 2]] });
    await syncWebOpenTurns('chatA');
    setChatState.mockClear();
    for (const l of [...claimListeners]) l({ chatState: ChatState.Streaming, messages: [] });
    expect(setChatState).not.toHaveBeenCalled();
  });

  it('a refusal during the replay is not an answer: it retries and lands when the store frees up', async () => {
    // The hole the box log showed: at chat-open the store is LoadingConversation, the conservative rule
    // refuses, and nothing ever asked again - so the chat looked dead for the rest of the turn.
    getSnapshot.mockReturnValue({ chatState: ChatState.LoadingConversation, messages: [] });
    route({ openTurns: [['staff01', 'chatA', 4]] });
    const first = await syncWebOpenTurns('chatA');
    expect(first).toContain('will retry');
    expect(setChatState).not.toHaveBeenCalled();     // we never stamp over a replaying store
    // the replay finishes: the store goes Idle and tells us so
    getSnapshot.mockReturnValue({ chatState: ChatState.Idle, messages: [] });
    for (const l of [...claimListeners]) l({ chatState: ChatState.Idle, messages: [] });
    // the listener re-asks asynchronously (it must not block a notification), so give the microtask a turn
    await new Promise((r) => setTimeout(r, 0));
    expect(setChatState).toHaveBeenLastCalledWith('chatA', ChatState.Thinking);
  });

  it('a pending chat whose turn finished stops caring and never stamps anything', async () => {
    getSnapshot.mockReturnValue({ chatState: ChatState.LoadingConversation, messages: [] });
    route({ openTurns: [['staff01', 'chatA', 4]] });
    await syncWebOpenTurns('chatA');
    route({ openTurns: [] });                        // the gateway says it is done
    setChatState.mockClear();
    const out = await syncWebOpenTurns('chatA');
    expect(out).toContain('no open turn');
    expect(setChatState).not.toHaveBeenCalled();     // a pending chat owns no state to give back
    expect(claimListeners.length).toBe(0);           // and it stopped listening
  });

  it('releasing the claim unsubscribes, so a later Idle is the store-s own business', async () => {

    route({ openTurns: [['staff01', 'chatA', 2]] });
    await syncWebOpenTurns('chatA');
    expect(claimListeners.length).toBe(1);
    route({ openTurns: [] });
    await syncWebOpenTurns('chatA');           // the gateway says finished -> we give it back
    expect(claimListeners.length).toBe(0);     // unsubscribed, or we would strand the spinner
    setChatState.mockClear();
    for (const l of [...claimListeners]) l({ chatState: ChatState.Idle, messages: [] });
    expect(setChatState).not.toHaveBeenCalled();
  });

  it('asks its own origin for the answer, never the gateway port (that fetch is CORS-blocked)', async () => {
    const m = route({ openTurns: [['staff01', 'chatA', 3]] });
    await fetchOpenTurns('chatA');
    const urls = m.mock.calls.map((c) => String(c[0]));
    expect(urls.length).toBeGreaterThan(0);
    // relative to the page = same origin. ':3281' or '//10.' here is the regression that hid the spinner.
    for (const u of urls) {
      expect(u.startsWith(OPEN_CALL)).toBe(true);
      expect(u).not.toContain('3281');
      expect(u).not.toMatch(/\/\/\d/);
    }
  });

  it('names the chat in the query so the answer is about THIS chat', async () => {
    const m = route({ openTurns: [['staff01', 'chatA', 3]] });
    await fetchOpenTurns('chatA');
    expect(String(m.mock.calls[0][0])).toContain('session=chatA');
  });

  it('a session with characters that need escaping still asks about the right chat', async () => {
    const m = route({ openTurns: [] });
    await fetchOpenTurns('a b&c');
    expect(String(m.mock.calls[0][0])).toContain('session=a%20b%26c');
  });

  it('an open turn on an Idle chat is painted as running (the bug this file exists for)', async () => {
    route({ openTurns: [['staff01', 'chatA', 3]] });
    const out = await syncWebOpenTurns('chatA');
    expect(out).toContain('marked streaming');
    // the state a live turn actually uses (controller sets ChatState.Thinking), so LoadingGoose paints it
    expect(setChatState).toHaveBeenCalledWith('chatA', ChatState.Thinking);
  });

  it('a chat the store already says is running is left ALONE (we never fight the real state)', async () => {
    getSnapshot.mockReturnValue({ chatState: ChatState.Streaming, messages: [] });
    route({ openTurns: [['staff01', 'chatA', 3]] });
    const out = await syncWebOpenTurns('chatA');
    expect(out).toContain('already running');
    expect(setChatState).not.toHaveBeenCalled();
  });

  it('no open turn means we do not invent a spinner', async () => {
    route({ openTurns: [['staff01', 'otherChat', 1]] });
    const out = await syncWebOpenTurns('chatA');
    expect(out).toContain('no open turn');
    expect(setChatState).not.toHaveBeenCalled();
  });

  it('when the gateway stops reporting the turn, the borrowed state is given back', async () => {
    route({ openTurns: [['staff01', 'chatA', 3]] });
    await syncWebOpenTurns('chatA');                     // marks it running
    route({ openTurns: [] });  // worker finished
    const out = await syncWebOpenTurns('chatA');
    expect(out).toContain('cleared');
    expect(setChatState).toHaveBeenLastCalledWith('chatA', ChatState.Idle);
  });

  it('text arriving does NOT end the claim when this page has no live attempt (the F5 case)', async () => {
    // Measured on the box: we claimed and then released on 'the transcript grew', which after an F5 deleted
    // the only spinner while the answer was still streaming. Growth is not ownership.
    route({ openTurns: [['staff01', 'chatA', 3]] });
    await syncWebOpenTurns('chatA');
    // CLEAR IT. Without this the two assertions below are satisfied by the FIRST claim and the arm passes
    // even when the re-assert in the running branch is deleted (measured: sabotaging that branch to `false`
    // failed only the listener arm, not this one). Only a call made AFTER the store went Idle under us proves
    // we re-asserted.
    setChatState.mockClear();
    getSnapshot.mockReturnValue({
      chatState: ChatState.Idle,
      messages: [{ role: 'user' }, { role: 'assistant', content: 'partial' }],
      activePromptAttemptId: null,
    });
    const out = await syncWebOpenTurns('chatA');
    expect(out).toContain('still open');
    expect(setChatState).toHaveBeenCalledTimes(1);
    expect(setChatState).toHaveBeenLastCalledWith('chatA', ChatState.Thinking);
    expect(setChatState).not.toHaveBeenCalledWith('chatA', ChatState.Idle);
  });

  it('a LIVE prompt attempt in this page owns the waiting state, so we stand down', async () => {    route({ openTurns: [['staff01', 'chatA', 3]] });
    await syncWebOpenTurns('chatA');
    expect(claimListeners.length).toBe(1);
    getSnapshot.mockReturnValue({
      chatState: ChatState.Streaming,
      messages: [{ role: 'user' }, { role: 'assistant', content: 'partial' }],
      activePromptAttemptId: 'attempt-1',
    });
    const out = await syncWebOpenTurns('chatA');
    expect(out).toContain('stood down');
    expect(claimListeners.length).toBe(0);            // we stopped listening, the store owns it now
    expect(setChatState).not.toHaveBeenCalledWith('chatA', ChatState.Idle);
  });

  it('a broken lookup returns a sentence, it does not throw into the chat view', async () => {
    route({ failOpen: true });
    const out = await syncWebOpenTurns('chatA');
    expect(out).toContain('open-turn lookup failed');
    expect(setChatState).not.toHaveBeenCalled();
  });

  it('an older deploy without the route (404) is a no-op, not a broken page', async () => {
    route({ missing: true });
    const out = await syncWebOpenTurns('chatA');
    expect(out).toContain('failed');
    expect(setChatState).not.toHaveBeenCalled();
  });

  it('no session id is said out loud instead of asking about every chat', async () => {
    const out = await syncWebOpenTurns('');
    expect(out).toContain('no session');
  });

  /**
   * THE APPROVAL CARD MUST WIN. On the box the approval buttons were in the DOM with a ZERO-SIZED BOX: the
   * card is only drawn outside the collapsed run while BaseChat's chatState is WaitingForUserInput (that is
   * what MessageList turns into TurnRun's `live`), and our own timer writes Thinking every 3s while the
   * gateway says a turn is open. A spinner that overwrites a question leaves staff staring at 'still waiting
   * on the model' while the agent waits for a click. These arms are the guard on that.
   */
  it('never stamps Thinking over a chat that is waiting for the person', async () => {
    getSnapshot.mockReturnValue({ chatState: ChatState.WaitingForUserInput, messages: [] });
    route({ openTurns: [['staff01', 'chatA', 5]] });
    setChatState.mockClear();
    const out = await syncWebOpenTurns('chatA');
    expect(out).toContain('will retry');            // refused, not answered - we do not own this moment
    expect(setChatState).not.toHaveBeenCalled();    // and we did not paint over the card
  });

  it('gives the screen up when the store starts waiting for the user', async () => {
    route({ openTurns: [['staff01', 'chatA', 5]] });
    await syncWebOpenTurns('chatA');                // we claim it: Idle -> Thinking
    getSnapshot.mockReturnValue({ chatState: ChatState.WaitingForUserInput, messages: [] });
    setChatState.mockClear();
    const out = await syncWebOpenTurns('chatA');
    expect(out).toContain('stood down');
    expect(setChatState).not.toHaveBeenCalled();    // not Thinking, and not Idle over the card either
  });

  it('the store listener stops re-asserting once the person owes an answer', async () => {
    route({ openTurns: [['staff01', 'chatA', 5]] });
    await syncWebOpenTurns('chatA');                // claim
    setChatState.mockClear();
    // the store now says the card is up; a notification must not stamp Thinking back over it
    for (const l of [...claimListeners]) l({ chatState: ChatState.WaitingForUserInput, messages: [] });
    expect(setChatState).not.toHaveBeenCalled();
    // AND the claim is gone: the next time the store is genuinely Idle we must be able to claim it again as
    // NEW ('marked streaming'), not inherit the old one ('still open'). Without the drop in the listener this
    // second call reads 'still open' - so this line is what makes the arm able to fail.
    getSnapshot.mockReturnValue({ chatState: ChatState.Idle, messages: [] });
    const again = await syncWebOpenTurns('chatA');
    expect(again).toContain('marked streaming');
  });


  // ---- the reconciler (pass 285). The bug it kills was measured on the staff box while he was looking at
  // it: a chat said 'no answer yet (467m 11s) - still waiting on the model' for EIGHT HOURS while the
  // gateway had no open turn for it at all. Every guard must be shown to KEEP the spinner; only one
  // combination may clear it, and an unreachable gateway must never count as a denial.
  const QUIET = 5 * 60 * 1000;   // longer than STALL_GRACE_MS

  function atWorkWithLiveAttempt(quietMs = QUIET) {
    getSnapshot.mockImplementation((sid: string) => (
      sid === 'chatA'
        ? { chatState: ChatState.Streaming, messages: [], activePromptAttemptId: 'attempt-1' }
        : { chatState: ChatState.Idle, messages: [] }
    ));
    stateLog.mockReturnValue([{ at: Date.now() - quietMs, state: 'Streaming', why: 'test' }]);
  }

  it('clears a turn the gateway denies, and says why', async () => {
    atWorkWithLiveAttempt();
    route({ openTurns: [] });
    const out = await reconcileStalledTurn('chatA');
    expect(out).toMatch(/cleared a turn the gateway denied/);
    expect(clearActivePromptAttempt).toHaveBeenCalledWith('chatA');
    expect(setChatState).toHaveBeenCalledWith('chatA', ChatState.Idle);
    expect(stalledTurnFor('chatA')?.why).toMatch(/stopped answering/);
  });

  it('keeps the spinner while the gateway still owes the answer', async () => {
    atWorkWithLiveAttempt();
    route({ openTurns: [['staff01', 'chatA', 30]] });
    const out = await reconcileStalledTurn('chatA');
    expect(out).toMatch(/gateway still owes it/);
    expect(clearActivePromptAttempt).not.toHaveBeenCalled();
    expect(stalledTurnFor('chatA')).toBeUndefined();
  });

  it('keeps the spinner when the chat is not at work', async () => {
    getSnapshot.mockReturnValue({ chatState: ChatState.Idle, messages: [], activePromptAttemptId: 'attempt-1' });
    stateLog.mockReturnValue([{ at: Date.now() - QUIET, state: 'Idle', why: 'test' }]);
    route({ openTurns: [] });
    const out = await reconcileStalledTurn('chatA');
    expect(out).toMatch(/not at work/);
    expect(clearActivePromptAttempt).not.toHaveBeenCalled();
  });

  it('keeps the spinner when no live attempt of ours owns the wait', async () => {
    getSnapshot.mockReturnValue({ chatState: ChatState.Streaming, messages: [] });   // no attempt id
    stateLog.mockReturnValue([{ at: Date.now() - QUIET, state: 'Streaming', why: 'test' }]);
    route({ openTurns: [] });
    const out = await reconcileStalledTurn('chatA');
    expect(out).toMatch(/no live attempt/);
    expect(clearActivePromptAttempt).not.toHaveBeenCalled();
  });

  it('requires SILENCE: a chat whose state moved a second ago is never cleared', async () => {
    atWorkWithLiveAttempt(1000);
    route({ openTurns: [] });
    const out = await reconcileStalledTurn('chatA');
    expect(out).toMatch(/quiet 1s < grace/);
    expect(clearActivePromptAttempt).not.toHaveBeenCalled();
  });

  it('requires a HISTORY: no chatState log is not the same as a quiet chat', async () => {
    atWorkWithLiveAttempt();
    stateLog.mockReturnValue([]);
    route({ openTurns: [] });
    const out = await reconcileStalledTurn('chatA');
    expect(out).toMatch(/quiet 0s < grace/);
    expect(clearActivePromptAttempt).not.toHaveBeenCalled();
  });

  it('does not treat an UNREACHABLE gateway as a denial', async () => {
    atWorkWithLiveAttempt();
    route({ openTurns: [], failOpen: true });
    const out = await reconcileStalledTurn('chatA');
    expect(out).toMatch(/kept the spinner, lookup failed/);
    expect(clearActivePromptAttempt).not.toHaveBeenCalled();
    expect(stalledTurnFor('chatA')).toBeUndefined();
  });

  it('leaves a claim WE made to its own budget instead of fighting it', async () => {
    route({ openTurns: [['staff01', 'chatA', 5]] });
    await syncWebOpenTurns('chatA');            // our claim: Idle -> Thinking
    getSnapshot.mockReturnValue({ chatState: ChatState.Thinking, messages: [], activePromptAttemptId: 'a' });
    stateLog.mockReturnValue([{ at: Date.now() - QUIET, state: 'Thinking', why: 'test' }]);
    route({ openTurns: [] });
    const out = await reconcileStalledTurn('chatA');
    expect(out).toMatch(/our own claim is watching it/);
    expect(clearActivePromptAttempt).not.toHaveBeenCalled();
  });

  it('dismisses the banner without re-claiming anything', async () => {
    atWorkWithLiveAttempt();
    route({ openTurns: [] });
    await reconcileStalledTurn('chatA');
    expect(stalledTurnFor('chatA')).toBeDefined();
    dismissStalledTurn('chatA');
    expect(stalledTurnFor('chatA')).toBeUndefined();
  });

  it('an empty session id is a no-op, not a crash', async () => {
    route({ openTurns: [] });
    expect(await reconcileStalledTurn('')).toMatch(/no session/);
    expect(clearActivePromptAttempt).not.toHaveBeenCalled();
  });

  it('a torn snapshot is not a reason to clear somebody-s turn', async () => {
    // stateOf() has its own try/catch, so a store that throws outright reads as 'not at work' and is already
    // covered by that arm. The branch named here is the one that needs the state to read fine and the
    // ATTEMPT read to blow up - a snapshot getter that throws while the reconciler asks for its attempt id.
    getSnapshot.mockReturnValue({
      chatState: ChatState.Streaming,
      messages: [],
      get activePromptAttemptId() {
        throw new Error('torn snapshot');
      },
    });
    stateLog.mockReturnValue([{ at: Date.now() - QUIET, state: 'Streaming', why: 'test' }]);
    route({ openTurns: [] });
    const out = await reconcileStalledTurn('chatA');
    expect(out).toMatch(/store unreadable, kept the spinner/);
    expect(clearActivePromptAttempt).not.toHaveBeenCalled();
  });

  it('a store that throws outright is not at work, so nothing is cleared either', async () => {
    getSnapshot.mockImplementation(() => {
      throw new Error('store gone');
    });
    route({ openTurns: [] });
    const out = await reconcileStalledTurn('chatA');
    expect(out).toMatch(/not at work/);
    expect(clearActivePromptAttempt).not.toHaveBeenCalled();
  });

  it('a denied turn does not clear twice when the gateway changes its mind', async () => {
    atWorkWithLiveAttempt();
    route({ openTurns: [] });
    await reconcileStalledTurn('chatA');
    // the gateway re-claims the turn (a late frame heartbeated it back): nothing new may be cleared, and
    // the banner we raised is the person-s to dismiss.
    route({ openTurns: [['staff01', 'chatA', 2]] });
    const out = await reconcileStalledTurn('chatA');
    expect(out).toMatch(/gateway still owes it/);
    expect(clearActivePromptAttempt).toHaveBeenCalledTimes(1);
  });



  it("a person who sends again is not left under the old 'stopped answering' banner", async () => {
    atWorkWithLiveAttempt();
    route({ openTurns: [] });
    await reconcileStalledTurn('chatA');
    expect(stalledTurnFor('chatA')).toBeDefined();
    // they send: the store is at work again and the gateway owes the turn (a new prompt crossed)
    getSnapshot.mockReturnValue({ chatState: ChatState.Streaming, messages: [], activePromptAttemptId: 'a2' });
    route({ openTurns: [['staff01', 'chatA', 1]] });
    const out = await syncWebOpenTurns('chatA');
    expect(out).toMatch(/already running/);
    expect(stalledTurnFor('chatA')).toBeUndefined();
  });

});
