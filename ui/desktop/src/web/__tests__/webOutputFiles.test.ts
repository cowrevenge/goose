/**
 * The one rule behind the output surfaces.
 *
 * Three claims, each of which could fail in a way that still looks like success:
 *   - producedOnly drops rows the backend labelled uploads (filtering on the NAME instead of the label
 *     would pass today's fixtures and hide real agent output the moment a file is named like a stamp);
 *   - dedupe keeps the NEWEST copy (the list arrives sorted newest first, so keeping the last is a bug);
 *   - producedBetween bounds a turn on BOTH sides, so scrolling the transcript shows which answer made
 *     which file rather than crediting every earlier turn with the newest file.
 */
import { describe, expect, it } from 'vitest';
import { attachedOnly, producedBetween, producedOnly } from '../webOutputFiles';

describe('producedOnly', () => {
  it('drops rows the backend labelled as uploads', () => {
    const rows = [
      { name: 'clean3.txt', path: '/c/20261219-033401-clean3.txt', uploaded: true },
      { name: 'ascii_chickens.txt', path: '/c/ascii_chickens.txt' },
    ];
    expect(producedOnly(rows).map((r) => r.name)).toEqual(['ascii_chickens.txt']);
  });

  it('keeps the newest copy when the same name was attached twice', () => {
    // The list arrives sorted newest first (the backend sorts by mtime), so the FIRST one seen is the newest.
    const rows = [
      { name: 'clean3.txt', path: '/c/20261219-033450-clean3.txt', modified: 300 },
      { name: 'clean3.txt', path: '/c/20261219-033400-clean3.txt', modified: 200 },
    ];
    const kept = producedOnly(rows);
    expect(kept.length).toBe(1);
    expect(kept[0].modified).toBe(300);
  });

  it('does not dedupe different names that share a display stem', () => {
    const rows = [
      { name: 'report.txt', path: '/a/report.txt' },
      { name: 'report.csv', path: '/a/report.csv' },
    ];
    expect(producedOnly(rows).length).toBe(2);
  });

  it('is inert on a plain agent output and tolerates junk', () => {
    const rows = [
      null as unknown as { name: string },
      { name: '', path: '' },
      { name: 'testymctest.txt', path: '/c/testymctest.txt' },
    ];
    expect(producedOnly(rows).map((r) => r.name)).toEqual(['testymctest.txt']);
    expect(producedOnly([] as never)).toEqual([]);
    expect(producedOnly(undefined as never)).toEqual([]);
  });

  it('decides on the label, not on the filename', () => {
    // A file we produced that merely LOOKS like an upload stamp is still output, because the authority is
    // the backend's `uploaded`, which it sets from the manifest it wrote at upload time.
    const rows = [{ name: '20261219-033400-notes.txt', path: '/c/20261219-033400-notes.txt' }];
    expect(producedOnly(rows).length).toBe(1);
  });
});

describe("attachedOnly (the rail's lower half)", () => {
  it('is the exact complement of producedOnly', () => {
    const rows = [
      { name: 'clean3.txt', path: '/c/20261219-033401-clean3.txt', uploaded: true },
      { name: 'ascii_chickens.txt', path: '/c/ascii_chickens.txt' },
    ];
    expect(attachedOnly(rows).map((r) => r.name)).toEqual(['clean3.txt']);
    expect(producedOnly(rows).map((r) => r.name)).toEqual(['ascii_chickens.txt']);
  });

  it('collapses the same attachment offered twice into one row, keeping the newest', () => {
    const rows = [
      { name: 'clean3.txt', path: '/c/20261219-033450-clean3.txt', uploaded: true, modified: 300 },
      { name: 'clean3.txt', path: '/c/20261219-033400-clean3.txt', uploaded: true, modified: 200 },
    ];
    const kept = attachedOnly(rows);
    expect(kept.length).toBe(1);
    expect(kept[0].modified).toBe(300);
  });
});

describe('producedBetween (the per-turn card in the transcript)', () => {
  const NOW = 1_700_000_000;

  it('claims nothing without a turn boundary', () => {
    const rows = [{ name: 'a.txt', path: '/c/a.txt', modified: NOW }];
    expect(producedBetween(rows, undefined)).toEqual([]);
  });

  it('bounds the turn on BOTH sides so a later file is not credited to an earlier answer', () => {
    const rows = [
      { name: 'before.txt', path: '/c/before.txt', modified: NOW - 10 },
      { name: 'mine.txt', path: '/c/mine.txt', modified: NOW + 5 },
      { name: 'theirs.txt', path: '/c/theirs.txt', modified: NOW + 400 },
    ];
    expect(producedBetween(rows, NOW, NOW + 200).map((r) => r.name)).toEqual(['mine.txt']);
  });

  it('leaves the newest turn open-ended', () => {
    const rows = [{ name: 'fresh.txt', path: '/c/fresh.txt', modified: NOW + 90_000 }];
    expect(producedBetween(rows, NOW).map((r) => r.name)).toEqual(['fresh.txt']);
  });

  it('gives a file written in the same second as the next prompt to the turn that made it', () => {
    const edge = [{ name: 'edge.txt', path: '/c/edge.txt', modified: NOW + 201 }];
    expect(producedBetween(edge, NOW, NOW + 200).map((r) => r.name)).toEqual(['edge.txt']);
    const late = [{ name: 'late.txt', path: '/c/late.txt', modified: NOW + 210 }];
    expect(producedBetween(late, NOW, NOW + 200)).toEqual([]);
  });

  it('ignores attachments inside the window and dedupes repeated names', () => {
    const rows = [
      {
        name: 'clean3.txt',
        path: '/c/20261219-033401-clean3.txt',
        modified: NOW + 1,
        uploaded: true,
      },
      { name: 'out.txt', path: '/c/out-a.txt', modified: NOW + 2 },
      { name: 'out.txt', path: '/c/out-b.txt', modified: NOW + 3 },
    ];
    expect(producedBetween(rows, NOW, NOW + 100).map((r) => r.name)).toEqual(['out.txt']);
  });
});
