import { useState } from 'react';
import { FileText, File as FileIcon, X } from 'lucide-react';
import type { AttachmentKind } from './attachments';

export interface AttachmentRowItem {
  id: string;
  kind: AttachmentKind;
  label: string;
  thumbnail?: string;
  isLoading?: boolean;
  error?: string;
  /** Short note under the name: "412 lines", "PDF". */
  detail?: string;
  /** A text attachment's content, shown when its chip is clicked. */
  content?: string;
  path?: string;
}

interface AttachmentRowProps {
  items: AttachmentRowItem[];
  onRemove: (id: string) => void;
  removeLabel: string;
}

function RemoveButton({ onClick, label }: { onClick: () => void; label: string }) {
  return (
    <button
      type="button"
      onClick={(e) => {
        e.stopPropagation();
        onClick();
      }}
      aria-label={label}
      title={label}
      className="flex-shrink-0 rounded-full p-0.5 text-text-secondary hover:bg-background-primary hover:text-text-primary focus:outline-none focus-visible:ring-2 focus-visible:ring-blue-400"
    >
      <X className="h-3.5 w-3.5" />
    </button>
  );
}

/** Every attachment of the message being written, above the input. The same ones are chips in the text. */
export default function AttachmentRow({ items, onRemove, removeLabel }: AttachmentRowProps) {
  const [openId, setOpenId] = useState<string | null>(null);
  if (items.length === 0) return null;
  const open = items.find((i) => i.id === openId && i.content != null);

  return (
    <div className="border-b border-border-primary pb-2 mb-1" data-testid="attachment-row">
      <div className="flex flex-wrap gap-2 px-3 pt-1">
        {items.map((item) => {
          if (item.error) {
            return (
              <div
                key={item.id}
                className="flex items-center gap-2 rounded-lg border border-red-500/60 bg-red-500/10 px-2.5 py-1.5 text-xs text-red-400 max-w-[320px]"
                title={item.error}
              >
                <span className="truncate">
                  {item.label ? `${item.label}: ` : ''}
                  {item.error}
                </span>
                <RemoveButton onClick={() => onRemove(item.id)} label={removeLabel} />
              </div>
            );
          }
          if (item.kind === 'image') {
            return (
              <div
                key={item.id}
                className="group flex items-center gap-2 rounded-lg border border-border-primary bg-background-secondary py-1 pl-1 pr-1.5"
                title={item.path || item.label}
              >
                <div className="relative h-9 w-9 overflow-hidden rounded-md bg-background-primary">
                  {item.thumbnail && (
                    <img
                      src={item.thumbnail}
                      alt={item.label}
                      className="h-full w-full object-cover"
                    />
                  )}
                  {item.isLoading && (
                    <div className="absolute inset-0 flex items-center justify-center">
                      <div className="h-4 w-4 animate-spin rounded-full border-2 border-text-secondary border-t-transparent" />
                    </div>
                  )}
                </div>
                <span className="max-w-[160px] truncate text-xs text-text-primary">
                  {item.label}
                </span>
                <RemoveButton onClick={() => onRemove(item.id)} label={removeLabel} />
              </div>
            );
          }
          const isText = item.kind === 'text';
          const Icon = isText ? FileText : FileIcon;
          const clickable = item.content != null;
          return (
            <div
              key={item.id}
              role={clickable ? 'button' : undefined}
              tabIndex={clickable ? 0 : undefined}
              onClick={clickable ? () => setOpenId(openId === item.id ? null : item.id) : undefined}
              onKeyDown={
                clickable
                  ? (e) => {
                      if (e.key === 'Enter' || e.key === ' ') {
                        e.preventDefault();
                        setOpenId(openId === item.id ? null : item.id);
                      }
                    }
                  : undefined
              }
              title={item.path || item.label}
              className={`flex items-center gap-2 rounded-lg border bg-background-secondary py-1.5 pl-2 pr-1.5 ${
                openId === item.id ? 'border-text-secondary' : 'border-border-primary'
              } ${clickable ? 'cursor-pointer hover:border-text-secondary' : ''}`}
            >
              <div className="flex h-7 w-7 flex-shrink-0 items-center justify-center rounded-md bg-background-primary text-text-secondary">
                {item.isLoading ? (
                  <div className="h-3.5 w-3.5 animate-spin rounded-full border-2 border-text-secondary border-t-transparent" />
                ) : (
                  <Icon className="h-4 w-4" />
                )}
              </div>
              <div className="min-w-0">
                <p className="max-w-[180px] truncate text-xs text-text-primary">{item.label}</p>
                {item.detail && <p className="text-[10px] text-text-secondary">{item.detail}</p>}
              </div>
              <RemoveButton onClick={() => onRemove(item.id)} label={removeLabel} />
            </div>
          );
        })}
      </div>
      {open && (
        <pre className="mx-3 mt-2 max-h-48 overflow-auto whitespace-pre-wrap break-words rounded-lg border border-border-primary bg-background-secondary p-2 text-xs text-text-primary">
          {open.content}
        </pre>
      )}
    </div>
  );
}
