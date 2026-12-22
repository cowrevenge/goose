/**
 * The command cards a staff member actually copies, and the copy buttons a control can click.
 *
 * The point of these arms is that the RENDERED shape is asserted, not the text: a model can produce
 * something that reads like steps in prose and still leave the person with nothing to copy. So each step
 * must be its own `command-step` with its own `command-step-copy`, the command must be exactly what the
 * contract said (no prompt characters added by us), and a bad contract must not blank the answer - which is
 * asserted through MarkdownContent, the component the chat actually uses.
 */
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import MarkdownContent from '../MarkdownContent';
import CommandSteps from '../CommandSteps';
import { IntlTestWrapper } from '../../i18n/test-utils';

const CONTRACT = JSON.stringify({
  steps: [
    { title: 'Extract', lang: 'powershell', command: 'Expand-Archive $HOME\\Downloads\\kit.zip' },
    {
      title: 'Apply, only if the dry run ends clean',
      lang: 'powershell',
      command: 'pwsh kit.ps1 -Apply',
    },
  ],
});

function renderSteps(steps: Parameters<typeof CommandSteps>[0]['steps']) {
  return render(<CommandSteps steps={steps} />, { wrapper: IntlTestWrapper });
}

beforeEach(() => {
  const writeText = vi.fn(async () => undefined);
  Object.defineProperty(navigator, 'clipboard', { value: { writeText }, configurable: true });
  return writeText;
});

describe('CommandSteps', () => {
  it('renders one copyable card per step, numbered, with the language said out loud', () => {
    renderSteps([
      { title: 'Extract', lang: 'powershell', command: 'Expand-Archive kit.zip' },
      { title: 'Apply', lang: 'bash', command: './kit.sh --apply' },
    ]);
    const rows = screen.getAllByTestId('command-step');
    expect(rows.length).toBe(2);
    expect(rows[0].textContent).toContain('1. Extract');
    expect(rows[1].textContent).toContain('2. Apply');
    expect(rows[1].textContent).toContain('./kit.sh --apply');
    expect(rows[1].getAttribute('data-lang')).toBe('bash');
    // we never decorate the command with a prompt character - what was copied is what was given
    expect(rows[0].querySelector('code')?.textContent).toBe('Expand-Archive kit.zip');
  });

  it('copies ONE command, not the title, not the number', async () => {
    renderSteps([{ title: 'Dry run', lang: 'powershell', command: 'pwsh kit.ps1' }]);
    const writeText = navigator.clipboard.writeText as unknown as ReturnType<typeof vi.fn>;
    await userEvent.click(screen.getByTestId('command-step-copy'));
    await waitFor(() => expect(writeText).toHaveBeenCalledWith('pwsh kit.ps1'));
  });

  it('copies all commands in order, each labelled, for a person who runs the whole kit', async () => {
    renderSteps([
      { title: 'Extract', lang: 'powershell', command: 'A' },
      { title: 'Apply', lang: 'powershell', command: 'B' },
    ]);
    await userEvent.click(screen.getByTestId('command-steps-copy-all'));
    const writeText = navigator.clipboard.writeText as unknown as ReturnType<typeof vi.fn>;
    await waitFor(() => expect(writeText).toHaveBeenCalled());
    const all = String(writeText.mock.calls[0][0]);
    expect(all.indexOf('A')).toBeLessThan(all.indexOf('B'));
    expect(all).toContain('# 1. Extract');
  });

  it('renders nothing for an empty list rather than an empty frame', () => {
    const { container } = renderSteps([]);
    expect(container.querySelector('[data-testid=command-steps]')).toBeNull();
  });
});

describe('MarkdownContent wired to the contract', () => {
  it('turns the fenced json block into command cards', () => {
    render(<MarkdownContent content={`Here you go:\n\n\`\`\`json\n${CONTRACT}\n\`\`\`\n`} />, {
      wrapper: IntlTestWrapper,
    });
    expect(screen.getByTestId('command-steps')).toBeTruthy();
    expect(screen.getAllByTestId('command-step').length).toBe(2);
    expect(screen.getAllByTestId('command-step-copy').length).toBe(2);
  });

  it('accepts the jsonc tag too (a model following the rule should not lose the cards)', () => {
    // Widening the TAG is safe because the parser is fail-closed: no cards unless the body parses AND every
    // step carries a command. Measured on the box: Deep rendered cards, Fast left the same contract as a
    // code block, and the fence tag is one of the two ways that happens.
    render(<MarkdownContent content={`Here you go:\n\n\`\`\`jsonc\n${CONTRACT}\n\`\`\`\n`} />, {
      wrapper: IntlTestWrapper,
    });
    expect(screen.getByTestId('command-steps')).toBeTruthy();
    expect(screen.getAllByTestId('command-step-copy').length).toBe(2);
  });

  it('still leaves an INLINE mention of the shape as code (the guard we widened around)', () => {
    // This is the only thing the block-level test exists to keep out - a single-line `inline` code span must
    // not turn into cards, so the widening (accepting a body that merely CONTAINS a newline) cannot be a
    // licence to cardify anything that mentions steps.
    render(<MarkdownContent content={'Try `{"steps":[{"command":"whoami"}]}` in your shell'} />, {
      wrapper: IntlTestWrapper,
    });
    expect(screen.queryByTestId('command-steps')).toBeNull();
  });

  it('does not cardify a TEMPLATE ECHO (what Fast actually sent on the box)', () => {
    // Verbatim from the shipped page: the model copied the rule's own shape back with placeholders, which is
    // not valid json. The parser is fail-closed, so the person still SEES the text (nothing is blanked) and
    // we do not fabricate cards from '...'. The fix for this case is the rule, not the renderer - and the
    // gateway rule now says the shape is an example, never a template to copy back.
    const echo =
      '{"steps":[\\n  {"title":"...", "lang":"powershell", "command":"..."},\\n  ...\\n]}';
    render(<MarkdownContent content={`Do this:\n\n\`\`\`json\n${echo}\n\`\`\`\n`} />, {
      wrapper: IntlTestWrapper,
    });
    expect(screen.queryByTestId('command-steps')).toBeNull();
    expect(screen.getByTestId('markdown-copy-code')).toBeTruthy();
  });

  it('leaves ordinary json as a code block (the model is allowed to show other json)', () => {
    render(<MarkdownContent content={'```json\n{"a":1}\n```\n'} />, { wrapper: IntlTestWrapper });
    expect(screen.queryByTestId('command-steps')).toBeNull();
    // the existing fenced-block copy button is still there, so nothing regressed for other code
    expect(screen.getByTestId('markdown-copy-code')).toBeTruthy();
  });

  it('still renders fenced powershell blocks as before (the old rule keeps working)', () => {
    render(<MarkdownContent content={'1. Dry run:\n\n```powershell\npwsh kit.ps1\n```\n'} />, {
      wrapper: IntlTestWrapper,
    });
    expect(screen.queryByTestId('command-steps')).toBeNull();
    expect(screen.getByTestId('markdown-copy-code')).toBeTruthy();
  });
});
