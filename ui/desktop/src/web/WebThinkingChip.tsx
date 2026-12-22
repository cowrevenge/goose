/**
 * The thinking / effort chip for the team web build.
 *
 * Desktop renders this inside ModelsBottomBar (settings/models/bottom_bar/ModelsBottomBar.tsx:410-439),
 * and the web build replaced that bar with our profiles - which silently took the control away with it.
 * This is the same control in the same place, using Desktop's own seam
 * (`acpSetSessionThinkingEffort` → ACP session/set_config_option, configId 'thinking_effort'), so the
 * level really reaches the worker: the gateway records what it forwarded (/gateway/debug-rpc) and that is
 * what prove_desktop.py asserts on, not that a menu opened.
 *
 * WHY IT REMEMBERS PER PROFILE AND NOT GLOBALLY
 * Desktop persists one value (`gooseThinkingEffort` in goose preferences - one per goose home). With three
 * profiles answering from three different models that is wrong: choosing High on Fast would light up
 * thinking on Flash, whose entire point is a quick no-reasoning answer. Shane caught exactly this on
 * screen - the profile said 'thinking off' while the button said High. So the chip keeps
 * `goose.web.thinking` in localStorage keyed by profile, and its starting value is OUR profile's
 * `effort:` / `thinking:` from profiles.yaml. The gateway applies the same keying when it stamps
 * enable_thinking, so what the chip shows and what the model receives are decided by one rule.
 *
 * A new chat gets the level applied to it (Desktop does this itself for its own model/session config,
 * ModelsBottomBar.tsx:293-299 - with the bar replaced, we must).
 */
import { useCallback, useEffect, useState } from 'react';
import { Brain, Check } from 'lucide-react';
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
} from '../components/ui/dropdown-menu';

import { defineMessages, useIntl } from '../i18n';
import { cn } from '../utils';
import { webActiveProfile } from './webContextLimit';

const i18n = defineMessages({
  thinking: { id: 'webThinking.thinking', defaultMessage: 'Thinking' },
  off: { id: 'webThinking.off', defaultMessage: 'Off' },
  low: { id: 'webThinking.low', defaultMessage: 'Low' },
  medium: { id: 'webThinking.medium', defaultMessage: 'Medium' },
  high: { id: 'webThinking.high', defaultMessage: 'High' },
});

const LEVELS = ['off', 'low', 'medium', 'high'] as const;
type Level = (typeof LEVELS)[number];
const LABELS: Record<Level, keyof typeof i18n> = {
  off: 'off',
  low: 'low',
  medium: 'medium',
  high: 'high',
};
// The per-profile memory and the push live in ONE module now (webThinkingLevel.ts). They used to be here,
// which is how the chip could show 'Off' while the gateway forwarded high - the browser remembered one
// thing, the gateway another, and the chip's own push swallowed its failures.
import { ensureWebSessionThinking, remember, remembered } from './webThinkingLevel';

export function WebThinkingChip({
  sessionId,
  disabled,
}: {
  sessionId?: string | null;
  disabled?: boolean;
}) {
  const intl = useIntl();
  const [level, setLevel] = useState<Level>('off');
  const [profile, setProfile] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const sync = useCallback(async () => {
    const active = await webActiveProfile();
    if (!active) return;
    setProfile(active.name);
    const stored = remembered()[active.name];
    const next = ((LEVELS as readonly string[]).includes(String(stored))
      ? stored
      : active.effortDefault) as Level;
    setLevel(next as Level);
    // A chat opened before the profile was known (or before this component mounted) still needs the
    // level the human chose. One call, one memory, and a failure that is not eaten.
    // A session we have never told is the moment the bar's value has to WIN: the gateway keeps its own
    // memory of the last level this person picked per (user, profile), and a previous chat's click is
    // not this chat's choice. Without `force` the dedupe in ensureWebSessionThinking can skip the one
    // push that matters and the screen then shows a level the worker was never told (measured twice
    // on the board: chip 'Off', stamp effort=high).
    if (sessionId) void ensureWebSessionThinking(sessionId, { force: true });
  }, [sessionId]);

  useEffect(() => {
    void sync();
  }, [sync]);

  useEffect(() => {
    const onProfile = () => void sync();
    window.addEventListener('cowweb:profile-changed', onProfile);
    return () => window.removeEventListener('cowweb:profile-changed', onProfile);
  }, [sync]);

  const pick = async (next: Level) => {
    // Do NOT early-return on `next === level`. The label the person sees is the browser's answer (their last
    // pick for this profile, or profiles.yaml); the level the worker will use is the GATEWAY's answer, and the
    // two are allowed to disagree - the gateway keeps its own per (user, profile) memory. Measured on the box:
    // the chip read 'Off', the click was dropped as a no-op, and the prompt went out with effort=high. A click
    // is the one event where the screen and the wire must be forced back into agreement.
    if (busy) return;
    const previous = level;
    setBusy(true);
    setError(null);
    setLevel(next);
    // The profile may not be known yet (sync() is async and a person can click the moment the bar paints).
    // A click that is not remembered is a preference silently lost, so resolve it rather than skip it.
    const who = profile || (await webActiveProfile())?.name || '';
    if (who) remember(who, next);
    try {
      if (sessionId) {
        // go through the shared push so the dedupe map and the reported failure are the same ones the
        // pre-send path uses; revert the chip if the worker did not take it.
        const res = await ensureWebSessionThinking(sessionId, { force: true });
        if (res.startsWith('thinking push failed')) throw new Error(res.slice(0, 120));
      }
    } catch (e) {
      setLevel(previous);                       // never leave the chip lying about what the worker has
      setError(e instanceof Error ? e.message : 'thinking level not applied');
    } finally {
      setBusy(false);
    }
  };

  return (
    <DropdownMenu onOpenChange={(open) => open && void sync()}>
      <DropdownMenuTrigger
        data-testid="thinking-picker"
        data-profile={profile || undefined}
        disabled={disabled || busy}
        title={error ?? intl.formatMessage(i18n.thinking)}
        className={cn(
          'ml-1 flex items-center hover:cursor-pointer text-text-primary/70 hover:text-text-primary transition-colors',
          (disabled || busy) && 'opacity-50 cursor-not-allowed'
        )}
      >
        <Brain className="mr-1 h-4 w-4 flex-shrink-0" />
        <span className="text-xs">{intl.formatMessage(i18n[LABELS[level]])}</span>
      </DropdownMenuTrigger>
      <DropdownMenuContent side="top" align="center" className="w-36 text-sm">
        <h6 className="text-xs text-text-primary mt-2 ml-2 mb-1">
          {intl.formatMessage(i18n.thinking)}
        </h6>
        {LEVELS.map((l) => (
          <DropdownMenuItem
            key={l}
            data-testid={`web-thinking-${l}`}
            onClick={() => void pick(l)}
          >
            <span>{intl.formatMessage(i18n[LABELS[l]])}</span>
            {l === level && <Check className="ml-auto h-4 w-4" />}
          </DropdownMenuItem>
        ))}
      </DropdownMenuContent>
    </DropdownMenu>
  );
}

export default WebThinkingChip;
