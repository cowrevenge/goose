import React, { useRef, useState, useEffect, useMemo, useCallback } from 'react';
import { ArrowUp } from 'lucide-react';
import { Tooltip, TooltipContent, TooltipTrigger } from './ui/Tooltip';
import { Button } from './ui/button';
import type { View } from '../utils/navigationUtils';
import Stop from './ui/Stop';
import { Attach, Microphone } from './icons';
import { ChatState } from '../types/chatState';
import debounce from 'lodash/debounce';
import { LocalMessageStorage } from '../utils/localMessageStorage';
import { DirSwitcher } from './bottom_menu/DirSwitcher';
import { GitBranchIndicator } from './GitBranchIndicator';
import ModelsBottomBar from './settings/models/bottom_bar/ModelsBottomBar';
import { BottomMenuExtensionSelection } from './bottom_menu/BottomMenuExtensionSelection';
import { LoopToggle } from './bottom_menu/LoopToggle';
import { ImageModelPicker } from './bottom_menu/ImageModelPicker';
import { WEB } from '../web/webFlags';
import { WebModelChip } from '../web/WebModelChip';
import { WebThinkingChip } from '../web/WebThinkingChip';
import { webProfileContextLimit } from '../web/webContextLimit';
import { cn } from '../utils';
import { useModelAndProvider } from './ModelAndProviderContext';
import { acpGetProviderDetails } from '../acp/providers';
import { useAudioRecorder } from '../hooks/useAudioRecorder';
import { useFocusOnTyping } from '../hooks/useFocusOnTyping';
import { toastError } from '../toasts';
import MentionPopover, { DisplayItemWithMatch } from './MentionPopover';
import { COST_TRACKING_ENABLED } from '../updates';
import { CostTracker } from './bottom_menu/CostTracker';
import { ContextWindowIndicator } from './bottom_menu/ContextWindowIndicator';
import { ContextXrayDialog } from './context_xray/ContextXrayDialog';
import { DroppedFile, useFileDrop } from '../hooks/useFileDrop';
import { Recipe } from '../recipe';
import { MessageQueue, QueuedMessage } from './MessageQueue';
import { detectInterruption } from '../utils/interruptionDetector';
import type { Message } from '../types/message';
import { getInitialWorkingDir } from '../utils/workingDir';
import { getPredefinedModelsFromEnv } from './settings/models/predefinedModelsUtils';
import { trackFileAttached, trackVoiceDictation } from '../utils/analytics';
import { getNavigationShortcutText } from '../utils/keyboardShortcuts';
import { UserInput, ImageData } from '../types/message';
import { compressImageDataUrl } from '../utils/conversionUtils';
import { fetchCanonicalModelInfo } from '../utils/canonical';
import { getTextDirection } from '../utils/textDirection';
import ComposerChipLayer, { chipCloseAt } from './composer/ComposerChipLayer';
import AttachmentRow, { type AttachmentRowItem } from './composer/AttachmentRow';
import {
  type ComposerAttachment,
  findTokens,
  hasTokens,
  insertToken,
  isLongPaste,
  lineCount,
  orphansToText,
  removeLabel,
  removeSpan,
  serializeForModel,
  textWithoutTokens,
  toMarkerText,
  type TokenSpan,
  uniqueLabel,
} from './composer/attachments';
import { defineMessages, useIntl } from '../i18n';
import TurndownService from 'turndown';
import type { NextChatExtensionDraft } from '../utils/nextChatExtensions';
import { LiveVoiceButton } from './LiveVoiceButton';
import type { LiveVoiceAvailabilityResponse_unstable } from '@aaif/goose-acp-client';
import { isLiveVoiceActive, type LiveVoiceController } from '../liveVoice/useLiveVoice';

const turndown = new TurndownService({
  headingStyle: 'atx',
  bulletListMarker: '-',
  codeBlockStyle: 'fenced',
});

turndown.addRule('complexLinks', {
  filter: (node) => {
    return (
      node.nodeName === 'A' && !!node.getAttribute('href') && /\n/.test(node.textContent || '')
    );
  },
  replacement: (content, node) => {
    const el = node as HTMLElement;
    const href = el.getAttribute('href')!;
    const label = content.replace(/\n+/g, ' ').trim();
    return `[${label}](${href})`;
  },
});

interface PastedImage {
  id: string;
  dataUrl: string;
  isLoading: boolean;
  error?: string;
}

type ChatInputLiveVoice = Pick<LiveVoiceController, 'phase' | 'muted' | 'stop' | 'toggleMute'> & {
  availability: LiveVoiceAvailabilityResponse_unstable | null;
  activeInAnotherSession: boolean;
  start: () => Promise<void>;
};

const moveQueuedMessageToFront = (
  messages: QueuedMessage[],
  messageId: string
): QueuedMessage[] => {
  const selectedMessage = messages.find((msg) => msg.id === messageId);
  if (!selectedMessage) return messages;
  return [selectedMessage, ...messages.filter((msg) => msg.id !== messageId)];
};

const removeQueuedMessage = (messages: QueuedMessage[], messageId: string): QueuedMessage[] =>
  messages.filter((msg) => msg.id !== messageId);

const MAX_IMAGES_PER_MESSAGE = 10;
// The textarea's padding and type: the chip layer behind it uses the same, so they line up exactly.
const COMPOSER_TEXT_CLASSES = 'px-3 pt-3 pb-1.5 text-sm';

const TOKEN_LIMIT_DEFAULT = 128000; // used before a session has a backend-resolved limit

// Manual compact trigger message - must match backend constant
const MANUAL_COMPACT_TRIGGER = '/compact';

const i18n = defineMessages({
  dictationError: {
    id: 'chatInput.dictationError',
    defaultMessage: 'Dictation Error',
  },
  removeImage: {
    id: 'chatInput.removeImage',
    defaultMessage: 'Remove image',
  },
  removeFile: {
    id: 'chatInput.removeFile',
    defaultMessage: 'Remove file',
  },
  pastedText: {
    id: 'chatInput.pastedText',
    defaultMessage: 'Pasted text',
  },
  pastedImage: {
    id: 'chatInput.pastedImage',
    defaultMessage: 'Pasted image',
  },
  unknownType: {
    id: 'chatInput.unknownType',
    defaultMessage: 'Unknown type',
  },
  waitingForImages: {
    id: 'chatInput.waitingForImages',
    defaultMessage: 'Waiting for images to save...',
  },
  processingDroppedFiles: {
    id: 'chatInput.processingDroppedFiles',
    defaultMessage: 'Processing dropped files...',
  },
  recording: {
    id: 'chatInput.recording',
    defaultMessage: 'Recording...',
  },
  transcribing: {
    id: 'chatInput.transcribing',
    defaultMessage: 'Transcribing...',
  },
  restartingSession: {
    id: 'chatInput.restartingSession',
    defaultMessage: 'Restarting session...',
  },
  typeMessage: {
    id: 'chatInput.typeMessage',
    defaultMessage: 'Type a message to send',
  },
  send: {
    id: 'chatInput.send',
    defaultMessage: 'Send',
  },
  waitingForCancellation: {
    id: 'chatInput.waitingForCancellation',
    defaultMessage: 'Waiting for cancellation to finish',
  },
  failedToReadImage: {
    id: 'chatInput.failedToReadImage',
    defaultMessage: 'Failed to read image file',
  },
  viewEditRecipe: {
    id: 'chatInput.viewEditRecipe',
    defaultMessage: 'View/Edit Recipe',
  },
});

interface ChatInputProps {
  sessionId: string | null;
  handleSubmit: (input: UserInput) => void;
  chatState: ChatState;
  hasActiveRun: boolean;
  onStop?: () => void;
  onSteerQueuedMessage?: (input: UserInput) => Promise<boolean>;
  pauseQueueOnStop?: boolean;
  queueProcessingBlocked?: boolean;
  commandHistory?: string[];
  initialValue?: string;
  /**
   * Unsent input, held above the route outlet so it outlives the unmount.
   * Only New Chat passes it: every other chat stays mounted in
   * `ChatSessionsContainer` and keeps its text in local state.
   */
  draftRef?: React.RefObject<string>;
  droppedFiles?: DroppedFile[];
  onFilesProcessed?: () => void;
  setView: (view: View) => void;
  totalTokens?: number;
  contextLimit?: number;
  accumulatedInputTokens?: number;
  accumulatedOutputTokens?: number;
  accumulatedCost?: number | null;
  messages?: Message[];
  disableAnimation?: boolean;
  recipe?: Recipe | null;
  recipeId?: string | null;
  initialPrompt?: string;
  append?: (message: Message) => void;
  onWorkingDirChange: (newDir: string) => Promise<void> | void;
  inputRef?: React.RefObject<HTMLTextAreaElement | null>;
  sessionModel?: string | null;
  sessionProvider?: string | null;
  sessionLoaded?: boolean;
  workingDir?: string | null;
  latestInference?: Message['metadata']['inference'] | null;
  nextChatExtensionDraft?: NextChatExtensionDraft;
  onNextChatExtensionDraftChange?: (draft: NextChatExtensionDraft) => void;
  liveVoice?: ChatInputLiveVoice;
  appendQuote?: string | null;
  onAppendQuoteConsumed?: () => void;
}

