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
    <IntlProvider locale="en" messages={{}}>
      <WebOutputsRail sessionId={sessionId} />
    </IntlProvider>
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
      ])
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
    vi.stubGlobal(
      'fetch',
      vi.fn(async () => {
        if (fail) throw new Error('network');
        return {
          ok: true,
          json: async () => ({ files: [{ name: 'keep.txt', path: '/x/keep.txt', size: 3 }] }),
        };
      })
    );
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

  it('splits the rail into what the agent PRODUCED and what the human ATTACHED', async () => {
    // His screenshot: an Outputs rail of clean3.txt, clean3.txt, ascii_chickens.txt, testymctest.txt after
    // he ATTACHED clean3.txt, and 'you can split the right side panel Procuded. half way down Attached'.
    // The rail is a folder view, so both kinds belong here - but they must not be presented as one list,
    // because an Outputs list that names inputs is not an Outputs list.
    vi.stubGlobal(
      'fetch',
      fetchFiles([
        {
          name: 'clean3.txt',
          path: '/srv/homes/u/chats/c1/20261219-033401-clean3.txt',
          size: 700,
          uploaded: true,
        },
        { name: 'ascii_chickens.txt', path: '/srv/homes/u/chats/c1/ascii_chickens.txt', size: 900 },
        { name: 'testymctest.txt', path: '/srv/homes/u/chats/c1/testymctest.txt', size: 590 },
      ])
    );
    renderRail('c1');
    await waitFor(() => expect(screen.getByText('ascii_chickens.txt')).toBeInTheDocument());
    const producedSection = screen.getByTestId('web-outputs-section-produced');
    const attachedSection = screen.getByTestId('web-outputs-section-attached');
    expect(producedSection).toHaveTextContent('testymctest.txt');
    expect(producedSection).toHaveTextContent('ascii_chickens.txt');
    expect(producedSection).not.toHaveTextContent('clean3.txt');
    expect(attachedSection).toHaveTextContent('clean3.txt');
    // the per-run summary in the transcript is a different surface, and it must not see the attachment
    expect(screen.getByTestId('web-outputs-rail').getAttribute('data-file-count')).toBe('3');
    expect(screen.getByText(/2 produced, 1 attached/)).toBeInTheDocument();
  });

  it('deletes a file only after a confirm, and tells the server which chat it belongs to', async () => {
    const calls: Array<{ url: string; method?: string }> = [];
    // A mutable server: the rail refetches after a delete (it announces 'cow:files-changed' so the
    // transcript cards refresh too), so a stub that always returned the same list would re-add the file we
    // just deleted and the arm would fail on the component doing the right thing.
    let server: Array<Record<string, unknown>> = [
      { name: 'gone.txt', path: '/srv/homes/u/chats/c1/gone.txt', size: 10 },
    ];
    vi.stubGlobal(
      'fetch',
      vi.fn(async (url: string, init?: { method?: string }) => {
        calls.push({ url: String(url), method: init?.method });
        if (init?.method === 'DELETE') {
          server = [];
          return { ok: true, json: async () => ({ deleted: 'gone.txt', freed: 10 }) };
        }
        return { ok: true, json: async () => ({ files: server }) };
      })
    );
    renderRail('c1');
    await waitFor(() => expect(screen.getByText('gone.txt')).toBeInTheDocument());
    const del = screen.getByTestId('web-outputs-delete-gone.txt');
    fireEvent.click(del);
    // first click asks; nothing is destroyed yet
    expect(screen.getByTestId('web-outputs-cancel-gone.txt')).toBeInTheDocument();
    expect(calls.filter((c) => c.method === 'DELETE').length).toBe(0);
    fireEvent.click(screen.getByTestId('web-outputs-delete-gone.txt'));
    await waitFor(() => expect(calls.filter((c) => c.method === 'DELETE').length).toBe(1));
    const del_call = calls.find((c) => c.method === 'DELETE');
    expect(del_call?.url).toContain('/api/files?');
    expect(del_call?.url).toContain('session=c1');
    expect(del_call?.url).toContain(encodeURIComponent('/srv/homes/u/chats/c1/gone.txt'));
    await waitFor(() => expect(screen.queryByText('gone.txt')).not.toBeInTheDocument());
  });

  it('cancels a delete before it happens', async () => {
    const deletes: string[] = [];
    vi.stubGlobal(
      'fetch',
      vi.fn(async (url: string, init?: { method?: string }) => {
        if (init?.method === 'DELETE') {
          deletes.push(String(url));
          return { ok: true, json: async () => ({}) };
        }
        return {
          ok: true,
          json: async () => ({ files: [{ name: 'keep.txt', path: '/c/keep.txt', size: 2 }] }),
        };
      })
    );
    renderRail('c1');
    await waitFor(() => expect(screen.getByText('keep.txt')).toBeInTheDocument());
    fireEvent.click(screen.getByTestId('web-outputs-delete-keep.txt'));
    fireEvent.click(screen.getByTestId('web-outputs-cancel-keep.txt'));
    expect(screen.queryByTestId('web-outputs-cancel-keep.txt')).not.toBeInTheDocument();
    await new Promise((r) => setTimeout(r, 20));
    expect(deletes.length).toBe(0);
    expect(screen.getByText('keep.txt')).toBeInTheDocument();
  });
});
