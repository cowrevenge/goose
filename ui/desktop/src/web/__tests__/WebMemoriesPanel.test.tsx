/**
 * Settings > Memories, the two behaviours that make the page trustworthy.
 *
 * The panel is where a staff member sees what goose sends with every message about them. The two things that
 * must never break, and which the server is the other half of:
 *  - a save the server REFUSED (over the cap) leaves their typed text in the box, because the server also
 *    promise 'nothing was saved' - losing the text while claiming it was not saved is the worst pair;
 *  - a file that is already full says so before they type (bytes against cap on the row), and the load path
 *    failing says so instead of showing an empty page that looks like 'no memories'.
 *
 * jsdom has no fetch, so fetch is stubbed per test with the shape /api/memories actually returns.
 */
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { WebMemoriesPanel, sessionFromHash } from '../WebMemoriesPanel';
import { IntlTestWrapper } from '../../i18n/test-utils';

const ROWS = [
  {
    scope: 'user',
    path: 'staff01/memories/user.md',
    bytes: 40,
    cap: 8192,
    full: false,
    text: '- drives a white Hilux',
    exists: true,
  },
  {
    scope: 'chat',
    path: 'staff01/memories/chats/20261220-aa.md',
    bytes: 4096,
    cap: 4096,
    full: true,
    text: '- task: rotate the cert',
    exists: true,
  },
  {
    scope: 'rules',
    path: 'staff01/memories/memory_rules.md',
    bytes: 800,
    cap: 4096,
    full: false,
    text: '# when to write',
    exists: true,
  },
];

function mockFetch(routes: { get?: unknown; post?: { ok: boolean; body: unknown } }) {
  const calls: { url: string; init?: RequestInit }[] = [];
  globalThis.fetch = vi.fn(async (url: string, init?: RequestInit) => {
    calls.push({ url, init });
    const status = String(url).includes('/api/memories')
      ? String(init?.method || 'GET') === 'POST'
        ? 'POST'
        : 'GET'
      : 'GET';
    const payload = status === 'POST' ? routes.post?.body : routes.get;
    const ok = status === 'POST' ? (routes.post?.ok ?? true) : true;
    return {
      ok,
      status: ok ? 200 : 413,
      json: async () => payload,
    } as Response;
  }) as unknown as typeof fetch;
  return calls;
}

const renderPanel = () =>
  render(<WebMemoriesPanel sessionId="20261220-aa" />, { wrapper: IntlTestWrapper });

describe('web memories panel', () => {
  beforeEach(() => vi.clearAllMocks());

  it('lists every scope with its bytes against the servers cap', async () => {
    mockFetch({ get: { memories: ROWS, autocapture: true } });
    renderPanel();
    await waitFor(() => expect(screen.getByTestId('web-memories-row-user')).toBeTruthy());
    expect(screen.getByTestId('web-memories-row-chat')).toBeTruthy();
    expect(screen.getByTestId('web-memories-bytes-user').textContent).toContain('40 / 8192');
    // the full one must be VISIBLY full before they type, not after
    expect(screen.getByTestId('web-memories-bytes-chat').getAttribute('data-full')).toBe('true');
    expect(screen.getByTestId('web-memories-bytes-chat').textContent).toContain('full');
  });

  it('asks for the chat its own scope by name', async () => {
    const calls = mockFetch({ get: { memories: ROWS, autocapture: true } });
    renderPanel();
    await waitFor(() => expect(screen.getByTestId('web-memories-panel')).toBeTruthy());
    expect(calls.some((c) => String(c.url).includes('session=20261220-aa'))).toBe(true);
  });

  it('keeps what was typed when the server refuses an over-cap save', async () => {
    mockFetch({
      get: { memories: ROWS, autocapture: true },
      post: {
        ok: false,
        body: {
          error:
            'that memory is 9000 bytes and the user file holds 8192 - shorten it. Nothing was saved.',
        },
      },
    });
    renderPanel();
    await waitFor(() => expect(screen.getByTestId('web-memories-text-user')).toBeTruthy());
    const box = screen.getByTestId('web-memories-text-user') as HTMLTextAreaElement;
    await userEvent.clear(box);
    await userEvent.type(box, 'a very long new memory about the person indeed');
    await userEvent.click(screen.getByTestId('web-memories-save-user'));
    await waitFor(() => expect(screen.getByTestId('web-memories-error-user')).toBeTruthy());
    expect(screen.getByTestId('web-memories-error-user').textContent).toContain('8192');
    // the claim: nothing was saved, so the text is still there
    expect(box.value).toContain('very long new memory');
    expect(screen.queryByTestId('web-memories-saved-user')).toBeNull();
  });

  it('says saved, and posts the scope it edited', async () => {
    const calls = mockFetch({
      get: { memories: ROWS, autocapture: true },
      post: { ok: true, body: { saved: 12, cap: 8192, scope: 'user' } },
    });
    renderPanel();
    await waitFor(() => expect(screen.getByTestId('web-memories-text-rules')).toBeTruthy());
    const box = screen.getByTestId('web-memories-text-rules') as HTMLTextAreaElement;
    await userEvent.clear(box);
    await userEvent.type(box, '# when to write: never on sundays');
    await userEvent.click(screen.getByTestId('web-memories-save-rules'));
    await waitFor(() => expect(screen.getByTestId('web-memories-saved-rules')).toBeTruthy());
    const post = calls.find((c) => String(c.init?.method) === 'POST');
    expect(post).toBeTruthy();
    const body = JSON.parse(String((post?.init as RequestInit)?.body));
    expect(body.scope).toBe('rules');
    expect(body.content).toContain('never on sundays');
    expect(body.session).toBe('20261220-aa');
  });

  it('tells the truth when the load itself fails, instead of an empty page', async () => {
    const badFetch = vi.fn(
      async () => ({ ok: false, status: 500, json: async () => ({}) }) as Response
    );
    globalThis.fetch = badFetch as unknown as typeof fetch;
    renderPanel();
    await waitFor(() => expect(screen.getByTestId('web-memories-load-error')).toBeTruthy());
    expect(screen.getByTestId('web-memories-load-error').textContent).toContain('500');
  });

  it('says whether the automatic note is on, because that is a promise staff can check', async () => {
    mockFetch({ get: { memories: ROWS, autocapture: false } });
    renderPanel();
    await waitFor(() => expect(screen.getByTestId('web-memories-autocapture')).toBeTruthy());
    expect(screen.getByTestId('web-memories-autocapture').textContent).toMatch(/switched off/i);
  });

  it('finds the chat from the hash when nobody passes one', () => {
    expect(sessionFromHash('#/pair?resumeSessionId=20261220_38')).toBe('20261220_38');
    expect(sessionFromHash('#/pair')).toBe('');
    expect(sessionFromHash('')).toBe('');
    expect(sessionFromHash('#/pair?resumeSessionId=a%2Fb')).toBe('a/b');
  });
});
