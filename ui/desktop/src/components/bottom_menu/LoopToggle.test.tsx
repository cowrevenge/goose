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

const renderToggle = (isLoading: boolean, onStartIdle = vi.fn(), sessionId = 's1') =>
  render(<LoopToggle sessionId={sessionId} isLoading={isLoading} onStartIdle={onStartIdle} />, {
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
    // The unkeyed copy is NOT a feature to preserve. It is the leak: every chat used to seed itself
    // from it, so one job's goal appeared in all the others. Reading it deletes it.
    expect(localStorage.getItem('goose.loop.lastGoal')).toBeNull();
    expect(mockSetGrind).not.toHaveBeenCalled();
    expect(await screen.findByText('Loop Off')).toBeInTheDocument();
    // Nothing left to save.
    expect(save).toBeDisabled();
  });

  it('a goal saved in one chat does not appear in another', async () => {
    mockGetItem.mockResolvedValue({});
    // chat A stores a goal for its own job
    const first = renderToggle(false, vi.fn(), 'chatA');
    fireEvent.click(screen.getByText('Open loop menu'));
    fireEvent.change(screen.getByTestId('loop-goal'), {
      target: { value: 'make judged gold the real number for pandora_xi' },
    });
    fireEvent.click(screen.getByTestId('loop-save'));
    await waitFor(() =>
      expect(localStorage.getItem('goose.loop.lastGoal.chatA')).toBe(
        'make judged gold the real number for pandora_xi'
      )
    );
    // unmount, or the next render shares the document and getByText finds two 'Open loop menu' buttons
    // (my first version of this arm failed on exactly that, not on the component)
    first.unmount();

    // chat B is an unrelated conversation with a fresh sessionId and no goal of its own. It must open
    // EMPTY - this is exactly what he caught: another project's goal prefilled the card.
    renderToggle(false, vi.fn(), 'chatB');
    fireEvent.click(screen.getByText('Open loop menu'));
    const box = await screen.findByTestId('loop-goal');
    expect((box as HTMLTextAreaElement).value).toBe('');
    expect(localStorage.getItem('goose.loop.lastGoal.chatB')).toBeNull();
    // and chat A still has its own, untouched
    expect(localStorage.getItem('goose.loop.lastGoal.chatA')).toBe(
      'make judged gold the real number for pandora_xi'
    );
  });

  it('a stale unkeyed global from the old build does not seed a new chat', async () => {
    // What an upgraded profile has sitting in localStorage: the old build wrote this on every save.
    localStorage.setItem('goose.loop.lastGoal', 'an old job left this here');
    mockGetItem.mockResolvedValue({});
    renderToggle(false, vi.fn(), 'freshChat');

    fireEvent.click(screen.getByText('Open loop menu'));
    const box = await screen.findByTestId('loop-goal');
    expect((box as HTMLTextAreaElement).value).toBe('');
    expect(localStorage.getItem('goose.loop.lastGoal')).toBeNull();
    // Start cannot run an empty goal, so the leak could not silently arm a loop either.
    expect(screen.getByTestId('loop-start')).toBeDisabled();
  });

  it("the session's own goal still wins over any local draft", async () => {
    localStorage.setItem('goose.loop.lastGoal.s1', 'a draft I typed once');
    mockGetItem.mockResolvedValue({ grind: 'the goal the loop is actually running' });
    renderToggle(false);

    fireEvent.click(screen.getByText('Open loop menu'));
    const box = await screen.findByTestId('loop-goal');
    expect((box as HTMLTextAreaElement).value).toBe('the goal the loop is actually running');
  });
});
