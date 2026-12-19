import { beforeEach, describe, expect, it, vi } from 'vitest';
import type { Message } from '../../types/message';
import { ChatState } from '../../types/chatState';
import type { Session } from '../../types/session';
import { acpChatSessionController } from '../chatSessionController';
import { acpChatSessionActions, acpChatSessionStore } from '../chatSessionStore';
import { acpCancelPrompt, acpPromptSession } from '../prompt';
import { acpTruncateSessionConversation } from '../sessions';

// The store is NOT mocked here: the gate that decides whether an edit is accepted reads the real
// chat state, and that is where an edit can be dropped on the floor.
vi.mock('../sessions', () => ({
  acpLoadSession: vi.fn(),
  isAcpSessionLoadInFlight: vi.fn(),
  sessionInfoToSession: vi.fn(),
  acpForkSession: vi.fn(),
  acpTruncateSessionConversation: vi.fn(async () => undefined),
}));

vi.mock('../prompt', () => ({
  acpCancelPrompt: vi.fn(async () => undefined),
  acpPromptSession: vi.fn(async () => undefined),
}));

vi.mock('../../utils/extensionErrorUtils', () => ({
  showExtensionLoadResults: vi.fn(),
}));

const SESSION_ID = 'session-edit-1';

function userMessage(id: string, text: string, created: number): Message & { id: string } {
  return {
    id,
    role: 'user',
    created,
    content: [{ type: 'text', text }],
    metadata: { userVisible: true, agentVisible: true },
  };
}

function assistantMessage(id: string, text: string, created: number): Message {
  return {
    id,
    role: 'assistant',
    created,
    content: [{ type: 'text', text }],
    metadata: { userVisible: true, agentVisible: true },
  };
}

function session(): Session {
  return {
    id: SESSION_ID,
    name: 'Editing',
    created_at: '2026-01-01T00:00:00Z',
    updated_at: '2026-01-01T00:00:00Z',
    working_dir: '/tmp',
    message_count: 2,
    extension_data: {},
    source: 'test',
  } as Session;
}

const options = {
  getCurrentSnapshot: () => acpChatSessionStore.getSnapshot(SESSION_ID),
  onFinish: vi.fn(),
};

async function seed(messages: Message[]) {
  acpChatSessionActions.finishSessionLoad(SESSION_ID, session());
  acpChatSessionActions.setMessages(SESSION_ID, messages);
}

/** What the real in-flight turn does when the cancel lands: it dies and clears the cancellation, which
 *  is what releases waitForPromptCancellation. A mocked cancel that only resolves leaves the edit waiting
 *  on a turn that never noticed, so the test has to speak for the model. */
function makeCancelKillTheTurn(attemptId: string) {
  vi.mocked(acpCancelPrompt).mockImplementation(async () => {
    acpChatSessionActions.clearPromptCancellation(SESSION_ID, attemptId);
  });
}

