/**
 * The socket URL is asked PER CHAT.
 *
 * Measured regression (20 Dec): a chat created on Deep had its next prompt served by the Fast worker, and
 * goose answered 'The model qwen3.8-27b does not exist' at Fast's host. The gateway routes by the profile in
 * the socket URL, and the shim used to ask /api/acp-info ONCE and cache it for the whole tab - so whatever
 * the user last clicked (or whatever the default was after a restart) decided every chat's worker.
 *
 * These arms are the two things that can silently be wrong: the session id must actually reach the server,
 * and the cache must key on it (a cache that ignores the key is how the second tab inherits the first tab's
 * model).
 */
import { afterEach, describe, expect, it, vi } from 'vitest';
import { buildElectronShim } from '../preloadShim';
import { currentChatSessionId } from '../preloadShim';

const setHash = (h: string) => {
  window.location.hash = h;
};

afterEach(() => {
  vi.unstubAllGlobals();
  setHash('');
  // The cache is deliberately module-level (that is what keeps it from refetching on every render), so a
  // test must clear it - otherwise the next test reads the previous one's answer and passes without a fetch.
  (buildElectronShim().__resetAcpConnectionInfo as () => void)();
});


describe('per-chat acp-info', () => {
  it('reads the session out of the route', () => {
    setHash('#/pair?resumeSessionId=20261220_77');
    expect(currentChatSessionId()).toBe('20261220_77');
  });

  it('asks for the profile that belongs to THIS chat', async () => {
    const urls: string[] = [];
    vi.stubGlobal(
      'fetch',
      vi.fn(async (u: string) => {
        urls.push(String(u));
        return { ok: true, json: async () => ({ acpUrl: 'ws://gw/acp?profile=Deep' }) };
      }),
    );
    setHash('#/pair?resumeSessionId=chatA');
    const shim = buildElectronShim();
    const get = shim.getAcpConnectionInfo as () => Promise<{ acpUrl: string }>;
    await get();
    expect(urls[0]).toContain('/api/acp-info');
    expect(urls[0]).toContain('session=chatA');
  });

  it("re-asks when the chat changes, instead of handing chat B chat A's worker", async () => {
    const urls: string[] = [];
    vi.stubGlobal(
      'fetch',
      vi.fn(async (u: string) => {
        urls.push(String(u));
        const profile = urls.length === 1 ? 'Deep' : 'Fast';
        return { ok: true, json: async () => ({ acpUrl: `ws://gw/acp?profile=${profile}` }) };
      }),
    );
    const shim = buildElectronShim();
    const get = shim.getAcpConnectionInfo as () => Promise<{ acpUrl: string; profile?: string }>;

    setHash('#/pair?resumeSessionId=chatA');
    const first = await get();
    const againA = await get();
    expect(againA).toBe(first);              // cached for the same chat (no stampede on every render)

    setHash('#/pair?resumeSessionId=chatB');
    const b = await get();
    expect(b).not.toBe(first);               // a different chat must not inherit the first one's socket
    expect(urls.length).toBe(2);
    expect(urls[1]).toContain('session=chatB');
  });

  it('asks plainly when no chat is open', async () => {
    const urls: string[] = [];
    vi.stubGlobal(
      'fetch',
      vi.fn(async (u: string) => {
        urls.push(String(u));
        return { ok: true, json: async () => ({ acpUrl: 'ws://gw/acp?profile=Fast' }) };
      }),
    );
    setHash('#/');
    const shim = buildElectronShim();
    await (shim.getAcpConnectionInfo as () => Promise<unknown>)();
    expect(urls[0]).not.toContain('session=');
  });
});
