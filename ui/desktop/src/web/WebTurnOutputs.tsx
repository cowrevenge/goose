/**
 * Web only: the files ONE turn produced, rendered in the transcript under the answer that made them.
 *
 * He, 19 Dec: ''This run produced' <- this should be in the TEXT and not in the window. so that you can
 * scroll up and find out which text produced a file. AND click downloadable'. The first version sat in a
 * fixed strip above the composer, which answers 'what did the last run do' and nothing else: scroll up two
 * turns and it no longer describes what you are looking at. In the transcript it is attributed - MessageList
 * hands us this turn's own window (from the prompt that started it to the prompt that started the next one)
 * and we list only files written inside it.
 *
 * Two rules keep it trustworthy:
 *   - attachments the human uploaded are not output, even though the backend keeps them in this same folder
 *     (it is the session cwd), and
 *   - with nothing to report it renders NOTHING. An empty titled box is what teaches people to ignore a
 *     summary.
 * Same source as the rail and the overlay (`GET /api/files?session=`), so the three views cannot disagree.
 */
import { useCallback, useEffect, useMemo, useState } from 'react';
import { useIntl } from 'react-intl';
import { FileText } from 'lucide-react';
import { WEB } from './webFlags';
import { producedBetween, type OutputFileRow } from './webOutputFiles';

const i18n = {
  produced: { id: 'web.turnOutputs.title', defaultMessage: 'This run produced' },
};

function extOf(name: string): string {
  const m = /\.([A-Za-z0-9]{1,5})$/.exec(name || '');
  return m ? m[1].toUpperCase() : '';
}

function downloadHref(sessionId: string | undefined, f: OutputFileRow): string {
  const q = new URLSearchParams();
  if (sessionId) q.set('session', sessionId);
  q.set('path', f.path || f.name);
  return `/api/files/download?${q.toString()}`;
}

export default function WebTurnOutputs({
  sessionId,
  since,
  until,
}: {
  sessionId?: string;
  /** seconds since the epoch: the prompt that started this turn */
  since?: number;
  /** seconds since the epoch: the prompt that started the NEXT turn, or undefined if this is the newest */
  until?: number;
}) {
  const intl = useIntl();
  const [rows, setRows] = useState<OutputFileRow[]>([]);

  const load = useCallback(async () => {
    if (!WEB.filePanel || !sessionId || !since) return;
    try {
      const res = await fetch(`/api/files?session=${encodeURIComponent(sessionId)}`, {
        credentials: 'same-origin',
      });
      if (!res.ok) return;
      const data = await res.json();
      const all: OutputFileRow[] = Array.isArray(data?.files) ? data.files : [];
      setRows(producedBetween(all, since, until));
    } catch {
      /* a failed poll keeps the last summary; the rail still shows the truth */
    }
  }, [sessionId, since, until]);

  useEffect(() => {
    void load();
    if (!sessionId || !since) return;
    // Only the newest turn can still be growing, and that is the one with no upper bound. Polling every
    // turn's card on a chat with fifty of them would be fifty timers for a list that never changes again.
    const openEnded = until === undefined;
    const t = openEnded ? window.setInterval(() => void load(), 8000) : undefined;
    const onChanged = () => void load();
    window.addEventListener('cow:files-changed', onChanged);
    return () => {
      if (t !== undefined) window.clearInterval(t);
      window.removeEventListener('cow:files-changed', onChanged);
    };
  }, [load, sessionId, since, until]);

  const shown = useMemo(() => rows.slice(0, 8), [rows]);

  if (!WEB.filePanel || shown.length === 0) return null;

  return (
    <div
      data-testid="web-turn-outputs"
      data-since={since ?? ''}
      data-until={until ?? ''}
      className="mx-6 mb-3 mt-1 flex max-w-[900px] flex-wrap items-center gap-2 text-xs"
    >
      <span className="text-[11px] font-medium uppercase tracking-wide text-muted-foreground">
        {intl.formatMessage(i18n.produced)}
      </span>
      {shown.map((f) => (
        <a
          key={`${f.path || ''}:${f.name}`}
          data-testid={`web-turn-output-${f.name}`}
          href={downloadHref(sessionId, f)}
          download={f.name}
          title={f.path || f.name}
          className="flex items-center gap-1.5 rounded-md border border-border/60 bg-muted/30 px-2 py-1 hover:bg-muted/60"
        >
          <FileText className="h-3.5 w-3.5 text-muted-foreground" />
          <span className="max-w-[220px] truncate">{f.name}</span>
          <span className="text-[10px] uppercase text-muted-foreground">{extOf(f.name)}</span>
        </a>
      ))}
      {rows.length > shown.length ? (
        <span className="text-[11px] text-muted-foreground">
          +{rows.length - shown.length} more
        </span>
      ) : null}
    </div>
  );
}
