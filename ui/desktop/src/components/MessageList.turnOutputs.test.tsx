import { render, screen, waitFor } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';
import { IntlProvider } from 'react-intl';

/**
 * The seam that makes 'scroll up and see which text produced a file' true (Shane, 19 Dec: ''This run
 * produced' <- this should be in the TEXT and not in the window'). MessageList owns the attribution, so the
 * two claims that can be silently wrong live here:
 *
 *   - one card per TURN, in the transcript, in document order after the turn that made the files;
 *   - the window is bounded ABOVE by the next HUMAN prompt - and a tool result also arrives with role
 *     'user', so closing at the first tool result would strand every file the agent wrote after it. That
 *     failure mode is an empty summary, not an error, which is exactly why it needs a test.
 *
 * The renderer is injected (web passes WebTurnOutputs). With no renderer - Desktop - nothing is added, so
 * this cannot change the desktop surfaces.
 */
vi.mock('../web/webFlags', () => ({ WEB: { filePanel: true } }));

import MessageList from './MessageList';

type Msg = {
  id: string;
  role: 'user' | 'assistant';
  created: number;
  content: Array<Record<string, unknown>>;
  metadata: Record<string, unknown>;
};

const meta = { agentVisible: true, userVisible: true };
const user = (id: string, created: number, text: string): Msg => ({
  id,
  role: 'user',
  created,
  content: [{ type: 'text', text }],
  metadata: meta,
});
const toolResult = (id: string, created: number, callId: string): Msg => ({
  id,
  role: 'user',
  created,
  content: [
    {
      type: 'toolResponse',
      id: callId,
      toolResult: {
        status: 'success',
        value: { content: [{ type: 'text', text: 'ok' }], isError: false },
      },
    },
  ],
  metadata: meta,
});
const assistant = (id: string, created: number, text: string, callId?: string): Msg => ({
  id,
  role: 'assistant',
  created,
  content: callId
    ? [
        { type: 'text', text },
        {
          type: 'toolRequest',
          id: callId,
          toolCall: { status: 'success', value: { name: 'shell', arguments: {} } },
        },
      ]
    : [{ type: 'text', text }],
  metadata: meta,
});

const messages: Msg[] = [
  user('u1', 100, 'make a file'),
  assistant('a1', 110, 'working', 'c1'),
  toolResult('r1', 115, 'c1'), // role 'user', but NOT a human prompt
  assistant('a2', 120, 'done'),
  user('u2', 200, 'make another'),
  assistant('a3', 210, 'working again', 'c2'),
  toolResult('r2', 215, 'c2'),
];

const renderList = (
  renderTurnOutputs?: (b: { since?: number; until?: number }) => React.ReactNode
) =>
  render(
    <IntlProvider locale="en" messages={{}}>
      <MessageList
        messages={messages as never}
        sessionId="s1"
        isUserMessage={(m) => (m as Msg).role === 'user'}
        renderTurnOutputs={renderTurnOutputs as never}
      />
    </IntlProvider>
  );

describe('MessageList per-turn file card', () => {
  it('bounds a turn by the next HUMAN prompt, not by the tool result that shares role user', async () => {
    const calls: Array<{ since?: number; until?: number }> = [];
    renderList((b) => {
      calls.push(b);
      return <div key={`${b.since}-${b.until}`}>card {String(b.since)}</div>;
    });
    await waitFor(() => expect(calls.length).toBeGreaterThan(0));
    const turn1 = calls.find((c) => c.since === 100);
    expect(turn1).toBeDefined();
    // 115 is the tool result; 200 is the next human prompt. Closing at 115 would lose the file the agent
    // wrote at 116-120 - the bug this arm exists to catch.
    expect(turn1!.until).toBe(200);
    expect(turn1!.until).not.toBe(115);
  });

  it('leaves the newest turn open-ended so a file still arriving shows up', async () => {
    const calls: Array<{ since?: number; until?: number }> = [];
    renderList((b) => {
      calls.push(b);
      return <div key={String(b.since)}>card</div>;
    });
    await waitFor(() => expect(calls.length).toBeGreaterThan(0));
    const last = calls[calls.length - 1];
    expect(last.since).toBe(200);
    expect(last.until).toBeUndefined();
  });

  it('puts each card in the transcript, after the turn that produced it', async () => {
    renderList(({ since }) => <div data-testid={`card-${since}`}>card</div>);
    await waitFor(() => expect(screen.getByTestId('card-100')).toBeInTheDocument());
    const order = Array.from(
      document.querySelectorAll('[data-testid="turn"], [data-testid^="card-"]')
    ).map((n) => n.getAttribute('data-testid'));
    // turn, its card, turn, its card - cards are interleaved with the turns, not stacked at the end.
    expect(order.slice(0, 4)).toEqual(['turn', 'card-100', 'turn', 'card-200']);
  });

  it('adds nothing when the card renderer returns null, and nothing without the prop (Desktop)', async () => {
    const { unmount } = renderList(() => null);
    await waitFor(() => expect(screen.getAllByTestId('turn').length).toBeGreaterThan(0));
    expect(screen.queryByTestId(/^card-/)).toBeNull();
    unmount();

    renderList(undefined);
    await waitFor(() => expect(screen.getAllByTestId('turn').length).toBeGreaterThan(0));
    expect(screen.queryByTestId(/^card-/)).toBeNull();
  });
});
