// Attachments in the composer: a chip in the sentence (a token in the textarea's text) and a row above it.
//
// A token is invisible marker + icon + space + label + space + close glyph + invisible marker. The textarea
// keeps it as ordinary text, so typing, mentions, history and dictation are untouched; ComposerChipLayer
// draws it as a chip behind the (then transparent) text, with the close glyph as its X.

export const TOKEN_START = '⁣';
export const TOKEN_END = '⁤';
export const TOKEN_CLOSE = '×';

export const MAX_INLINE_TEXT_BYTES = 512 * 1024;
export const LONG_PASTE_CHARS = 2000;
export const LONG_PASTE_LINES = 30;

export type AttachmentKind = 'image' | 'text' | 'file';

export interface ComposerAttachment {
  id: string;
  kind: AttachmentKind;
  label: string;
  path?: string;
  content?: string;
  imageIndex?: number;
}

export interface TokenSpan {
  start: number;
  end: number;
  label: string;
}

const ICONS: Record<AttachmentKind, string> = {
  image: '\u{1F5BC}',
  text: '\u{1F4DD}',
  file: '\u{1F4C4}',
};

export function iconFor(kind: AttachmentKind): string {
  return ICONS[kind];
}

export function tokenFor(kind: AttachmentKind, label: string): string {
  return `${TOKEN_START}${ICONS[kind]} ${label} ${TOKEN_CLOSE}${TOKEN_END}`;
}

const TOKEN_RE = /⁣([^⁣⁤]*)⁤/g;

function labelOf(inner: string): string {
  const afterIcon = inner.indexOf(' ');
  const body = afterIcon >= 0 ? inner.slice(afterIcon + 1) : inner;
  return body.endsWith(` ${TOKEN_CLOSE}`) ? body.slice(0, -2) : body;
}

export function findTokens(text: string): TokenSpan[] {
  const spans: TokenSpan[] = [];
  for (const m of text.matchAll(TOKEN_RE)) {
    spans.push({ start: m.index, end: m.index + m[0].length, label: labelOf(m[1]) });
  }
  return spans;
}

export function hasTokens(text: string): boolean {
  return text.includes(TOKEN_START);
}

/** The token the position is strictly inside of (not at its edges). */
export function tokenInside(text: string, pos: number): TokenSpan | undefined {
  return findTokens(text).find((t) => pos > t.start && pos < t.end);
}

/** Removes a token and one of the spaces around it, so no double space is left behind. */
export function removeSpan(text: string, span: TokenSpan): { text: string; caret: number } {
  let { start, end } = span;
  if (text[end] === ' ' && (start === 0 || text[start - 1] === ' ' || text[start - 1] === '\n')) {
    end += 1;
  } else if (text[start - 1] === ' ' && (end === text.length || text[end] === '\n')) {
    start -= 1;
  }
  return { text: text.slice(0, start) + text.slice(end), caret: start };
}

export function removeLabel(text: string, label: string): string {
  const span = findTokens(text).find((t) => t.label === label);
  return span ? removeSpan(text, span).text : text;
}

/** Inserts a token at pos with a space on either side where the neighbouring text needs one. */
export function insertToken(
  text: string,
  pos: number,
  kind: AttachmentKind,
  label: string
): { text: string; caret: number } {
  const at = Math.max(0, Math.min(pos, text.length));
  const before = text.slice(0, at);
  const after = text.slice(at);
  const lead = before && !/\s$/.test(before) ? ' ' : '';
  const trail = after.startsWith(' ') ? '' : ' ';
  const inserted = lead + tokenFor(kind, label) + trail;
  return { text: before + inserted + after, caret: before.length + inserted.length };
}

/** A token whose attachment is gone (a draft or history entry from earlier) becomes plain [label]. */
export function orphansToText(text: string, known: Set<string>): string {
  const kept: string[] = [];
  const marked = text.replace(TOKEN_RE, (whole, inner: string) => {
    if (!known.has(labelOf(inner))) return `[${labelOf(inner)}]`;
    kept.push(whole);
    return `\uE000${kept.length - 1}\uE001`;
  });
  // a lone marker (half a token cut by an edit) is dropped
  return marked
    .replace(/[⁣⁤]/g, '')
    .replace(/\uE000(\d+)\uE001/g, (_m, n: string) => kept[Number(n)]);
}

/** The text with every chip taken out: what is left when nothing but attachments was typed. */
export function textWithoutTokens(text: string): string {
  const spans = findTokens(text);
  if (spans.length === 0) return text;
  let out = '';
  let cursor = 0;
  for (const s of spans) {
    out += text.slice(cursor, s.start);
    cursor = s.end;
  }
  return out + text.slice(cursor);
}

