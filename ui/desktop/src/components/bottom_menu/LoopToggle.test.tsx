import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { IntlTestWrapper } from '../../i18n/test-utils';
import { LoopToggle } from './LoopToggle';

const mockGetItem = vi.fn();
const mockSetGrind = vi.fn();

vi.mock('../../acp/sessions', () => ({
  acpGetSessionListItem: (...args: unknown[]) => mockGetItem(...args),
  acpSetSessionGrind: (...args: unknown[]) => mockSetGrind(...args),
}));

// Render the menu flat so its content is always on screen.
vi.mock('../ui/dropdown-menu', () => ({
  DropdownMenu: ({
    children,
    onOpenChange,
  }: {
    children: React.ReactNode;
    onOpenChange: (open: boolean) => void;
  }) => (
    <div>
      <button onClick={() => onOpenChange(true)}>Open loop menu</button>
      {children}
    </div>
  ),
  DropdownMenuTrigger: ({ children }: { children: React.ReactNode }) => <div>{children}</div>,
  DropdownMenuContent: ({ children }: { children: React.ReactNode }) => <div>{children}</div>,
}));

const renderToggle = (isLoading: boolean, onStartIdle = vi.fn()) =>
  render(<LoopToggle sessionId="s1" isLoading={isLoading} onStartIdle={onStartIdle} />, {
    wrapper: IntlTestWrapper,
  });

describe('LoopToggle', () => {
  beforeEach(() => {
    mockGetItem.mockReset();
    mockSetGrind.mockReset().mockResolvedValue(undefined);
    localStorage.clear();
  });

  it('shows the session loop state', async () => {
    mockGetItem.mockResolvedValue({ grind: 'convert everything' });
    renderToggle(false);
    expect(await screen.findByText('Loop On')).toBeInTheDocument();
  });

  it('starts an idle session through the /grind turn', async () => {
    mockGetItem.mockResolvedValue({});
    const onStartIdle = vi.fn();
    renderToggle(false, onStartIdle);
    expect(await screen.findByText('Loop Off')).toBeInTheDocument();

    fireEvent.click(screen.getByText('Open loop menu'));
    fireEvent.change(screen.getByTestId('loop-goal'), { target: { value: '  keep going  ' } });
    fireEvent.click(screen.getByTestId('loop-start'));

    await waitFor(() => expect(onStartIdle).toHaveBeenCalledWith('keep going'));
    expect(mockSetGrind).not.toHaveBeenCalled();
    expect(await screen.findByText('Loop On')).toBeInTheDocument();
  });

  it('starts mid-turn without a chat message, and remembers the goal', async () => {
    mockGetItem.mockResolvedValue({});
    const onStartIdle = vi.fn();
    renderToggle(true, onStartIdle);

    fireEvent.click(screen.getByText('Open loop menu'));
    fireEvent.change(screen.getByTestId('loop-goal'), { target: { value: 'keep going' } });
    fireEvent.click(screen.getByTestId('loop-start'));

    await waitFor(() => expect(mockSetGrind).toHaveBeenCalledWith('s1', 'keep going'));
    expect(onStartIdle).not.toHaveBeenCalled();
    expect(localStorage.getItem('goose.loop.lastGoal.s1')).toBe('keep going');
  });

  it('stops the loop without a chat message', async () => {
    mockGetItem.mockResolvedValue({ grind: 'convert everything' });
    renderToggle(true);
    expect(await screen.findByText('Loop On')).toBeInTheDocument();

    fireEvent.click(screen.getByTestId('loop-stop'));

    await waitFor(() => expect(mockSetGrind).toHaveBeenCalledWith('s1', null));
    expect(await screen.findByText('Loop Off')).toBeInTheDocument();
  });
  it('saves the goal without starting the loop', async () => {
    mockGetItem.mockResolvedValue({});
    const onStartIdle = vi.fn();
    renderToggle(false, onStartIdle);

    fireEvent.click(screen.getByText('Open loop menu'));
    fireEvent.change(screen.getByTestId('loop-goal'), { target: { value: '  write the docs  ' } });
    fireEvent.click(screen.getByTestId('loop-save'));

    await waitFor(() =>
      expect(localStorage.getItem('goose.loop.lastGoal.s1')).toBe('write the docs')
    );
    // Neither path that arms the loop was touched.
    expect(mockSetGrind).not.toHaveBeenCalled();
    expect(onStartIdle).not.toHaveBeenCalled();
    expect(await screen.findByText('Loop Off')).toBeInTheDocument();
    expect(screen.getByText('Saved')).toBeInTheDocument();
  });

  it('offers Save only when the draft differs from the stored goal', async () => {
    localStorage.setItem('goose.loop.lastGoal.s1', 'already stored');
    mockGetItem.mockResolvedValue({});
    renderToggle(false);

    fireEvent.click(screen.getByText('Open loop menu'));
    const save = screen.getByTestId('loop-save');
    expect(save).toBeDisabled();

    fireEvent.change(screen.getByTestId('loop-goal'), { target: { value: 'already stored!' } });
    expect(save).toBeEnabled();
  });
  it('clears a stored goal by saving an empty one', async () => {
    localStorage.setItem('goose.loop.lastGoal.s1', 'stale goal');
    localStorage.setItem('goose.loop.lastGoal', 'shared fallback');
    mockGetItem.mockResolvedValue({});
    renderToggle(false);

    fireEvent.click(screen.getByText('Open loop menu'));
    const save = screen.getByTestId('loop-save');
    const start = screen.getByTestId('loop-start');
    expect(save).toBeDisabled();  // nothing changed yet
    expect(start).toBeEnabled();  // it still holds the stored goal

    fireEvent.change(screen.getByTestId('loop-goal'), { target: { value: '   ' } });
    expect(save).toBeEnabled();   // now differs from what is stored
    expect(start).toBeDisabled(); // Start still needs a goal
    fireEvent.click(save);

    await waitFor(() => expect(localStorage.getItem('goose.loop.lastGoal.s1')).toBe(''));
    // The fallback every new chat seeds from is left alone.
    expect(localStorage.getItem('goose.loop.lastGoal')).toBe('shared fallback');
    expect(mockSetGrind).not.toHaveBeenCalled();
    expect(await screen.findByText('Loop Off')).toBeInTheDocument();
    // Nothing left to save.
    expect(save).toBeDisabled();
  });
});
