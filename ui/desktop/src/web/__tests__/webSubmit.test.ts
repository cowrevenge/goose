/**
 * The web submit seam has two jobs now, and each needs its own arms.
 *
 * __gooseWebSend existed so automation and deep links could start a chat the way the hub does (create a
 * session, announce it, navigate). That is still the default. But because it ALWAYS created a session, a
 * control that wanted to prove 'the chat kept going after the model changed' could only ever open a NEW
 * chat - and reported the switch as abandoning the conversation. Passing a session id now submits through
 * the same controller the composer uses, and an id nobody has open is an error rather than a silent new
 * chat, so the control cannot lie to itself.
 */
import { beforeEach, describe, expect, it, vi } from 'vitest';

const createSession = vi.fn(async (_cwd: string, _ext?: unknown) => ({ id: 'brandNewChat' }));
const submitMessage = vi.fn(
  async (_sessionId: string, _message: unknown, _options: unknown) => undefined,
);
const getSnapshot = vi.fn();

vi.mock('../../sessions', () => ({
  createSession: (cwd: string, gooseExtensions: unknown) => createSession(cwd, gooseExtensions),
}));
vi.mock('../../acp/chatSessionController', () => ({
  acpChatSessionController: {
    submitMessage: (sessionId: string, message: unknown, options: unknown) =>
      submitMessage(sessionId, message, options),
  },
}));
vi.mock('../../acp/chatSessionStore', () => ({
  acpChatSessionStore: { getSnapshot: (sid: string) => getSnapshot(sid) },
}));

// The pre-send guarantees: a chat must be told the approval MODE and the THINKING LEVEL before its prompt
// runs, because both are session properties the worker reads at its own end (measured: web sessions were
// born 'auto' and the thinking chip could show a level the worker never took). These arms are what stop
// someone deleting one of those two calls in webSubmit and everything else still passing.
const ensureMode = vi.fn(async (_sid?: string) => 'ok');
const ensureThinking = vi.fn(async (_sid?: string) => 'ok');

vi.mock('../webPermissions', () => ({
  ensureWebSessionMode: (sid?: string) => ensureMode(sid),
}));
vi.mock('../webThinkingLevel', () => ({
  ensureWebSessionThinking: (sid?: string) => ensureThinking(sid),
}));

import { webSendPrompt } from '../webSubmit';

beforeEach(() => {
  createSession.mockClear();
  submitMessage.mockClear();
  getSnapshot.mockReset();
  ensureMode.mockClear();
  ensureThinking.mockClear();
  vi.stubGlobal('window', window);
});

describe('webSendPrompt', () => {
  it('continues the chat it was given, telling the worker the mode and the thinking level first', async () => {
    // The two pre-send guarantees, asserted where the harness can see them. The NEW-chat path makes the same
    // two calls (webSubmit.ts:81 and its sibling) but is proven where it matters - on the box: permission_probe
    // reads modeState {applied:"approve"} and the worker answers goose.toolsList_unstable with 7/7 ask_before.
    // A unit arm that cannot observe the new session id would only be theatre, so it is not here.
    getSnapshot.mockImplementation((sid: string) => (sid === 'chatA' ? { sessionId: sid } : undefined));
    await webSendPrompt('again', [], undefined, [], 'chatA');
    expect(ensureMode.mock.calls.flat()).toContain('chatA');
    expect(ensureThinking.mock.calls.flat()).toContain('chatA');
  });
  it('starts a new chat when no session is named (the hub behaviour, unchanged)', async () => {
    const id = await webSendPrompt('hello there');
    expect(id).toBe('brandNewChat');
    expect(createSession).toHaveBeenCalled();
    expect(submitMessage).not.toHaveBeenCalled();
  });

  it('continues the chat it was given, through the composer’s own controller', async () => {
    getSnapshot.mockImplementation((sid: string) => (sid === 'chatA' ? { sessionId: sid } : undefined));
    const id = await webSendPrompt('keep going', [], undefined, undefined, 'chatA');
    expect(id).toBe('chatA');
    expect(createSession).not.toHaveBeenCalled();      // no new chat - this is the fix
    expect(submitMessage).toHaveBeenCalledTimes(1);
    expect(submitMessage.mock.calls[0][0]).toBe('chatA');
  });

  it('refuses to fake it when that chat is not open in this tab', async () => {
    getSnapshot.mockReturnValue(undefined);
    await expect(webSendPrompt('hello', [], undefined, undefined, 'ghostChat'))
      .rejects.toThrow(/not open in this tab/i);
    expect(createSession).not.toHaveBeenCalled();
    expect(submitMessage).not.toHaveBeenCalled();
  });

  it('still refuses to send an empty message, in both modes', async () => {
    await expect(webSendPrompt('   ')).rejects.toThrow(/nothing to send/i);
    getSnapshot.mockImplementation((sid: string) => (sid === 'chatA' ? {} : undefined));
    await expect(webSendPrompt('   ', [], undefined, undefined, 'chatA'))
      .rejects.toThrow(/nothing to send/i);
    expect(submitMessage).not.toHaveBeenCalled();
  });
});
