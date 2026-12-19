/**
 * Which files count as things this chat PRODUCED.
 *
 * He, 19 Dec: 'attachments are showing up in the list of files the chat made.. which is wrong. and then
 * system gets confuse' - the composer writes an uploaded file into the SAME folder the agent works in (that
 * folder is the session's cwd, which is what makes relative-path tools work), so a plain directory listing
 * returns the human's attachments next to the agent's output, and an 'Outputs' list that names inputs is
 * lying about what the run did.
 *
 * The backend decides this once (`GET /api/files` marks each row `uploaded`) and both web surfaces consume
 * that decision here, so the rail, the per-run summary and the overlay can never disagree about what an
 * upload is. Two things are filtered, and both are display rules rather than data rules:
 *
 *   - rows the backend says are uploads (the human attached them), and
 *   - a repeated display name. Uploads are stored with a timestamp prefix so two picks of the same file
 *     both survive on disk; as outputs they were one name shown twice, which is what made the list look
 *     broken. The newest copy wins - the list is already sorted newest first.
 */

export type OutputFileRow = {
  name: string;
  path?: string;
  size?: number;
  modified?: number;
  uploaded?: boolean;
};

/** Rows that are the agent's own output: not uploads, and one entry per visible name (newest first). */
export function producedOnly<T extends OutputFileRow>(rows: T[]): T[] {
  return dedupeByName((rows || []).filter((f) => f && !f.uploaded));
}

/** Rows the human attached, newest first, one per visible name - the rail's 'Attached' half. */
export function attachedOnly<T extends OutputFileRow>(rows: T[]): T[] {
  return dedupeByName((rows || []).filter((f) => f && f.uploaded));
}

function dedupeByName<T extends OutputFileRow>(rows: T[]): T[] {
  const seen = new Set<string>();
  const out: T[] = [];
  for (const f of rows) {
    const key = f.name || f.path || '';
    if (!key || seen.has(key)) continue;
    seen.add(key);
    out.push(f);
  }
  return out;
}

/**
 * The files ONE turn produced, for showing in the transcript under the answer that made them.
 *
 * He, 19 Dec: ''This run produced' <- this should be in the TEXT and not in the window. so that you can
 * scroll up and find out which text produced a file. AND click downloadable'. Attribution is the hard part:
 * a file belongs to the turn that was running when it was written, so the window is bounded at BOTH ends -
 * from the prompt that started this turn, up to the prompt that started the next one. Without the upper
 * bound every later file would be claimed by every earlier turn, and scrolling up would lie.
 *
 * `since`/`until` are seconds since the epoch (message.created and st_mtime are both seconds). A small
 * slack on `until` keeps a file the agent wrote in the same second as the next prompt attached to the turn
 * that made it. `until` undefined means this is the newest turn, so anything from `since` onwards is ours.
 */
export function producedBetween<T extends OutputFileRow>(
  rows: T[],
  since?: number,
  until?: number,
): T[] {
  if (!since) return [];
  const UPPER_SLACK = 2;
  const keep = (rows || []).filter((f) => {
    if (!f || f.uploaded) return false;
    const m = Number(f.modified || 0);
    if (!m || m < since) return false;
    if (until !== undefined && m > until + UPPER_SLACK) return false;
    return true;
  });
  return dedupeByName(keep);
}
