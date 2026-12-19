import { useEffect, useRef, useState } from 'react';
import GooseLogo from './GooseLogo';
import AnimatedIcons from './AnimatedIcons';
import FlyingBird from './FlyingBird';
import { ChatState } from '../types/chatState';
import { defineMessages, useIntl } from '../i18n';

interface LoadingGooseProps {
  message?: string;
  chatState?: ChatState;
  /**
   * Seconds of silence before goose says so out loud. The spinner alone is the bug this answers: on a
   * reasoning-only model (Deep returns `reasoning_content` and no `content`) a turn can sit here for
   * minutes showing nothing but an animation, and staff cannot tell 'thinking' from 'dead' - so they
   * close the tab, or assume the tool is broken. After this long with nothing to show, the line states
   * how long it has been waiting and what to do about it.
   */
  stallAfterSeconds?: number;
}

const i18n = defineMessages({
  loadingConversation: {
    id: 'loadingGoose.loadingConversation',
    defaultMessage: 'loading conversation...',
  },
  thinking: {
    id: 'loadingGoose.thinking',
    defaultMessage: 'goose is thinking…',
  },
  streaming: {
    id: 'loadingGoose.streaming',
    defaultMessage: 'goose is working on it…',
  },
  waiting: {
    id: 'loadingGoose.waiting',
    defaultMessage: 'goose is waiting…',
  },
  compacting: {
    id: 'loadingGoose.compacting',
    defaultMessage: 'goose is compacting the conversation...',
  },
  idle: {
    id: 'loadingGoose.idle',
    defaultMessage: 'goose is working on it…',
  },
  restartingAgent: {
    id: 'loadingGoose.restartingAgent',
    defaultMessage: 'restarting session...',
  },
  stalled: {
    id: 'loadingGoose.stalled',
    defaultMessage:
      'no answer yet ({elapsed}) - still waiting on the model. Press Stop to end this turn and send it again.',
  },
});

/** '45s', '2m 03s' - a person reads a wait as minutes, not as a float. */
function formatElapsed(seconds: number): string {
  if (seconds < 60) return `${seconds}s`;
  const m = Math.floor(seconds / 60);
  const s = String(seconds % 60).padStart(2, '0');
  return `${m}m ${s}s`;
}

const STATE_ICONS: Record<ChatState, React.ReactNode> = {
  [ChatState.LoadingConversation]: <AnimatedIcons className="flex-shrink-0" cycleInterval={600} />,
  [ChatState.Thinking]: <AnimatedIcons className="flex-shrink-0" cycleInterval={600} />,
  [ChatState.Streaming]: <FlyingBird className="flex-shrink-0" cycleInterval={150} />,
  [ChatState.WaitingForUserInput]: (
    <AnimatedIcons className="flex-shrink-0" cycleInterval={600} variant="waiting" />
  ),
  [ChatState.Compacting]: <AnimatedIcons className="flex-shrink-0" cycleInterval={600} />,
  [ChatState.Idle]: <GooseLogo size="small" hover={false} />,
  [ChatState.RestartingAgent]: <AnimatedIcons className="flex-shrink-0" cycleInterval={600} />,
};

const STATE_MESSAGE_KEYS: Record<ChatState, keyof typeof i18n> = {
  [ChatState.LoadingConversation]: 'loadingConversation',
  [ChatState.Thinking]: 'thinking',
  [ChatState.Streaming]: 'streaming',
  [ChatState.WaitingForUserInput]: 'waiting',
  [ChatState.Compacting]: 'compacting',
  [ChatState.Idle]: 'idle',
  [ChatState.RestartingAgent]: 'restartingAgent',
};

const LoadingGoose = ({
  message,
  chatState = ChatState.Idle,
  stallAfterSeconds = 45,
}: LoadingGooseProps) => {
  const intl = useIntl();
  // When did we START waiting? The component mounts at the beginning of the wait and unmounts when the
  // chat goes idle, so mount time is the honest clock - a message.created would miss a resumed turn.
  const startedRef = useRef<number>(Date.now());
  const lastStateRef = useRef<ChatState>(chatState);
  const [elapsed, setElapsed] = useState<number>(0);

  // One interval for the life of the mount. The clock is reset only when a wait BEGINS (we were not
  // waiting on the model before): a turn flickers Thinking <-> Streaming as chunks arrive, and resetting
  // on every change would restart the stall timer on each chunk and never fire.
  useEffect(() => {
    const wasWaiting =
      lastStateRef.current === ChatState.Thinking || lastStateRef.current === ChatState.Streaming;
    const isWaiting = chatState === ChatState.Thinking || chatState === ChatState.Streaming;
    if (isWaiting && !wasWaiting) {
      startedRef.current = Date.now();
      setElapsed(0);
    }
    lastStateRef.current = chatState;
  }, [chatState]);

  useEffect(() => {
    const t = window.setInterval(
      () => setElapsed(Math.round((Date.now() - startedRef.current) / 1000)),
      1000,
    );
    return () => window.clearInterval(t);
  }, []);

  // Only these two states mean 'the model owes us something'. WaitingForUserInput / Compacting /
  // RestartingAgent are us being busy, not the model being silent - and telling someone their own
  // approval prompt has 'no answer' is worse than saying nothing.
  const waitingOnModel = chatState === ChatState.Thinking || chatState === ChatState.Streaming;
  const stalled = waitingOnModel && !message && elapsed >= stallAfterSeconds;

  const displayMessage = stalled
    ? intl.formatMessage(i18n.stalled, { elapsed: formatElapsed(elapsed) })
    : message || intl.formatMessage(i18n[STATE_MESSAGE_KEYS[chatState]]);
  const icon = STATE_ICONS[chatState];

  return (
    <div className="w-full animate-fade-slide-up">
      <div
        // ONE sentence on the page, never the spinner line plus a duplicate under it. The stall is
        // asserted through attributes, so a control can tell 'spinner' from 'spinner that has given a
        // reason and an elapsed time' without scraping prose.
        data-testid="loading-indicator"
        data-stalled={stalled ? 'true' : 'false'}
        data-elapsed-seconds={elapsed}
        className={`flex items-center gap-2 text-xs py-2 ${stalled ? 'text-text-secondary' : 'text-text-primary'}`}
      >
        {icon}
        {displayMessage}
      </div>
    </div>
  );
};

export default LoadingGoose;
