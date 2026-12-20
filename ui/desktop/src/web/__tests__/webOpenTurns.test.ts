/**
 * Arms for the after-reload waiting state.
 *
 * The behaviour being protected is small but user-visible: hit F5 while goose is answering, and the page must
 * still say 'goose is working on it' (measured otherwise: reopened=True, answer_landed=True, waited_again=False).
 * The claims worth testing are the conservative ones - that we only borrow the Streaming state when the store
 * is Idle, that we give it back when the gateway stops reporting the turn or the transcript grows, and that a
 * broken lookup degrades to a string instead of throwing into a chat view that otherwise works.
 */
import { beforeEach, describe, expect, it, vi } from 'vitest';

const setChatState = vi.fn();
const getSnapshot = vi.fn();

vi.mock('../../acp/chatSessionStore', () => ({
  acpChatSessionStore: {
    getSnapshot: (sid: string) => getSnapshot(sid),
  },
  // setChatState is on the ACTIONS (chatSessionStore.ts:592) - tsc caught me reaching for it on the store.
  acpChatSessionActions: {
    setChatState: (sid: string, st: unknown) => setChatState(sid, st),
  },
}));

import { ChatState } from '../../types/chatState';
import {
  fetchOpenTurns,
  gatewayHttpBase,
  resetWebOpenTurnsForTests,
  syncWebOpenTurns,
} from '../webOpenTurns';

const GW_CALL = '/gateway/debug-chats';

function route({ acpUrl, openTurns, failAcp = false, failChats = false }:
  { acpUrl?: string; openTurns?: Array<[string, string, number]>;
    failAcp?: boolean; failChats?: boolean }) {
  const fetchMock = vi.fn(async (url: string) => {
    const u = String(url);
    if (u.includes('/api/acp-info')) {
      if (failAcp) return { ok: false, status: 500 } as Response;
      return { ok: true, status: 200, json: async () => ({ acpUrl }) } as Response;
    }
    if (u.includes(GW_CALL)) {
      if (failChats) return { ok: false, status: 404 } as Response;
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
    resetWebOpenTurnsForTests();
  });

  it('derives the gateway origin from the ACP url the page already uses', async () => {
    route({ acpUrl: 'ws://10.0.0.93:3281/acp?as=staff01&profile=Fast' });
    expect(await gatewayHttpBase('s1')).toBe('http://10.0.0.93:3281');
  });

  it('https when the socket is wss (a TLS box must not be asked over http)', async () => {
    route({ acpUrl: 'wss://sg.gs/acp' });
    expect(await gatewayHttpBase('s1')).toBe('https://sg.gs');
  });

  it('no acp url means no base, not a crash', async () => {
    route({ acpUrl: '' });
    expect(await gatewayHttpBase('s1')).toBe('');
    expect(await fetchOpenTurns('s1')).toEqual([]);
  });

  it('an open turn on an Idle chat is painted as running (the bug this file exists for)', async () => {
    route({ acpUrl: 'ws://h:3281/acp', openTurns: [['staff01', 'chatA', 3]] });
    const out = await syncWebOpenTurns('chatA');
    expect(out).toContain('marked streaming');
    // the state a live turn actually uses (controller sets ChatState.Thinking), so LoadingGoose paints it
    expect(setChatState).toHaveBeenCalledWith('chatA', ChatState.Thinking);
  });

  it('a chat the store already says is running is left ALONE (we never fight the real state)', async () => {
    getSnapshot.mockReturnValue({ chatState: ChatState.Streaming, messages: [] });
    route({ acpUrl: 'ws://h:3281/acp', openTurns: [['staff01', 'chatA', 3]] });
    const out = await syncWebOpenTurns('chatA');
    expect(out).toContain('already running');
    expect(setChatState).not.toHaveBeenCalled();
  });

  it('no open turn means we do not invent a spinner', async () => {
    route({ acpUrl: 'ws://h:3281/acp', openTurns: [['staff01', 'otherChat', 1]] });
    const out = await syncWebOpenTurns('chatA');
    expect(out).toContain('no open turn');
    expect(setChatState).not.toHaveBeenCalled();
  });

  it('when the gateway stops reporting the turn, the borrowed state is given back', async () => {
    route({ acpUrl: 'ws://h:3281/acp', openTurns: [['staff01', 'chatA', 3]] });
    await syncWebOpenTurns('chatA');                     // marks it running
    route({ acpUrl: 'ws://h:3281/acp', openTurns: [] });  // worker finished
    const out = await syncWebOpenTurns('chatA');
    expect(out).toContain('cleared');
    expect(setChatState).toHaveBeenLastCalledWith('chatA', ChatState.Idle);
  });

  it('when the transcript grows we stop claiming, and do not stamp Idle over a live stream', async () => {
    route({ acpUrl: 'ws://h:3281/acp', openTurns: [['staff01', 'chatA', 3]] });
    await syncWebOpenTurns('chatA');
    getSnapshot.mockReturnValue({
      chatState: ChatState.Streaming,
      messages: [{ role: 'user' }, { role: 'assistant', content: 'partial' }],
    });
    const out = await syncWebOpenTurns('chatA');
    expect(out).toContain('answer arriving');
    expect(setChatState).not.toHaveBeenCalledWith('chatA', ChatState.Idle);
  });

  it('a broken lookup returns a sentence, it does not throw into the chat view', async () => {
    route({ acpUrl: 'ws://h:3281/acp', failAcp: true });
    const out = await syncWebOpenTurns('chatA');
    expect(out).toContain('open-turn lookup failed');
    expect(setChatState).not.toHaveBeenCalled();
  });

  it('a gateway without the route (an older deploy) is a no-op, not a broken page', async () => {
    route({ acpUrl: 'ws://h:3281/acp', failChats: true });
    const out = await syncWebOpenTurns('chatA');
    expect(out).toContain('failed');
    expect(setChatState).not.toHaveBeenCalled();
  });

  it('no session id is said out loud instead of asking about every chat', async () => {
    const out = await syncWebOpenTurns('');
    expect(out).toContain('no session');
  });
});
