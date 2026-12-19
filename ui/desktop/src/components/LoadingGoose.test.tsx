/**
 * The spinner has to admit when it has been waiting too long.
 *
 * Measured (20 Dec, staff surface): Deep answers with `reasoning_content` and no `content`, so a turn can
 * sit in Thinking/Streaming with nothing to show. Staff saw an animation and could not tell 'still thinking'
 * from 'dead' - so the requirement is a sentence that names the wait and says what to do. These arms pin the
 * two ways that sentence can be wrong: it must not appear while the model is merely slow-but-talking (a
 * progress message exists), and it must not fire on states where WE are the ones holding the turn.
 */
import { act, render, screen } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { ChatState } from '../types/chatState';
import { IntlTestWrapper } from '../i18n/test-utils';
import LoadingGoose from './LoadingGoose';

const renderIt = (props: Parameters<typeof LoadingGoose>[0]) =>
  render(<LoadingGoose {...props} />, { wrapper: IntlTestWrapper });

const line = () => screen.getByTestId('loading-indicator');

beforeEach(() => {
  vi.useFakeTimers();
});

afterEach(() => {
  vi.useRealTimers();
});

const advance = (seconds: number) =>
  act(() => {
    vi.advanceTimersByTime(seconds * 1000);
  });

describe('LoadingGoose stall sentence', () => {
  it('is quiet while the model is still inside the patience window', () => {
    renderIt({ chatState: ChatState.Thinking });
    advance(10);
    expect(line().getAttribute('data-stalled')).toBe('false');
    expect(line().textContent).toContain('thinking');
  });

  it('says so, with the elapsed time, once the wait is long', () => {
    renderIt({ chatState: ChatState.Streaming, stallAfterSeconds: 45 });
    advance(46);
    expect(line().getAttribute('data-stalled')).toBe('true');
    expect(Number(line().getAttribute('data-elapsed-seconds'))).toBeGreaterThanOrEqual(46);
    // the two things the person needs: how long, and that Stop then send is the way out
    expect(line().textContent).toMatch(/no answer yet/i);
    expect(line().textContent).toMatch(/46s/);
    expect(line().textContent).toMatch(/Press Stop/i);
  });

  it('counts minutes for a long wait instead of a bare 130', () => {
    renderIt({ chatState: ChatState.Thinking, stallAfterSeconds: 45 });
    advance(130);
    expect(line().textContent).toMatch(/2m 10s/);
  });

  it('does not restart the clock when the turn flickers between thinking and streaming', () => {
    // Chunks flip the state as they arrive. A stall timer that resets on every change never fires, and
    // 'it never stalls' is exactly the bug this component exists to fix.
    const { rerender } = render(
      <LoadingGoose chatState={ChatState.Thinking} stallAfterSeconds={45} />,
      { wrapper: IntlTestWrapper },
    );
    advance(20);
    rerender(<LoadingGoose chatState={ChatState.Streaming} stallAfterSeconds={45} />);
    advance(20);
    expect(line().getAttribute('data-stalled')).toBe('false');
    rerender(<LoadingGoose chatState={ChatState.Thinking} stallAfterSeconds={45} />);
    advance(10);
    expect(line().getAttribute('data-stalled')).toBe('true');
    expect(Number(line().getAttribute('data-elapsed-seconds'))).toBeGreaterThanOrEqual(50);
  });

  it('stays out of the way when there IS progress to show', () => {
    renderIt({ chatState: ChatState.Streaming, message: 'reading /etc/hosts', stallAfterSeconds: 5 });
    advance(30);
    expect(line().getAttribute('data-stalled')).toBe('false');
    expect(line().textContent).toContain('reading /etc/hosts');
  });

  it('does not blame the model when goose itself is the one holding the turn', () => {
    // WaitingForUserInput is an approval prompt: 'no answer yet, press Stop' would be nonsense there.
    renderIt({ chatState: ChatState.WaitingForUserInput, stallAfterSeconds: 5 });
    advance(30);
    expect(line().getAttribute('data-stalled')).toBe('false');
    expect(line().textContent).not.toMatch(/no answer yet/i);
  });
});
