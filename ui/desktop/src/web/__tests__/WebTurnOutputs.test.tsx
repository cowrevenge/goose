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

const stub = (
  files: Array<{ name: string; path?: string; modified: number; uploaded?: boolean }>
) =>
  vi.fn(async (url: string) => {
    (globalThis as Record<string, unknown>).__lastUrl = url;
    return { ok: true, json: async () => ({ files }) };
  });

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  delete (globalThis as Record<string, unknown>).__lastUrl;
});

const renderIt = (sessionId?: string, since?: number, until?: number) =>
  render(
    <IntlProvider locale="en" messages={{}}>
      <WebTurnOutputs sessionId={sessionId} since={since} until={until} />
    </IntlProvider>
  );

describe('WebTurnOutputs', () => {
  it('lists files written at or after the turn boundary', async () => {
    vi.stubGlobal(
      'fetch',
      stub([
        { name: 'thisrun.txt', path: '/c/thisrun.txt', modified: NOW + 5 },
        { name: 'older.txt', path: '/c/older.txt', modified: NOW - 500 },
      ])
    );
    renderIt('c1', NOW);
    await waitFor(() => expect(screen.getByText('thisrun.txt')).toBeInTheDocument());
    expect(screen.queryByText('older.txt')).not.toBeInTheDocument();
    expect(screen.getByText(/This run produced/i)).toBeInTheDocument();
    const link = screen.getByText('thisrun.txt').closest('a') as HTMLAnchorElement;
    expect(link.getAttribute('href')).toContain('session=c1');
    expect((globalThis as Record<string, unknown>).__lastUrl).toBe('/api/files?session=c1');
  });

  it('renders nothing when the turn produced no files', async () => {
    vi.stubGlobal(
      'fetch',
      stub([{ name: 'older.txt', path: '/c/older.txt', modified: NOW - 900 }])
    );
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

  it('does not claim a file that a LATER turn wrote (the upper bound is the next prompt)', async () => {
    // In the transcript every turn carries its own card, so attribution has to be exact: a file written
    // after the next user message belongs to that later turn, not to this one. Without the upper bound,
    // scrolling up would show the same file under every answer.
    vi.stubGlobal(
      'fetch',
      stub([
        { name: 'mine.txt', path: '/c/mine.txt', modified: NOW + 5 },
        { name: 'theirs.txt', path: '/c/theirs.txt', modified: NOW + 400 },
      ])
    );
    renderIt('c1', NOW, NOW + 200);
    await waitFor(() => expect(screen.getByText('mine.txt')).toBeInTheDocument());
    expect(screen.queryByText('theirs.txt')).not.toBeInTheDocument();
  });

  it('does not call an attachment something the run produced', async () => {
    // An uploaded file is written into the chat folder (the session cwd) with an mtime inside this turn, so
    // the turn-boundary test alone would happily present it as output. The backend's `uploaded` label is
    // what separates an input from a result, and the strip has to honour it.
    vi.stubGlobal(
      'fetch',
      stub([
        {
          name: 'clean3.txt',
          path: '/c/20261219-033401-clean3.txt',
          modified: NOW + 3,
          uploaded: true,
        },
        {
          name: 'clean3.txt',
          path: '/c/20261219-033405-clean3.txt',
          modified: NOW + 4,
          uploaded: true,
        },
        { name: 'ascii_chickens.txt', path: '/c/ascii_chickens.txt', modified: NOW + 6 },
      ])
    );
    const { container } = renderIt('c1', NOW);
    await waitFor(() => expect(screen.getByText('ascii_chickens.txt')).toBeInTheDocument());
    expect(screen.queryByText('clean3.txt')).not.toBeInTheDocument();
    expect(container.querySelectorAll('[data-testid^="web-turn-output-"]').length).toBe(1);
  });
});
