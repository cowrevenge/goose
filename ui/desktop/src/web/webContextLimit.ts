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
import { currentChatSessionId, webProfilesUrl } from './preloadShim';

let info: { at: number; forSession: string; profile: ActiveProfile | null } | null = null;
const TTL_MS = 30_000;

export interface ActiveProfile {
  name: string;
  context: number | null;
  thinkingDefault: 'on' | 'off';
  /** what the Thinking chip shows before the user chooses: the level OUR admin set for this profile. */
  effortDefault: 'off' | 'low' | 'medium' | 'high';
  label: string;
}

/** The profile the backend says THIS CHAT is on, with the numbers that belong to it. One fetch per chat,
 *  cached 30s and keyed by the chat (a cache that ignored the key is how one tab's model became every
 *  chat's); the profile chip invalidates it when it switches. */
export async function webActiveProfile(): Promise<ActiveProfile | null> {
  const now = Date.now();
  const sid = currentChatSessionId();
  if (info && info.forSession === sid && now - info.at < TTL_MS) return info.profile;
  try {
    const res = await fetch(webProfilesUrl(), { credentials: 'same-origin' });
    if (!res.ok) return info && info.forSession === sid ? info.profile : null;
    const data = (await res.json()) as {
      profiles?: {
        name: string;
        active?: boolean;
        context?: number | string;
        thinking_default?: string;
        effort?: string;
        label?: string;
      }[];
      default?: string;
    };
    const list = data.profiles || [];
    const chosen =
      list.find((p) => p.active) || list.find((p) => p.name === data.default) || list[0];
    if (!chosen) return null;
    const ctx = Number(chosen.context);
    const eff = String(chosen.effort || '').toLowerCase();
    const thinkingDefault = ['off', 'false', 'no', '0'].includes(
      String(chosen.thinking_default).toLowerCase()
    )
      ? 'off'
      : 'on';
    const profile: ActiveProfile = {
      name: chosen.name,
      context: Number.isFinite(ctx) && ctx > 0 ? ctx : null,
      thinkingDefault,
      // No effort configured: reason from the thinking flag rather than inventing a level - off means
      // off, on means the model's own default, which the chip shows as High for our Qwen servers.
      effortDefault: (['off', 'low', 'medium', 'high'].includes(eff)
        ? eff
        : thinkingDefault === 'off'
          ? 'off'
          : 'high') as ActiveProfile['effortDefault'],
      label: chosen.label || `sg.gs/${chosen.name.toLowerCase()}`,
    };
    info = { at: now, forSession: sid, profile };
    return profile;
  } catch {
    // on a network error we may still show a cached answer, but only the one that belongs to THIS chat -
    // handing chat B chat A's context window is the same class of bug as the chip lying about the model
    return info && info.forSession === sid ? info.profile : null;
  }
}

export async function webProfileContextLimit(): Promise<number | null> {
  const p = await webActiveProfile();
  return p?.context ?? null;
}

/** Called by the profile chip after a switch so the counter and the thinking chip are not stale. */
export function invalidateWebProfileContext(): void {
  info = null;
}