export default function ChatInput({
  sessionId,
  handleSubmit,
  chatState = ChatState.Idle,
  hasActiveRun,
  onStop,
  onSteerQueuedMessage,
  pauseQueueOnStop = false,
  queueProcessingBlocked = false,
  commandHistory = [],
  initialValue = '',
  draftRef,
  droppedFiles = [],
  onFilesProcessed,
  setView,
  totalTokens,
  contextLimit,
  accumulatedInputTokens,
  accumulatedOutputTokens,
  accumulatedCost,
  messages = [],
  disableAnimation = false,
  recipe: _recipe,
  recipeId: _recipeId,
  initialPrompt,
  append: _append,
  onWorkingDirChange,
  inputRef,
  sessionModel,
  sessionProvider,
  sessionLoaded,
  workingDir,
  latestInference,
  nextChatExtensionDraft,
  onNextChatExtensionDraftChange,
  liveVoice,
  appendQuote,
  onAppendQuoteConsumed,
}: ChatInputProps) {
  const [_value, setValue] = useState(initialValue);
  const [displayValue, setDisplayValue] = useState(initialValue); // For immediate visual feedback
  const [isFocused, setIsFocused] = useState(false);
  const [pastedImages, setPastedImages] = useState<PastedImage[]>([]);
  const [isFilePickerOpen, setIsFilePickerOpen] = useState(false);

  // Every path that puts text in the input goes through here, so the draft cannot
  // miss one: typing, dictation, link paste, history, file and mention insertion.
  const applyInputValue = useCallback(
    (next: string) => {
      setDisplayValue(next);
      setValue(next);
      if (draftRef) {
        draftRef.current = next;
      }
    },
    [draftRef]
  );

  // Derived state - chatState != Idle means we're in some form of loading state
  const isLoading = chatState !== ChatState.Idle;
  const liveVoiceBlocksSubmission = liveVoice ? isLiveVoiceActive(liveVoice.phase) : false;
  const isSubmissionBusy = isLoading || hasActiveRun || liveVoiceBlocksSubmission;
  const isSubmissionBusyRef = useRef(isSubmissionBusy);
  const composerDir = useMemo(() => getTextDirection(displayValue) ?? undefined, [displayValue]);
  const queueProcessingBlockedRef = useRef(queueProcessingBlocked);
  const wasSubmissionBusyRef = useRef(isSubmissionBusy);
  const wasQueueProcessingBlockedRef = useRef(queueProcessingBlocked);
  isSubmissionBusyRef.current = isSubmissionBusy;
  queueProcessingBlockedRef.current = queueProcessingBlocked;

  // Queue functionality - ephemeral, only exists in memory for this chat instance
  const [queuedMessages, setQueuedMessages] = useState<QueuedMessage[]>([]);
  const queuePausedRef = useRef(false);
  const editingMessageIdRef = useRef<string | null>(null);
  const sendAfterStopMessageIdRef = useRef<string | null>(null);
  const sendNowInFlightMessageIdsRef = useRef<Set<string>>(new Set());
  const [sendNowInFlightMessageIds, setSendNowInFlightMessageIds] = useState<ReadonlySet<string>>(
    new Set()
  );
  const [lastInterruption, setLastInterruption] = useState<string | null>(null);

  const setSendNowInFlightMessage = useCallback((messageId: string, isInFlight: boolean) => {
    const nextMessageIds = new Set(sendNowInFlightMessageIdsRef.current);
    if (isInFlight) {
      nextMessageIds.add(messageId);
    } else {
      nextMessageIds.delete(messageId);
    }
    sendNowInFlightMessageIdsRef.current = nextMessageIds;
    setSendNowInFlightMessageIds(nextMessageIds);
  }, []);

  const pauseRemainingQueue = useCallback(() => {
    queuePausedRef.current = true;
  }, []);

  const clearPendingSendAfterStop = useCallback((messageId?: string) => {
    if (!messageId || sendAfterStopMessageIdRef.current === messageId) {
      sendAfterStopMessageIdRef.current = null;
    }
  }, []);

  const clearQueueState = useCallback(() => {
    queuePausedRef.current = false;
    sendAfterStopMessageIdRef.current = null;
    setLastInterruption(null);
  }, []);

  const dropdownRef: React.RefObject<HTMLDivElement> = useRef<HTMLDivElement>(
    null
  ) as React.RefObject<HTMLDivElement>;
  const intl = useIntl();
  const {
    getCurrentModelAndProvider,
    currentModel: configModel,
    currentProvider: configProvider,
  } = useModelAndProvider();

  // Local override for when the user changes the model in the modal,
  // before the session object is re-fetched from the backend.
  const [modelOverride, setModelOverride] = useState<{ model: string; provider: string } | null>(
    null
  );
  const effectiveModel = modelOverride?.model ?? sessionModel ?? configModel;
  const effectiveProvider = modelOverride?.provider ?? sessionProvider ?? configProvider;

  // Clear override when the underlying data catches up (session props for
  // active chats, config defaults for Hub / no-session contexts).
  useEffect(() => {
    if (!modelOverride) return;
    const sessionCaughtUp =
      sessionModel === modelOverride.model && sessionProvider === modelOverride.provider;
    const configCaughtUp =
      !sessionId &&
      configModel === modelOverride.model &&
      configProvider === modelOverride.provider;
    if (sessionCaughtUp || configCaughtUp) {
      setModelOverride(null);
    }
  }, [sessionModel, sessionProvider, configModel, configProvider, sessionId, modelOverride]);
  const [tokenLimit, setTokenLimit] = useState<number>(TOKEN_LIMIT_DEFAULT);
  const [contextXrayOpen, setContextXrayOpen] = useState(false);
  const [workingDirOverride, setWorkingDirOverride] = useState<string | null>(null);
  const currentWorkingDir = workingDirOverride ?? workingDir ?? getInitialWorkingDir();

  // Hide non-essential bottom-bar controls when the chat input is narrow.
  // Only the model selector, mic, and send button remain visible.
  const bottomBarRef = useRef<HTMLDivElement>(null);
  const [isBottomBarNarrow, setIsBottomBarNarrow] = useState(false);
  useEffect(() => {
    const el = bottomBarRef.current;
    if (!el) return;
    const observer = new ResizeObserver((entries) => {
      const width = entries[0]?.contentRect.width ?? 0;
      setIsBottomBarNarrow(width < 480);
    });
    observer.observe(el);
    return () => observer.disconnect();
  }, []);

  useEffect(() => {
    setWorkingDirOverride(null);
  }, [sessionId, workingDir]);

  // Save queue state (paused/interrupted) to storage
  useEffect(() => {
    try {
      window.sessionStorage.setItem('goose-queue-paused', JSON.stringify(queuePausedRef.current));
    } catch (error) {
      console.error('Error saving queue pause state:', error);
    }
  }, [queuedMessages]); // Save when queue changes

  useEffect(() => {
    try {
      window.sessionStorage.setItem('goose-queue-interruption', JSON.stringify(lastInterruption));
    } catch (error) {
      console.error('Error saving queue interruption state:', error);
    }
  }, [lastInterruption]);

  // Cleanup effect - save final state on component unmount
  useEffect(() => {
    return () => {
      // Save final queue state when component unmounts
      try {
        window.sessionStorage.setItem('goose-queue-paused', JSON.stringify(queuePausedRef.current));
        window.sessionStorage.setItem('goose-queue-interruption', JSON.stringify(lastInterruption));
      } catch (error) {
        console.error('Error saving queue state on unmount:', error);
      }
    };
  }, [lastInterruption]); // Include lastInterruption in dependency array

  // Queue processing
  useEffect(() => {
    const becameAvailable = wasSubmissionBusyRef.current && !isSubmissionBusy;
    const becameUnblocked = wasQueueProcessingBlockedRef.current && !queueProcessingBlocked;
    const hasSendNowInFlight = sendNowInFlightMessageIdsRef.current.size > 0;

    if (
      (becameAvailable || (becameUnblocked && !isSubmissionBusy)) &&
      !queueProcessingBlocked &&
      !hasSendNowInFlight &&
      queuedMessages.length > 0
    ) {
      const pendingSendAfterStopId = sendAfterStopMessageIdRef.current;
      const messageToSend = pendingSendAfterStopId
        ? queuedMessages.find((message) => message.id === pendingSendAfterStopId)
        : queuedMessages[0];

      if (pendingSendAfterStopId && !messageToSend) {
        clearPendingSendAfterStop(pendingSendAfterStopId);
        wasSubmissionBusyRef.current = isSubmissionBusy;
        wasQueueProcessingBlockedRef.current = queueProcessingBlocked;
        return;
      }

      if (!messageToSend) {
        wasSubmissionBusyRef.current = isSubmissionBusy;
        wasQueueProcessingBlockedRef.current = queueProcessingBlocked;
        return;
      }

      const shouldSendAfterStop = pendingSendAfterStopId === messageToSend.id;
      const shouldProcessQueue = !queuePausedRef.current || lastInterruption || shouldSendAfterStop;

      if (shouldProcessQueue) {
        LocalMessageStorage.addMessage(messageToSend.content);
        handleSubmit({ msg: messageToSend.content, images: messageToSend.images });
        if (shouldSendAfterStop) {
          clearPendingSendAfterStop(messageToSend.id);
        }
        setQueuedMessages((prev) => {
          const newQueue = shouldSendAfterStop
            ? removeQueuedMessage(prev, messageToSend.id)
            : prev.slice(1);
          // If queue becomes empty after processing, clear the paused state
          if (newQueue.length === 0) {
            clearQueueState();
          } else if (shouldSendAfterStop) {
            pauseRemainingQueue();
          }
          return newQueue;
        });

        // Clear the interruption flag after processing the interruption message
        if (lastInterruption) {
          setLastInterruption(null);
          // Keep the queue paused after sending the interruption message
          // User can manually resume if they want to continue with queued messages
          pauseRemainingQueue();
        }
      }
    }
    wasSubmissionBusyRef.current = isSubmissionBusy;
    wasQueueProcessingBlockedRef.current = queueProcessingBlocked;
  }, [
    isSubmissionBusy,
    queueProcessingBlocked,
    queuedMessages,
    handleSubmit,
    lastInterruption,
    clearPendingSendAfterStop,
    clearQueueState,
    pauseRemainingQueue,
  ]);
  const [mentionPopover, setMentionPopover] = useState<{
    isOpen: boolean;
    position: { x: number; y: number };
    query: string;
    mentionStart: number;
    selectedIndex: number;
    isSlashCommand: boolean;
  }>({
    isOpen: false,
    position: { x: 0, y: 0 },
    query: '',
    mentionStart: -1,
    selectedIndex: 0,
    isSlashCommand: false,
  });
  const mentionPopoverRef = useRef<{
    getDisplayFiles: () => DisplayItemWithMatch[];
    selectFile: (index: number) => void;
  }>(null);

  // Audio recorder hook for voice dictation
  const {
    isEnabled,
    dictationProvider,
    isRecording,
    isTranscribing,
    startRecording,
    stopRecording,
  } = useAudioRecorder({
    onTranscription: (text) => {
      trackVoiceDictation('transcribed');

      let filteredText = text.replace(/\([^)]*\)/g, '').trim();

      if (!filteredText) {
        return;
      }

      const shouldAutoSubmit = /\bsubmit[.,!?;'"\s]*$/i.test(filteredText);

      const cleanedText = shouldAutoSubmit
        ? filteredText.replace(/\bsubmit[.,!?;'"\s]*$/i, '').trim()
        : filteredText;

      const newValue =
        displayValue.trim() && cleanedText
          ? `${displayValue.trim()} ${cleanedText}`
          : displayValue.trim() || cleanedText;

      applyInputValue(newValue);

      if (shouldAutoSubmit && newValue.trim()) {
        trackVoiceDictation('auto_submit');
        setTimeout(() => {
          performSubmit(newValue);
        }, 100);
      } else {
        textAreaRef.current?.focus();
      }
    },
    onError: (message) => {
      const errorType = 'DictationError';
      trackVoiceDictation('error', undefined, errorType);
      toastError({
        title: intl.formatMessage(i18n.dictationError),
        msg: message,
      });
    },
  });
  const internalTextAreaRef = useRef<HTMLTextAreaElement>(null);
  const textAreaRef = inputRef || internalTextAreaRef;
  const timeoutRefsRef = useRef<Set<ReturnType<typeof setTimeout>>>(new Set());

  useEffect(() => {
    // The draft is restored here rather than through `initialValue`, because this
    // effect also runs on mount and would overwrite a value seeded into `useState`.
    // It stays a ref for the same reason: a prop that changed on every keystroke
    // would re-run this effect and reset the state it clears below.
    const restored = draftRef?.current || initialValue;
    setValue(restored);
    setDisplayValue(restored);
    setPastedImages([]);
    setHistoryIndex(-1);
    setIsInGlobalHistory(false);
    setHasUserTyped(false);
  }, [initialValue, draftRef]);

  useEffect(() => {
    if (initialPrompt && messages.length === 0) {
      setDisplayValue(initialPrompt);
      setValue(initialPrompt);
      setTimeout(() => {
        textAreaRef.current?.focus();
      }, 0);
    }
  }, [initialPrompt, messages.length, textAreaRef]);

  useEffect(() => {
    if (!appendQuote) return;
    const blockquote = appendQuote
      .split('\n')
      .map((line) => `> ${line}`)
      .join('\n');
    applyInputValue((_value ? _value + '\n\n' : '') + blockquote + '\n\n');
    setTimeout(() => textAreaRef.current?.focus(), 0);
    onAppendQuoteConsumed?.();
  }, [appendQuote]); // eslint-disable-line react-hooks/exhaustive-deps

  const [isComposing, setIsComposing] = useState(false);
  const [historyIndex, setHistoryIndex] = useState(-1);
  const [savedInput, setSavedInput] = useState('');
  const [isInGlobalHistory, setIsInGlobalHistory] = useState(false);
  const [hasUserTyped, setHasUserTyped] = useState(false);

  // Use shared file drop hook for ChatInput
  const {
    droppedFiles: localDroppedFiles,
    setDroppedFiles: setLocalDroppedFiles,
    addFiles: addLocalFiles,
    handleDrop: handleLocalDrop,
    handleDragOver: handleLocalDragOver,
    rejectUnsupportedFiles,
  } = useFileDrop();

  // Merge local dropped files with parent dropped files
  const allDroppedFiles = useMemo(
    () => [...droppedFiles, ...localDroppedFiles],
    [droppedFiles, localDroppedFiles]
  );

  // ---- attachments: a chip in the sentence (a token in the text) and the row above the input ----
  // Pastes become attachments of their own; images and files come from pastedImages / the dropped files.
  const [pastedTexts, setPastedTexts] = useState<ComposerAttachment[]>([]);
  const labelsRef = useRef(new Map<string, string>());
  const tokenizedRef = useRef(new Set<string>());
  const displayValueRef = useRef(displayValue);
  displayValueRef.current = displayValue;
  const lastCaretRef = useRef(0);

  const labelFor = (id: string, name: string): string => {
    let label = labelsRef.current.get(id);
    if (!label) {
      label = uniqueLabel(name, new Set(labelsRef.current.values()));
      labelsRef.current.set(id, label);
    }
    return label;
  };

  // In the order the images are sent (convertImagesToImageData): pasted first, then dropped.
  const composerAttachments: ComposerAttachment[] = (() => {
    const out: ComposerAttachment[] = [];
    let imageIndex = 0;
    let pastedNumber = 0;
    for (const img of pastedImages) {
      if (img.error) continue;
      pastedNumber += 1;
      const sendable = !!img.dataUrl && !img.isLoading;
      out.push({
        id: img.id,
        kind: 'image',
        label: labelFor(img.id, `${intl.formatMessage(i18n.pastedImage)} ${pastedNumber}`),
        imageIndex: sendable ? imageIndex++ : undefined,
      });
    }
    const files = allDroppedFiles.filter((f) => !f.error || f.uploadedToBox);
    for (const file of files.filter((f) => f.isImage)) {
      const sendable = !!file.dataUrl && !file.isLoading;
      out.push({
        id: file.id,
        kind: 'image',
        label: labelFor(file.id, file.name),
        path: file.path,
        imageIndex: sendable ? imageIndex++ : undefined,
      });
    }
    for (const file of files.filter((f) => !f.isImage)) {
      // A file whose bytes are ON THE BOX travels as a path even when it is not text-like: that is the
      // whole point of the upload (web only - see web/webUpload.ts). Inline content still wins for text.
      const isText = file.textContent != null;
      out.push({
        id: file.id,
        kind: isText ? 'text' : 'file',
        label: labelFor(file.id, file.name),
        path: file.path,
        content: file.textContent,
      });
    }
    for (const paste of pastedTexts) {
      out.push({ ...paste, label: labelFor(paste.id, paste.label) });
    }
    return out;
  })();
  const attachmentIds = composerAttachments.map((a) => `${a.id}:${a.label}`).join('|');

  // A chip whose picture has not finished loading is not submittable yet. Submitting on Enter
  // anyway sends the [label] and leaves the image behind - on a new chat that is what made an
  // empty chat: a blank turn was written and the picture never arrived.
  const imageAttachmentPending = composerAttachments.some(
    (a) => a.kind === 'image' && a.imageIndex == null
  );
  // Web: a file whose bytes are still on their way to the box is not submittable yet. Sending now would
  // emit `<attachment name="x" />` with no path - the exact empty reference that made attach useless
  // once already (see web/webUpload.ts).
  const boxUploadPending = allDroppedFiles.some((f) => f.uploading);
  const hasSendableImage =
    pastedImages.some((img) => img.dataUrl && !img.error && !img.isLoading) ||
    allDroppedFiles.some((f) => f.isImage && f.dataUrl && !f.error && !f.isLoading);
  // True when something was typed beyond the chips themselves.
  const hasTextBeyondChips = textWithoutTokens(displayValue).trim().length > 0;
  // A pasted block of text, a text file or a dropped file is content in its own right, but only
  // once it has actually been read.
  const hasReadyNonImageAttachment = composerAttachments.some((a) =>
    a.kind === 'text' ? a.content != null : a.kind === 'file' && !!a.path
  );


  // Removed from the row: its chip comes out of the text in the effect below, which still knows its label.
  const dropAttachment = useCallback(
    (id: string) => {
      setPastedImages((prev) => prev.filter((img) => img.id !== id));
      setPastedTexts((prev) => prev.filter((t) => t.id !== id));
      setLocalDroppedFiles((prev) => prev.filter((f) => f.id !== id));
      if (onFilesProcessed && droppedFiles.some((f) => f.id === id)) {
        onFilesProcessed();
      }
    },
    [droppedFiles, onFilesProcessed, setLocalDroppedFiles]
  );

  // Its chip already left the text (Backspace, an edit, its X in the text).
  const removeAttachment = useCallback(
    (id: string) => {
      tokenizedRef.current.delete(id);
      labelsRef.current.delete(id);
      dropAttachment(id);
    },
    [dropAttachment]
  );

  const idForLabel = (label: string): string | undefined => {
    for (const [id, l] of labelsRef.current) if (l === label) return id;
    return undefined;
  };

  // Files dropped on the chat (outside the input) arrive from the parent; once read they move here, so
  // removing one removes only that one (the parent can only clear all of its files at once).
  useEffect(() => {
    if (droppedFiles.length === 0 || droppedFiles.some((f) => f.isLoading)) return;
    setLocalDroppedFiles((prev) => [...prev, ...droppedFiles]);
    onFilesProcessed?.();
  }, [droppedFiles]); // eslint-disable-line react-hooks/exhaustive-deps

  // Every attachment has its chip in the text: a new one gets a chip at the caret, a removed one loses it.
  useEffect(() => {
    let text = displayValueRef.current;
    const present = new Set(composerAttachments.map((a) => a.id));
    for (const id of [...tokenizedRef.current]) {
      if (present.has(id)) continue;
      const label = labelsRef.current.get(id);
      if (label) text = removeLabel(text, label);
      tokenizedRef.current.delete(id);
      labelsRef.current.delete(id);
    }
    let caret: number | null = null;
    const textarea = textAreaRef.current;
    for (const a of composerAttachments) {
      if (tokenizedRef.current.has(a.id)) continue;
      const at =
        caret ??
        (textarea && document.activeElement === textarea ? textarea.selectionStart : text.length);
      const next = insertToken(text, at, a.kind, a.label);
      text = next.text;
      caret = next.caret;
      tokenizedRef.current.add(a.id);
    }
    if (text !== displayValueRef.current) {
      applyInputValue(text);
      if (caret != null && textarea) {
        const pos = caret;
        requestAnimationFrame(() => textarea.setSelectionRange(pos, pos));
      }
    }
  }, [attachmentIds]); // eslint-disable-line react-hooks/exhaustive-deps

  // A chip whose attachment is gone (a draft or a history entry) turns back into plain [name].
  useEffect(() => {
    if (!hasTokens(displayValue)) return;
    const known = new Set<string>();
    for (const id of tokenizedRef.current) {
      const label = labelsRef.current.get(id);
      if (label) known.add(label);
    }
    const fixed = orphansToText(displayValue, known);
    if (fixed !== displayValue) applyInputValue(fixed);
  }, [displayValue]); // eslint-disable-line react-hooks/exhaustive-deps

  const removeTokenSpan = (span: TokenSpan) => {
    const next = removeSpan(displayValueRef.current, span);
    const id = idForLabel(span.label);
    if (id) tokenizedRef.current.delete(id);
    applyInputValue(next.text);
    if (id) removeAttachment(id);
    const textarea = textAreaRef.current;
    if (textarea) requestAnimationFrame(() => textarea.setSelectionRange(next.caret, next.caret));
  };

  const removeByLabel = (label: string) => {
    const span = findTokens(displayValueRef.current).find((t) => t.label === label);
    if (span) removeTokenSpan(span);
  };

  // The caret never stops inside a chip: it jumps to the side it came from (selections take whole chips).
  const handleSelect = (evt: React.SyntheticEvent<HTMLTextAreaElement>) => {
    const textarea = evt.currentTarget;
    const { selectionStart: start, selectionEnd: end } = textarea;
    if (!hasTokens(textarea.value)) {
      lastCaretRef.current = end;
      return;
    }
    const spans = findTokens(textarea.value);
    if (start === end) {
      const t = spans.find((s) => start > s.start && start < s.end);
      if (t) {
        const pos = lastCaretRef.current >= t.end ? t.start : t.end;
        textarea.setSelectionRange(pos, pos);
        lastCaretRef.current = pos;
        return;
      }
      lastCaretRef.current = start;
      return;
    }
    let s = start;
    let e = end;
    for (const t of spans) {
      if (s > t.start && s < t.end) s = t.start;
      if (e > t.start && e < t.end) e = t.end;
    }
    if (s !== start || e !== end) textarea.setSelectionRange(s, e);
  };

  const handleChipMouseMove = (evt: React.MouseEvent<HTMLTextAreaElement>) => {
    if (!hasTokens(displayValue)) return;
    evt.currentTarget.style.cursor = chipCloseAt(evt.clientX, evt.clientY) ? 'pointer' : '';
  };

  const handleChipMouseDown = (evt: React.MouseEvent<HTMLTextAreaElement>) => {
    if (!hasTokens(displayValue)) return;
    const label = chipCloseAt(evt.clientX, evt.clientY);
    if (label == null) return;
    evt.preventDefault();
    removeByLabel(label);
  };

  const attachmentRowItems: AttachmentRowItem[] = [
    ...pastedImages
      .filter((img) => img.error)
      .map((img) => ({ id: img.id, kind: 'image' as const, label: '', error: img.error })),
    ...allDroppedFiles
      .filter((f) => f.error)
      .map((f) => ({ id: f.id, kind: 'file' as const, label: f.name, error: f.error })),
    ...composerAttachments.map((a) => {
      const img = pastedImages.find((p) => p.id === a.id);
      const dropped = allDroppedFiles.find((f) => f.id === a.id);
      return {
        id: a.id,
        kind: a.kind,
        label: a.label,
        thumbnail: img?.dataUrl || dropped?.dataUrl,
        isLoading: img?.isLoading || dropped?.isLoading,
        content: a.content,
        detail:
          a.kind === 'text' && a.content != null
            ? `${lineCount(a.content)} lines`
            : a.kind === 'file'
              ? a.label.split('.').pop()?.toUpperCase()
              : undefined,
        path: a.path,
      };
    }),
  ];

  useEffect(() => {
    if (textAreaRef.current) {
      textAreaRef.current.focus();
    }
  }, [textAreaRef]);

  useFocusOnTyping(textAreaRef, !isRecording);

  // Load providers and get current model's token limit
  const loadProviderDetails = async () => {
    try {
      // Web build: staff have no Desktop provider catalogue, so every resolution below would fall
      // through to TOKEN_LIMIT_DEFAULT and the composer would read '0 / 128k' for a 262k model. Ask OUR
      // backend for the context the profile's vLLM server was actually started with (cow/web/profiles.yaml).
      if (WEB.contextFromProfiles) {
        const profileLimit = await webProfileContextLimit();
        if (profileLimit) {
          setTokenLimit(profileLimit);
          return;
        }
      }
      if (sessionId) {
        setTokenLimit(0);
        return;
      }

      // Use effective model/provider (includes overrides from in-session model changes),
      // fall back to config defaults
      let model = effectiveModel;
      let provider = effectiveProvider;
      if (!model || !provider) {
        const configModelAndProvider = await getCurrentModelAndProvider();
        model = configModelAndProvider.model;
        provider = configModelAndProvider.provider;
      }
      if (!model || !provider) {
        return;
      }

      // Priority 1: Check predefined models from environment
      const predefinedModels = getPredefinedModelsFromEnv();
      const predefinedModel = predefinedModels.find((m) => m.name === model);
      if (predefinedModel?.context_limit) {
        setTokenLimit(predefinedModel.context_limit);
        return;
      }

      // Priority 2: Check canonical model info (source of truth)
      const canonicalInfo = await fetchCanonicalModelInfo(provider, model);
      if (canonicalInfo?.contextLimit) {
        setTokenLimit(canonicalInfo.contextLimit);
        return;
      }

      // Priority 3: Fall back to provider metadata known_models (may be outdated)
      const currentProvider = await acpGetProviderDetails(provider);
      if (currentProvider?.metadata?.known_models) {
        const modelConfig = currentProvider.metadata.known_models.find((m) => m.name === model);
        if (modelConfig?.context_limit) {
          setTokenLimit(modelConfig.context_limit);
          return;
        }
      }

      // Priority 4: Use default if nothing else found
      setTokenLimit(TOKEN_LIMIT_DEFAULT);
    } catch (err) {
      console.error('Error loading providers or token limit:', err);
      // Set default limit on error
      setTokenLimit(TOKEN_LIMIT_DEFAULT);
    }
  };

  // Initial load and refresh when model changes (effective model includes overrides,
  // config model is the fallback for Hub/no-session contexts)
  useEffect(() => {
    loadProviderDetails();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [effectiveModel, effectiveProvider, configModel, configProvider, sessionId]);

  // The profile chip switching models also changes the context window (each profile is a different
  // vLLM server), so re-read the limit when it says it switched.
  useEffect(() => {
    if (!WEB.contextFromProfiles) return;
    const onProfile = () => void loadProviderDetails();
    window.addEventListener('cowweb:profile-changed', onProfile);
    return () => window.removeEventListener('cowweb:profile-changed', onProfile);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  useEffect(() => {
    if (contextLimit === undefined) {
      if (sessionId) {
        setTokenLimit(0);
      }
      return;
    }

    setTokenLimit(contextLimit);
  }, [contextLimit, sessionId]);

  // Cleanup effect for component unmount - prevent memory leaks
  useEffect(() => {
    return () => {
      // Clear all tracked timeouts
      // eslint-disable-next-line react-hooks/exhaustive-deps
      const timeouts = timeoutRefsRef.current;
      timeouts.forEach((timeoutId) => {
        window.clearTimeout(timeoutId);
      });
      timeouts.clear();
    };
  }, []);

  const maxHeight = 10 * 24;

  const minTextareaHeight = 38;

  const debouncedAutosize = useMemo(
    () =>
      debounce((element: HTMLTextAreaElement) => {
        // Store current scroll position to prevent jump
        const scrollTop = element.scrollTop;

        // Temporarily set to auto to measure natural height, but use minHeight to prevent collapse
        element.style.height = `${minTextareaHeight}px`;
        const scrollHeight = element.scrollHeight;
        const newHeight = Math.max(minTextareaHeight, Math.min(scrollHeight, maxHeight));
        element.style.height = `${newHeight}px`;

        // Restore scroll position
        element.scrollTop = scrollTop;
      }, 50),
    [maxHeight, minTextareaHeight]
  );

  useEffect(() => {
    if (textAreaRef.current) {
      debouncedAutosize(textAreaRef.current);
    }
  }, [debouncedAutosize, displayValue, textAreaRef]);

  // Set consistent minimum height when displayValue is empty
  useEffect(() => {
    if (textAreaRef.current && displayValue === '') {
      textAreaRef.current.style.height = `${minTextareaHeight}px`;
    }
  }, [displayValue, textAreaRef, minTextareaHeight]);

  const handleChange = (evt: React.ChangeEvent<HTMLTextAreaElement>) => {
    let val = evt.target.value;
    const cursorPosition = evt.target.selectionStart;

    if (hasTokens(displayValue) || hasTokens(val)) {
      const kept = new Set(findTokens(val).map((t) => t.label));
      for (const t of findTokens(displayValue)) {
        if (kept.has(t.label)) continue;
        const id = idForLabel(t.label);
        if (id) removeAttachment(id);
      }
      val = orphansToText(val, kept);
    }

    applyInputValue(val);
    setHasUserTyped(true);
    checkForMentionOrSlash(val, cursorPosition, evt.target);
  };

  const checkForMentionOrSlash = (
    text: string,
    cursorPosition: number,
    textArea: HTMLTextAreaElement
  ) => {
    const isSlashCommand = text.startsWith('/');
    const beforeCursor = text.slice(0, cursorPosition);
    const lastAtIndex = isSlashCommand ? 0 : beforeCursor.lastIndexOf('@');

    if (lastAtIndex === -1) {
      // No @ found, close mention popover
      setMentionPopover((prev) => ({ ...prev, isOpen: false }));
      return;
    }

    // Check if there's a space between @ and cursor (which would end the mention)
    const afterAt = beforeCursor.slice(lastAtIndex + 1);
    if (afterAt.includes(' ') || afterAt.includes('\n')) {
      setMentionPopover((prev) => ({ ...prev, isOpen: false }));
      return;
    }

    // Calculate position for the popover - position it above the chat input
    const textAreaRect = textArea.getBoundingClientRect();

    setMentionPopover((prev) => ({
      ...prev,
      isOpen: true,
      position: {
        x: textAreaRect.left,
        y: textAreaRect.top, // Position at the top of the textarea
      },
      query: afterAt,
      mentionStart: lastAtIndex,
      selectedIndex: 0, // Reset selection when query changes
      isSlashCommand,
      // filteredFiles will be populated by the MentionPopover component
    }));
  };

  const convertImagesToImageData = useCallback((): ImageData[] => {
    const pastedImageData: ImageData[] = pastedImages
      .filter((img) => img.dataUrl && !img.error && !img.isLoading)
      .map((img) => {
        const matches = img.dataUrl.match(/^data:([^;]+);base64,(.+)$/);
        if (matches) {
          return {
            data: matches[2],
            mimeType: matches[1],
          };
        }
        return null;
      })
      .filter((img): img is ImageData => img !== null);

    const droppedImageData: ImageData[] = allDroppedFiles
      .filter((file) => file.isImage && file.dataUrl && !file.error && !file.isLoading)
      .map((file) => {
        const matches = file.dataUrl!.match(/^data:([^;]+);base64,(.+)$/);
        if (matches) {
          return {
            data: matches[2],
            mimeType: matches[1],
          };
        }
        return null;
      })
      .filter((img): img is ImageData => img !== null);

    return [...pastedImageData, ...droppedImageData];
  }, [pastedImages, allDroppedFiles]);

  // The sentence with [name] markers, then each attachment under its name: text inline, files as paths.
  const appendDroppedFilePaths = useCallback(
    (text: string): string =>
      serializeForModel(
        text,
        composerAttachments.filter((a) => a.kind !== 'image' || a.imageIndex != null)
      ),
    [attachmentIds] // eslint-disable-line react-hooks/exhaustive-deps
  );

  const clearInputState = useCallback(() => {
    setDisplayValue('');
    setValue('');
    setPastedImages([]);
    setPastedTexts([]);
    tokenizedRef.current.clear();
    labelsRef.current.clear();
    if (draftRef) {
      draftRef.current = '';
    }
    if (onFilesProcessed && droppedFiles.length > 0) {
      onFilesProcessed();
    }
    if (localDroppedFiles.length > 0) {
      setLocalDroppedFiles([]);
    }
  }, [
    draftRef,
    droppedFiles.length,
    localDroppedFiles.length,
    onFilesProcessed,
    setLocalDroppedFiles,
  ]);

  const handlePaste = async (evt: React.ClipboardEvent<HTMLTextAreaElement>) => {
    if (isRecording) return;

    const files = Array.from(evt.clipboardData.files || []);
    const imageFiles = files.filter((file) => file.type.startsWith('image/'));

    const otherFiles = files.filter((file) => !file.type.startsWith('image/'));
    if (otherFiles.length > 0) {
      evt.preventDefault();
      addLocalFiles(otherFiles);
      if (imageFiles.length === 0) return;
    }

    if (imageFiles.length === 0) {
      const plain = evt.clipboardData.getData('text/plain');
      if (plain && isLongPaste(plain)) {
        evt.preventDefault();
        const textarea = evt.currentTarget;
        const start = textarea.selectionStart;
        const rest = displayValue.slice(0, start) + displayValue.slice(textarea.selectionEnd);
        const id = `paste-${Date.now()}-${Math.random().toString(36).slice(2, 7)}`;
        const label = labelFor(id, intl.formatMessage(i18n.pastedText));
        const next = insertToken(rest, start, 'text', label);
        tokenizedRef.current.add(id);
        setPastedTexts((prev) => [...prev, { id, kind: 'text', label, content: plain }]);
        applyInputValue(next.text);
        setHasUserTyped(true);
        requestAnimationFrame(() => textarea.setSelectionRange(next.caret, next.caret));
        return;
      }

      const html = evt.clipboardData.getData('text/html');
      if (html) {
        const doc = new DOMParser().parseFromString(html, 'text/html');
        const hasLinks = doc.querySelectorAll('a[href]').length > 0;
        if (hasLinks) {
          const markdown = turndown.turndown(doc.body).trim();
          if (markdown) {
            evt.preventDefault();
            const textarea = textAreaRef.current;
            if (textarea) {
              const start = textarea.selectionStart;
              const end = textarea.selectionEnd;
              const newValue =
                displayValue.substring(0, start) + markdown + displayValue.substring(end);
              const cursorPos = start + markdown.length;
              applyInputValue(newValue);
              setHasUserTyped(true);
              checkForMentionOrSlash(newValue, cursorPos, textarea);
              requestAnimationFrame(() => {
                textarea.selectionStart = textarea.selectionEnd = cursorPos;
              });
            }
          }
        }
      }
      return;
    }

    // Check if adding these images would exceed the limit
    if (pastedImages.length + imageFiles.length > MAX_IMAGES_PER_MESSAGE) {
      // Show error message to user
      setPastedImages((prev) => [
        ...prev,
        {
          id: `error-${Date.now()}`,
          dataUrl: '',
          isLoading: false,
          error: `Cannot paste ${imageFiles.length} image(s). Maximum ${MAX_IMAGES_PER_MESSAGE} images per message allowed. Currently have ${pastedImages.length}.`,
        },
      ]);

      // Remove the error message after 5 seconds with cleanup tracking
      const timeoutId = setTimeout(() => {
        setPastedImages((prev) => prev.filter((img) => !img.id.startsWith('error-')));
        timeoutRefsRef.current.delete(timeoutId);
      }, 5000);
      timeoutRefsRef.current.add(timeoutId);

      return;
    }

    evt.preventDefault();

    // Process each image file
    const newImages: PastedImage[] = [];

    for (const file of imageFiles) {
      const imageId = `img-${Date.now()}-${Math.random().toString(36).substring(2, 9)}`;

      // Add the image with loading state
      newImages.push({
        id: imageId,
        dataUrl: '',
        isLoading: true,
      });

      // Process the image asynchronously
      const reader = new FileReader();
      reader.onload = async (e) => {
        const dataUrl = e.target?.result as string;
        if (dataUrl) {
          const compressedDataUrl = await compressImageDataUrl(dataUrl);
          setPastedImages((prev) =>
            prev.map((img) =>
              img.id === imageId ? { ...img, dataUrl: compressedDataUrl, isLoading: false } : img
            )
          );
        }
      };
      reader.onerror = () => {
        console.error('Failed to read image file:', file.name);
        setPastedImages((prev) =>
          prev.map((img) =>
            img.id === imageId
              ? { ...img, error: intl.formatMessage(i18n.failedToReadImage), isLoading: false }
              : img
          )
        );
      };
      reader.readAsDataURL(file);
    }

    // Add all new images to the existing list
    setPastedImages((prev) => [...prev, ...newImages]);
  };

  // Cleanup debounced functions on unmount
  useEffect(() => {
    return () => {
      debouncedAutosize.cancel?.();
    };
  }, [debouncedAutosize]);

  // Handlers for composition events, which are crucial for proper IME behavior
  const handleCompositionStart = () => {
    setIsComposing(true);
  };

  const handleCompositionEnd = () => {
    setIsComposing(false);
  };

  const handleHistoryNavigation = (evt: React.KeyboardEvent<HTMLTextAreaElement>) => {
    const isUp = evt.key === 'ArrowUp';
    const isDown = evt.key === 'ArrowDown';

    // Only handle up/down keys with Cmd/Ctrl modifier
    if ((!isUp && !isDown) || !(evt.metaKey || evt.ctrlKey) || evt.altKey || evt.shiftKey) {
      return;
    }

    // Only prevent history navigation if the user has actively typed something
    // This allows history navigation when text is populated from history or other sources
    // but prevents it when the user is actively editing text
    if (hasUserTyped && displayValue.trim() !== '') {
      return;
    }

    evt.preventDefault();

    // Get global history once to avoid multiple calls
    const globalHistory = LocalMessageStorage.getRecentMessages() || [];

    // Save current input if we're just starting to navigate history
    if (historyIndex === -1) {
      setSavedInput(displayValue || '');
      setIsInGlobalHistory(commandHistory.length === 0);
    }

    // Determine which history we're using
    const currentHistory = isInGlobalHistory ? globalHistory : commandHistory;
    let newIndex = historyIndex;
    let newValue = '';

    // Handle navigation
    if (isUp) {
      // Moving up through history
      if (newIndex < currentHistory.length - 1) {
        // Still have items in current history
        newIndex = historyIndex + 1;
        newValue = currentHistory[newIndex];
      } else if (!isInGlobalHistory && globalHistory.length > 0) {
        // Switch to global history
        setIsInGlobalHistory(true);
        newIndex = 0;
        newValue = globalHistory[newIndex];
      }
    } else {
      // Moving down through history
      if (newIndex > 0) {
        // Still have items in current history
        newIndex = historyIndex - 1;
        newValue = currentHistory[newIndex];
      } else if (isInGlobalHistory && commandHistory.length > 0) {
        // Switch to chat history
        setIsInGlobalHistory(false);
        newIndex = commandHistory.length - 1;
        newValue = commandHistory[newIndex];
      } else {
        // Return to original input
        newIndex = -1;
        newValue = savedInput;
      }
    }

    // Update display if we have a new value
    if (newIndex !== historyIndex) {
      setHistoryIndex(newIndex);
      applyInputValue((newIndex === -1 ? savedInput : newValue) || '');
      // Reset hasUserTyped when we populate from history
      setHasUserTyped(false);
    }
  };

  const handleInterruptionAndQueue = () => {
    if (!isSubmissionBusy || !hasSubmittableContent) {
      return false;
    }

    const imageData = convertImagesToImageData();
    const contentToQueue = appendDroppedFilePaths(displayValue.trim());

    const interruptionMatch = isLoading ? detectInterruption(displayValue.trim()) : null;

    if (interruptionMatch && interruptionMatch.shouldInterrupt) {
      setLastInterruption(interruptionMatch.matchedText);
      if (onStop) onStop();
      pauseRemainingQueue();

      // For interruptions, we need to queue the message to be sent after the stop completes
      // rather than trying to send it immediately while the system is still loading
      const interruptionMessage: QueuedMessage = {
        id: Date.now().toString() + Math.random().toString(36).substr(2, 9),
        content: contentToQueue,
        timestamp: Date.now(),
        images: imageData,
      };

      // Add the interruption message to the front of the queue so it gets sent first
      setQueuedMessages((prev) => [interruptionMessage, ...prev]);

      clearInputState();
      return true;
    }

    const newMessage: QueuedMessage = {
      id: Date.now().toString() + Math.random().toString(36).substr(2, 9),
      content: contentToQueue,
      timestamp: Date.now(),
      images: imageData,
    };
    setQueuedMessages((prev) => {
      const newQueue = [...prev, newMessage];
      // If adding to an empty queue, reset the paused state
      if (prev.length === 0) {
        queuePausedRef.current = false;
        setLastInterruption(null);
      }
      return newQueue;
    });
    clearInputState();
    return true;
  };

  const canSubmit =
    !isSubmissionBusy &&
    !queueProcessingBlocked &&
    !imageAttachmentPending &&
    !boxUploadPending &&
    (hasTextBeyondChips ||
      hasSendableImage ||
      hasReadyNonImageAttachment);

  const performSubmit = useCallback(
    (text?: string) => {
      const imageData = convertImagesToImageData();
      const textToSend = appendDroppedFilePaths(text ?? displayValue.trim());

      if (textToSend || imageData.length > 0) {
        // Store original message in history
        if (displayValue.trim()) {
          LocalMessageStorage.addMessage(toMarkerText(displayValue));
        } else {
          const droppedFilePaths = allDroppedFiles
            .filter((file) => !file.isImage && !file.error && !file.isLoading)
            .map((file) => file.path);
          if (droppedFilePaths.length > 0) {
            LocalMessageStorage.addMessage(droppedFilePaths.join(' '));
          }
        }

        handleSubmit({ msg: textToSend, images: imageData });

        // Auto-resume queue after sending a NON-interruption message (if it was paused due to interruption)
        if (
          queuePausedRef.current &&
          lastInterruption &&
          textToSend &&
          !detectInterruption(textToSend)
        ) {
          queuePausedRef.current = false;
          setLastInterruption(null);
        }

        if (sessionId !== null) {
          clearInputState();
        }
        setHistoryIndex(-1);
        setSavedInput('');
        setIsInGlobalHistory(false);
        setHasUserTyped(false);
      }
    },
    [
      convertImagesToImageData,
      appendDroppedFilePaths,
      displayValue,
      allDroppedFiles,
      handleSubmit,
      lastInterruption,
      clearInputState,
      sessionId,
    ]
  );

  const handleKeyDown = (evt: React.KeyboardEvent<HTMLTextAreaElement>) => {
    if ((evt.key === 'Backspace' || evt.key === 'Delete') && hasTokens(displayValue)) {
      const { selectionStart: start, selectionEnd: end } = evt.currentTarget;
      if (start === end) {
        const spans = findTokens(displayValue);
        const hit =
          evt.key === 'Backspace'
            ? spans.find((t) => start > t.start && start <= t.end)
            : spans.find((t) => start >= t.start && start < t.end);
        if (hit) {
          evt.preventDefault();
          removeTokenSpan(hit);
          return;
        }
      }
    }
    if (mentionPopover.isOpen && mentionPopoverRef.current) {
      if (evt.key === 'ArrowDown') {
        evt.preventDefault();
        const displayFiles = mentionPopoverRef.current.getDisplayFiles();
        const maxIndex = Math.max(0, displayFiles.length - 1);
        setMentionPopover((prev) => ({
          ...prev,
          selectedIndex: Math.min(prev.selectedIndex + 1, maxIndex),
        }));
        return;
      }
      if (evt.key === 'ArrowUp') {
        evt.preventDefault();
        setMentionPopover((prev) => ({
          ...prev,
          selectedIndex: Math.max(prev.selectedIndex - 1, 0),
        }));
        return;
      }
      if (evt.key === 'Enter') {
        evt.preventDefault();
        mentionPopoverRef.current.selectFile(mentionPopover.selectedIndex);
        return;
      }
      if (evt.key === 'Escape') {
        evt.preventDefault();
        setMentionPopover((prev) => ({ ...prev, isOpen: false }));
        return;
      }
    }

    handleHistoryNavigation(evt);

    if (evt.key === 'Enter') {
      // should not trigger submit on Enter if it's composing (IME input in progress) or shift/alt(option) is pressed
      if (evt.shiftKey || isComposing) {
        // Allow line break for Shift+Enter, or during IME composition
        return;
      }

      if (evt.altKey) {
        applyInputValue(displayValue + '\n');
        return;
      }

      evt.preventDefault();

      // Handle interruption and queue logic
      if (handleInterruptionAndQueue()) {
        return;
      }

      if (canSubmit) {
        performSubmit();
      }
    }
  };

  const onFormSubmit = (e: React.FormEvent | React.MouseEvent) => {
    e.preventDefault();
    if (queueProcessingBlocked) {
      return;
    }
    if (isSubmissionBusy && hasSubmittableContent) {
      handleInterruptionAndQueue();
      return;
    }
    const canSubmit =
      !isSubmissionBusy &&
      !queueProcessingBlocked &&
      !imageAttachmentPending &&
      !boxUploadPending &&
      (hasTextBeyondChips ||
        hasSendableImage ||
        hasReadyNonImageAttachment);
    if (canSubmit) {
      performSubmit();
    }
  };

  const fileInputRef = React.useRef<HTMLInputElement>(null);

  const handleFileSelect = () => {
    if (isFilePickerOpen) return;
    fileInputRef.current?.click();
  };

  const handleFileInputChange = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const files = e.target.files;
    if (!files || files.length === 0) return;

    setIsFilePickerOpen(true);
    const file = files[0];
    const isImage = file.type.startsWith('image/');

    if (isImage) {
      trackFileAttached('file');

      if (pastedImages.length >= MAX_IMAGES_PER_MESSAGE) {
        console.warn(`Maximum ${MAX_IMAGES_PER_MESSAGE} images per message`);
        setIsFilePickerOpen(false);
        return;
      }

      const uniqueId = `upload-${Date.now()}-${Math.random().toString(36).substr(2, 9)}`;

      setPastedImages((prev) => [
        ...prev,
        {
          id: uniqueId,
          dataUrl: '',
          isLoading: true,
          error: undefined,
        },
      ]);

      const reader = new FileReader();
      reader.onload = async (evt) => {
        const dataUrl = evt.target?.result as string;
        if (dataUrl) {
          const compressedDataUrl = await compressImageDataUrl(dataUrl);
          setPastedImages((prev) =>
            prev.map((img) =>
              img.id === uniqueId
                ? { ...img, dataUrl: compressedDataUrl, isLoading: false, error: undefined }
                : img
            )
          );
        }
      };
      reader.onerror = () => {
        setPastedImages((prev) =>
          prev.map((img) =>
            img.id === uniqueId
              ? { ...img, isLoading: false, error: intl.formatMessage(i18n.failedToReadImage) }
              : img
          )
        );
      };
      reader.readAsDataURL(file);
    } else if (rejectUnsupportedFiles([file]).length > 0) {
      trackFileAttached('file');
      addLocalFiles([file], sessionId ?? undefined);
    }

    textAreaRef.current?.focus();
    setIsFilePickerOpen(false);
    if (e.target) {
      e.target.value = '';
    }
  };

  const handleMentionItemSelect = (itemText: string) => {
    // Replace the @ mention with the file path
    const beforeMention = displayValue.slice(0, mentionPopover.mentionStart);
    const afterMention = displayValue.slice(
      mentionPopover.mentionStart + 1 + mentionPopover.query.length
    );
    const newValue = `${beforeMention}${itemText}${afterMention}`;

    applyInputValue(newValue);
    setMentionPopover((prev) => ({ ...prev, isOpen: false }));
    textAreaRef.current?.focus();

    // Set cursor position after the inserted file path
    setTimeout(() => {
      if (textAreaRef.current) {
        const newCursorPosition = beforeMention.length + itemText.length;
        textAreaRef.current.setSelectionRange(newCursorPosition, newCursorPosition);
      }
    }, 0);
  };

  const hasSubmittableContent =
    displayValue.trim() ||
    pastedImages.some((img) => img.dataUrl && !img.error && !img.isLoading) ||
    allDroppedFiles.some((file) => !file.error && !file.isLoading);
  const isAnyImageLoading = pastedImages.some((img) => img.isLoading);
  const isAnyDroppedFileLoading = allDroppedFiles.some((file) => file.isLoading);
  const isSubmitButtonDisabled =
    !hasSubmittableContent ||
    isAnyImageLoading ||
    isAnyDroppedFileLoading ||
    isRecording ||
    isTranscribing ||
    queueProcessingBlocked ||
    chatState === ChatState.RestartingAgent;

  const getSubmitButtonTooltip = (): string => {
    if (queueProcessingBlocked) return intl.formatMessage(i18n.waitingForCancellation);
    if (isAnyImageLoading) return intl.formatMessage(i18n.waitingForImages);
    if (isAnyDroppedFileLoading) return intl.formatMessage(i18n.processingDroppedFiles);
    if (isRecording) return intl.formatMessage(i18n.recording);
    if (isTranscribing) return intl.formatMessage(i18n.transcribing);
    if (chatState === ChatState.RestartingAgent) return intl.formatMessage(i18n.restartingSession);
    if (!hasSubmittableContent) return intl.formatMessage(i18n.typeMessage);
    return intl.formatMessage(i18n.send);
  };

  // Queue management functions - no storage persistence, only in-memory
  const handleRemoveQueuedMessage = (messageId: string) => {
    if (sendNowInFlightMessageIdsRef.current.has(messageId)) return;
    clearPendingSendAfterStop(messageId);
    setQueuedMessages((prev) => prev.filter((msg) => msg.id !== messageId));
  };

  const handleClearQueue = () => {
    if (sendNowInFlightMessageIdsRef.current.size > 0) return;
    setQueuedMessages([]);
    clearQueueState();
  };

  const handleReorderMessages = (reorderedMessages: QueuedMessage[]) => {
    if (reorderedMessages.some((message) => sendNowInFlightMessageIdsRef.current.has(message.id))) {
      return;
    }
    setQueuedMessages(reorderedMessages);
  };

  const handleEditMessage = (messageId: string, newContent: string) => {
    if (sendNowInFlightMessageIdsRef.current.has(messageId)) return;
    setQueuedMessages((prev) =>
      prev.map((msg) => (msg.id === messageId ? { ...msg, content: newContent } : msg))
    );
  };

  const handleStopAndSend = async (messageId: string) => {
    const messageToSend = queuedMessages.find((msg) => msg.id === messageId);
    if (!messageToSend) return;
    if (queueProcessingBlocked) return;

    if (!isSubmissionBusy) {
      setQueuedMessages((prev) => removeQueuedMessage(prev, messageId));
      LocalMessageStorage.addMessage(messageToSend.content);
      handleSubmit({ msg: messageToSend.content, images: messageToSend.images });
      return;
    }

    if (onSteerQueuedMessage) {
      if (sendNowInFlightMessageIdsRef.current.has(messageId)) {
        return;
      }

      const wasQueuePausedBeforeSteer = queuePausedRef.current;
      pauseRemainingQueue();
      setSendNowInFlightMessage(messageId, true);
      try {
        const steerAccepted = await onSteerQueuedMessage({
          msg: messageToSend.content,
          images: messageToSend.images,
        });

        if (steerAccepted) {
          LocalMessageStorage.addMessage(messageToSend.content);
          clearPendingSendAfterStop(messageId);
          setQueuedMessages((prev) => {
            const newQueue = removeQueuedMessage(prev, messageId);
            if (newQueue.length === 0) {
              clearQueueState();
            } else {
              pauseRemainingQueue();
            }
            return newQueue;
          });
          return;
        }
      } finally {
        setSendNowInFlightMessage(messageId, false);
      }

      if (!isSubmissionBusyRef.current && !queueProcessingBlockedRef.current) {
        queuePausedRef.current = wasQueuePausedBeforeSteer;
        setQueuedMessages((prev) => {
          const newQueue = removeQueuedMessage(prev, messageId);
          if (newQueue.length === 0) {
            clearQueueState();
          }
          return newQueue;
        });
        LocalMessageStorage.addMessage(messageToSend.content);
        handleSubmit({ msg: messageToSend.content, images: messageToSend.images });
        return;
      }
    }

    sendAfterStopMessageIdRef.current = messageId;
    pauseRemainingQueue();
    setQueuedMessages((prev) => moveQueuedMessageToFront(prev, messageId));
    if (onStop) onStop();
  };

  const handleStop = () => {
    if (pauseQueueOnStop && queuedMessages.length > 0) {
      pauseRemainingQueue();
    }
    if (onStop) onStop();
  };

  const handleResumeQueue = () => {
    queuePausedRef.current = false;
    setLastInterruption(null);
    if (!isSubmissionBusy && !queueProcessingBlocked && queuedMessages.length > 0) {
      const nextMessage = queuedMessages[0];
      LocalMessageStorage.addMessage(nextMessage.content);
      handleSubmit({ msg: nextMessage.content, images: nextMessage.images });
      setQueuedMessages((prev) => {
        const newQueue = prev.slice(1);
        // If queue becomes empty after processing, clear the paused state
        if (newQueue.length === 0) {
          queuePausedRef.current = false;
          setLastInterruption(null);
        }
        return newQueue;
      });
    }
  };

  const chipsShown = hasTokens(displayValue);

  return (
    <div
      className={`flex flex-col relative h-auto p-4 transition-colors ${
        disableAnimation ? '' : 'page-transition'
      } ${
        isFocused
          ? 'border-border-secondary hover:border-border-secondary'
          : 'border-border-primary hover:border-border-primary'
      } bg-background-primary z-10`}
      data-drop-zone="true"
      onDrop={handleLocalDrop}
      onDragOver={handleLocalDragOver}
    >
      <input
        ref={fileInputRef}
        type="file"
        // the browser control feeds a real file here with DOM.setFileInputFiles
        data-testid="attach-file-input"
        onChange={handleFileInputChange}
        style={{ display: 'none' }}
        accept="*/*"
      />
      {/* Message Queue Display */}
      {queuedMessages.length > 0 && (
        <MessageQueue
          queuedMessages={queuedMessages}
          onRemoveMessage={handleRemoveQueuedMessage}
          onClearQueue={handleClearQueue}
          onStopAndSend={handleStopAndSend}
          onReorderMessages={handleReorderMessages}
          onEditMessage={handleEditMessage}
          onTriggerQueueProcessing={handleResumeQueue}
          editingMessageIdRef={editingMessageIdRef}
          sendingMessageIds={sendNowInFlightMessageIds}
          isPaused={queuePausedRef.current}
          className="border-b border-border-primary"
        />
      )}
      <AttachmentRow
        items={attachmentRowItems}
        onRemove={dropAttachment}
        removeLabel={intl.formatMessage(i18n.removeFile)}
      />
      {/* Input row with inline action buttons wrapped in form */}
      <form onSubmit={onFormSubmit} className="relative">
        <div className="relative">
          {chipsShown && (
            <ComposerChipLayer
              text={displayValue}
              textareaRef={textAreaRef}
              className={COMPOSER_TEXT_CLASSES}
            />
          )}
          <textarea
            data-testid="chat-input"
            autoFocus
            id="dynamic-textarea"
            dir={composerDir}
            placeholder={isRecording ? '' : getNavigationShortcutText(intl)}
            value={displayValue}
            onChange={handleChange}
            onCompositionStart={handleCompositionStart}
            onCompositionEnd={handleCompositionEnd}
            onKeyDown={handleKeyDown}
            onPaste={handlePaste}
            onSelect={handleSelect}
            onMouseMove={handleChipMouseMove}
            onMouseDown={handleChipMouseDown}
            onFocus={() => setIsFocused(true)}
            onBlur={() => setIsFocused(false)}
            ref={textAreaRef}
            rows={1}
            readOnly={isRecording || liveVoiceBlocksSubmission}
            style={{
              minHeight: `${minTextareaHeight}px`,
              maxHeight: `${maxHeight}px`,
              overflowY: 'auto',
            }}
            className={cn(
              'relative w-full outline-none border-none focus:ring-0 bg-transparent resize-none text-text-primary placeholder:text-text-secondary',
              COMPOSER_TEXT_CLASSES,
              chipsShown && 'text-transparent caret-text-primary [scrollbar-gutter:stable]'
            )}
          />

          {/* Recording/transcribing status indicator (floats above the bottom bar) */}
          {(isRecording || isTranscribing) && (
            <div className="absolute right-2 -bottom-2 bg-background-primary px-2 py-1 rounded text-xs whitespace-nowrap shadow-md border border-border-primary">
              <span className="flex items-center gap-2">
                {isRecording && (
                  <span className="flex items-center gap-1 text-text-secondary">
                    <span className="inline-block w-2 h-2 bg-red-500 rounded-full animate-pulse" />
                    Listening
                  </span>
                )}
                {isRecording && isTranscribing && <span className="text-text-secondary">•</span>}
                {isTranscribing && (
                  <span className="flex items-center gap-1 text-blue-500">
                    <span className="inline-block w-2 h-2 bg-blue-500 rounded-full animate-pulse" />
                    Transcribing
                  </span>
                )}
              </span>
            </div>
          )}
        </div>
      </form>

      {/* Bottom action bar, two rows; no dividers.
          Row 1: model, thinking, image model, loop (in a chat).
          Row 2: attach, working dir, git branch, then (after a spacer) cost,
          context, extensions, voice, mic, send. Nothing hides on a narrow
          window; the working dir name is shortened instead. */}
      <div ref={bottomBarRef} className="flex flex-col gap-1 px-3 py-2 relative">
        <div className="flex flex-row flex-wrap items-center gap-2">
          {/* Row 1: model selector (with the thinking picker) - on the web build our profiles replace
              Desktop's provider catalogue (WebModelChip), styled with the same dropdown primitives. */}
          {WEB.hideModelMenu ? (
            <>
              <WebModelChip disabled={isSubmissionBusy || queueProcessingBlocked} />
              {/* Desktop keeps the thinking picker inside the bar we replaced, so the web build would
                  have lost it with the provider menu. Same control, same seams, next to the chip. */}
              <WebThinkingChip
                sessionId={sessionId}
                disabled={isSubmissionBusy || queueProcessingBlocked}
              />
            </>
          ) : (
            <Tooltip>
              <div>
                <ModelsBottomBar
                  sessionId={sessionId}
                  dropdownRef={dropdownRef}
                  setView={setView}
                  sessionModel={effectiveModel}
                  sessionProvider={effectiveProvider}
                  latestInference={latestInference}
                  onModelChanged={setModelOverride}
                  sessionLoaded={sessionLoaded}
                  disabled={isSubmissionBusy || queueProcessingBlocked}
                />
              </div>
            </Tooltip>
          )}

          {/* Row 1: image model (the local image server's, switched through StrataTray) */}
          <ImageModelPicker isLoading={isLoading} />

          {/* Row 1: loop on/off (the session's /grind goal) */}
          {sessionId && (
            <LoopToggle
              sessionId={sessionId}
              isLoading={isLoading}
              onStartIdle={(goal) => handleSubmit({ msg: `/grind ${goal}`, images: [] })}
            />
          )}
        </div>

        <div className="flex flex-row items-center gap-2">
          {/* Row 2: attach */}
          <Tooltip>
            <TooltipTrigger asChild>
              <Button
                type="button"
                hidden={WEB.hideAttachments}
                // the browser control clicks this and feeds the hidden input a real file
                // (DOM.setFileInputFiles), so it needs a stable handle
                data-testid="attach-file-button"
                onClick={handleFileSelect}
                disabled={isFilePickerOpen}
                variant="ghost"
                size="sm"
                shape="round"
                className={cn(
                  // -ml-2: the round button pads its icon by 8px; this lines the icon up
                  // with the model icon on row 1.
                  '-ml-2 text-text-primary/70 hover:text-text-primary transition-colors',
                  isFilePickerOpen ? 'opacity-50 cursor-not-allowed' : 'cursor-pointer'
                )}
              >
                <Attach className="w-4 h-4" />
              </Button>
            </TooltipTrigger>
            <TooltipContent>Attach file</TooltipContent>
          </Tooltip>

          {/* Row 2: working directory + git branch. Machine-local paths: a staff browser has no
              working copy, so the web build shows neither (webFlags.WEB). */}
          {!WEB.hideWorkingDir && (
            <DirSwitcher
              className={cn('min-w-0', isBottomBarNarrow ? 'max-w-[120px]' : 'max-w-[320px]')}
              sessionId={sessionId ?? undefined}
              workingDir={currentWorkingDir}
              onWorkingDirChange={async (newDir) => {
                await onWorkingDirChange(newDir);
                setWorkingDirOverride(newDir);
              }}
            />
          )}

          {!WEB.hideGitBranch && currentWorkingDir && (
            <GitBranchIndicator dir={currentWorkingDir} className="ml-1" />
          )}

          {/* Spacer */}
          <div className="flex-1" />

          {/* Row 2 right: cost tracker (when enabled) */}
          {COST_TRACKING_ENABLED && (
            <CostTracker
              inputTokens={accumulatedInputTokens}
              outputTokens={accumulatedOutputTokens}
              accumulatedCost={accumulatedCost}
              model={effectiveModel}
              provider={effectiveProvider}
            />
          )}

          {/* Row 2 right: context window indicator (opens the context viewer in a chat) */}
          <ContextWindowIndicator
            totalTokens={totalTokens || 0}
            tokenLimit={tokenLimit}
            onOpen={sessionId ? () => setContextXrayOpen(true) : undefined}
          />

          {/* Row 2 right: extension selector - hidden on web (webFlags.WEB.hideExtensionManager): a
              staff browser cannot manage extensions on someone else's box. */}
          {!WEB.hideExtensionManager && (
            <BottomMenuExtensionSelection
              sessionId={sessionId}
              nextChatExtensionDraft={nextChatExtensionDraft}
              onNextChatExtensionDraftChange={onNextChatExtensionDraftChange}
            />
          )}

          {!WEB.hideVoice && liveVoice && (
            <LiveVoiceButton
              availability={liveVoice.availability}
              phase={liveVoice.phase}
              muted={liveVoice.muted}
              activeInAnotherSession={liveVoice.activeInAnotherSession}
              onStart={() => void liveVoice.start()}
              onStop={() => void liveVoice.stop()}
              onToggleMute={liveVoice.toggleMute}
              composerEmpty={
                displayValue.trim().length === 0 &&
                pastedImages.length === 0 &&
                allDroppedFiles.length === 0
              }
            />
          )}

          {/* Right: mic — ghost icon, no background when idle.
              Web: dictation records on THIS machine and transcribes with a locally-held provider key;
              a staff tab has neither, so the button is not rendered at all (WEB.hideDictation). */}
          {!WEB.hideDictation && dictationProvider && (
            <Tooltip>
              <TooltipTrigger asChild>
                <Button
                  type="button"
                  variant="ghost"
                  size="sm"
                  shape="round"
                  onClick={() => {
                    if (!isEnabled) return;
                    if (isRecording) {
                      trackVoiceDictation('stop');
                      stopRecording();
                    } else {
                      trackVoiceDictation('start');
                      startRecording();
                    }
                  }}
                  // Keep the button hoverable when only !isEnabled so the
                  // "Dictation not configured" tooltip stays reachable.
                  // We still natively disable while transcribing.
                  disabled={isTranscribing}
                  aria-disabled={!isEnabled}
                  className={cn(
                    'transition-colors',
                    isRecording
                      ? 'text-red-500 hover:text-red-600'
                      : 'text-text-primary/70 hover:text-text-primary',
                    isTranscribing && 'animate-pulse',
                    !isEnabled && 'opacity-50 cursor-not-allowed'
                  )}
                >
                  <Microphone size={16} />
                </Button>
              </TooltipTrigger>
              <TooltipContent>
                {!isEnabled ? (
                  <p>Dictation not configured (Settings)</p>
                ) : (
                  <p>Voice dictation{isRecording ? '' : ' • Say "submit" to send'}</p>
                )}
              </TooltipContent>
            </Tooltip>
          )}

          {/* Right: send / stop — soft gray circle with up-arrow */}
          {isLoading && !hasSubmittableContent ? (
            <Button
              type="button"
              onClick={handleStop}
              size="sm"
              shape="round"
              variant="ghost"
              aria-label="Stop"
              className="bg-background-tertiary text-text-primary hover:bg-background-tertiary/70"
            >
              <Stop />
            </Button>
          ) : (
            <Tooltip>
              <TooltipTrigger asChild>
                <span>
                  <Button
                    type="button"
                    size="sm"
                    shape="round"
                    variant="ghost"
                    disabled={isSubmitButtonDisabled}
                    aria-label={intl.formatMessage(i18n.send)}
                    onClick={onFormSubmit}
                    className={cn(
                      'bg-background-tertiary',
                      isSubmitButtonDisabled
                        ? 'text-text-secondary cursor-not-allowed opacity-60'
                        : 'text-text-primary hover:bg-background-tertiary/70 hover:cursor-pointer'
                    )}
                  >
                    <ArrowUp className="w-4 h-4" strokeWidth={2.25} />
                  </Button>
                </span>
              </TooltipTrigger>
              <TooltipContent>
                <p>{getSubmitButtonTooltip()}</p>
              </TooltipContent>
            </Tooltip>
          )}
        </div>
        {sessionId && (
          <ContextXrayDialog
            open={contextXrayOpen}
            onOpenChange={setContextXrayOpen}
            sessionId={sessionId}
            totalTokens={totalTokens || 0}
            onCompact={() => handleSubmit({ msg: MANUAL_COMPACT_TRIGGER, images: [] })}
            compactDisabled={!totalTokens || isLoading}
          />
        )}
        <MentionPopover
          ref={mentionPopoverRef}
          isOpen={mentionPopover.isOpen}
          isSlashCommand={mentionPopover.isSlashCommand}
          onClose={() => setMentionPopover((prev) => ({ ...prev, isOpen: false }))}
          onSelect={handleMentionItemSelect}
          position={mentionPopover.position}
          query={mentionPopover.query}
          selectedIndex={mentionPopover.selectedIndex}
          onSelectedIndexChange={(index) =>
            setMentionPopover((prev) => ({ ...prev, selectedIndex: index }))
          }
          workingDir={currentWorkingDir}
          sessionId={sessionId}
        />
      </div>
    </div>
  );
}
