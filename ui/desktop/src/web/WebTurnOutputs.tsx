/**
 * Web only: the bottom summary of the files THIS RUN produced.
 *
 * He, 19 Dec: 'we want the bottom summary of produced files in that run, and a right side collapse of all
 * files in the chat. rolling.' - two different asks, and this is the first one: a compact strip at the
 * bottom of the conversation listing what the agent just wrote, next to the composer, so a staff member
 * can see and grab the output without opening anything. The reference he sent shows the same idea as cards
 * under the answer.
 *
 * What 'this run' means, said out loud rather than guessed: the file's own mtime has to be inside the
 * window since the last turn started. The turn boundary comes from the caller (it knows when it sent); we
 * never call a file 'from this run' because it happens to exist. If the window has no files the strip
 * renders NOTHING - an empty box with a confident title is how a UI teaches people to ignore it.
 *
 * Same source as the rail and the overlay (`GET /api/files?session=`), so the three views cannot disagree.
 */
import { useCallback, useEffect, useState } from 'react';
import { useIntl } from 'react-intl';
import { FileText } from 'lucide-react';
import { WEB } from './webFlags';
import { producedOnly } from './webOutputFiles';

type FileRow = { name: string; path?: string; size?: number; modified?: number };

const i18n = {
  produced: { id: 'web.turnOutputs.title', defaultMessage: 'This run produced' },
};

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

export default function WebTurnOutputs({
  sessionId,
  since,
}: {
  sessionId?: string;
  /** seconds since the epoch: only files modified at/after this count as 'this run' */
  since?: number;
}) {
  const intl = useIntl();
  const [rows, setRows] = useState<FileRow[]>([]);

  const load = useCallback(async () => {
    if (!WEB.filePanel || !sessionId || !since) return;
    try {
      const res = await fetch(`/api/files?session=${encodeURIComponent(sessionId)}`, {
        credentials: 'same-origin',
      });
      if (!res.ok) return;
      const data = await res.json();
      const all: FileRow[] = Array.isArray(data?.files) ? data.files : [];
      // Attachments the human uploaded are not 'what this run produced' even though they sit in the same
      // folder, and two uploads of the same filename must not show as the same output twice.
      setRows(producedOnly(all).filter((f) => Number(f.modified || 0) >= since));
    } catch {
      /* a failed poll keeps the last summary; the rail and the overlay still show the truth */
    }
  }, [sessionId, since]);

  useEffect(() => {
    void load();
    if (!sessionId || !since) return;
    const t = window.setInterval(() => void load(), 8000);
    const onChanged = () => void load();
    window.addEventListener('cow:files-changed', onChanged);
    return () => {
      window.clearInterval(t);
      window.removeEventListener('cow:files-changed', onChanged);
    };
  }, [load, sessionId, since]);

  if (!WEB.filePanel || rows.length === 0) return null;

  return (
    <div
      data-testid='web-turn-outputs'
      className='mx-auto mb-2 flex max-w-[900px] flex-wrap items-center gap-2 rounded-lg border border-border/60 bg-muted/30 px-3 py-2'
    >
      <span className='text-[11px] font-medium uppercase tracking-wide text-muted-foreground'>
        {intl.formatMessage(i18n.produced)}
      </span>
      {rows.slice(0, 8).map((f) => (
        <a
          key={`${f.path || ''}:${f.name}`}
          data-testid={`web-turn-output-${f.name}`}
          href={downloadHref(sessionId, f)}
          download={f.name}
          className='flex items-center gap-1.5 rounded-md border border-border/60 bg-background/70 px-2 py-1 text-xs hover:bg-muted/60'
        >
          <FileText className='h-3.5 w-3.5 text-muted-foreground' />
          <span className='max-w-[220px] truncate'>{f.name}</span>
          <span className='text-[10px] uppercase text-muted-foreground'>{extOf(f.name)}</span>
        </a>
      ))}
      {rows.length > 8 ? (
        <span className='text-[11px] text-muted-foreground'>+{rows.length - 8} more</span>
      ) : null}
    </div>
  );
}
