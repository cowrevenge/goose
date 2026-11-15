/**
 * @vitest-environment jsdom
 */
import { act, fireEvent, render, screen } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import ChatInput from '../ChatInput';
import { IntlTestWrapper } from '../../i18n/test-utils';
import { ChatState } from '../../types/chatState';
import type { UserInput } from '../../types/message';
import { findTokens, TOKEN_START } from './attachments';

const { stub } = vi.hoisted(() => ({ stub: () => null }));
vi.mock('../settings/models/bottom_bar/ModelsBottomBar', () => ({ default: stub }));
vi.mock('../bottom_menu/BottomMenuExtensionSelection', () => ({
  BottomMenuExtensionSelection: stub,
}));
vi.mock('../bottom_menu/LoopToggle', () => ({ LoopToggle: stub }));
vi.mock('../bottom_menu/ImageModelPicker', () => ({ ImageModelPicker: stub }));
vi.mock('../bottom_menu/DirSwitcher', () => ({ DirSwitcher: stub }));
vi.mock('../bottom_menu/CostTracker', () => ({ CostTracker: stub }));
vi.mock('../bottom_menu/ContextWindowIndicator', () => ({ ContextWindowIndicator: stub }));
vi.mock('../context_xray/ContextXrayDialog', () => ({ ContextXrayDialog: stub }));
vi.mock('../GitBranchIndicator', () => ({ GitBranchIndicator: stub }));
vi.mock('../LiveVoiceButton', () => ({ default: stub, LiveVoiceButton: stub }));
vi.mock('../ModelAndProviderContext', () => ({
  useModelAndProvider: () => ({
    getCurrentModelAndProvider: async () => ({ model: 'm', provider: 'p' }),
    currentModel: 'm',
    currentProvider: 'p',
  }),
}));
vi.mock('../../hooks/useAudioRecorder', () => ({
  useAudioRecorder: () => ({
    isEnabled: false,
    dictationProvider: null,
    isRecording: false,
    isTranscribing: false,
    startRecording: vi.fn(),
    stopRecording: vi.fn(),
  }),
}));
vi.mock('../../acp/providers', () => ({ acpGetProviderDetails: vi.fn(async () => null) }));
vi.mock('../../utils/canonical', () => ({ fetchCanonicalModelInfo: vi.fn(async () => null) }));

const LONG = Array.from({ length: 40 }, (_, i) => `log line ${i + 1}`).join('\n');

function setup() {
  const handleSubmit = vi.fn<(input: UserInput) => void>();
  render(
    <IntlTestWrapper>
      <ChatInput
        sessionId="s1"
        handleSubmit={handleSubmit}
        chatState={ChatState.Idle}
        hasActiveRun={false}
        setView={vi.fn()}
        onWorkingDirChange={vi.fn()}
      />
    </IntlTestWrapper>
  );
  const textarea = screen.getByTestId('chat-input') as HTMLTextAreaElement;
  return { textarea, handleSubmit };
}

function paste(textarea: HTMLTextAreaElement, text: string) {
  fireEvent.paste(textarea, {
    clipboardData: { files: [], getData: (type: string) => (type === 'text/plain' ? text : '') },
  });
}

async function flush() {
  await act(async () => {
    await new Promise((r) => requestAnimationFrame(() => r(null)));
  });
}

beforeEach(() => {
  globalThis.ResizeObserver ??= class {
    observe() {}
    unobserve() {}
    disconnect() {}
  } as unknown as typeof ResizeObserver;
  document.elementsFromPoint ??= () => [];
  Object.assign(window, {
    electron: {
      ...(window as { electron?: object }).electron,
      logInfo: vi.fn(),
      getPathForFile: vi.fn(),
    },
  });
});

describe('ChatInput attachments', () => {
  it('turns a long paste into a chip in the sentence and a chip in the row', async () => {
    const { textarea } = setup();
    fireEvent.change(textarea, { target: { value: 'check ' } });
    textarea.setSelectionRange(6, 6);
    paste(textarea, LONG);
    await flush();

    expect(findTokens(textarea.value).map((t) => t.label)).toEqual(['Pasted text']);
    expect(textarea.value.startsWith(`check ${TOKEN_START}`)).toBe(true);
    expect(screen.getByTestId('composer-chip-layer')).toBeTruthy();
    expect(screen.getByTestId('attachment-row').textContent).toContain('40 lines');
  });

  it('leaves a short paste in the text', async () => {
    const { textarea } = setup();
    paste(textarea, 'just a line');
    await flush();
    expect(screen.queryByTestId('attachment-row')).toBeNull();
  });

  it('sends [name] in the sentence and the pasted text under it', async () => {
    const { textarea, handleSubmit } = setup();
    fireEvent.change(textarea, { target: { value: 'what is in ' } });
    textarea.setSelectionRange(11, 11);
    paste(textarea, LONG);
    await flush();
    fireEvent.keyDown(textarea, { key: 'Enter' });

    expect(handleSubmit).toHaveBeenCalledTimes(1);
    const msg = handleSubmit.mock.calls[0][0].msg;
    expect(msg).toBe(
      `what is in [Pasted text]\n\n<attachment name="Pasted text">\n${LONG}\n</attachment>`
    );
  });

  it('removes the attachment with Backspace right after its chip', async () => {
    const { textarea } = setup();
    paste(textarea, LONG);
    await flush();
    const token = findTokens(textarea.value)[0];
    textarea.setSelectionRange(token.end, token.end);
    fireEvent.keyDown(textarea, { key: 'Backspace' });
    await flush();

    expect(findTokens(textarea.value)).toEqual([]);
    expect(screen.queryByTestId('attachment-row')).toBeNull();
  });

  it('removes the chip from the sentence when its X in the row is clicked', async () => {
    const { textarea } = setup();
    fireEvent.change(textarea, { target: { value: 'see ' } });
    textarea.setSelectionRange(4, 4);
    paste(textarea, LONG);
    await flush();
    fireEvent.click(screen.getByTestId('attachment-row').querySelector('button[aria-label]')!);
    await flush();

    expect(findTokens(textarea.value)).toEqual([]);
    expect(textarea.value.trim()).toBe('see');
  });
});
