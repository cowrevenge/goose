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
import { acpSetSessionThinkingEffort } from '../acp/providers';
import type { ThinkingEffort } from '../types/providers';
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
const STORE_KEY = '***';
/** sessions we have already pushed a level to, so a re-render does not spam set_config_option */
const applied = new Set<string>();

function remembered(): Record<string, string> {
  try {
    return JSON.parse(localStorage.getItem(STORE_KEY) || '{}') as Record<string, string>;
  } catch {
    return {};
  }
}

function remember(profile: string, level: Level): void {
  try {
    const all = remembered();
    all[profile] = level;
    localStorage.setItem(STORE_KEY, JSON.stringify(all));
  } catch {
    /* no storage: the chip still works for this chat */
  }
}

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
    // level the human chose; Desktop does the same for a new session it builds.
    if (sessionId && !applied.has(sessionId)) {
      applied.add(sessionId);
      void acpSetSessionThinkingEffort(sessionId, next as ThinkingEffort).catch(() => {
        applied.delete(sessionId);
      });
    }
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
    if (busy || next === level) return;
    const previous = level;
    setBusy(true);
    setError(null);
    setLevel(next);
    if (profile) remember(profile, next);
    try {
      if (sessionId) {
        await acpSetSessionThinkingEffort(sessionId, next as ThinkingEffort);
        applied.add(sessionId);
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