/** The text with every token as [label]: what the model reads and what history keeps. */
export function toMarkerText(text: string): string {
  return text.replace(TOKEN_RE, (_whole, inner: string) => `[${labelOf(inner)}]`);
}

export function uniqueLabel(name: string, taken: Set<string>): string {
  const clean = name.replace(/[⁣⁤\n\r]/g, '').trim() || 'attachment';
  if (!taken.has(clean)) return clean;
  const dot = clean.lastIndexOf('.');
  const stem = dot > 0 ? clean.slice(0, dot) : clean;
  const ext = dot > 0 ? clean.slice(dot) : '';
  for (let n = 2; ; n++) {
    const next = `${stem} (${n})${ext}`;
    if (!taken.has(next)) return next;
  }
}

const TEXT_EXT =
  /\.(txt|md|markdown|rst|tex|py|pyi|ipynb|js|mjs|cjs|ts|tsx|jsx|vue|svelte|json|jsonl|csv|tsv|log|ya?ml|toml|ini|cfg|conf|env|xml|html?|css|scss|less|c|cc|cpp|cxx|h|hh|hpp|cu|cuh|rs|go|java|kt|kts|swift|rb|php|pl|lua|r|jl|scala|sql|sh|bash|zsh|fish|ps1|psm1|bat|cmd|diff|patch|gradle|cmake|mk|dockerfile|gitignore|proto|graphql|lua|sol)$/i;

export function isTextFile(name: string, type: string): boolean {
  return (
    type.startsWith('text/') ||
    /json|xml|javascript|yaml|toml|x-sh|x-python/.test(type) ||
    TEXT_EXT.test(name) ||
    /(^|[\\/])(makefile|dockerfile|readme|license)$/i.test(name)
  );
}

export function isLongPaste(text: string): boolean {
  if (text.length > LONG_PASTE_CHARS) return true;
  let lines = 1;
  for (const ch of text) {
    if (ch === '\n' && ++lines > LONG_PASTE_LINES) return true;
  }
  return false;
}

export function lineCount(text: string): number {
  return text ? text.split('\n').length : 0;
}

const attr = (v: string) => v.replace(/&/g, '&amp;').replace(/"/g, '&quot;');
const unattr = (v: string) => v.replace(/&quot;/g, '"').replace(/&amp;/g, '&');

/**
 * What the model gets: the sentence with [label] markers, then one block per attachment under the same
 * label. Text (pastes, text files) is inline; other files are a path the agent opens with its tools; an
 * image points at its place among the message's images.
 */
export function serializeForModel(text: string, attachments: ComposerAttachment[]): string {
  const body = toMarkerText(text).trim();
  if (attachments.length === 0) return body;
  const blocks = attachments.map((a) => {
    const name = `name="${attr(a.label)}"`;
    const path = a.path ? ` path="${attr(a.path)}"` : '';
    if (a.kind === 'image')
      return `<attachment ${name}${path} image="${(a.imageIndex ?? 0) + 1}" />`;
    if (a.kind === 'text' && a.content != null) {
      return `<attachment ${name}${path}>\n${a.content}\n</attachment>`;
    }
    return `<attachment ${name}${path} />`;
  });
  return body ? `${body}\n\n${blocks.join('\n')}` : blocks.join('\n');
}

export interface SentAttachment {
  label: string;
  kind: AttachmentKind;
  path?: string;
  content?: string;
}

const BLOCK_RE =
  /^<attachment((?:\s+[a-z]+="[^"]*")*)\s*(?:\/>|>\n([\s\S]*?)\n<\/attachment>)[ \t]*(?:\n|$)/;
const ATTR_RE = /([a-z]+)="([^"]*)"/g;

/** Splits a sent message back into what was typed and its attachments; none when it has no attachment blocks. */
export function parseSentMessage(text: string): { body: string; attachments: SentAttachment[] } {
  const starts: number[] = [];
  const head = /(^|\n\n)<attachment\s/g;
  for (const m of text.matchAll(head)) starts.push(m.index + m[1].length);
  for (const start of starts) {
    let rest = text.slice(start);
    const found: SentAttachment[] = [];
    while (rest) {
      const m = BLOCK_RE.exec(rest);
      if (!m) break;
      const attrs: Record<string, string> = {};
      for (const a of m[1].matchAll(ATTR_RE)) attrs[a[1]] = unattr(a[2]);
      if (!attrs.name) break;
      const kind: AttachmentKind = attrs.image ? 'image' : m[2] != null ? 'text' : 'file';
      found.push({ label: attrs.name, kind, path: attrs.path, content: m[2] });
      rest = rest.slice(m[0].length);
    }
    if (!rest.trim() && found.length > 0) {
      return { body: text.slice(0, start).trimEnd(), attachments: found };
    }
  }
  return { body: text, attachments: [] };
}
