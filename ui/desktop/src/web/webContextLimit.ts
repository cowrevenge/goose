/**
 * The composer's context number, for the team web build.
 *
 * Desktop resolves a model's context window from its provider catalogue (ChatInput.tsx:884-937) and
 * falls back to 128000 when nothing answers. Staff have no Desktop provider - their model is one of OUR
 * profiles, and the only place the real number is written down is profiles.yaml on the server, where it
 * is the `max_model_len` that vLLM was started with. So we ask our own backend for it instead of letting
 * the composer show a number nobody chose (which also misleads the human about when goose will compact).
 *
 * /api/profiles is the staff endpoint: names, hints and a server-composed label, no hosts
 * (prove_backend.py has an arm on that). 'context' is a token count, not an endpoint.
 */
let cached: { at: number; limits: Record<string, number>; active: string } | null = null;
const TTL_MS = 30_000;

export async function webProfileContextLimit(): Promise<number | null> {
  const now = Date.now();
  if (cached && now - cached.at < TTL_MS) {
    return cached.limits[cached.active] ?? null;
  }
  try {
    const res = await fetch('/api/profiles', { credentials: 'same-origin' });
    if (!res.ok) return cached?.limits[cached.active] ?? null;
    const data = (await res.json()) as {
      profiles?: { name: string; active?: boolean; context?: number | string }[];
      default?: string;
    };
    const limits: Record<string, number> = {};
    let active = '';
    for (const p of data.profiles || []) {
      const n = Number(p.context);
      if (Number.isFinite(n) && n > 0) limits[p.name] = n;
      if (p.active) active = p.name;
    }
    if (!active) active = data.default || Object.keys(limits)[0] || '';
    if (Object.keys(limits).length) cached = { at: now, limits, active };
    return limits[active] ?? null;
  } catch {
    return cached?.limits[cached.active] ?? null;
  }
}

/** Called by the profile chip after a switch so the counter is not stale for 30s. */
export function invalidateWebProfileContext(): void {
  cached = null;
}
