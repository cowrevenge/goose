import { act, fireEvent, render, screen } from '@testing-library/react';
import { IntlProvider } from 'react-intl';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { SessionRow } from '../NavigationPanel';

vi.mock('../../../acp/sessions', () => ({
  acpRenameSession: vi.fn(async () => undefined),
}));

vi.mock('../../../acp/deleteSessionWithCleanup', () => ({
  deleteSessionWithCleanup: vi.fn(async () => undefined),
}));

vi.mock('react-toastify', () => ({
  toast: { success: vi.fn(), error: vi.fn() },
}));

const noMessages = {};

function Wrapper({ children }: { children: React.ReactNode }) {
  return (
    <IntlProvider locale="en" defaultLocale="en" messages={noMessages}>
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

/** The click sequence a real double-click produces: down, click, down, click, dblclick. */
function doubleClickTitle(title: HTMLElement) {
  fireEvent.mouseDown(title);
  fireEvent.click(title);
  fireEvent.mouseDown(title);
  fireEvent.click(title);
  fireEvent.dblClick(title);
}

describe('sidebar chat row', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    vi.useFakeTimers();
  });

  it('opens the chat when you click its title', () => {
    const onClick = vi.fn();
    const { title } = renderRow(onClick);

    fireEvent.mouseDown(title);
    fireEvent.click(title);

    // held back briefly, in case the click turns out to be the start of a rename
    expect(onClick).not.toHaveBeenCalled();
    act(() => {
      vi.advanceTimersByTime(500);
    });
    expect(onClick).toHaveBeenCalledTimes(1);
  });

  it('opens immediately when the click did not start on the title', () => {
    const onClick = vi.fn();
    const { row } = renderRow(onClick);

    fireEvent.click(row);

    expect(onClick).toHaveBeenCalledTimes(1);
  });

  it('renames on a double-click without opening the chat', () => {
    const onClick = vi.fn();
    const { title } = renderRow(onClick);

    doubleClickTitle(title);

    act(() => {
      vi.advanceTimersByTime(1000);
    });

    // the rename editor is open, and the row never navigated
    expect(screen.getByRole('textbox')).toBeInTheDocument();
    expect(onClick).not.toHaveBeenCalled();
  });
});
