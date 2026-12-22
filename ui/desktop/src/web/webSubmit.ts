/**
 * The web build's submit path.
 *
 * Desktop starts a chat from the hub through sessions.ts startNewSession: createSession over ACP, then
 * dispatch SESSION_CREATED + ADD_ACTIVE_SESSION, then navigate to the pair view. A browser tab has no
 * second window to open, and headless automation cannot drive their controlled composer (measured:
 * insertText / execCommand / native setter + Event / InputEvent / per-character key events all changed
 * the DOM value but never reached the component's state), so the web build exposes the SAME steps as a
 * function. Staff still type into Desktop's own composer; this is the seam the automation - and any
 * future "open this log file and audit it" deep link - uses.
 *
 * It calls Desktop's own createSession and dispatches Desktop's own AppEvents: no component is edited
 * and no second implementation of session start exists.
 */
import { createSession } from '../sessions';
import { ensureWebSessionMode } from './webPermissions';
import { ensureWebSessionThinking } from './webThinkingLevel';
import { acpChatSessionController } from '../acp/chatSessionController';
import { acpChatSessionStore } from '../acp/chatSessionStore';
import { AppEvents } from '../constants/events';
import { getInitialWorkingDir } from '../utils/workingDir';
import { createUserMessage, type ImageData } from '../types/message';
import { serializeForModel, type ComposerAttachment } from '../components/composer/attachments';
import { WEB } from './webFlags';

export async function webSendPrompt(
  msg: string,
  images: unknown[] = [],
  workingDir?: string,
  attachments?: ComposerAttachment[],
  /**
   * Continue THIS chat instead of starting a new one. Without it the seam always creates a session, which
   * is what the hub does - and it made a control claim it could not support: after a mid-chat model switch
   * the next prompt went to a NEW chat and looked like the switch had abandoned the conversation, when in
   * fact the seam had opened a fresh chat (the composer never does that). Passing a session id submits
   * through the same controller the composer uses, so 'this chat kept going' is a thing we can actually
   * drive and assert.
   */
  sessionId?: string
): Promise<string> {
  const typed = (msg || '').trim();
  if (!typed && !(attachments || []).length) throw new Error('nothing to send');
  // Desktop's own serializer, not a hand-built string: an attachment must reach the model exactly as
  // typing it into the composer would (`<attachment name=...>content</attachment>` after the sentence).
  // This is the seam the browser control uses to prove a file's CONTENT crosses to the worker - the
  // controlled textarea cannot be driven headlessly (measured, see the note above), so the picker half
  // is asserted separately by reading the chip row the file input produces.
  const sends = attachments || [];
  const text = sends.length ? serializeForModel(typed, sends).trim() : typed;
  if (!text) throw new Error('nothing to send');
  // goose validates that cwd is absolute (the hub uses window.appConfig.GOOSE_WORKING_DIR, which only
  // Electron's main sets). Our backend hands us the honest one - the per-user home on the box - via
  // /api/web-config; '/tmp' is the last-resort fallback so a chat never dies on an empty string.
  const cfg =
    (globalThis as unknown as { __GOOSE_WEB_CONFIG__?: { workingDir?: string } })
      .__GOOSE_WEB_CONFIG__ || {};
  const cwd = workingDir || cfg.workingDir || getInitialWorkingDir() || '/tmp';
  const target = (sessionId || '').trim();
  if (target) {
    // Continue an EXISTING chat: same controller call the composer makes, same store, no new session and
    // no navigation. If nobody has that chat open in this tab, say so rather than quietly starting one -
    // a control that thinks it continued a chat while it opened a new one is how this whole mix-up began.
    // The worker honours the mode the SESSION carries (server/tools.rs reads session.goose_mode), and a
    // web session is born 'auto', which answers its own permission request. Tell it before the prompt.
    await ensureWebSessionMode(target);
    await ensureWebSessionThinking(target);
    const snapshot = acpChatSessionStore.getSnapshot(target);
    if (!snapshot) throw new Error(`chat ${target} is not open in this tab`);
    await acpChatSessionController.submitMessage(
      target,
      createUserMessage(text, images as ImageData[]),
      {
        getCurrentSnapshot: () => acpChatSessionStore.getSnapshot(target),
        onFinish: () => undefined,
      }
    );
    return target;
  }
  const session = await createSession(cwd, {});
  // A brand-new session is 'auto' by birth; if the person chose approve, say so BEFORE the first
  // message runs, or the first tool call of every new chat slips through unasked.
  await ensureWebSessionMode(session.id);
  // Same rule for the thinking level, and the same reason it was missing: the continue path above tells BOTH
  // before submitting, so only a new chat could run its first prompt on the gateway's memory of an earlier
  // click (measured on the box, three runs: chip 'Off', stamp effort='high'). The level on screen is the
  // level the worker must be given, or the bar lies about whether the model reasons.
  await ensureWebSessionThinking(session.id);
  const initialMessage = { msg: text, images } as { msg: string; images: never[] };

  window.dispatchEvent(new CustomEvent(AppEvents.SESSION_CREATED, { detail: { session } }));
  window.dispatchEvent(
    new CustomEvent(AppEvents.ADD_ACTIVE_SESSION, {
      detail: { sessionId: session.id, initialMessage },
    })
  );

  // Same view the hub switches to, with the same route state App.tsx PairRoute reads - with the chat's own
  // id in the QUERY, because that is where PairRoute looks for it (searchParams.get('resumeSessionId')).
  // Without it the route sees 'initialMessage and no session' and creates a second chat for the prompt this
  // function already started; WEB.singleChatOnSend=0 restores the bare hash.
  try {
    window.location.hash = WEB.singleChatOnSend
      ? `#/pair?resumeSessionId=${encodeURIComponent(session.id)}`
      : '#/pair';
    const state = { ...((window.history && window.history.state) || {}), initialMessage,
                    resumeSessionId: session.id };
    window.history.replaceState(state, '');
    window.dispatchEvent(new window.PopStateEvent('popstate', { state }));
  } catch (e) {
    console.warn('[web] navigation to the chat view failed', e);
  }
  return session.id;
}

/** Installed by web.tsx so automation and deep links have one documented entry point. */
export function installWebSubmit() {
  (globalThis as Record<string, unknown>).__gooseWebSend = (
    msg: string,
    images?: unknown[],
    attachments?: ComposerAttachment[],
    sessionId?: string
  ) => webSendPrompt(msg, images || [], undefined, attachments, sessionId);
}
