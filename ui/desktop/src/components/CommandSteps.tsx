/**
 * Render the command-steps contract as what staff actually need: numbered steps, one line of plain English
 * above each command, one copyable block per command.
 *
 * This is the UI half of the rule in each goose home's config/AGENTS.md. The prose half is why it exists -
 * a model that returns numbered prose cannot be copied, and a person who cannot copy a command types it by
 * hand into a terminal, which is how a small fleet gets a bad afternoon. Every element carries a data-testid
 * so a browser control can assert the RENDERED shape rather than scraping text: `command-steps` wraps the
 * list, `command-step` is one step, `command-step-copy` is its button.
 *
 * Styling follows the message surface (the same tokens as MarkdownContent's code blocks) rather than
 * inventing a look, so this reads as Goose Desktop on all three surfaces.
 */
import { memo, useCallback, useEffect, useRef, useState } from 'react';
import { Check, Copy } from './icons';
import { defineMessages, useIntl } from '../i18n';
import type { CommandStep } from './commandContract';

const i18n = defineMessages({
  copyCommand: {
    id: 'commandSteps.copyCommand',
    defaultMessage: 'Copy this command',
  },
  copied: {
    id: 'commandSteps.copied',
    defaultMessage: 'Copied',
  },
  copyAll: {
    id: 'commandSteps.copyAll',
    defaultMessage: 'Copy all',
  },
  runTheseSteps: {
    id: 'commandSteps.runTheseSteps',
    defaultMessage: 'Run these steps',
  },
});

const CommandStepRow = memo(function CommandStepRow({
  step,
  index,
}: {
  step: CommandStep;
  index: number;
}) {
  const intl = useIntl();
  const [copied, setCopied] = useState(false);
  const timeoutRef = useRef<number | null>(null);

  useEffect(() => {
    return () => {
      if (timeoutRef.current) window.clearTimeout(timeoutRef.current);
    };
  }, []);

  const copy = useCallback(async () => {
    try {
      await navigator.clipboard.writeText(step.command);
      setCopied(true);
      if (timeoutRef.current) window.clearTimeout(timeoutRef.current);
      timeoutRef.current = window.setTimeout(() => setCopied(false), 2000);
    } catch (error) {
      console.error('Failed to copy command:', error);
    }
  }, [step.command]);

  return (
    <li
      className="mb-2 last:mb-0"
      data-testid="command-step"
      data-step-index={index}
      data-lang={step.lang}
    >
      {step.title ? (
        // one short line saying what it does - the sentence the model wrote, not our own narration
        <p className="mt-0 mb-1 text-sm text-text-primary">{`${index + 1}. ${step.title}`}</p>
      ) : (
        <p className="mt-0 mb-1 text-sm text-text-secondary">{`${index + 1}.`}</p>
      )}
      <div
        className="relative group w-full rounded-lg border border-border-primary bg-[var(--code-block-background,#282c34)]"
        dir="ltr"
      >
        <button
          onClick={() => void copy()}
          data-testid="command-step-copy"
          className="absolute right-2 top-2 p-1.5 rounded-lg bg-gray-700/50 text-gray-300 font-sans text-sm
                     opacity-0 group-hover:opacity-100 focus:opacity-100 transition-opacity duration-200
                     hover:bg-gray-600/50 hover:text-gray-100 z-10"
          title={intl.formatMessage(i18n.copyCommand)}
          aria-label={intl.formatMessage(i18n.copyCommand)}
        >
          {copied ? <Check className="h-4 w-4" /> : <Copy className="h-4 w-4" />}
        </button>
        <pre className="m-0 w-full overflow-x-auto p-3 pr-12">
          <code
            className="break-all whitespace-pre-wrap font-mono"
            style={{ fontSize: '14px', fontFamily: 'var(--font-mono)' }}
          >
            {step.command}
          </code>
        </pre>
        {/* the language tag is information, not decoration: staff need to see whether this is a PowerShell
            or a bash line before they paste it */}
        <span className="absolute left-2 bottom-1.5 text-[10px] uppercase tracking-wide text-gray-400">
          {step.lang}
        </span>
      </div>
    </li>
  );
});

export const CommandSteps = memo(function CommandSteps({ steps }: { steps: CommandStep[] }) {
  const intl = useIntl();
  const [copiedAll, setCopiedAll] = useState(false);
  const timeoutRef = useRef<number | null>(null);

  useEffect(() => {
    return () => {
      if (timeoutRef.current) window.clearTimeout(timeoutRef.current);
    };
  }, []);

  const copyAll = useCallback(async () => {
    const all = steps.map((s, i) => `# ${i + 1}. ${s.title || 'step'}\n${s.command}`).join('\n');
    try {
      await navigator.clipboard.writeText(all);
      setCopiedAll(true);
      if (timeoutRef.current) window.clearTimeout(timeoutRef.current);
      timeoutRef.current = window.setTimeout(() => setCopiedAll(false), 2000);
    } catch (error) {
      console.error('Failed to copy commands:', error);
    }
  }, [steps]);

  if (!steps.length) return null;

  return (
    <div className="my-2 w-full" data-testid="command-steps">
      <div className="mb-1 flex items-center justify-between gap-2">
        <span className="text-xs font-medium uppercase tracking-wide text-text-secondary">
          {intl.formatMessage(i18n.runTheseSteps)}
        </span>
        <button
          onClick={() => void copyAll()}
          data-testid="command-steps-copy-all"
          className="flex items-center gap-1 rounded-md border border-border-primary px-2 py-1 text-xs
                     text-text-secondary hover:bg-background-secondary"
          title={intl.formatMessage(i18n.copyAll)}
        >
          {copiedAll ? <Check className="h-3.5 w-3.5" /> : <Copy className="h-3.5 w-3.5" />}
          {intl.formatMessage(i18n.copyAll)}
        </button>
      </div>
      <ol className="m-0 list-none p-0">
        {steps.map((s, i) => (
          <CommandStepRow key={`${i}-${s.command.slice(0, 24)}`} step={s} index={i} />
        ))}
      </ol>
    </div>
  );
});

export default CommandSteps;
