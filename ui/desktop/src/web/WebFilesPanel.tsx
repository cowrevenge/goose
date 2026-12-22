/**
 * Web build only: the files THIS CHAT put on the box, in a panel on the right - Claude's artifacts shape.
 *
 * Why it moved here. The first version was a strip above the composer reading GET /api/files for the whole
 * USER, and Shane's screenshot (2026-12-18 08:19) says exactly what was wrong with it: **'Files from this
 * chat (12)' ... 'there is only one file'** - twelve chips from every chat this person has ever had, over
 * the box where they are trying to send one file. So:
 *
 *  - the composer line is gone; the attachment row already names the file you are sending NOW;
 *  - this panel opens from a button at the TOP of the chat and lists only this chat's folder
 *    (GET /api/files?session=...), which the BACKEND owns - the browser never chooses a path, only the
 *    session id. His words: 'if it can already do per user, it should be able to have chat folders', and
 *    'the harness should take care of this'. It does: backend.chat_folder is the per-chat directory and it
 *    is also the session's cwd, so files the agent writes land in it.
 *  - 'All my files on this box' is still reachable, as an explicit choice at the bottom of the panel, not
 *    as the default thing in front of a staff member typing a message.
 */
import { useCallback, useEffect, useMemo, useState } from 'react';
import { defineMessages, useIntl } from '../i18n';
import { WEB } from './webFlags';
import { Button } from '../components/ui/button';
import {
  X,
  Download,
  FileText,
  Image as ImageIcon,
  File as FileIcon,
  FolderOpen,
} from 'lucide-react';

const i18n = defineMessages({
  title: { id: 'webFilesPanel.title', defaultMessage: 'Files from this chat' },
  titleAll: { id: 'webFilesPanel.titleAll', defaultMessage: 'All my files on this box' },
  empty: {
    id: 'webFilesPanel.empty',
    defaultMessage: 'Nothing written in this chat yet.',
  },
  emptyHint: {
    id: 'webFilesPanel.emptyHint',
    defaultMessage: 'Ask goose to save something and it will appear here.',
  },
  all: { id: 'webFilesPanel.all', defaultMessage: 'All my files on this box' },
  thisChat: { id: 'webFilesPanel.thisChat', defaultMessage: 'Only this chat' },
  close: { id: 'webFilesPanel.close', defaultMessage: 'Close files panel' },
  download: { id: 'webFilesPanel.download', defaultMessage: 'Download {name}' },
});

