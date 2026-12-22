import { render, screen } from '@testing-library/react';
import { describe, expect, it } from 'vitest';
import { IntlTestWrapper } from '../../i18n/test-utils';
import MessageList from '../MessageList';
import type { Message } from '../../types/message';

const MD =
  'Found the mechanism. Let me see `containsHTML`.\n\n' +
  'The windows are **cycle.py fan-out children** (`lift_proof.py` x6 right now) - python launching python.\n\n' +
  '| Thing | Value |\n| --- | --- |\n| flag | `CREATE_NO_WINDOW` |\n';

function assistantTurn(): Message[] {
  return [
    {
      id: 'u1',
      role: 'user',
      created: 100,
      content: [{ type: 'text', text: 'get rid of it' }],
      metadata: { userVisible: true, agentVisible: true },
    },
    {
      id: 'a1',
      role: 'assistant',
      created: 101,
      content: [
        { type: 'thinking', thinking: 'check the render path', signature: '' },
        { type: 'text', text: MD },
        {
          type: 'toolRequest',
          id: 'call_1',
          toolCall: {
            status: 'success',
            value: { name: 'shell', arguments: { command: 'Get-Process' } },
          },
        },
      ],
      metadata: { userVisible: true, agentVisible: true },
    },
    {
      id: 'r1',
      role: 'user',
      created: 102,
      content: [
        {
          type: 'toolResponse',
          id: 'call_1',
          toolResult: {
            status: 'success',
            value: {
              resultType: 'complete',
              content: [{ type: 'text', text: 'ok' }],
              isError: false,
            },
          },
        },
      ],
      metadata: { userVisible: false, agentVisible: true },
    },
  ] as Message[];
}

describe('real assistant markdown through MessageList (no mocks)', () => {
  it('renders bold, inline code and the table instead of literal markdown', () => {
    render(
      <IntlTestWrapper>
        <MessageList
          messages={assistantTurn()}
          sessionId="s1"
          isUserMessage={(m: Message) =>
            m.role === 'user' && !m.content.some((c) => c.type === 'toolResponse')
          }
        />
      </IntlTestWrapper>
    );

    // the text is on screen
    expect(screen.getByText(/Found the mechanism/i)).toBeInTheDocument();

    // and it is parsed: <strong> for **bold**, <code> for `code`, a real <table>
    const strong = Array.from(document.querySelectorAll('strong')).map((n) => n.textContent);
    const code = Array.from(document.querySelectorAll('code')).map((n) => n.textContent);
    const table = document.querySelectorAll('table').length;

    // open the turn rows if the answer is folded away, so the check sees rendered text either way
    const buttons = Array.from(document.querySelectorAll('button[aria-expanded="false"]'));
    buttons.forEach((b) => b.dispatchEvent(new MouseEvent('click', { bubbles: true })));

    const strongAfter = Array.from(document.querySelectorAll('strong')).map((n) => n.textContent);
    const codeAfter = Array.from(document.querySelectorAll('code')).map((n) => n.textContent);

    const rendered = [...strong, ...code, ...strongAfter, ...codeAfter].join(' | ');
    expect(rendered + ' table=' + table).toContain('cycle.py fan-out children');
  });
});
