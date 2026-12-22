import { describe, expect, it } from 'vitest';
import { applyContentChunk } from '../adapter/messages';
import type { AdapterState } from '../adapter/shared';

type ChunkUpdate = Parameters<typeof applyContentChunk>[2];

function state(): AdapterState {
  return {
    messages: [],
    localSteerTextByMessageId: new Map(),
    toolCallStatesById: new Map(),
  } as unknown as AdapterState;
}

function chunk(
  sessionUpdate: 'user_message_chunk' | 'agent_message_chunk',
  text: string,
  goose?: Record<string, unknown>
): ChunkUpdate {
  return {
    sessionUpdate,
    ...(goose?.messageId ? { messageId: goose.messageId as string } : {}),
    content: { type: 'text', text },
    _meta: goose ? { goose } : undefined,
  } as unknown as ChunkUpdate;
}

function textsOf(stateValue: AdapterState): string[] {
  return stateValue.messages.map((message) =>
    message.content.map((content) => (content.type === 'text' ? content.text : '')).join('')
  );
}

describe('streamed user chunks hidden from the user', () => {
  it('drops the loop echo the backend marked userVisible=false', () => {
    const stateValue = state();
    // The user's own message, then the loop's kickoff carrying the same goal text.
    applyContentChunk(
      stateValue,
      'user',
      chunk('user_message_chunk', '/grind build the dll', { messageId: 'msg_1' })
    );
    applyContentChunk(
      stateValue,
      'user',
      chunk('user_message_chunk', 'Start working toward this goal now: **Goal:** build the dll', {
        messageId: 'msg_2',
        userVisible: false,
      })
    );

    expect(textsOf(stateValue)).toEqual(['/grind build the dll']);
    expect(stateValue.messages).toHaveLength(1);
  });

  it('drops a repeated grind nudge the same way', () => {
    const stateValue = state();
    applyContentChunk(
      stateValue,
      'user',
      chunk('user_message_chunk', 'keep going please', { messageId: 'msg_a' })
    );
    for (let i = 0; i < 3; i++) {
      applyContentChunk(
        stateValue,
        'user',
        chunk(
          'user_message_chunk',
          'Keep working. The grind goal is not yet complete: **Goal:** keep going please',
          {
            messageId: `msg_nudge_${i}`,
            userVisible: false,
          }
        )
      );
    }
    expect(textsOf(stateValue)).toEqual(['keep going please']);
  });

  it('keeps a user chunk that says nothing about visibility', () => {
    const stateValue = state();
    applyContentChunk(
      stateValue,
      'user',
      chunk('user_message_chunk', 'hello', { messageId: 'msg_3' })
    );
    expect(textsOf(stateValue)).toEqual(['hello']);
  });

  it('keeps a visible user chunk that says so explicitly', () => {
    const stateValue = state();
    applyContentChunk(
      stateValue,
      'user',
      chunk('user_message_chunk', 'shown', { messageId: 'msg_4', userVisible: true })
    );
    expect(textsOf(stateValue)).toEqual(['shown']);
  });

  it('does not hide assistant chunks - only user messages are audience-filtered', () => {
    const stateValue = state();
    applyContentChunk(
      stateValue,
      'assistant',
      chunk('agent_message_chunk', 'thinking out loud', { messageId: 'msg_5', userVisible: false })
    );
    expect(textsOf(stateValue)).toEqual(['thinking out loud']);
  });
});
