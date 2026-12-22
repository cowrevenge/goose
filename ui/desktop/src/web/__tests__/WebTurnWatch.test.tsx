/**
 * Arms for the banner that replaces the eternal spinner.
 *
 * The product promise is narrow and entirely user-visible: when the gateway denies a turn the page has been
 * claiming, the chat must show WHY instead of spinning. So the arms are (1) nothing renders when there is no
 * notice, (2) the reason and a way to get rid of it render for the chat on screen, and (3) a notice raised for
 * a DIFFERENT chat does not follow the person into the chat they are reading.
 */
import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen, fireEvent, cleanup, act } from '@testing-library/react';

const state: { session: string; notices: Map<string, { at: number; why: string }> } = {
  session: 'chatA',
  notices: new Map(),
};
let listeners: Array<() => void> = [];

vi.mock('../preloadShim', () => ({
  currentChatSessionId: () => state.session,
}));

vi.mock('../webOpenTurns', () => ({
  stalledTurnFor: (sid: string) => state.notices.get(sid),
  subscribeStalledTurns: (fn: () => void) => {
    listeners.push(fn);
    return () => {
      listeners = listeners.filter((f) => f !== fn);
    };
  },
  dismissStalledTurn: (sid: string) => {
    state.notices.delete(sid);
    listeners.forEach((f) => f());
  },
  reconcileStalledTurn: vi.fn(),
}));

import WebTurnWatch from '../WebTurnWatch';

function announce(sid: string, why: string): void {
  state.notices.set(sid, { at: Date.now(), why });
  // React 19 does not flush a state update raised outside act() - without this the component re-renders
  // after the assertion has already run and the arm reads 'no banner' on a banner that is coming.
  act(() => {
    listeners.forEach((f) => f());
  });
}

describe('WebTurnWatch (the reason instead of the spinner)', () => {
  beforeEach(() => {
    cleanup();
    state.session = 'chatA';
    state.notices.clear();
    listeners = [];
  });

  it('renders nothing when the chat has no notice', () => {
    render(React.createElement(WebTurnWatch));
    expect(screen.queryByTestId('web-turn-watch')).toBeNull();
  });

  it('shows the reason and a way to dismiss it', () => {
    render(React.createElement(WebTurnWatch));
    announce('chatA', 'goose stopped answering this turn');
    const bar = screen.getByTestId('web-turn-watch');
    expect(bar.getAttribute('role')).toBe('alert');
    expect(screen.getByTestId('web-turn-watch-why').textContent).toMatch(/stopped answering/);
    fireEvent.click(screen.getByTestId('web-turn-watch-dismiss'));
    expect(screen.queryByTestId('web-turn-watch')).toBeNull();
  });

  it("does not follow the person into another chat's notice", () => {
    announce('chatB', 'a notice raised for a chat nobody is reading');
    render(React.createElement(WebTurnWatch));
    expect(screen.queryByTestId('web-turn-watch')).toBeNull();
  });

  it('picks up the notice for the chat after a hash change', () => {
    render(React.createElement(WebTurnWatch));
    announce('chatB', 'now the chat on screen');
    state.session = 'chatB';
    act(() => {
      window.dispatchEvent(new Event('hashchange'));
    });
    expect(screen.getByTestId('web-turn-watch-why').textContent).toMatch(/now the chat on screen/);
  });
});
