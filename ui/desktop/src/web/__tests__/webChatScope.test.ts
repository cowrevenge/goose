/**
 * A chat carries its model, so every per-chat surface must be re-read when the chat changes.
 *
 * Measured 20 Dec: the socket URL was already asked per chat and /api/profiles?session= answers per chat,
 * but nothing told the composer the chat had changed, so the bar kept showing the account's last pick. The
 * routing was right and the page disagreed with it - which is how a correct backend looks like a broken
 * switcher. These arms pin the ONE thing that was missing: a chat change has to invalidate the profile
 * context and announce itself.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

const invalidate = vi.fn();
vi.mock('../webContextLimit', () => ({
  invalidateWebProfileContext: () => invalidate(),
}));

import { webProfilesUrl } from '../preloadShim';
import {
  WEB_CHAT_CHANGED_EVENT,
  installWebChatScope,
  resetWebChatScopeForTests,
  syncWebChatScope,
} from '../webChatScope';

const setHash = (h: string) => {
  window.location.hash = h;
};

beforeEach(() => {
  resetWebChatScopeForTests();
  invalidate.mockClear();
  setHash('');
});

afterEach(() => {
  setHash('');
});

describe('webProfilesUrl', () => {
  it('asks for the profile list of the chat that is open', () => {
    setHash('#/pair?resumeSessionId=chatA');
    expect(webProfilesUrl()).toBe('/api/profiles?session=chatA');
  });

  it('asks plainly with no chat open', () => {
    setHash('#/');
    expect(webProfilesUrl()).toBe('/api/profiles');
  });
});

describe('web chat scope', () => {
  it('uses one event name everywhere (a string typed twice is a string that drifts)', () => {
    expect(WEB_CHAT_CHANGED_EVENT).toBe('cowweb:chat-changed');
  });

  it('announces a real chat change and drops the cached profile context', () => {
    setHash('#/pair?resumeSessionId=chatA');
    syncWebChatScope();                                   // establish the current chat
    invalidate.mockClear();

    const heard: string[] = [];
    const onChat = () => heard.push('chat');
    const onProfile = () => heard.push('profile');
    window.addEventListener(WEB_CHAT_CHANGED_EVENT, onChat);
    window.addEventListener('cowweb:profile-changed', onProfile);

    setHash('#/pair?resumeSessionId=chatB');
    const changed = syncWebChatScope();

    expect(changed).toBe(true);
    expect(invalidate).toHaveBeenCalledTimes(1);   // counter + thinking defaults re-read for chat B
    expect(heard).toEqual(['chat', 'profile']);    // composer and the chips are told

    window.removeEventListener(WEB_CHAT_CHANGED_EVENT, onChat);
    window.removeEventListener('cowweb:profile-changed', onProfile);
  });

  it('says nothing when the chat did not actually change', () => {
    // Without this, every hashchange inside a chat (a search param, a scroll-to-message route) refetches
    // the profile list and re-syncs the chips, and the app stamps on the wire as if the model had moved.
    setHash('#/pair?resumeSessionId=chatA');
    installWebChatScope();
    expect(syncWebChatScope()).toBe(false);
    expect(invalidate).not.toHaveBeenCalled();
  });

  it('is installed once and starts from the chat already on screen', () => {
    setHash('#/pair?resumeSessionId=chatA');
    installWebChatScope();
    installWebChatScope();                    // idempotent: no double listener
    expect(syncWebChatScope()).toBe(false);
    setHash('#/pair?resumeSessionId=chatC');
    expect(syncWebChatScope()).toBe(true);
  });
});