interface BoxFile {
  name: string;
  stored?: string;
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

function when(ts: number): string {
  try {
    return new Date(ts * 1000).toLocaleString();
  } catch {
    return '';
  }
}

function KindIcon({ kind }: { kind: BoxFile['kind'] }) {
  const cls = 'h-4 w-4 shrink-0 text-muted-foreground';
  if (kind === 'image') return <ImageIcon className={cls} />;
  if (kind === 'text') return <FileText className={cls} />;
  return <FileIcon className={cls} />;
}

export function WebFilesPanel({ sessionId }: { sessionId?: string }) {
  const intl = useIntl();
  const [open, setOpen] = useState(false);
  const [scope, setScope] = useState<'chat' | 'all'>('chat');
  const [files, setFiles] = useState<BoxFile[]>([]);
  const [failed, setFailed] = useState(false);

  // the header button owns the toggle; the panel keeps the state so opening it from the button cannot be
  // lost by a re-render of the conversation.
  //
  // The event MUST be filtered by session. The pair view keeps several chats mounted (measured: three sets
  // of web-files-toggle in the DOM), and a bare window event made EVERY mounted panel flip on ONE click -
  // so clicking 'Chat files' in chat A also opened chat B's panel, and with an even number of chats open
  // the browser control's own clicks closed them all and it reported an empty panel. That is not a test
  // problem: a staff member clicking one button must not reveal another conversation's files.
  useEffect(() => {
    const mine = (e: Event) => {
      const detail = (e as CustomEvent)?.detail as { sessionId?: string } | undefined;
      // no detail = a caller that means 'this panel' (there is only one of us), and an empty sessionId on
      // both sides also matches - but two different chats never match each other.
      if (!detail || typeof detail.sessionId === 'undefined') return !sessionId;
      return String(detail.sessionId) === String(sessionId ?? '');
    };
    const toggle = (e: Event) => {
      if (mine(e)) setOpen((v) => !v);
    };
    // Closing is permissive on purpose: a caller that says 'close the files panel' without naming a chat
    // means 'put these away', and hiding a panel reveals nothing. OPENING is the one that must be exact.
    const close = () => setOpen(false);
    window.addEventListener('cow:files-panel-toggle', toggle);
    window.addEventListener('cow:files-panel-close', close);
    return () => {
      window.removeEventListener('cow:files-panel-toggle', toggle);
      window.removeEventListener('cow:files-panel-close', close);
    };
  }, [sessionId]);

  const wantChat = scope === 'chat' && !!sessionId;
  const url = useMemo(
    () =>
      wantChat ? `/api/files?session=${encodeURIComponent(sessionId as string)}` : '/api/files',
    [wantChat, sessionId]
  );

  const load = useCallback(async () => {
    if (!WEB.filePanel || !open) return;
    try {
      const res = await fetch(url, { credentials: 'same-origin' });
      if (!res.ok) {
        setFailed(true);
        return;
      }
      const data = await res.json();
      setFiles(Array.isArray(data?.files) ? data.files : []);
      setFailed(false);
    } catch {
      setFailed(true);
    }
  }, [open, url]);

  useEffect(() => {
    void load();
    if (!open) return;
    const timer = window.setInterval(() => void load(), 15000);
    const onChanged = () => void load();
    window.addEventListener('cow:files-changed', onChanged);
    document.addEventListener('visibilitychange', onChanged);
    return () => {
      window.clearInterval(timer);
      window.removeEventListener('cow:files-changed', onChanged);
      document.removeEventListener('visibilitychange', onChanged);
    };
  }, [load, open]);

  if (!WEB.filePanel || !open) return null;
  return (
    <aside
      data-testid="web-files-panel"
      className="fixed right-0 top-0 z-40 flex h-full w-[340px] max-w-[90vw] flex-col border-l border-border/60 bg-background/95 shadow-xl backdrop-blur"
    >
      <header className="flex items-center gap-2 border-b border-border/60 px-3 py-2">
        <FolderOpen className="h-4 w-4 text-muted-foreground" />
        <h2 className="flex-1 truncate text-sm font-medium">
          {intl.formatMessage(wantChat ? i18n.title : i18n.titleAll)}
          <span className="ml-1 text-muted-foreground">({files.length})</span>
        </h2>
        <Button
          variant="ghost"
          size="sm"
          data-testid="web-files-close"
          aria-label={intl.formatMessage(i18n.close)}
          onClick={() => setOpen(false)}
        >
          <X className="h-4 w-4" />
        </Button>
      </header>

      <div className="flex-1 overflow-y-auto px-2 py-2">
        {files.length === 0 ? (
          <div className="px-2 py-6 text-center text-xs text-muted-foreground">
            <p>{intl.formatMessage(wantChat ? i18n.empty : i18n.titleAll)}</p>
            {wantChat ? (
              <p className="mt-1 opacity-70">{intl.formatMessage(i18n.emptyHint)}</p>
            ) : null}
            {failed ? (
              <p className="mt-2 opacity-70">the list did not load; it will retry</p>
            ) : null}
          </div>
        ) : (
          <ul className="flex flex-col gap-1">
            {files.map((f) => (
              <li key={`${f.root}:${f.path}`} data-testid={`web-files-row-${f.name}`}>
                <a
                  href={`/api/files/download?path=${encodeURIComponent(f.path)}`}
                  download={f.name}
                  title={`${f.dir === '.' ? f.root : `${f.root}/${f.dir}`} · ${when(f.modified)}`}
                  className="group flex items-center gap-2 rounded-md px-2 py-1.5 text-xs hover:bg-muted"
                >
                  <KindIcon kind={f.kind} />
                  <span className="min-w-0 flex-1 truncate">{f.name}</span>
                  <span className="shrink-0 text-muted-foreground">{human(f.size)}</span>
                  <Download
                    className="h-3.5 w-3.5 shrink-0 text-muted-foreground opacity-0 group-hover:opacity-100"
                    aria-label={intl.formatMessage(i18n.download, { name: f.name })}
                  />
                </a>
              </li>
            ))}
          </ul>
        )}
      </div>

      <footer className="border-t border-border/60 px-3 py-2 text-xs">
        <button
          type="button"
          data-testid="web-files-scope"
          className="text-muted-foreground underline underline-offset-2"
          onClick={() => setScope(wantChat || !sessionId ? 'all' : 'chat')}
        >
          {intl.formatMessage(scope === 'chat' ? i18n.all : i18n.thisChat)}
        </button>
      </footer>
    </aside>
  );
}

export default WebFilesPanel;
