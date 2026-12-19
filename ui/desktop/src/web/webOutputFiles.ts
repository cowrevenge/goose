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
  const seen = new Set<string>();
  const out: T[] = [];
  for (const f of rows || []) {
    if (!f || f.uploaded) continue;
    const key = f.name || f.path || '';
    if (!key || seen.has(key)) continue;
    seen.add(key);
    out.push(f);
  }
  return out;
}
