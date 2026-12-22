import type {
  ContentBlock as AcpContentBlock,
  SessionNotification,
} from '@agentclientprotocol/sdk/unstable';
import type { ContentBlock, Message } from '../../types/message';
import {
  type AcpChatStateChange,
  type AdapterState,
  applyInferenceMeta,
  DEFAULT_VISIBLE_MESSAGE_METADATA,
  getGooseMessageMeta,
  messagesChange,
} from './shared';

type StreamedContentBlock = Extract<ContentBlock, { type: 'text' | 'image' }>;

export function applyContentChunk(
  state: AdapterState,
  role: Message['role'],
  update: Extract<
    SessionNotification['update'],
    { sessionUpdate: 'user_message_chunk' | 'agent_message_chunk' }
  >
): AcpChatStateChange[] {
  const content = messageContentFromAcpContentBlock(update.content);
  if (!content) {
    return [];
  }

  const gooseMeta = getGooseMessageMeta(update);
  // The backend marks a user message it wrote for the agent only - the loop's kickoff and
  // its periodic nudge, which repeat the goal text the user just typed - with
  // userVisible=false, and load_session drops those on replay. Drop them here as well, or
  // the live transcript posts the same prompt twice under the user's own message.
  if (role === 'user' && gooseMeta.userVisible === false) {
    return [];
  }

  const messageId = update.messageId ?? gooseMeta.messageId;
  // Remember the un-ided local echo BEFORE the match, because findMessageForChunk below CLAIMS it
  // (it assigns the worker's id to the pending message) and afterwards I cannot tell 'this message is
  // ours' from 'this message came from the worker'.
  const pendingUserEcho = role === 'user' ? lastMergeableMessageWithRole(state, 'user') : undefined;
  const echoHadNoId = !!pendingUserEcho && !pendingUserEcho.id;
  const existing = findMessageForChunk(state, role, messageId, gooseMeta.created);

  if (existing) {
    const isOutputLimitFallbackChunk =
      gooseMeta.outputTokenLimitReached === true && gooseMeta.fallbackContent === true;
    const existingMessageHasContent = existing.content.length > 0;
    const shouldSkipFallbackChunk = isOutputLimitFallbackChunk && existingMessageHasContent;

    existing.metadata.outputTokenLimitReached = gooseMeta.outputTokenLimitReached;
    existing.metadata.outputTokenLimitKind = gooseMeta.outputTokenLimitKind;
    existing.metadata.fallbackContent = shouldSkipFallbackChunk
      ? undefined
      : gooseMeta.fallbackContent;
    if (gooseMeta.operationLogs) {
      existing.metadata.operationLogs = gooseMeta.operationLogs;
    }
    applyInferenceMeta(existing, gooseMeta);

    if (shouldSkipFallbackChunk) {
      return messagesChangeWithLocalSteerConfirmation(state, existing, gooseMeta.steer);
    }

    const lastContent = existing.content[existing.content.length - 1];
    if (reconcileLocalSteerTextChunk(state, existing, content, gooseMeta.steer)) {
      return messagesChangeWithLocalSteerConfirmation(state, existing, gooseMeta.steer);
    }

    // The composer paints what the user typed immediately; the worker then streams the SAME prompt back
    // as a user_message_chunk. A user message arrives complete, not tokenised, so when the text we are
    // handed is already the whole text of that message, appending it is what showed staff their own
    // message twice inside one bubble (measured on the box 2026-12-18: goose's own store holds the text
    // ONCE, so this was never a backend write). Where we just adopted an un-ided local echo the chunk
    // may also arrive in pieces, and each piece is already inside the text we painted - a piece that
    // adds nothing is dropped, not appended.
    if (
      role === 'user' &&
      content.type === 'text' &&
      content.text &&
      existing === pendingUserEcho
    ) {
      const have = messagePlainText(existing);
      const ours = echoHadNoId || existing.metadata?.localUserEcho === true;
      if (ours && (have.trim() === content.text.trim() || have.includes(content.text))) {
        if (existing.metadata) existing.metadata.localUserEcho = true;
        return messagesChangeWithLocalSteerConfirmation(state, existing, gooseMeta.steer);
      }
    }

    if (lastContent?.type === 'text' && content.type === 'text') {
      lastContent.text += content.text;
    } else if (content.type === 'image' && hasImageContent(existing, content)) {
      return messagesChangeWithLocalSteerConfirmation(state, existing, gooseMeta.steer);
    } else {
      existing.content.push(content);
    }

    return messagesChangeWithLocalSteerConfirmation(state, existing, gooseMeta.steer);
  } else {
    // ...or the ids never matched at all. The local echo has ITS id (createUserMessage assigns one) and
    // the worker's chunk carries the worker's, so without this the echo becomes a SECOND user message
    // and turn grouping paints it under the first - the same doubled bubble seen from the other side.
    const echo =
      role === 'user' && content.type === 'text' && content.text.trim()
        ? repeatedLocalUserEcho(state, content.text)
        : undefined;
    if (echo) {
      if (messageId && !echo.id) echo.id = messageId;
      if (echo.metadata) echo.metadata.localUserEcho = true;
      return messagesChangeWithLocalSteerConfirmation(state, echo, gooseMeta.steer);
    }

    const message: Message = {
      ...(messageId ? { id: messageId } : {}),
      role,
      created: gooseMeta.created ?? Math.floor(Date.now() / 1000),
      content: [content],
      metadata: {
        ...DEFAULT_VISIBLE_MESSAGE_METADATA,
        ...(gooseMeta.steer ? { steer: true } : {}),
        outputTokenLimitReached: gooseMeta.outputTokenLimitReached,
        outputTokenLimitKind: gooseMeta.outputTokenLimitKind,
        fallbackContent: gooseMeta.fallbackContent,
        ...(gooseMeta.operationLogs ? { operationLogs: gooseMeta.operationLogs } : {}),
      },
    };
    applyInferenceMeta(message, gooseMeta);
    state.messages.push(message);
  }

  return messagesChange(state, []);
}

