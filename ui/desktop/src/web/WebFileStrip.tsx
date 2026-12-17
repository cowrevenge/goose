/**
 * Web build only: the files this user's chats put ON THE BOX, clickable to download.
 *
 * Staff asked for it directly: 'if chat makes something, the user should be able to click it and download
 * it.' The agent writes into its own working directory (the per-profile goose home on this server), which
 * the browser has never seen, so Desktop has nothing like this: it lists local paths. Here the backend
 * lists files inside this user's homes (GET /api/files, newest first) and serves them back as a download
 * (GET /api/files/download?path=...), and this strip turns each one into a link.
 *
 * It is deliberately small: a row of chips over the composer, collapsed to a toggle once there is more
 * than one file, so it never competes with the conversation.
 */
import { useCallback, useEffect, useRef, useState } from 'react';
import { defineMessages, useIntl } from '../i18n';
import { WEB } from './webFlags';

const i18n = defineMessages({
  filesTitle: {
    id: 'webFileStrip.filesTitle',
    defaultMessage: 'Files from this chat',
  },
  filesMore: {
    id: 'webFileStrip.filesMore',
    defaultMessage: 'Show {count} more',
  },
  noFiles: {
    id: 'webFileStrip.noFiles',
    defaultMessage: 'No files yet',
  },
});

interface BoxFile {
  name: string;
  path: string;
  root: string;
  dir: string;
  size: number;
  modified: number;
  kind: 'image' | 'text' | 'file';
}

function human(n: number): string {
  if (n < 1024) return `${n} B`;
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(1)} KB`;
  return `${(n / 1048576).toFixed(1)} MB`;
}

const SHOWN = 6;
const POLL_MS = 20000;

export function WebFileStrip({ refreshKey }: { refreshKey?: string | number }) {
  const intl = useIntl();
  const [files, setFiles] = useState<BoxFile[]>([]);
  const [open, setOpen] = useState(false);
  const timer = useRef<number | undefined>(undefined);

  const load = useCallback(async () => {
    if (!WEB.fileStrip) return;
    try {
      const res = await fetch('/api/files', { credentials: 'same-origin' });
      if (!res.ok) return;
      const data = await res.json();
      setFiles(Array.isArray(data?.files) ? data.files : []);
    } catch {
      // the strip is an extra, never an error state: a failed poll just keeps the last list
    }
  }, []);

  useEffect(() => {
    if (!WEB.fileStrip) return;
    void load();
    timer.current = window.setInterval(() => void load(), POLL_MS);
    const onVisible = () => {
      if (document.visibilityState === 'visible') void load();
    };
    document.addEventListener('visibilitychange', onVisible);
    window.addEventListener('focus', onVisible);
    return () => {
      if (timer.current) window.clearInterval(timer.current);
      document.removeEventListener('visibilitychange', onVisible);
      window.removeEventListener('focus', onVisible);
    };
  }, [load]);

  // a finished turn is exactly when a new file may exist - do not wait for the poll
  useEffect(() => {
    if (refreshKey !== undefined) void load();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [refreshKey]);

  useEffect(() => {
    const handler = () => void load();
    window.addEventListener('cow:files-changed', handler);
    return () => window.removeEventListener('cow:files-changed', handler);
  }, [load]);

  if (!WEB.fileStrip || files.length === 0) return null;
  const shown = open ? files : files.slice(0, SHOWN);
  return (
    <div
      data-testid="web-file-strip"
      className="mx-4 mb-1 flex flex-wrap items-center gap-1.5 text-xs"
    >
      <span className="text-muted-foreground">
        {intl.formatMessage(i18n.filesTitle)} ({files.length})
      </span>
      {shown.map((f) => (
        <a
          key={`${f.root}:${f.path}`}
          data-testid="web-file-chip"
          href={`/api/files/download?path=${encodeURIComponent(f.path)}`}
          download={f.name}
          title={`${f.dir === '.' ? f.root : f.root + '/' + f.dir} - ${human(f.size)}`}
          className="inline-flex max-w-[260px] items-center gap-1 rounded-full border border-border/60 bg-muted/40 px-2 py-0.5 hover:bg-muted"
        >
          <span aria-hidden="true">{f.kind === 'image' ? '\u{1F5BC}' : '\u{1F4C4}'}</span>
          <span className="truncate">{f.name}</span>
          <span className="text-muted-foreground">{human(f.size)}</span>
        </a>
      ))}
      {!open && files.length > SHOWN ? (
        <button
          type="button"
          data-testid="web-file-more"
          className="text-muted-foreground underline"
          onClick={() => setOpen(true)}
        >
          {intl.formatMessage(i18n.filesMore, { count: files.length - SHOWN })}
        </button>
      ) : null}
    </div>
  );
}

export default WebFileStrip;
