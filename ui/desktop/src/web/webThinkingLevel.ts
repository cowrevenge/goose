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

/** Where the person's per-profile picks live. Namespaced like every other web-surface store. */
export const STORE_KEY = 'goose.web.thinkingLevel';
/**
 * The key this file shipped with before 22 Dec: a placeholder committed as-is. It is not namespaced, it is
 * not greppable, and it made a control report 'nothing stored' while a level HAD been picked. Read once and
 * MOVED (not copied - two stores for one setting is the bug class this file exists to prevent).
 */
export const LEGACY_STORE_KEY = '***';
export const THINKING_LEVELS = ['off', 'low', 'medium', 'high'] as const;
export type ThinkingLevel = (typeof THINKING_LEVELS)[number];

/** sessions we have already told, so a re-render or a retry does not spam set_config_option */
const applied = new Map<string, string>();

export function remembered(): Record<string, string> {
  try {
    const raw = localStorage.getItem(STORE_KEY);
    if (raw) return JSON.parse(raw) as Record<string, string>;
    // one-time migration off the placeholder key (see LEGACY_STORE_KEY): a pick already taken has to survive
    // the key getting a name.
    const legacy = localStorage.getItem(LEGACY_STORE_KEY);
    if (!legacy) return {};
    const migrated = JSON.parse(legacy) as Record<string, string>;
    localStorage.setItem(STORE_KEY, JSON.stringify(migrated));
    localStorage.removeItem(LEGACY_STORE_KEY);
    return migrated;
  } catch {
    // a corrupt store is an empty store, not a crash on mount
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
 *
 * `force` exists because a CLICK is not a re-render. The dedupe below is there to stop a component that mounts
 * twenty times from spamming set_config_option; it must not also silence the one moment a person actually
 * chose. Measured on the board (prove_desktop, thinking-stamped, 22 Dec): the chip read 'Off' and the gateway
 * forwarded effort=high, because the person's click on 'Off' was swallowed by `next === level` in the chip and
 * the gateway still remembered a High pick taken earlier for that profile. Showing one level and sending another
 * is the switcher bug all over again, in the one control staff use to decide whether the model reasons.
 */
export async function ensureWebSessionThinking(
  sessionId?: string,
  opts?: { force?: boolean },
): Promise<string> {
  const sid = String(sessionId ?? '');
  if (!sid) return 'skipped: no session yet';
  const want = await levelForActiveProfile();
  if (!opts?.force && applied.get(sid) === want) return `already ${want}`;
  try {
    await acpSetSessionThinkingEffort(sid, want as ThinkingEffort);
    applied.set(sid, want);
    return `session thinking=${want}${opts?.force ? ' (forced)' : ''}`;
  } catch (e) {
    // Reported, not swallowed: the chip must not be the only place that believes this level is in force.
    return `thinking push failed: ${String(e).slice(0, 140)}`;
  }
}

/** test seam */
export function resetWebThinkingForTests(): void {
  applied.clear();
}
