/**
 * The docked Outputs rail: what it renders, and what it must never do.
 *
 * The claim he made (19 Dec, with a reference screenshot) is that the files a chat produced are listed on
 * the RIGHT and can be collapsed, and that the Team button must not be covered. In jsdom there is no
 * stacking, so the arms here are the parts that CAN fail offline:
 *   - it fetches the CHAT-SCOPED list (a user-wide /api/files would show another chat's work),
 *   - every file becomes a row with its name, its extension, and a download link that carries the session,
 *   - collapsing removes the rail and leaves an expand control that brings it back,
 *   - a failed refresh keeps the last list rather than showing an empty rail (an empty rail reads as
 *     'the agent produced nothing', which is a lie the UI must not tell).
 */
import { render, screen, waitFor, fireEvent, cleanup } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { IntlProvider } from 'react-intl';

// WEB.filePanel is computed at IMPORT time from globalThis.__GOOSE_WEB__, so the flag has to be set before
// the component is loaded - hence the dynamic import below. Without this the rail returns null in jsdom and
// every test here would pass while proving nothing (an arm that cannot fail).
(globalThis as Record<string, unknown>).__GOOSE_WEB__ = true;
const { default: WebOutputsRail } = await import('../WebOutputsRail');

const fetchFiles = (files: unknown) =>
  vi.fn(async (url: string) => ({
    ok: true,
    json: async () => {
      (globalThis as Record<string, unknown>).__lastUrl = url;
      return { files };
    },
  }));

const renderRail = (sessionId?: string) =>
  render(
    <IntlProvider locale='en' messages={{}}>
      <WebOutputsRail sessionId={sessionId} />
    </IntlProvider>,
  );

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  delete (globalThis as Record<string, unknown>).__lastUrl;
});

describe('WebOutputsRail', () => {
  it('lists the files this chat produced, with a per-file download', async () => {
    vi.stubGlobal(
      'fetch',
      fetchFiles([
        { name: 'testymctest.txt', path: '/srv/homes/staff01/chats/c1/testymctest.txt', size: 590 },
        { name: 'notes.md', path: '/srv/homes/staff01/chats/c1/notes.md', size: 40 },
      ]),
    );
    renderRail('c1');
    await waitFor(() => expect(screen.getByText('testymctest.txt')).toBeInTheDocument());
    expect(screen.getByText('notes.md')).toBeInTheDocument();
    expect(screen.getByText('TXT')).toBeInTheDocument();
    expect(screen.getByText('MD')).toBeInTheDocument();
    const link = screen.getByText('testymctest.txt').closest('a') as HTMLAnchorElement;
    expect(link.getAttribute('href')).toContain('session=c1');
    expect(link.getAttribute('href')).toContain('testymctest.txt');
    // the summary line he asked for: how many, and how big
    expect(screen.getByText(/2 files/)).toBeInTheDocument();
    expect((globalThis as Record<string, unknown>).__lastUrl).toBe('/api/files?session=c1');
  });

  it('asks for the chat-scoped list, never the user-wide one', async () => {
    vi.stubGlobal('fetch', fetchFiles([{ name: 'a.txt', path: '/x/a.txt', size: 1 }]));
    renderRail('chat-42');
    await waitFor(() => expect(screen.getByText('a.txt')).toBeInTheDocument());
    expect((globalThis as Record<string, unknown>).__lastUrl).toBe('/api/files?session=chat-42');
  });

  it('collapses to an edge strip and expands again', async () => {
    vi.stubGlobal('fetch', fetchFiles([{ name: 'b.txt', path: '/x/b.txt', size: 1 }]));
    renderRail('c1');
    await waitFor(() => expect(screen.getByText('b.txt')).toBeInTheDocument());
    fireEvent.click(screen.getByTestId('web-outputs-collapse'));
    expect(screen.queryByTestId('web-outputs-rail')).not.toBeInTheDocument();
    fireEvent.click(screen.getByTestId('web-outputs-expand'));
    expect(await screen.findByText('b.txt')).toBeInTheDocument();
  });

  it('keeps the last list when a refresh fails, instead of showing an empty rail', async () => {
    let fail = false;
    vi.stubGlobal('fetch', vi.fn(async () => {
      if (fail) throw new Error('network');
      return { ok: true, json: async () => ({ files: [{ name: 'keep.txt', path: '/x/keep.txt', size: 3 }] }) };
    }));
    renderRail('c1');
    await waitFor(() => expect(screen.getByText('keep.txt')).toBeInTheDocument());
    fail = true;
    fireEvent.click(screen.getByTestId('web-outputs-refresh'));
    await waitFor(() => expect(screen.getByTestId('web-outputs-refresh')).toBeInTheDocument());
    expect(screen.getByText('keep.txt')).toBeInTheDocument();
  });

  it('says there are no files yet when the chat really has none', async () => {
    vi.stubGlobal('fetch', fetchFiles([]));
    renderRail('c1');
    await waitFor(() => expect(screen.getByText(/No files yet in this chat/i)).toBeInTheDocument());
  });

  it('does not list attachments the human uploaded, nor the same name twice', async () => {
    // His screenshot: an 'Outputs' rail of clean3.txt, clean3.txt, ascii_chickens.txt, testymctest.txt after
    // he ATTACHED clean3.txt. The uploads live in this same folder because it is the session cwd, so the
    // backend labels them and the rail must drop them - an Outputs list naming inputs is not an Outputs list.
    vi.stubGlobal(
      'fetch',
      fetchFiles([
        { name: 'clean3.txt', path: '/srv/homes/u/chats/c1/20261219-033401-clean3.txt', size: 700, uploaded: true },
        { name: 'clean3.txt', path: '/srv/homes/u/chats/c1/20261219-033405-clean3.txt', size: 700, uploaded: true },
        { name: 'ascii_chickens.txt', path: '/srv/homes/u/chats/c1/ascii_chickens.txt', size: 900 },
        { name: 'testymctest.txt', path: '/srv/homes/u/chats/c1/testymctest.txt', size: 590 },
      ]),
    );
    renderRail('c1');
    await waitFor(() => expect(screen.getByText('ascii_chickens.txt')).toBeInTheDocument());
    expect(screen.queryByText('clean3.txt')).not.toBeInTheDocument();
    expect(screen.getByText(/2 files/)).toBeInTheDocument();
    expect(screen.getByTestId('web-outputs-rail').getAttribute('data-file-count')).toBe('2');
  });
});
