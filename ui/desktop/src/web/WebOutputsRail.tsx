/**
 * Web only: the 'Outputs' rail, matching the reference he sent (Claude's artifacts panel).
 *
 * Two surfaces, two jobs, and this is the one that was missing:
 *   - WebFilesPanel  = a whole-window OVERLAY for 'all my files / this chat's files', opened by a button.
 *   - this file      = a docked RIGHT COLUMN that is part of the layout, always showing the files this
 *                      CHAT produced, and it collapses to an edge strip so the chat keeps its width.
 * He, 19 Dec: 'we want the bottom summary of produced files in that run, and a right side collapse of all
 * files in the chat. rolling.' The reference screenshot shows exactly that: an `Outputs` header with rows
 * (`Testymctest` / `TXT`) docked right, not floating over the answer.
 *
 * Why docked instead of another overlay: an overlay covers the answer and the composer, and it is what put
 * the Team button into a stacking fight. A column takes layout space, so nothing has to be painted over
 * anything, and the buttons can simply sit left of it (his 'do not cover the admin button').
 *
 * One source of truth: the same `GET /api/files?session=<id>` the overlay uses and the backend already
 * scopes to this chat's folder. No new endpoint, so no second answer to disagree with the first.
 */
import { useCallback, useEffect, useMemo, useState } from 'react';
import { useIntl } from 'react-intl';
import { FileText, Download, PanelRightClose, PanelRightOpen, RefreshCw, X } from 'lucide-react';
import { WEB } from './webFlags';
import { attachedOnly, producedOnly } from './webOutputFiles';

type FileRow = {
  name: string;
  path?: string;
  size?: number;
  modified?: number;
  kind?: string;
  uploaded?: boolean;
};

const i18n = {
  outputs: { id: 'web.outputs.title', defaultMessage: 'Outputs' },
  produced: { id: 'web.outputs.produced', defaultMessage: 'Produced' },
  attached: { id: 'web.outputs.attached', defaultMessage: 'Attached' },
  empty: { id: 'web.outputs.empty', defaultMessage: 'No files yet in this chat' },
  emptyHint: {
    id: 'web.outputs.emptyHint',
    defaultMessage: 'Files the agent writes with a relative path land here',
  },
  collapse: { id: 'web.outputs.collapse', defaultMessage: 'Collapse outputs' },
  expand: { id: 'web.outputs.expand', defaultMessage: 'Show outputs' },
  refresh: { id: 'web.outputs.refresh', defaultMessage: 'Refresh outputs' },
  remove: { id: 'web.outputs.remove', defaultMessage: 'Delete file' },
  removeConfirm: {
    id: 'web.outputs.removeConfirm',
    defaultMessage: 'Delete this file from the chat? This cannot be undone.',
  },
  removeFailed: { id: 'web.outputs.removeFailed', defaultMessage: 'could not delete' },
};

function fmtBytes(n: number): string {
  const units = ['B', 'KB', 'MB', 'GB'];
  let v = n;
  let i = 0;
  while (v >= 1024 && i < units.length - 1) {
    v /= 1024;
    i += 1;
  }
  return `${v >= 10 || i === 0 ? Math.round(v) : v.toFixed(1)} ${units[i]}`;
}

function extOf(name: string): string {
  const m = /\.([A-Za-z0-9]{1,5})$/.exec(name || '');
  return m ? m[1].toUpperCase() : '';
}

function downloadHref(sessionId: string | undefined, f: FileRow): string {
  const q = new URLSearchParams();
  if (sessionId) q.set('session', sessionId);
  q.set('path', f.path || f.name);
  return `/api/files/download?${q.toString()}`;
}

