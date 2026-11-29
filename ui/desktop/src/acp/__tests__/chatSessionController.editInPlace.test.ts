import { beforeEach, describe, expect, it, vi } from 'vitest';
import type { Message } from '../../types/message';
import { ChatState } from '../../types/chatState';
import type { Session } from '../../types/session';
import { acpChatSessionController } from '../chatSessionController';
import { acpChatSessionActions, acpChatSessionStore } from '../chatSessionStore';
import { acpPromptSession } from '../prompt';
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
  });

  it('does not lose the edit when the session still looks busy', async () => {
    await seed([userMessage('u1', 'original', 100), assistantMessage('a1', 'reply', 101)]);

    // a prompt attempt left open (a loop, a steer, or a finish that did not match) keeps the
    // session out of Idle
    acpChatSessionActions.startPromptAttempt(SESSION_ID, 'attempt-stuck');

    const promise = acpChatSessionController.updateMessage(
      SESSION_ID,
      'u1',
      'edited',
      'edit',
      [],
      options
    );

    await expect(promise).rejects.toThrow(/not idle|busy|active/i);
    // and nothing was destroyed while it was unclear whether the edit could go through
    expect(acpTruncateSessionConversation).not.toHaveBeenCalled();
  });
});
