/**
 * The bottom 'this run produced' strip: the two things that make it trustworthy.
 *
 *   - it only lists files at/after the turn boundary. Calling every existing file 'from this run' is the
 *     lie this component could tell, and it is the whole reason `since` is a prop instead of a guess;
 *   - with nothing to report it renders NOTHING - an empty titled box is what teaches people to ignore a
 *     summary. Also: the download link carries the session, so a file is fetched from THIS chat's folder.
 */
import { render, screen, waitFor, cleanup } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { IntlProvider } from 'react-intl';

(globalThis as Record<string, unknown>).__GOOSE_WEB__ = true;
const { default: WebTurnOutputs } = await import('../WebTurnOutputs');

const NOW = 1_700_000_000;

const stub = (files: Array<{ name: string; path?: string; modified: number }>) =>
  vi.fn(async (url: string) => {
    (globalThis as Record<string, unknown>).__lastUrl = url;
    return { ok: true, json: async () => ({ files }) };
  });

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  delete (globalThis as Record<string, unknown>).__lastUrl;
});

const renderIt = (sessionId?: string, since?: number) =>
  render(
    <IntlProvider locale='en' messages={{}}>
      <WebTurnOutputs sessionId={sessionId} since={since} />
    </IntlProvider>,
  );

describe('WebTurnOutputs', () => {
  it('lists files written at or after the turn boundary', async () => {
    vi.stubGlobal('fetch', stub([
      { name: 'thisrun.txt', path: '/c/thisrun.txt', modified: NOW + 5 },
      { name: 'older.txt', path: '/c/older.txt', modified: NOW - 500 },
    ]));
    renderIt('c1', NOW);
    await waitFor(() => expect(screen.getByText('thisrun.txt')).toBeInTheDocument());
    expect(screen.queryByText('older.txt')).not.toBeInTheDocument();
    expect(screen.getByText(/This run produced/i)).toBeInTheDocument();
    const link = screen.getByText('thisrun.txt').closest('a') as HTMLAnchorElement;
    expect(link.getAttribute('href')).toContain('session=c1');
    expect((globalThis as Record<string, unknown>).__lastUrl).toBe('/api/files?session=c1');
  });

  it('renders nothing when the turn produced no files', async () => {
    vi.stubGlobal('fetch', stub([{ name: 'older.txt', path: '/c/older.txt', modified: NOW - 900 }]));
    const { container } = renderIt('c1', NOW);
    await waitFor(() => expect((globalThis as Record<string, unknown>).__lastUrl).toBeTruthy());
    expect(container.querySelector('[data-testid="web-turn-outputs"]')).toBeNull();
  });

  it('asks nothing at all without a turn boundary', async () => {
    const f = stub([{ name: 'x.txt', path: '/c/x.txt', modified: NOW }]);
    vi.stubGlobal('fetch', f);
    renderIt('c1', undefined);
    await new Promise((r) => setTimeout(r, 30));
    expect(f).not.toHaveBeenCalled();
  });
});
