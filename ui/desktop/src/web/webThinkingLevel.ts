/**
 * The thinking level the person chose, and the one place it is pushed to a session.
 *
 * Why this is separate from WebThinkingChip.tsx: the chip is the CONTROL, but the value it shows has to be the
 * value the worker ACTS on. Measured (prove_desktop, thinking-stamped): the chip said 'Off' while the gateway
 * forwarded enable_thinking=true effort=high for the same chat - two memories of one setting, the browser's
 * localStorage per profile and the gateway's own per (user, profile). The chip did push, but it pushed only
 * when it happened to mount with a session id and it SWALLOWED the failure (`.catch(() => applied.delete(...))`),
 * so a level the worker never accepted could still be displayed. That is the exact class of bug the model
 * switcher was: the screen lies and there is no signal.
 *
 * So the push now happens where the turn is about to run - webSubmit, before the prompt - using the same
 * 'ensure before send' shape that fixed the approval mode, and a failure is reported instead of eaten.
 */
import { webActiveProfile } from './webContextLimit';
import { acpSetSessionThinkingEffort } from '../acp/providers';
import type { ThinkingEffort } from '../types/providers';

const STORE_KEY = '***';
export const THINKING_LEVELS = ['off', 'low', 'medium', 'high'] as const;
export type ThinkingLevel = (typeof THINKING_LEVELS)[number];

/** sessions we have already told, so a re-render or a retry does not spam set_config_option */
const applied = new Map<string, string>();

export function remembered(): Record<string, string> {
  try {
    return JSON.parse(localStorage.getItem(STORE_KEY) || '{}') as Record<string, string>;
  } catch {
    return {};
  }
}

export function remember(profile: string, level: ThinkingLevel): void {
  try {
    const all = remembered();
    all[profile] = level;
    localStorage.setItem(STORE_KEY, JSON.stringify(all));
  } catch {
    /* no storage: the chip still works for this chat */
  }
}

/** What the person last picked for THIS profile, or the profile's own default from profiles.yaml. */
export async function levelForActiveProfile(): Promise<ThinkingLevel> {
  const active = await webActiveProfile();
  if (!active) return 'off';
  const stored = remembered()[active.name];
  if (THINKING_LEVELS.includes(String(stored) as ThinkingLevel)) return stored as ThinkingLevel;
  const d = String((active as { effortDefault?: string }).effortDefault || '');
  return (THINKING_LEVELS as readonly string[]).includes(d) ? (d as ThinkingLevel) : 'off';
}

/**
 * Tell the worker the level the screen is showing, before this turn runs. webSubmit calls it; the chip calls
 * it too when a session appears. Returns a short string so a control (or a console) can see what happened
 * instead of trusting that it worked.
 */
export async function ensureWebSessionThinking(sessionId?: string): Promise<string> {
  const sid = String(sessionId ?? '');
  if (!sid) return 'skipped: no session yet';
  const want = await levelForActiveProfile();
  if (applied.get(sid) === want) return `already ${want}`;
  try {
    await acpSetSessionThinkingEffort(sid, want as ThinkingEffort);
    applied.set(sid, want);
    return `session thinking=${want}`;
  } catch (e) {
    // Reported, not swallowed: the chip must not be the only place that believes this level is in force.
    return `thinking push failed: ${String(e).slice(0, 140)}`;
  }
}

/** test seam */
export function resetWebThinkingForTests(): void {
  applied.clear();
}
