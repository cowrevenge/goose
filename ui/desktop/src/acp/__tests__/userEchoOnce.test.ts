import { describe, expect, it } from 'vitest';
import { applyContentChunk } from '../adapter/messages';
import type { AdapterState } from '../adapter/shared';
import { createUserMessage, type Message } from '../../types/message';

type ChunkUpdate = Parameters<typeof applyContentChunk>[2];

function state(messages: Message[] = []): AdapterState {
  return {
    messages,
    localSteerTextByMessageId: new Map(),
    toolCallStatesById: new Map(),
  } as unknown as AdapterState;
}

function chunk(text: string, extra: Record<string, unknown> = {}): ChunkUpdate {
  const { messageId, ...goose } = extra;
  return {
    sessionUpdate: 'user_message_chunk',
    ...(messageId ? { messageId } : {}),
    content: { type: 'text', text },
    _meta: Object.keys(goose).length ? { goose } : undefined,
  } as unknown as ChunkUpdate;
}

function agentChunk(text: string, messageId: string): ChunkUpdate {
  return {
    sessionUpdate: 'agent_message_chunk',
    messageId,
    content: { type: 'text', text },
  } as unknown as ChunkUpdate;
}

function textsOf(stateValue: AdapterState): string[] {
  return stateValue.messages.map((m) =>
    m.content.map((c) => (c.type === 'text' ? c.text : '')).join(''),
  );
}

const assistant = (text: string): Message => ({
  id: 'a-' + text,
  role: 'assistant',
  created: 2,
  content: [{ type: 'text', text }],
  metadata: { userVisible: true, agentVisible: true },
});

/**
 * What the user typed must appear ONCE.
 *
 * The composer paints the message immediately (createUserMessage gives it a local id) and the worker
 * then streams the same prompt back as a user_message_chunk carrying the WORKER's id. The two ids are
 * never equal, so before this fix the echo either merged into the bubble (text twice, no separator) or
 * became a second user message that turn grouping painted under the first. Measured on the box
 * 2026-12-18: goose's own store held the text exactly once, so this was never a backend write.
 */
describe('the streamed echo of the user own message', () => {
  it('does not make a second message when the ids differ (the composer path)', () => {
    const text = 'Tahts a real bug.. you cannot use TODO lists from other chats.';
    const echo = createUserMessage(text);
    const s = state([echo]);
    // read the echo through the same join the adapter uses - MessageContent is a union, so
    // `echo.content[0].text` is a type error and the join is what the product actually compares
    const echoText = echo.content.map((c) => (c.type === 'text' ? c.text : '')).join('');
    applyContentChunk(s, 'user', chunk(echoText, { messageId: 'srv_1' }));

    expect(s.messages).toHaveLength(1);
    expect(textsOf(s)).toEqual([text]);
  });

  it('does not append the text into the bubble when it adopts an un-ided echo', () => {
    const s = state([
      {
        role: 'user',
        created: 1,
        content: [{ type: 'text', text: 'hello there' }],
        metadata: { userVisible: true, agentVisible: true },
      } as unknown as Message,
    ]);
    applyContentChunk(s, 'user', chunk('hello there', { messageId: 'srv_2' }));

    expect(s.messages).toHaveLength(1);
    expect(textsOf(s)).toEqual(['hello there']);
    // the echo took the worker's name, so later chunks for that message still match it
    expect(s.messages[0].id).toBe('srv_2');
  });

  it('drops an echo that arrives in pieces, because the text is already painted', () => {
    const s = state([
      {
        role: 'user',
        created: 1,
        content: [{ type: 'text', text: 'hello there' }],
        metadata: { userVisible: true, agentVisible: true },
      } as unknown as Message,
    ]);
    applyContentChunk(s, 'user', chunk('hello ', { messageId: 'srv_3' }));
    applyContentChunk(s, 'user', chunk('there', { messageId: 'srv_3' }));

    expect(s.messages).toHaveLength(1);
    expect(textsOf(s)).toEqual(['hello there']);
  });

  it('still shows a genuinely different user message as its own row', () => {
    const echo = createUserMessage('first thing');
    const s = state([echo]);
    applyContentChunk(s, 'user', chunk('a different thing entirely', { messageId: 'srv_4' }));

    expect(s.messages).toHaveLength(2);
    expect(textsOf(s)).toEqual(['first thing', 'a different thing entirely']);
  });

  it('shows each send once when the same text is sent twice', () => {
    const s = state();
    const first = createUserMessage('ping');
    s.messages.push(first);
    applyContentChunk(s, 'user', chunk('ping', { messageId: 'srv_5' }));
    expect(s.messages).toHaveLength(1);

    // a second, deliberate send: the assistant answered in between, so this is a new row - and its own
    // echo must not double it
    s.messages.push(assistant('pong'));
    s.messages.push(createUserMessage('ping'));
    applyContentChunk(s, 'user', chunk('ping', { messageId: 'srv_6' }));
    expect(textsOf(s)).toEqual(['ping', 'pong', 'ping']);
  });

  it('does not touch agent chunks - only the user echo is deduplicated', () => {
    const s = state();
    // two chunks of the SAME streamed reply must still concatenate, or this guard would eat the answer
    applyContentChunk(s, 'assistant', agentChunk('once upon', 'm1'));
    applyContentChunk(s, 'assistant', agentChunk(' a time', 'm1'));
    expect(textsOf(s)).toEqual(['once upon a time']);

    // and a repeated whole sentence from an agent is still kept: the rule is user-only
    applyContentChunk(s, 'assistant', agentChunk('again', 'm2'));
    applyContentChunk(s, 'assistant', agentChunk('again', 'm2'));
    expect(textsOf(s)).toEqual(['once upon a time', 'againagain']);
  });

  it('leaves a hidden injected user message dropped, as the audience rule already does', () => {
    const echo = createUserMessage('/grind build the dll');
    const s = state([echo]);
    applyContentChunk(
      s,
      'user',
      chunk('Start working toward this goal now: **Goal:** build the dll', {
        messageId: 'srv_7',
        userVisible: false,
      }),
    );
    expect(s.messages).toHaveLength(1);
    expect(textsOf(s)).toEqual(['/grind build the dll']);
  });
});
