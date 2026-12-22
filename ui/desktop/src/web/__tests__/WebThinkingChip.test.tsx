/**
 * The thinking chip must never show one level and send another.
 *
 * Measured on the box (prove_desktop, 'thinking-stamped', 22 Dec): the chip read 'Off' while the gateway
 * forwarded effort=high for the same chat. Two memories of one setting - the browser's per-profile pick and
 * the gateway's per (user, profile) - and the click that should have reconciled them was dropped by
 * `if (busy || next === level) return;`, because the label already said what the person clicked. A control
 * that ignores the click the person aimed at it is the same class of bug as the model switcher: the screen
 * lies and nothing anywhere can see it.
 *
 * These arms pin the three things that have to be true:
 *  - a deliberate click on the level ALREADY SHOWN still goes to the worker (a click is not a re-render);
 *  - a click on a different level goes to the worker (the ordinary path, so the first arm cannot pass because
 *    the push is simply broken in general);
 *  - when the worker refuses, the label goes back - the chip may not keep a level it failed to apply.
 */
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { IntlTestWrapper } from '../../i18n/test-utils';

const setEffort = vi.fn();
let activeProfile: { name: string; effortDefault?: string } | null = { name: 'Flash', effortDefault: 'off' };

vi.mock('../../acp/providers', () => ({
  acpSetSessionThinkingEffort: (sessionId: string, effort: string) => setEffort(sessionId, effort),
}));

vi.mock('../webContextLimit', () => ({
  webActiveProfile: async () => activeProfile,
}));

import { WebThinkingChip } from '../WebThinkingChip';
import { remember, remembered, resetWebThinkingForTests } from '../webThinkingLevel';

beforeEach(() => {
  setEffort.mockReset();
  setEffort.mockResolvedValue(undefined);
  resetWebThinkingForTests();
  globalThis.localStorage?.clear();
  activeProfile = { name: 'Flash', effortDefault: 'off' };
});

async function openMenu(user: ReturnType<typeof userEvent.setup>) {
  await user.click(screen.getByTestId('thinking-picker'));
}

describe('WebThinkingChip', () => {
  it('a deliberate click on the level ALREADY SHOWN still tells the worker (a click is not a re-render)',
    async () => {
      const user = userEvent.setup();
      // The person's remembered pick for Flash is Off and the profile default is Off, so the chip opens
      // reading 'Off' - and the gateway may still hold a High pick from another chat on this profile.
      remember('Flash', 'off');
      render(<WebThinkingChip sessionId='chatA' />, { wrapper: IntlTestWrapper });
      await waitFor(() => expect(screen.getByTestId('thinking-picker').textContent).toMatch(/Off/));
      setEffort.mockClear();                       // ignore the mount-time ensure

      await openMenu(user);
      await user.click(await screen.findByTestId('web-thinking-off'));

      // THE regression: before the fix this was 0 calls, because next === level returned early.
      await waitFor(() => expect(setEffort).toHaveBeenCalledWith('chatA', 'off'));
    });

  it('a click on a DIFFERENT level pushes it (so the arm above cannot pass by the push being broken)',
    async () => {
      const user = userEvent.setup();
      render(<WebThinkingChip sessionId='chatB' />, { wrapper: IntlTestWrapper });
      await waitFor(() => expect(screen.getByTestId('thinking-picker').textContent).toMatch(/Off/));
      setEffort.mockClear();

      await openMenu(user);
      await user.click(await screen.findByTestId('web-thinking-high'));

      await waitFor(() => expect(setEffort).toHaveBeenCalledWith('chatB', 'high'));
      expect(screen.getByTestId('thinking-picker').textContent).toMatch(/High/);
      // and the pick is remembered PER PROFILE, so another chat on Flash starts from High
      expect(rememberedFor('Flash')).toBe('high');
    });

  it('when the worker refuses, the label goes back - the chip keeps no level it could not apply', async () => {
    const user = userEvent.setup();
    render(<WebThinkingChip sessionId='chatC' />, { wrapper: IntlTestWrapper });
    await waitFor(() => expect(screen.getByTestId('thinking-picker').textContent).toMatch(/Off/));
    setEffort.mockClear();
    setEffort.mockRejectedValueOnce(new Error('provider has no effort option'));

    await openMenu(user);
    await user.click(await screen.findByTestId('web-thinking-high'));

    await waitFor(() => expect(setEffort).toHaveBeenCalledWith('chatC', 'high'));
    await waitFor(() => expect(screen.getByTestId('thinking-picker').textContent).toMatch(/Off/));
    // the title carries the reported failure (never a silent swallow), and the label is back to what the
    // worker actually has
    expect(screen.getByTestId('thinking-picker').getAttribute('title')).toContain('push failed');
  });
});

function rememberedFor(profile: string): string | undefined {
  // ask the module that owns the store rather than guessing its key (the key is its business, and a test
  // that duplicates a constant silently rots when the constant moves)
  try {
    return remembered()[profile];
  } catch {
    return undefined;
  }
}
