/**
 * Arms for the shared thinking-level memory and the push.
 *
 * There was NO test on this path, which is how the chip could show 'Off' while the gateway forwarded
 * enable_thinking=true effort=high (thinking-stamped FAIL, prove_desktop 20 Dec): the component pushed from
 * inside sync() and swallowed the rejection with `.catch(() => applied.delete(...))`, so nothing anywhere
 * could see that the worker never took the level. The arms that matter here are the failure one and the
 * retry-after-failure one - a push that fails and is then deduped as if it succeeded is how a UI lies.
 */
import { beforeEach, describe, expect, it, vi } from 'vitest';

const setEffort = vi.fn();
let activeProfile: { name: string; effortDefault?: string } | null = null;

vi.mock('../../acp/providers', () => ({
  acpSetSessionThinkingEffort: (sessionId: string, effort: string) => setEffort(sessionId, effort),
}));

vi.mock('../webContextLimit', () => ({
  webActiveProfile: async () => activeProfile,
}));

import {
  ensureWebSessionThinking,
  remember,
  remembered,
  resetWebThinkingForTests,
  levelForActiveProfile,
  STORE_KEY,
  LEGACY_STORE_KEY,
} from '../webThinkingLevel';

describe('web thinking level', () => {
  beforeEach(() => {
    setEffort.mockReset();
    setEffort.mockResolvedValue(undefined);
    resetWebThinkingForTests();
    globalThis.localStorage?.clear();
    activeProfile = { name: 'Fast', effortDefault: 'high' };
  });

  it('remembers per PROFILE, not globally (three models, three answers)', () => {
    remember('Fast', 'high');
    remember('Flash', 'off');
    expect(remembered()).toEqual({ Fast: 'high', Flash: 'off' });
  });

  it('the store is NAMED, and the old placeholder key is moved rather than copied', () => {
    // Asserted by STRUCTURE, not by spelling: a terminal renders a value assigned to a *KEY* variable masked,
    // and pasting that rendering back is how the placeholder got committed here.
    expect(STORE_KEY.split('.')).toEqual(['goose', 'web', 'thinkingLevel']);
    expect(LEGACY_STORE_KEY).not.toBe(STORE_KEY);
    expect(Array.from(LEGACY_STORE_KEY).every((c) => c === String.fromCharCode(42))).toBe(true);
    localStorage.clear();
    localStorage.setItem(LEGACY_STORE_KEY, JSON.stringify({ Flash: 'high' }));
    expect(remembered()).toEqual({ Flash: 'high' });                       // honoured, not lost
    expect(localStorage.getItem(LEGACY_STORE_KEY)).toBeNull();             // moved, not copied
    remember('Deep', 'low');
    expect(JSON.parse(String(localStorage.getItem(STORE_KEY))))
      .toEqual({ Flash: 'high', Deep: 'low' });                            // merged, not overwritten
    localStorage.clear();
  });

  it('a corrupt store is an empty store, not a crash on mount', () => {
    globalThis.localStorage?.setItem('cowweb.thinking', '{not json');
    expect(remembered()).toEqual({});
  });

  it('the persons pick beats the profile default', async () => {
    remember('Fast', 'low');
    expect(await levelForActiveProfile()).toBe('low');
  });

  it('with no pick, the profiles.yaml default is shown', async () => {
    expect(await levelForActiveProfile()).toBe('high');
  });

  it('an unusable stored value falls back to the profiles.yaml default (not a crash, not a lie)', async () => {
    // 'ultra' is not a level goose has. Silently honouring it would show a chip the worker never accepts,
    // which is the bug this whole file exists to stop; falling back to the profile default is the honest pick.
    globalThis.localStorage?.setItem('cowweb.thinking', JSON.stringify({ Fast: 'ultra' }));
    expect(await levelForActiveProfile()).toBe('high');
  });

  it('no active profile means off, and does not throw on mount', async () => {
    activeProfile = null;
    expect(await levelForActiveProfile()).toBe('off');
  });

  it('pushes the level the screen shows, to the session about to run', async () => {
    const out = await ensureWebSessionThinking('sess-1');
    expect(setEffort).toHaveBeenCalledWith('sess-1', 'high');
    expect(out).toContain('session thinking=high');
  });

  it('does not spam the worker for a session it already told', async () => {
    await ensureWebSessionThinking('sess-dup');
    const again = await ensureWebSessionThinking('sess-dup');
    expect(setEffort).toHaveBeenCalledTimes(1);
    expect(again).toContain('already high');
  });

  it('a FORCED push re-tells a session it already told (the chip clicks through the dedupe)', async () => {
    await ensureWebSessionThinking('sess-force');
    const out = await ensureWebSessionThinking('sess-force', { force: true });
    expect(setEffort).toHaveBeenCalledTimes(2);
    expect(setEffort).toHaveBeenLastCalledWith('sess-force', 'high');
    expect(out).toContain('(forced)');
  });

  it('and force does not invent a level: it sends what the screen shows', async () => {
    remember('Fast', 'off');                     // the person chose Off; the profile default is high
    const out = await ensureWebSessionThinking('sess-force2', { force: true });
    expect(setEffort).toHaveBeenCalledWith('sess-force2', 'off');
    expect(out).toContain('session thinking=off');
  });

  it('a FAILED push is REPORTED, not swallowed (the bug that let the chip lie)', async () => {
    setEffort.mockRejectedValue(new Error('provider has no effort option'));
    const out = await ensureWebSessionThinking('sess-bad');
    expect(out).toContain('thinking push failed');
    expect(out).toContain('provider has no effort option');
  });

  it('after a failure, the next turn TRIES AGAIN (a failed push must not count as applied)', async () => {
    setEffort.mockRejectedValueOnce(new Error('boom'));
    await ensureWebSessionThinking('sess-retry');
    setEffort.mockResolvedValue(undefined);
    const out = await ensureWebSessionThinking('sess-retry');
    expect(out).toContain('session thinking=high');
    expect(setEffort).toHaveBeenCalledTimes(2);
  });

  it('a changed pick re-pushes to the SAME session (dedupe is per level, not per session)', async () => {
    await ensureWebSessionThinking('sess-change');
    remember('Fast', 'medium');
    const out = await ensureWebSessionThinking('sess-change');
    expect(out).toContain('session thinking=medium');
    expect(setEffort).toHaveBeenLastCalledWith('sess-change', 'medium');
  });

  it('with no session there is nothing to tell, and that is said out loud', async () => {
    const out = await ensureWebSessionThinking('');
    expect(setEffort).not.toHaveBeenCalled();
    expect(out).toContain('no session');
  });
});
