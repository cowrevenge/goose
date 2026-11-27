import { fireEvent, render, screen } from '@testing-library/react';
import { IntlProvider } from 'react-intl';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { SessionRow } from '../NavigationPanel';

// the row's indicators animate with framer-motion, which needs an API jsdom does not provide
class ResizeObserverStub {
  observe() {}
  unobserve() {}
  disconnect() {}
}
globalThis.ResizeObserver ??= ResizeObserverStub as unknown as typeof ResizeObserver;

vi.mock('../../../acp/sessions', () => ({
  acpRenameSession: vi.fn(async () => undefined),
}));

vi.mock('../../../acp/deleteSessionWithCleanup', () => ({
  deleteSessionWithCleanup: vi.fn(async () => undefined),
}));

vi.mock('react-toastify', () => ({
  toast: { success: vi.fn(), error: vi.fn() },
}));

function Wrapper({ children }: { children: React.ReactNode }) {
  return (
    <IntlProvider locale="en" defaultLocale="en" messages={{}}>
      {children}
    </IntlProvider>
  );
}

function renderRow(onClick: () => void) {
  const session = {
    id: 'session-1',
    name: 'My chat',
    created_at: '2026-01-01T00:00:00Z',
    updated_at: '2026-01-01T00:00:00Z',
    working_dir: '/tmp',
    message_count: 2,
    extension_data: {},
    source: 'test',
  } as never;

  const result = render(
    <Wrapper>
      <SessionRow
        session={session}
        active={false}
        isLiveVoiceActive={false}
        status={{ streamState: 'idle', hasUnreadActivity: false }}
        onClick={onClick}
        onRenamed={vi.fn()}
      />
    </Wrapper>
  );
  // the row wrapper is the element the click handlers live on
  const row = result.container.querySelector('div[class*="cursor-pointer"]') as HTMLElement;
  const title = screen.getByText('My chat') as HTMLElement;
  return { ...result, row, title };
}

describe('sidebar chat row', () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  it('opens the chat straight away when you click its title', () => {
    const onClick = vi.fn();
    const { title } = renderRow(onClick);

    fireEvent.mouseDown(title);
    fireEvent.click(title);

    // nothing is held back: a click is a click, not the start of a rename
    expect(onClick).toHaveBeenCalledTimes(1);
  });

  it('opens straight away when the click lands elsewhere in the row', () => {
    const onClick = vi.fn();
    const { row } = renderRow(onClick);

    fireEvent.click(row);

    expect(onClick).toHaveBeenCalledTimes(1);
  });

  it('renames from the pencil without opening the chat', () => {
    const onClick = vi.fn();
    renderRow(onClick);

    fireEvent.click(screen.getByRole('button', { name: 'Rename chat' }));

    expect(screen.getByRole('textbox')).toBeInTheDocument();
    expect(onClick).not.toHaveBeenCalled();
  });

  it('still renames on a double-click of the title', () => {
    const onClick = vi.fn();
    const { title } = renderRow(onClick);

    fireEvent.mouseDown(title);
    fireEvent.click(title);
    fireEvent.mouseDown(title);
    fireEvent.click(title);
    fireEvent.dblClick(title);

    expect(screen.getByRole('textbox')).toBeInTheDocument();
  });

  it('saves the new name and leaves the editor', async () => {
    const { acpRenameSession } = await import('../../../acp/sessions');
    const onClick = vi.fn();
    const onRenamed = vi.fn();
    render(
      <Wrapper>
        <SessionRow
          session={
            {
              id: 'session-1',
              name: 'My chat',
              created_at: '2026-01-01T00:00:00Z',
              updated_at: '2026-01-01T00:00:00Z',
              working_dir: '/tmp',
              message_count: 2,
              extension_data: {},
              source: 'test',
            } as never
          }
          active={false}
          isLiveVoiceActive={false}
          status={{ streamState: 'idle', hasUnreadActivity: false }}
          onClick={onClick}
          onRenamed={onRenamed}
        />
      </Wrapper>
    );

    fireEvent.click(screen.getByRole('button', { name: 'Rename chat' }));
    const input = screen.getByRole('textbox') as HTMLInputElement;
    fireEvent.change(input, { target: { value: 'Renamed chat' } });
    fireEvent.keyDown(input, { key: 'Enter' });

    await vi.waitFor(() => {
      expect(acpRenameSession).toHaveBeenCalledWith('session-1', 'Renamed chat');
    });
    expect(onRenamed).toHaveBeenCalled();
    // the state that closes the editor lands after the awaited save, so wait for it
    await vi.waitFor(() => expect(screen.queryByRole('textbox')).not.toBeInTheDocument());
  });
});
