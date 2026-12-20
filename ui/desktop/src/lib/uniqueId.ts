/**
 * A unique id that works in ANY browser context - including plain http.
 *
 * WHY THIS EXISTS (measured on the team webui box, in the worker's own log):
 *
 *   goose::acp::server  "permission request failed"  -32603
 *     {"details": "globalThis.crypto.randomUUID is not a function"}
 *
 * `crypto.randomUUID` is a SECURE-CONTEXT-only API (https, or localhost). The team web UI is served over plain
 * http://10.0.0.93 to staff until the public hostname gets TLS, so on the surface that matters it is undefined.
 * The permission handler called it before the card could render, so the agent's `session/request_permission`
 * came back as a JSON-RPC internal error: no card on screen AND a tool call waiting forever for an approval
 * that could never arrive. One missing browser API produced two open bugs - the permission card and the turn
 * stuck on 'still waiting on the model'.
 *
 * `crypto.getRandomValues` IS available in a non-secure context, so it is the fallback and the id keeps the
 * RFC 4122 v4 shape (nothing downstream can tell the difference). Math.random plus a module counter is the last
 * resort: an id is a bookkeeping detail and a chat must never die over one.
 *
 * Callers that want a domain-specific name may alias this (see permissionGenerationId).
 */
let lastResortSeq = 0;

export function uniqueId(): string {
  // READ crypto INSIDE each try, not before it: a browser can define it as a getter that throws, and reading
  // it outside is how the first version of this helper failed its own 'survives a throwing crypto' arm.
  try {
    const c = (globalThis as { crypto?: Crypto }).crypto;
    if (c && typeof c.randomUUID === 'function') {
      return c.randomUUID();
    }
  } catch {
    /* the case we are working around */
  }
  try {
    const c = (globalThis as { crypto?: Crypto }).crypto;
    if (c && typeof c.getRandomValues === 'function') {
      const b = new Uint8Array(16);
      c.getRandomValues(b);
      b[6] = (b[6] & 0x0f) | 0x40;              // version 4
      b[8] = (b[8] & 0x3f) | 0x80;              // RFC 4122 variant
      const hex = Array.from(b, (x) => x.toString(16).padStart(2, '0')).join('');
      return `${hex.slice(0, 8)}-${hex.slice(8, 12)}-${hex.slice(12, 16)}-${hex.slice(16, 20)}-${hex.slice(20)}`;
    }
  } catch {
    /* as above */
  }
  lastResortSeq += 1;
  return `u-${Date.now().toString(16)}-${Math.random().toString(16).slice(2, 10)}-${lastResortSeq.toString(16)}`;
}
