import { useLayoutEffect, useRef } from 'react';
import { findTokens, TOKEN_CLOSE, TOKEN_END, TOKEN_START } from './attachments';

interface ComposerChipLayerProps {
  text: string;
  textareaRef: React.RefObject<HTMLTextAreaElement | null>;
  /** The textarea's own padding and text classes, so every character lands where the textarea puts it. */
  className: string;
}

/**
 * Draws the composer's text behind the textarea with every attachment token as a chip. The textarea's text
 * is transparent while chips are shown, so this layer is what is seen; the caret and selection stay the
 * textarea's. The chip is styled with background and box-shadow only, which take no room: a chip is exactly
 * as wide as its token's characters, so wrapping matches the textarea's.
 */
export default function ComposerChipLayer({
  text,
  textareaRef,
  className,
}: ComposerChipLayerProps) {
  const layerRef = useRef<HTMLDivElement>(null);

  useLayoutEffect(() => {
    const textarea = textareaRef.current;
    const layer = layerRef.current;
    if (!textarea || !layer) return;
    const sync = () => {
      layer.scrollTop = textarea.scrollTop;
    };
    sync();
    textarea.addEventListener('scroll', sync);
    return () => textarea.removeEventListener('scroll', sync);
  }, [text, textareaRef]);

  const parts: React.ReactNode[] = [];
  let at = 0;
  for (const token of findTokens(text)) {
    if (token.start > at) parts.push(text.slice(at, token.start));
    const inner = text.slice(token.start + 1, token.end - 1);
    const closeAt = inner.lastIndexOf(TOKEN_CLOSE);
    parts.push(
      <span
        key={token.start}
        data-chip={token.label}
        className="rounded-md bg-background-tertiary text-text-primary shadow-[0_0_0_1px_var(--color-border-primary)]"
      >
        {TOKEN_START}
        {inner.slice(0, closeAt)}
        <span data-chip-x={token.label} className="text-text-secondary">
          {TOKEN_CLOSE}
        </span>
        {TOKEN_END}
      </span>
    );
    at = token.end;
  }
  if (at < text.length) parts.push(text.slice(at));
  // a trailing newline needs a character after it to take up its line, as it does in the textarea
  parts.push('​');

  return (
    <div
      ref={layerRef}
      aria-hidden="true"
      data-testid="composer-chip-layer"
      className={`pointer-events-none absolute inset-0 overflow-hidden whitespace-pre-wrap break-words [overflow-wrap:break-word] [scrollbar-gutter:stable] text-text-primary ${className}`}
    >
      {parts}
    </div>
  );
}

/** The chip whose X is under the pointer, read from the layer behind the textarea. */
export function chipCloseAt(x: number, y: number): string | null {
  for (const el of document.elementsFromPoint(x, y)) {
    const label = (el as HTMLElement).dataset?.chipX;
    if (label != null) return label;
  }
  return null;
}
