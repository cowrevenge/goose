import { describe, expect, it } from 'vitest';
import {
  findTokens,
  insertToken,
  isLongPaste,
  orphansToText,
  parseSentMessage,
  removeLabel,
  removeSpan,
  serializeForModel,
  toMarkerText,
  tokenFor,
  uniqueLabel,
  type ComposerAttachment,
} from './attachments';

describe('composer attachment tokens', () => {
  it('puts a chip in the sentence with a space on each side, and finds it again', () => {
    const { text, caret } = insertToken('compare with mary', 8, 'file', 'john.pdf');
    expect(toMarkerText(text)).toBe('compare [john.pdf] with mary');
    expect(caret).toBe(text.indexOf('with'));
    expect(findTokens(text).map((t) => t.label)).toEqual(['john.pdf']);
  });

  it('removes a chip without leaving a double space', () => {
    const { text } = insertToken('compare with mary', 8, 'file', 'john.pdf');
    expect(removeLabel(text, 'john.pdf')).toBe('compare with mary');
    const end = insertToken('see', 3, 'text', 'Pasted text').text;
    expect(removeSpan(end, findTokens(end)[0]).text).toBe('see ');
  });

  it('turns a chip without an attachment into [name] and drops half-deleted markers', () => {
    const text = `a ${tokenFor('file', 'gone.pdf')} b ${tokenFor('text', 'kept.txt')} \u2063half`;
    expect(orphansToText(text, new Set(['kept.txt']))).toBe(
      `a [gone.pdf] b ${tokenFor('text', 'kept.txt')} half`
    );
  });

  it('gives a second file of the same name its own label', () => {
    expect(uniqueLabel('john.pdf', new Set(['john.pdf']))).toBe('john (2).pdf');
    expect(uniqueLabel('Pasted text', new Set(['Pasted text', 'Pasted text (2)']))).toBe(
      'Pasted text (3)'
    );
  });

  it('calls a paste long by size or by lines', () => {
    expect(isLongPaste('short')).toBe(false);
    expect(isLongPaste('x'.repeat(2001))).toBe(true);
    expect(isLongPaste(Array(31).fill('a').join('\n'))).toBe(true);
  });
});

describe('what the model gets, and reading it back', () => {
  const attachments: ComposerAttachment[] = [
    { id: '1', kind: 'file', label: 'john.pdf', path: 'C:\\docs\\john.pdf' },
    { id: '2', kind: 'text', label: 'Pasted text', content: 'line one\nline "two"' },
    { id: '3', kind: 'image', label: 'cat.png', imageIndex: 0 },
  ];
  const typed = `compare ${tokenFor('file', 'john.pdf')} with ${tokenFor('text', 'Pasted text')}`;

  it('sends the sentence with [name] markers and one block per attachment', () => {
    expect(serializeForModel(typed, attachments)).toBe(
      'compare [john.pdf] with [Pasted text]\n\n' +
        '<attachment name="john.pdf" path="C:\\docs\\john.pdf" />\n' +
        '<attachment name="Pasted text">\nline one\nline "two"\n</attachment>\n' +
        '<attachment name="cat.png" image="1" />'
    );
  });

  it('reads a sent message back into the typed text and its attachments', () => {
    const { body, attachments: back } = parseSentMessage(serializeForModel(typed, attachments));
    expect(body).toBe('compare [john.pdf] with [Pasted text]');
    expect(back).toEqual([
      { label: 'john.pdf', kind: 'file', path: 'C:\\docs\\john.pdf', content: undefined },
      { label: 'Pasted text', kind: 'text', path: undefined, content: 'line one\nline "two"' },
      { label: 'cat.png', kind: 'image', path: undefined, content: undefined },
    ]);
  });

  it('leaves a message without attachments as it is', () => {
    expect(parseSentMessage('just <attachment> talk')).toEqual({
      body: 'just <attachment> talk',
      attachments: [],
    });
    expect(serializeForModel('plain', [])).toBe('plain');
  });
});
