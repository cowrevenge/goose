/**
 * The one rule behind both output surfaces.
 *
 * `producedOnly` is what stops an attachment being presented as a result of the run, and what stops the
 * same filename appearing twice because the human attached it twice (uploads are stored timestamp-prefixed,
 * so both copies are real files and both would otherwise be listed). The arms below are the parts that can
 * fail: a truthy-but-wrong filter (e.g. filtering on name instead of the backend's label), or a dedupe that
 * keeps the OLDEST copy.
 */
import { describe, expect, it } from 'vitest';
import { producedOnly } from '../webOutputFiles';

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
