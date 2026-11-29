import { useState } from 'react';
import { FileText, File as FileIcon } from 'lucide-react';
import { lineCount, type SentAttachment } from './attachments';

/** A sent message's text and file attachments, as chips under it. Images show as pictures already. */
export default function SentAttachments({ attachments }: { attachments: SentAttachment[] }) {
  const [openLabel, setOpenLabel] = useState<string | null>(null);
  const shown = attachments.filter((a) => a.kind !== 'image');
  if (shown.length === 0) return null;
  const open = shown.find((a) => a.label === openLabel && a.content != null);

  return (
    <div className="mt-2 flex flex-col items-end gap-2" data-testid="sent-attachments">
      <div className="flex flex-wrap justify-end gap-2">
        {shown.map((a) => {
          const clickable = a.content != null;
          const Icon = a.kind === 'text' ? FileText : FileIcon;
          const detail =
            a.kind === 'text' && a.content != null
              ? `${lineCount(a.content)} lines`
              : a.label.split('.').pop()?.toUpperCase();
          return (
            <button
              key={a.label}
              type="button"
              disabled={!clickable}
              onClick={() => setOpenLabel(openLabel === a.label ? null : a.label)}
              title={a.path || a.label}
              className={`flex items-center gap-2 rounded-lg border bg-background-secondary py-1.5 pl-2 pr-3 text-left ${
                openLabel === a.label ? 'border-text-secondary' : 'border-border-primary'
              } ${clickable ? 'cursor-pointer hover:border-text-secondary' : 'cursor-default'}`}
            >
              <span className="flex h-7 w-7 flex-shrink-0 items-center justify-center rounded-md bg-background-primary text-text-secondary">
                <Icon className="h-4 w-4" />
              </span>
              <span className="min-w-0">
                <span className="block max-w-[200px] truncate text-xs text-text-primary">
                  {a.label}
                </span>
                {detail && <span className="block text-[10px] text-text-secondary">{detail}</span>}
              </span>
            </button>
          );
        })}
      </div>
      {open && (
        <pre className="max-h-64 w-full overflow-auto whitespace-pre-wrap break-words rounded-lg border border-border-primary bg-background-secondary p-2 text-xs text-text-primary">
          {open.content}
        </pre>
      )}
    </div>
  );
}
