import { fireEvent, render, screen } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';
import { IntlTestWrapper } from '../i18n/test-utils';
import type { Message } from '../types/message';
import UserMessage from './UserMessage';

const message: Message = {
  content: [{ type: 'text', text: 'Find all callers of load_session' }],
  created: Date.now(),
  id: 'msg-1',
  metadata: { agentVisible: true, userVisible: true },
  role: 'user',
};

describe('UserMessage', () => {
  it('offers editing when the message can be updated', () => {
    render(<UserMessage message={message} onMessageUpdate={vi.fn()} />, {
      wrapper: IntlTestWrapper,
    });

    expect(screen.getByRole('button', { name: /Edit message/ })).toBeInTheDocument();
  });

  it('hides editing when the message cannot be updated', () => {
    render(<UserMessage message={message} />, { wrapper: IntlTestWrapper });

    expect(screen.queryByRole('button', { name: /Edit message/ })).not.toBeInTheDocument();
  });
});

describe('UserMessage with attachments', () => {
  const sent: Message = {
    ...message,
    id: 'msg-2',
    content: [
      {
        type: 'text',
        text:
          'compare [john.pdf] with [Pasted text]\n\n' +
          '<attachment name="john.pdf" path="C:\\docs\\john.pdf" />\n' +
          '<attachment name="Pasted text">\nsecret pasted body\n</attachment>',
      },
    ],
  };

  it('shows what was typed and the attachments as chips, not their blocks', () => {
    render(<UserMessage message={sent} />, { wrapper: IntlTestWrapper });

    expect(screen.queryByText(/<attachment/)).not.toBeInTheDocument();
    expect(screen.queryByText(/secret pasted body/)).not.toBeInTheDocument();
    const chips = screen.getByTestId('sent-attachments');
    expect(chips.textContent).toContain('john.pdf');
    expect(chips.textContent).toContain('Pasted text');
  });

  it('keeps the attachments when the message is edited', () => {
    const onMessageUpdate = vi.fn();
    render(<UserMessage message={sent} onMessageUpdate={onMessageUpdate} />, {
      wrapper: IntlTestWrapper,
    });

    fireEvent.click(screen.getByRole('button', { name: /Edit message/ }));
    const box = screen.getByRole('textbox');
    expect((box as HTMLTextAreaElement).value).toBe('compare [john.pdf] with [Pasted text]');
    fireEvent.change(box, { target: { value: 'compare [john.pdf] only' } });
    fireEvent.click(screen.getByRole('button', { name: /Edit message in place/ }));

    expect(onMessageUpdate.mock.calls[0][1]).toBe(
      'compare [john.pdf] only\n\n' +
        '<attachment name="john.pdf" path="C:\\docs\\john.pdf" />\n' +
        '<attachment name="Pasted text">\nsecret pasted body\n</attachment>'
    );
  });
});
