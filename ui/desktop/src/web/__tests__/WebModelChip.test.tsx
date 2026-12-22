/**
 * Switching the model inside a chat must move THAT chat and bring it with you.
 *
 * Two claims, both measured failures from 20 Dec:
 *  - the click has to say WHICH chat it belongs to, or the server moves the person's default and every
 *    other chat follows it (the 404 Shane screenshotted: a Deep chat served by the Fast worker);
 *  - after the socket re-dials for the new profile, the chat you were reading must be re-attached, not
 *    abandoned (the arm measured the next prompt landing in a NEW chat).
 */
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { IntlTestWrapper } from '../../i18n/test-utils';
import { WebModelChip } from '../WebModelChip';

const restoreSession = vi.fn(async (_sid: string) => undefined);
const reconnect = vi.fn();

vi.mock('../../acp/chatSessionController', () => ({
  acpChatSessionController: {
    restoreSession: (sid: string) => restoreSession(sid),
  },
}));

vi.mock('../../acp/acpConnection', () => ({
  reconnectAcpAfterSystemResume: () => reconnect(),
}));

const PROFILE_ROWS = [
  { name: 'Fast', label: 'sg.gs/qwen4-35b-a3b', active: true, available: true },
  { name: 'Deep', label: 'sg.gs/qwen3.8-27b', active: false, available: true },
];

function stubFetch(captured: { url: string; body: string }[]) {
  vi.stubGlobal(
    'fetch',
    vi.fn(async (u: string, init?: RequestInit) => {
      const url = String(u);
      if (url.startsWith('/api/profiles')) {
        captured.push({ url, body: '' });
        return { ok: true, json: async () => ({ profiles: PROFILE_ROWS, default: 'Fast' }) };
      }
      captured.push({ url, body: String(init?.body ?? '') });
      return { ok: true, text: async () => '', json: async () => ({}) };
    })
  );
}

beforeEach(() => {
  vi.unstubAllGlobals();
  restoreSession.mockClear();
  reconnect.mockClear();
  window.location.hash = '';
});

describe('WebModelChip', () => {
  it('tells the server WHICH chat the click belongs to, and re-attaches that chat', async () => {
    const user = userEvent.setup();
    const captured: { url: string; body: string }[] = [];
    stubFetch(captured);
    window.location.hash = '#/pair?resumeSessionId=chatA';
    render(<WebModelChip />, { wrapper: IntlTestWrapper });

    // the per-chat ask is what makes the bar describe this chat, not the account
    await waitFor(() =>
      expect(captured.some((c) => c.url.includes('/api/profiles?session=chatA'))).toBe(true)
    );

    await user.click(screen.getByTestId('web-model-chip'));
    await user.click(await screen.findByTestId('web-model-Deep'));

    await waitFor(() => expect(captured.some((c) => c.url === '/api/profile')).toBe(true));
    const post = captured.find((c) => c.url === '/api/profile');
    expect(post?.body).toContain('"profile":"Deep"');
    expect(post?.body).toContain('"session":"chatA"');
    // the socket must re-dial AND the chat must come with it
    expect(reconnect).toHaveBeenCalled();
    await waitFor(() => expect(restoreSession).toHaveBeenCalledWith('chatA'));
  });

  it('does not re-attach a chat that is not open', async () => {
    const user = userEvent.setup();
    const captured: { url: string; body: string }[] = [];
    stubFetch(captured);
    window.location.hash = '#/';
    render(<WebModelChip />, { wrapper: IntlTestWrapper });

    await waitFor(() => expect(captured.some((c) => c.url === '/api/profiles')).toBe(true));
    await user.click(screen.getByTestId('web-model-chip'));
    await user.click(await screen.findByTestId('web-model-Deep'));
    await waitFor(() => expect(captured.some((c) => c.url === '/api/profile')).toBe(true));

    expect(restoreSession).not.toHaveBeenCalled();
    const post = captured.find((c) => c.url === '/api/profile');
    expect(post?.body).not.toContain('"session"'); // hub: the click is a preference, not a chat move
  });

  it('a failed re-attach does not throw at the person mid-read', async () => {
    const user = userEvent.setup();
    restoreSession.mockRejectedValueOnce(new Error('worker not ready'));
    const captured: { url: string; body: string }[] = [];
    stubFetch(captured);
    window.location.hash = '#/pair?resumeSessionId=chatB';
    render(<WebModelChip />, { wrapper: IntlTestWrapper });

    await waitFor(() => expect(captured.length).toBeGreaterThan(0));
    await user.click(screen.getByTestId('web-model-chip'));
    await user.click(await screen.findByTestId('web-model-Deep'));

    // the switch still completes (no unhandled rejection, the bar moved), and the chat is left on screen
    await waitFor(() => expect(restoreSession).toHaveBeenCalledWith('chatB'));
    expect(screen.getByTestId('web-model-chip')).toBeTruthy();
  });
});
