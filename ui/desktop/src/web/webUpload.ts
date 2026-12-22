/**
 * Web build only: put an attached file ON THE BOX so the agent can open it by path.
 *
 * Why this exists. A browser gives us bytes, never a server-visible path, and the goose worker runs on
 * the sg.gs box. Desktop hands a non-image attachment over as `path` and the agent opens it; on web that
 * path was '', so the model received `<attachment name="clean.txt" />` with nothing behind it and answered
 * 'the file content [was not] materialized on disk' (Shane's screenshot, 2026-12-18 01:29). The backend's
 * POST /api/attachments writes the bytes under this user's home and returns the absolute path; we keep it
 * on the dropped file so Desktop's own serializer emits `<attachment name=... path="/srv/.../x.txt" />`
 * and the agent's file tools can read it.
 *
 * Text files still travel inline as well (small ones never need a tool call), and the server also returns
 * the head it stored so an over-cap log is quoted honestly rather than silently dropped.
 *
 * Failures are returned, not thrown: an upload that fails must leave the old behaviour (inline text)
 * intact and must never block the message.
 */
import { WEB } from './webFlags';

export interface BoxUpload {
  path: string;
  name: string;
  size: number;
  kind: 'image' | 'text' | 'file';
  text?: string;
  truncated?: boolean;
  lines?: number;
  error?: string;
}

const DEFAULT_MAX_UPLOAD_MB = 25;

/** The cap the SERVER enforces, read from /api/web-config (maxUploadMb). We refuse on the client only to
 *  save the user a pointless upload, so it must be the SAME number the server quotes - if we guess our
 *  own and ops raise GOOSE_WEB_MAX_UPLOAD_MB, staff would be refused for no reason. */
function maxUploadBytes(): number {
  const cfg = (globalThis as Record<string, unknown>).__GOOSE_WEB_CONFIG__ as
    { maxUploadMb?: number } | undefined;
  const mb = Number(cfg?.maxUploadMb);
  return (Number.isFinite(mb) && mb > 0 ? mb : DEFAULT_MAX_UPLOAD_MB) * 1024 * 1024;
}

function human(n: number): string {
  return n >= 1048576 ? `${Math.ceil(n / 1048576)} MB` : `${Math.max(1, Math.ceil(n / 1024))} KB`;
}

/** The one sentence staff see for a big file, on both sides of the wire. */
function tooBig(size: number): string {
  const cap = maxUploadBytes();
  return (
    `${human(size)} is too big to upload - the limit is ${human(cap)}. ` +
    'Attach a smaller file, or paste the part you need.'
  );
}

/** FileReader as a promise, in the one shape we need here: raw bytes -> base64 without the data: prefix. */
function readBase64(file: File): Promise<string> {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => {
      const url = String(reader.result ?? '');
      resolve(url.slice(url.indexOf(',') + 1));
    };
    reader.onerror = () => reject(new Error('could not read the file'));
    reader.onabort = () => reject(new Error('reading was cancelled'));
    reader.readAsDataURL(file);
  });
}

export async function uploadToBox(file: File, sessionId?: string): Promise<BoxUpload | null> {
  if (!WEB.attachUploads) return null;
  if (WEB.attachSizeGuard && file.size > maxUploadBytes()) {
    // refuse here, in words, so the user is not left staring at a spinner while 60 MB base64s
    return { error: tooBig(file.size), path: '', name: file.name, size: file.size, kind: 'file' };
  }
  try {
    const content_base64 = await readBase64(file);
    const res = await fetch('/api/attachments', {
      method: 'POST',
      credentials: 'same-origin',
      headers: { 'Content-Type': 'application/json' },
      // the session id, not a path: the backend owns homes/<user>/chats/<sid> and decides where the bytes
      // go, so a chat's files cannot be scattered by a browser that does not know the layout
      body: JSON.stringify({
        name: file.name,
        content_base64,
        ...(sessionId ? { session: sessionId } : {}),
      }),
    });
    const data = (await res.json().catch(() => ({}))) as BoxUpload & { error?: string };
    if (!res.ok || !data?.path) {
      return {
        error: data?.error || `the box refused the file (${res.status})`,
        path: '',
        name: file.name,
        size: file.size,
        kind: 'file',
      };
    }
    return data;
  } catch (e) {
    return {
      error: `upload failed: ${e instanceof Error ? e.message : String(e)}`,
      path: '',
      name: file.name,
      size: file.size,
      kind: 'file',
    };
  }
}
