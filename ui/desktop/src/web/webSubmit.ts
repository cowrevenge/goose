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
import { AppEvents } from '../constants/events';
import { getInitialWorkingDir } from '../utils/workingDir';

export async function webSendPrompt(
  msg: string,
  images: unknown[] = [],
  workingDir?: string
): Promise<string> {
  const text = (msg || '').trim();
  if (!text) throw new Error('nothing to send');
  // goose validates that cwd is absolute (the hub uses window.appConfig.GOOSE_WORKING_DIR, which only
  // Electron's main sets). Our backend hands us the honest one - the per-user home on the box - via
  // /api/web-config; '/tmp' is the last-resort fallback so a chat never dies on an empty string.
  const cfg =
    (globalThis as unknown as { __GOOSE_WEB_CONFIG__?: { workingDir?: string } })
      .__GOOSE_WEB_CONFIG__ || {};
  const cwd = workingDir || cfg.workingDir || getInitialWorkingDir() || '/tmp';
  const session = await createSession(cwd, {});
  const initialMessage = { msg: text, images } as { msg: string; images: never[] };

  window.dispatchEvent(new CustomEvent(AppEvents.SESSION_CREATED, { detail: { session } }));
  window.dispatchEvent(
    new CustomEvent(AppEvents.ADD_ACTIVE_SESSION, {
      detail: { sessionId: session.id, initialMessage },
    })
  );

  // Same view the hub switches to, with the same route state App.tsx PairRoute reads.
  try {
    window.location.hash = '#/pair';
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
  (globalThis as Record<string, unknown>).__gooseWebSend = (msg: string, images?: unknown[]) =>
    webSendPrompt(msg, images || []);
}