describe('edit in place after a finished turn', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    acpChatSessionActions.clearActivePromptAttempt(SESSION_ID);
  });

  it('accepts the edit once the turn is over', async () => {
    await seed([userMessage('u1', 'original', 100), assistantMessage('a1', 'reply', 101)]);

    // a turn that ran and finished, as the chat does before the user edits an earlier message
    acpChatSessionActions.startPromptAttempt(SESSION_ID, 'attempt-1');
    acpChatSessionActions.finishPromptAttemptIfCurrent(SESSION_ID, 'attempt-1');

    expect(acpChatSessionStore.getSnapshot(SESSION_ID)?.chatState).toBe(ChatState.Idle);

    await acpChatSessionController.updateMessage(SESSION_ID, 'u1', 'edited', 'edit', [], options);

    expect(acpTruncateSessionConversation).toHaveBeenCalledWith(SESSION_ID, 100);
    const messages = acpChatSessionStore.getSnapshot(SESSION_ID)?.messages ?? [];
    expect(messages.map((m) => m.role)).toEqual(['user']);
    expect((messages[0].content[0] as { text?: string }).text).toBe('edited');
    expect(acpPromptSession).toHaveBeenCalled();
    // an idle chat has nothing to stop: a cancel here would mean we cancelled a turn that already ended
    expect(acpCancelPrompt).not.toHaveBeenCalled();
  });

  it('STOPS a running turn and runs the edit, instead of erroring', async () => {
    // The staff ask (20 Dec): 'edit in place, STOPS the current chat and runs, instead of erroring'.
    // Before this the save threw 'stop the reply and try again' and the typed text depended on the view
    // still being mounted. This is a live turn: Streaming with an active attempt.
    await seed([userMessage('u1', 'original', 100), assistantMessage('a1', 'reply', 101)]);
    acpChatSessionActions.startPromptAttempt(SESSION_ID, 'attempt-live');
    expect(acpChatSessionStore.getSnapshot(SESSION_ID)?.chatState).toBe(ChatState.Streaming);
    makeCancelKillTheTurn('attempt-live');

    await acpChatSessionController.updateMessage(SESSION_ID, 'u1', 'edited', 'edit', [], options);

    expect(acpCancelPrompt).toHaveBeenCalledWith(SESSION_ID);
    expect(acpTruncateSessionConversation).toHaveBeenCalledWith(SESSION_ID, 100);
    const messages = acpChatSessionStore.getSnapshot(SESSION_ID)?.messages ?? [];
    expect(messages.map((m) => m.role)).toEqual(['user']);
    expect((messages[0].content[0] as { text?: string }).text).toBe('edited');
    expect(acpPromptSession).toHaveBeenCalled();
  });

  it('retries a cancel that fails once (the socket being mid-chunk is not a hung prompt)', async () => {
    await seed([userMessage('u1', 'original', 100), assistantMessage('a1', 'reply', 101)]);
    acpChatSessionActions.startPromptAttempt(SESSION_ID, 'attempt-flaky');
    let calls = 0;
    vi.mocked(acpCancelPrompt).mockImplementation(async () => {
      calls += 1;
      if (calls === 1) throw new Error('socket busy');
      acpChatSessionActions.clearPromptCancellation(SESSION_ID, 'attempt-flaky');
    });

    await acpChatSessionController.updateMessage(SESSION_ID, 'u1', 'edited', 'edit', [], options);

    expect(calls).toBe(2);
    expect(acpTruncateSessionConversation).toHaveBeenCalledWith(SESSION_ID, 100);
    expect(acpPromptSession).toHaveBeenCalled();
  });

  it('gives up WITHOUT destroying anything when the turn will not stop', async () => {
    // This is the arm that keeps the retry honest: past the bound we must leave the chat exactly as it
    // was - the running turn still streaming, nothing truncated - and the message must say the text is kept.
    await seed([userMessage('u1', 'original', 100), assistantMessage('a1', 'reply', 101)]);
    acpChatSessionActions.startPromptAttempt(SESSION_ID, 'attempt-stubborn');
    vi.mocked(acpCancelPrompt).mockRejectedValue(new Error('no route to worker'));

    await expect(
      acpChatSessionController.updateMessage(SESSION_ID, 'u1', 'edited', 'edit', [], options)
    ).rejects.toThrow(/edit is still here/i);

    expect(acpTruncateSessionConversation).not.toHaveBeenCalled();
    expect(acpPromptSession).not.toHaveBeenCalled();
    // the cancellation was rolled back, so the live turn is live again rather than half-stopped
    const snap = acpChatSessionStore.getSnapshot(SESSION_ID);
    expect(snap?.activePromptAttemptId).toBe('attempt-stubborn');
    expect(snap?.chatState).toBe(ChatState.Streaming);
  });

  it('refuses a load that has nothing to cancel, and says why', async () => {
    // Not idle, but no prompt attempt of ours: a session load/replay. There is no turn to stop, so the
    // only honest answer is to wait - and it must not reach for a cancel it does not own.
    await seed([userMessage('u1', 'original', 100), assistantMessage('a1', 'reply', 101)]);
    acpChatSessionActions.clearActivePromptAttempt(SESSION_ID);
    acpChatSessionActions.setChatState(SESSION_ID, ChatState.LoadingConversation);

    await expect(
      acpChatSessionController.updateMessage(SESSION_ID, 'u1', 'edited', 'edit', [], options)
    ).rejects.toThrow(/settling/i);

    expect(acpCancelPrompt).not.toHaveBeenCalled();
    expect(acpTruncateSessionConversation).not.toHaveBeenCalled();
  });
});