export function applyThoughtChunk(
  state: AdapterState,
  update: Extract<SessionNotification['update'], { sessionUpdate: 'agent_thought_chunk' }>
): AcpChatStateChange[] {
  if (update.content.type !== 'text') {
    return [];
  }

  const gooseMeta = getGooseMessageMeta(update);
  const messageId = update.messageId ?? gooseMeta.messageId;
  let message = findMessageForChunk(state, 'assistant', messageId, gooseMeta.created);

  if (!message) {
    message = {
      ...(messageId ? { id: messageId } : {}),
      role: 'assistant',
      created: gooseMeta.created ?? Math.floor(Date.now() / 1000),
      content: [],
      metadata: { ...DEFAULT_VISIBLE_MESSAGE_METADATA },
    };
    state.messages.push(message);
  }

  message.metadata.outputTokenLimitReached = gooseMeta.outputTokenLimitReached;
  message.metadata.outputTokenLimitKind = gooseMeta.outputTokenLimitKind;
  if (gooseMeta.operationLogs) {
    message.metadata.operationLogs = gooseMeta.operationLogs;
  }
  applyInferenceMeta(message, gooseMeta);

  const lastContent = message.content[message.content.length - 1];
  if (lastContent?.type === 'thinking') {
    lastContent.thinking += update.content.text;
  } else {
    message.content.push({ type: 'thinking', thinking: update.content.text, signature: '' });
  }

  return messagesChange(state, [message]);
}

function messageContentFromAcpContentBlock(
  content: AcpContentBlock
): StreamedContentBlock | undefined {
  switch (content.type) {
    case 'text':
      return {
        type: 'text',
        text: content.text,
        ...(content._meta ? { _meta: content._meta } : {}),
        ...(content.annotations ? { annotations: content.annotations } : {}),
      };
    case 'image':
      return {
        type: 'image',
        data: content.data,
        mimeType: content.mimeType,
        ...(content._meta ? { _meta: content._meta } : {}),
        ...(content.annotations ? { annotations: content.annotations } : {}),
      };
    default:
      return undefined;
  }
}

export function findMessageForChunk(
  state: AdapterState,
  role: Message['role'],
  messageId: string | undefined,
  created: number | undefined
): Message | undefined {
  if (!messageId) {
    return lastMergeableMessageWithRole(state, role);
  }

  // A chunk belongs to one of the newest messages, so look from the end: a long conversation
  // is then not walked for every streamed chunk. An id is on one message only.
  for (let index = state.messages.length - 1; index >= 0; index--) {
    const message = state.messages[index];
    if (message.id === messageId && message.role === role) {
      return message;
    }
  }

  const pending = lastMergeableMessageWithRole(state, role);
  if (pending && !pending.id) {
    pending.id = messageId;
    pending.created = created ?? pending.created;
    return pending;
  }

  return undefined;
}

/** The text of a message, joined across its text blocks. */
function messagePlainText(message: Message): string {
  return message.content
    .filter((block) => block.type === 'text')
    .map((block) => (block.type === 'text' ? block.text : ''))
    .join('');
}

/** The last user message, if it already says exactly this. That is our own composer echo being streamed
 *  back by the worker, not a second thing the user said. */
function repeatedLocalUserEcho(state: AdapterState, text: string): Message | undefined {
  const last = state.messages[state.messages.length - 1];
  if (!last || last.role !== 'user') {
    return undefined;
  }
  if (last.metadata?.userVisible === false) {
    return undefined;
  }
  const have = messagePlainText(last);
  return have.trim() !== '' && have.trim() === text.trim() ? last : undefined;
}

function lastMergeableMessageWithRole(
  state: AdapterState,
  role: Message['role']
): Message | undefined {
  const lastMessage = state.messages[state.messages.length - 1];
  if (lastMessage?.role !== role || lastMessage.metadata.agentVisible === false) {
    return undefined;
  }
  return lastMessage;
}

function hasImageContent(
  message: Message,
  image: Extract<StreamedContentBlock, { type: 'image' }>
) {
  return message.content.some(
    (content) =>
      content.type === 'image' && content.data === image.data && content.mimeType === image.mimeType
  );
}

function messagesChangeWithLocalSteerConfirmation(
  state: AdapterState,
  message: Message,
  isSteerChunk: boolean | undefined
): AcpChatStateChange[] {
  const changes = messagesChange(state, [message]);
  if (isSteerChunk && message.metadata.steer && message.role === 'user' && message.id) {
    changes.push({ type: 'localSteerConfirmed', messageId: message.id });
  }
  return changes;
}

function reconcileLocalSteerTextChunk(
  state: AdapterState,
  message: Message,
  content: StreamedContentBlock,
  isSteerChunk: boolean | undefined
): boolean {
  if (!isSteerChunk || !message.metadata.steer || message.role !== 'user') {
    return false;
  }

  if (
    content.type !== 'text' ||
    message.content.length === 0 ||
    message.content[0].type !== 'text'
  ) {
    return false;
  }

  const text = (message.id ? state.localSteerTextByMessageId.get(message.id) : undefined) ?? '';
  const nextText = text + content.text;
  if (message.id) {
    state.localSteerTextByMessageId.set(message.id, nextText);
  }

  message.content = [{ ...content, text: nextText }, ...message.content.slice(1)];
  message.metadata = { ...message.metadata, steer: true };
  return true;
}
