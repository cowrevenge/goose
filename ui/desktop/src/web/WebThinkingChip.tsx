/**
 * The thinking / effort chip for the team web build.
 *
 * Desktop renders this inside ModelsBottomBar (settings/models/bottom_bar/ModelsBottomBar.tsx:410-439),
 * and we replaced that bar with our profiles - which silently took the control away with it. This chip is
 * the same control in the same place with the same three seams Desktop uses:
 *
 *   acpReadThinkingEffort()            goose preference 'gooseThinkingEffort' (persists per user home)
 *   acpSaveThinkingEffort(level)       same
 *   acpSetSessionThinkingEffort(id, l) ACP session/set_config_option with configId 'thinking_effort'
 *
 * so the level is not decoration: it goes to the worker over the same ACP connection the chat uses, and
 * the gateway records what it forwarded (/gateway/debug-rpc) which is what prove_desktop.py asserts on.
 *
 * Levels are Off/Low/Medium/High - what our vLLM Qwen servers answer to. Desktop filters the list by
 * asking the provider catalogue (`fetchModelThinking`), which staff do not have, and silently hides the
 * whole chip when the model is reported as non-reasoning; showing it always is the honest choice here
 * because the profiles are ours and they all reason.
 */
import { useCallback, useEffect, useState } from 'react';
import { Brain, Check } from 'lucide-react';
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
} from '../components/ui/dropdown-menu';
import {
  acpReadThinkingEffort,
  acpSaveThinkingEffort,
  acpSetSessionThinkingEffort,
} from '../acp/providers';
import { defineMessages, useIntl } from '../i18n';
import { cn } from '../utils';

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

export function WebThinkingChip({
  sessionId,
  disabled,
}: {
  sessionId?: string | null;
  disabled?: boolean;
}) {
  const intl = useIntl();
  const [level, setLevel] = useState<Level>('off');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    try {
      const saved = await acpReadThinkingEffort();
      if (saved && (LEVELS as readonly string[]).includes(saved)) setLevel(saved as Level);
    } catch {
      // Desktop's own picker falls back to the same default; a preferences read is not load-bearing.
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  const pick = async (next: Level) => {
    if (busy || next === level) return;
    const previous = level;
    setBusy(true);
    setError(null);
    setLevel(next);
    try {
      // exactly the order Desktop uses: the live session first, then the preference that a NEW session
      // should start from (ModelsBottomBar.tsx:184-194).
      if (sessionId) await acpSetSessionThinkingEffort(sessionId, next);
      await acpSaveThinkingEffort(next);
    } catch (e) {
      setLevel(previous);                       // never leave the chip lying about what the worker has
      setError(e instanceof Error ? e.message : 'thinking level not applied');
    } finally {
      setBusy(false);
    }
  };

  return (
    <DropdownMenu onOpenChange={(open) => open && void load()}>
      <DropdownMenuTrigger
        data-testid="thinking-picker"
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