export default function WebOutputsRail({ sessionId }: { sessionId?: string }) {
  const intl = useIntl();
  const [files, setFiles] = useState<FileRow[]>([]);
  const [open, setOpen] = useState(true);
  const [busy, setBusy] = useState(false);
  // Telemetry for the control. 'The rail is empty' has three different causes - the fetch 401ed, it threw,
  // or the backend really has nothing for this chat - and a control cannot tell them apart from the DOM
  // alone. I spent a cycle guessing; these attributes end that.
  const [lastStatus, setLastStatus] = useState<number>(0);
  const [lastError, setLastError] = useState<string>('');
  // Delete is destructive, so it is confirmed IN the row rather than by a native dialog: the first click
  // asks, the second removes. A native window.confirm is invisible to jsdom (and to a control), which is
  // how a 'has a confirm' claim can be true in a screenshot and false in code.
  const [confirmPath, setConfirmPath] = useState<string | null>(null);
  const [deletingPath, setDeletingPath] = useState<string | null>(null);
  const [failedPath, setFailedPath] = useState<string | null>(null);

  const removeFile = useCallback(
    async (f: FileRow) => {
      const ref = f.path || f.name;
      if (!ref) return;
      setDeletingPath(ref);
      setFailedPath(null);
      try {
        const q = new URLSearchParams();
        if (sessionId) q.set('session', sessionId);
        q.set('path', ref);
        const res = await fetch(`/api/files?${q.toString()}`, {
          method: 'DELETE',
          credentials: 'same-origin',
        });
        if (!res.ok) {
          setFailedPath(ref);
          return;
        }
        // Drop it locally AND announce it, so the transcript's per-turn cards and the overlay refresh rather
        // than showing a file that is gone.
        setFiles((prev) => prev.filter((x) => (x.path || x.name) !== ref));
        window.dispatchEvent(new CustomEvent('cow:files-changed'));
      } catch {
        setFailedPath(ref);
      } finally {
        setDeletingPath(null);
        setConfirmPath(null);
      }
    },
    [sessionId]
  );

  // Remember the operator's choice per chat window (not per chat): collapsing is a layout preference, and
  // a staff member who put it away should not have it spring back on every new message.
  const load = useCallback(async () => {
    if (!WEB.filePanel || !sessionId) return;
    setBusy(true);
    try {
      const res = await fetch(`/api/files?session=${encodeURIComponent(sessionId)}`, {
        credentials: 'same-origin',
      });
      setLastStatus(res.status);
      if (!res.ok) return;
      const data = await res.json();
      // Keep the raw rows: the rail now shows BOTH kinds, split into Produced and Attached, because he asked
      // for that split ('you can split the right side panel Procuded. half way down Attached'). What the
      // backend labels `uploaded` decides the half a row lands in - the rail is a folder view, so an
      // attachment belongs here even though it must never appear in the transcript's 'this run produced'.
      setFiles(Array.isArray(data?.files) ? data.files : []);
    } catch (e) {
      setLastStatus(0);
      setLastError(String((e as Error)?.message || e).slice(0, 80));
      /* keep the last list; a refresh failure must not empty the rail */
    } finally {
      setBusy(false);
    }
  }, [sessionId]);

  useEffect(() => {
    void load();
    if (!open || !sessionId) return;
    // 8s, not 15s: 'what did this run produce' is asked immediately after the run, and a half-minute lag
    // reads as 'it never shows the file'. The list is one scoped GET, so the cost is a stat walk of a
    // single chat folder.
    const timer = window.setInterval(() => void load(), 8000);
    const onChanged = () => void load();
    window.addEventListener('cow:files-changed', onChanged);
    document.addEventListener('visibilitychange', onChanged);
    return () => {
      window.clearInterval(timer);
      window.removeEventListener('cow:files-changed', onChanged);
      document.removeEventListener('visibilitychange', onChanged);
    };
  }, [load, open, sessionId]);

  // A new turn's files should appear without a reload: the composer announces uploads, and a finished turn
  // is not announced anywhere today, so poll while the chat is visible (cheap: one scoped list).
  const produced = useMemo(() => producedOnly(files).slice(0, 50), [files]);
  const attached = useMemo(() => attachedOnly(files).slice(0, 50), [files]);

  // Publish the rail's width once, so the buttons that must sit LEFT of it (Chat files, Team) can share a
  // single source of truth instead of hardcoding a pixel offset each. Without this the two systems drift
  // apart the moment the rail is collapsed: the Chat-files button lives inside the chat column (so it moves
  // with the rail) while the Team button is mounted at the window root (so it would not).
  useEffect(() => {
    const root = document.documentElement;
    const w = WEB.filePanel && open ? '260px' : '0px';
    root.style.setProperty('--web-outputs-w', w);
    return () => {
      root.style.removeProperty('--web-outputs-w');
    };
  }, [open]);

  // One half of the rail. 'Produced' is what the agent wrote; 'Attached' is what the human uploaded. They
  // live in the same folder on the box (the folder is the session cwd), so the split is the backend's
  // `uploaded` label, not a guess from the filename.
  const renderSection = (testId: string, label: string, list: FileRow[]) => {
    if (list.length === 0) return null;
    return (
      <section data-testid={`web-outputs-section-${testId}`} className="mb-2">
        <h3 className="px-2 py-1 text-[10px] font-medium uppercase tracking-wide text-muted-foreground">
          {label} <span className="opacity-70">{list.length}</span>
        </h3>
        <ul className="flex flex-col gap-1">
          {list.map((f) => {
            const ref = f.path || f.name;
            const asking = confirmPath === ref;
            const rowBusy = deletingPath === ref;
            return (
              <li key={`${ref}:${f.name}`} data-testid={`web-outputs-row-${f.name}`}>
                <div className="group flex items-center gap-2 rounded-md border border-transparent px-2 py-1.5 hover:border-border/60 hover:bg-muted/50">
                  <FileText className="h-4 w-4 flex-shrink-0 text-muted-foreground" />
                  <a
                    href={downloadHref(sessionId, f)}
                    download={f.name}
                    title={f.path || f.name}
                    className="min-w-0 flex-1 truncate text-xs hover:underline"
                  >
                    {f.name}
                  </a>
                  <span className="flex-shrink-0 text-[10px] uppercase text-muted-foreground">
                    {extOf(f.name)}
                  </span>
                  <Download className="h-3.5 w-3.5 flex-shrink-0 opacity-0 transition-opacity group-hover:opacity-100" />
                  <button
                    type="button"
                    data-testid={`web-outputs-delete-${f.name}`}
                    title={
                      asking
                        ? intl.formatMessage(i18n.removeConfirm)
                        : intl.formatMessage(i18n.remove)
                    }
                    aria-label={
                      asking
                        ? intl.formatMessage(i18n.removeConfirm)
                        : intl.formatMessage(i18n.remove)
                    }
                    disabled={rowBusy}
                    onClick={() => {
                      if (!asking) {
                        setConfirmPath(ref);
                        setFailedPath(null);
                        return;
                      }
                      void removeFile(f);
                    }}
                    className={
                      'flex flex-shrink-0 items-center gap-1 rounded px-1 py-0.5 text-[10px] transition-colors hover:bg-destructive/15 hover:text-destructive ' +
                      (asking ? 'bg-destructive/15 text-destructive' : 'text-muted-foreground')
                    }
                  >
                    {rowBusy ? (
                      <span className="opacity-70">…</span>
                    ) : asking ? (
                      <span>{intl.formatMessage(i18n.remove)}?</span>
                    ) : (
                      <X className="h-3.5 w-3.5" />
                    )}
                  </button>
                </div>
                {asking ? (
                  <div className="mx-2 mt-1 flex items-center gap-2 rounded-md border border-destructive/40 bg-destructive/10 px-2 py-1 text-[11px]">
                    <span className="min-w-0 flex-1 truncate" title={f.path || f.name}>
                      {intl.formatMessage(i18n.removeConfirm)}
                    </span>
                    <button
                      type="button"
                      data-testid={`web-outputs-cancel-${f.name}`}
                      onClick={() => setConfirmPath(null)}
                      className="rounded px-1.5 py-0.5 text-[10px] text-muted-foreground hover:bg-muted/60"
                    >
                      {intl.formatMessage({ id: 'web.outputs.cancel', defaultMessage: 'Cancel' })}
                    </button>
                  </div>
                ) : null}
                {failedPath === ref ? (
                  <p className="mx-2 mt-1 text-[11px] text-destructive">
                    {intl.formatMessage(i18n.removeFailed)}
                  </p>
                ) : null}
              </li>
            );
          })}
        </ul>
      </section>
    );
  };

  if (!WEB.filePanel) return null;

  if (!open) {
    return (
      <button
        type="button"
        data-testid="web-outputs-expand"
        title={intl.formatMessage(i18n.expand)}
        aria-label={intl.formatMessage(i18n.expand)}
        onClick={() => setOpen(true)}
        className="absolute right-0 top-1/2 z-30 flex -translate-y-1/2 flex-col items-center gap-1 rounded-l-md border border-r-0 border-border/60 bg-background/85 px-1.5 py-2 text-muted-foreground backdrop-blur transition-colors hover:bg-muted/70 hover:text-foreground"
      >
        <PanelRightOpen className="h-4 w-4" />
        <span className="text-[10px] leading-none">{files.length}</span>
      </button>
    );
  }

  return (
    <aside
      data-testid="web-outputs-rail"
      // Which chat this rail is answering. The tab strip keeps several BaseChat surfaces mounted, so a
      // control that sees an empty rail has to be able to tell 'the rail is asking about another chat'
      // from 'the backend has nothing'. Without it I spent a cycle guessing exactly that.
      data-session={sessionId ?? ''}
      data-file-count={files.length}
      data-last-status={lastStatus}
      data-last-error={lastError}
      className="flex h-full w-[260px] max-w-[45vw] flex-shrink-0 flex-col border-l border-border/60 bg-background/60"
    >
      <header className="flex items-center gap-2 border-b border-border/60 px-3 py-2">
        <h2 className="flex-1 truncate text-sm font-medium">{intl.formatMessage(i18n.outputs)}</h2>
        <span className="text-[11px] text-muted-foreground">{files.length}</span>
        <button
          type="button"
          title={intl.formatMessage(i18n.refresh)}
          aria-label={intl.formatMessage(i18n.refresh)}
          data-testid="web-outputs-refresh"
          onClick={() => void load()}
          className="rounded-md p-1 text-muted-foreground hover:bg-muted/60"
        >
          <RefreshCw className={`h-3.5 w-3.5 ${busy ? 'animate-spin' : ''}`} />
        </button>
        <button
          type="button"
          title={intl.formatMessage(i18n.collapse)}
          aria-label={intl.formatMessage(i18n.collapse)}
          data-testid="web-outputs-collapse"
          onClick={() => setOpen(false)}
          className="rounded-md p-1 text-muted-foreground hover:bg-muted/60"
        >
          <PanelRightClose className="h-3.5 w-3.5" />
        </button>
      </header>

      <div className="flex-1 overflow-y-auto px-2 py-2">
        {files.length === 0 ? (
          <div className="px-2 py-6 text-center text-xs text-muted-foreground">
            <p>{intl.formatMessage(i18n.empty)}</p>
            <p className="mt-1 opacity-70">{intl.formatMessage(i18n.emptyHint)}</p>
          </div>
        ) : (
          <>
            {renderSection('produced', intl.formatMessage(i18n.produced), produced)}
            {renderSection('attached', intl.formatMessage(i18n.attached), attached)}
          </>
        )}
      </div>

      {files.length > 0 ? (
        <footer className="border-t border-border/60 px-3 py-1.5 text-[11px] text-muted-foreground">
          {files.length} file{files.length === 1 ? '' : 's'} ·{' '}
          {fmtBytes(files.reduce((n, f) => n + (Number(f.size) || 0), 0))} in this chat ·{' '}
          {produced.length} produced, {attached.length} attached
        </footer>
      ) : null}
    </aside>
  );
}
