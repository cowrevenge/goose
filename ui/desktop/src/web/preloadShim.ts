/**
 * The browser-side replacement for Goose Desktop's Electron preload.
 *
 * Desktop's renderer talks to the machine through `window.electron` (see preload.ts) and opens its
 * ACP connection with `window.electron.getAcpConnectionInfo()` (acp/acpConnection.ts:142 ->
 * createWebSocketStream(backend.acpUrl)). Those are the ONLY transport seams: give them a working
 * browser implementation and every Desktop component - message stream, Thought block, collapsed
 * tool rows, the failed-calls chip, the composer bar - renders unchanged.
 *
 * Rules this file follows:
 *  - machine-local calls return empty/no-op, never throw (an unimplemented method that throws takes
 *    the chat down; an unknown method is answered by the Proxy fallback below and logged)
 *  - nothing here may learn a vLLM host or a goose secret: the ACP URL comes from OUR backend
 *    (`/api/acp-info`), which is also where identity is checked
 *  - settings live in localStorage, so 'show thinking' and theme behave as in Desktop
 */
import { WEB } from './webFlags';

export interface WebConfig {
  /** base URL of our backend, same origin as the page by default */
  apiBase: string;
  /** identity shown in the UI (dev mode or SSO header sets this server-side) */
  user: string;
  /** the agent's working directory on the box, decided by backend.py (goose needs it absolute) */
  workingDir?: string;
}

const SETTINGS_KEY = 'goose.web.settings';
const CONFIG_KEY = '__GOOSE_WEB_CONFIG__';

type Listener = (...args: unknown[]) => void;
const listeners = new Map<string, Set<Listener>>();

function readStore(): Record<string, unknown> {
  try {
    return JSON.parse(localStorage.getItem(SETTINGS_KEY) || '{}') as Record<string, unknown>;
  } catch {
    return {};
  }
}

function writeStore(s: Record<string, unknown>) {
  try {
    localStorage.setItem(SETTINGS_KEY, JSON.stringify(s));
  } catch {
    /* private mode: settings just do not persist */
  }
}

function emit(event: string, ...args: unknown[]) {
  const set = listeners.get(event);
  if (!set) return;
  for (const fn of set) {
    try {
      fn(...args);
    } catch (e) {
      console.warn('[web preload] listener threw for', event, e);
    }
  }
}

// Defaults that make the chat surface behave like Desktop without a settings store behind it.
const DEFAULTS: Record<string, unknown> = {
  showThinking: 'always',
  costTrackingEnabled: false,
  use_system_theme: false,
  theme: 'dark',
  developerMode: false,
};

function webConfig(): WebConfig {
  const c = (globalThis as Record<string, unknown>)[CONFIG_KEY] as Partial<WebConfig> | undefined;
  return { apiBase: c?.apiBase || '', user: c?.user || 'staff' };
}

export function currentChatSessionId(): string {
  return currentSessionId();
}

/**
 * Where the staff model list comes from. With a chat open it is asked PER CHAT, because which model is
 * 'active' is a property of the CHAT (see backend's /api/profiles): one account holds a Fast chat and a
 * Deep chat, and the bar and the context counter must describe the one you are looking at - not whatever
 * the person last clicked in another tab. Measured 20 Dec: the routing was already per chat while the
 * chip still showed the account's last pick, which is what made the switcher look broken again.
 */
export function webProfilesUrl(): string {
  const sid = currentSessionId();
  return `/api/profiles${sid ? `?session=${encodeURIComponent(sid)}` : ''}`;
}

function currentSessionId(): string {
  // The chat the tab is looking at. The profile belongs to the CHAT (a chat created on Deep must stay on
  // the Deep worker), so the socket URL has to be asked per chat - one account can hold two chats on two
  // models in two tabs, and a restart must not move either.
  try {
    const hash = (typeof window !== 'undefined' && window.location?.hash) || '';
    const qi = hash.indexOf('?');
    if (qi >= 0) {
      const p = new URLSearchParams(hash.slice(qi + 1));
      return p.get('resumeSessionId') || p.get('sessionId') || '';
    }
  } catch {
    /* no hash, no session: the caller gets the user-level answer */
  }
  return '';
}

async function acpConnectionInfo(sessionId?: string) {
  // Our backend decides the socket URL (and therefore which worker, per user + profile). The browser
  // never learns a host, a port of a model server, or a goose secret.
  const { apiBase } = webConfig();
  const sid = sessionId || currentSessionId();
  const url = `${apiBase}/api/acp-info${sid ? `?session=${encodeURIComponent(sid)}` : ''}`;
  const res = await fetch(url, { credentials: 'same-origin' });
  if (!res.ok) throw new Error(`acp-info ${res.status}`);
  const info = (await res.json()) as { acpUrl?: string; profile?: string };
  if (!info.acpUrl) throw new Error('acp-info returned no acpUrl');
  return { acpUrl: info.acpUrl, isManagedBackend: false, profile: info.profile };
}

let cachedInfo: Awaited<ReturnType<typeof acpConnectionInfo>> | null = null;
let cachedFor: string | null = null;

/** The preload object. Every method here exists because the chat path calls it - see
 *  webapp/preload_contract.txt for who calls what. */
export function buildElectronShim(): Record<string, unknown> {
  const api: Record<string, unknown> = {
    // --- transport seam ---------------------------------------------------------------
    getAcpConnectionInfo: async () => {
      const sid = currentSessionId();
      // per-chat cache: a second tab on another model must not inherit the first tab's socket URL
      if (!cachedInfo || cachedFor !== sid) {
        cachedInfo = await acpConnectionInfo(sid);
        cachedFor = sid;
      }
      return cachedInfo;
    },
    /** the web build asks for this after a profile switch so the socket re-dials */
    __resetAcpConnectionInfo: () => {
      cachedInfo = null;
      cachedFor = null;
    },

    // --- settings (Desktop reads these through the preload) ----------------------------
    getSetting: async (key: string) => {
      const s = readStore();
      return key in s ? s[key] : DEFAULTS[key] ?? null;
    },
    setSetting: async (key: string, value: unknown) => {
      const s = readStore();
      s[key] = value;
      writeStore(s);
      emit('setting-changed', key, value);
      return true;
    },

    // --- events (AppEvents.SHOW_THINKING_CHANGED and friends) -------------------------
    on: (event: string, fn: Listener) => {
      if (!listeners.has(event)) listeners.set(event, new Set());
      listeners.get(event)!.add(fn);
      return () => api.off as unknown;
    },
    off: (event: string, fn?: Listener) => {
      const set = listeners.get(event);
      if (set) {
        if (fn) {
          set.delete(fn);
        } else {
          set.clear();
        }
      }
      return true;
    },
    emit: (event: string, ...args: unknown[]) => emit(event, ...args),

    // --- platform: drives the shortcut labels (Ctrl vs Cmd) ---------------------------
    platform: /Mac|iPhone|iPad/i.test(navigator.platform || navigator.userAgent) ? 'darwin' : 'linux',

    // --- machine-local: answer empty, never throw (these UIs are hidden on web anyway) -
    directoryChooser: async () => null,
    listFiles: async () => ({ files: [], hasMore: false }),
    listRecentDirs: async () => [],
    addRecentDir: async () => undefined,
    openDirectoryInExplorer: async () => true,
    getGitBranchInfo: async () => ({ hasGit: false, branch: null, worktreeRoot: null }),
    listGitBranches: async () => [],
    switchGitBranch: async () => ({ success: false, error: 'not available in the web build' }),
    listGitWorktreeDirs: async () => [],
    getPathForFile: (_f: unknown) => '',
    getIsFullScreen: async () => false,
    isAnyWindowFocused: async () => true,
    showMessageBox: async () => ({ response: 0 }),
    showNotification: async (opts: { title?: string; body?: string }) => {
      // Desktop raises an OS notification; a browser tab has no tray, so the in-page toast does it.
      console.info('[goose]', opts?.title, opts?.body);
      return true;
    },

    // --- windows: a browser has one document; Desktop's launcher starts a chat by asking main for a
    // new window (LauncherView:22 window.electron.createChatWindow({query, dir})), and the chat route
    // reads location.state.initialMessage (App.tsx PairRoute, UserInput = {msg, images} from
    // types/message.ts:292). So on web the equivalent of "open a window" is "go to #/pair with that
    // state" - same route, same component, same submission path as Desktop.
    createChatWindow: (options?: { query?: unknown; dir?: string; url?: string }) => {
      const q = options?.query as { msg?: string; images?: unknown[] } | string | undefined;
      const initialMessage =
        typeof q === 'string'
          ? { msg: q, images: [] }
          : q && typeof q === 'object' && typeof q.msg === 'string'
            ? { msg: q.msg, images: Array.isArray(q.images) ? q.images : [] }
            : undefined;
      try {
        window.location.hash = '#/pair';
        const state = { ...((window.history && window.history.state) || {}) };
        if (initialMessage) state.initialMessage = initialMessage;
        if (options?.dir) state.workingDir = options.dir;
        window.history.replaceState(state, '');
        window.dispatchEvent(new window.PopStateEvent('popstate', { state }));
      } catch (e) {
        console.warn('[web preload] createChatWindow navigation failed', e);
      }
      emit('web:new-chat', options || {});
      return true;
    },
    closeWindow: async () => {
      emit('web:close-view');
      return true;
    },
    reloadApp: async () => {
      window.location.reload();
      return true;
    },
    refreshApp: async () => {
      window.location.reload();
      return true;
    },

    // --- things the extension manager asks for (hidden on web, answered anyway) --------
    getAllowedExtensions: async () => [],

    launchApp: async () => ({ success: false, error: 'Apps are disabled in the web build' }),
    closeApp: async () => ({ success: false }),

    selectImportSessionFile: async () => null,

    // --- synchronous preload methods (Electron's preload exposes these NOT as promises) ----------
    // Typed in preload.ts as: reactReady: () => void; getConfig: () => Record<string, unknown>;
    // onStartRecipe: (cb) => () => void. Returning Promises here breaks synchronous call sites
    // (ExtensionInstallModal:182 `const config = window.electron.getConfig();`), and forgetting to
    // return an unsubscribe from onStartRecipe crashes App.tsx:601 when it cleans up.
    reactReady: () => undefined,
    getConfig: () => ({}),
    onStartRecipe: (_cb: (payload: unknown) => void) => () => undefined,
    onStartSubagent: (_cb: (payload: unknown) => void) => () => undefined,
    onDeepLink: (_cb: (payload: unknown) => void) => () => undefined,

    openExternal: async (url: string) => {
      window.open(url, '_blank', 'noopener,noreferrer');
      return true;
    },

    logInfo: (...a: unknown[]) => console.info('[goose-desktop]', ...a),
    logError: (...a: unknown[]) => console.error('[goose-desktop]', ...a),

    broadcastThemeChange: async (theme: string) => emit('theme-changed', theme),
  };

  if (WEB.hideExtensionManager) {
    // the extension selector asks for these; an empty answer keeps the control quiet rather than dead
    api.getExtensions = async () => [];
    api.getSessionExtensions = async () => [];
  }

  // Fallback: an unknown method logs once and resolves undefined instead of throwing. Without this a
  // single missed preload method takes the whole chat down at runtime.
  const seen = new Set<string>();
  return new Proxy(api, {
    get(target, prop: string) {
      if (prop in target) return (target as Record<string, unknown>)[prop];
      if (typeof prop === 'string' && !prop.startsWith('then')) {
        if (!seen.has(prop)) {
          seen.add(prop);
          console.warn(`[web preload] unhandled window.electron.${prop}() - returning undefined`);
        }
        return () => undefined;
      }
      return undefined;
    },
  });
}

export function installElectronShim() {
  const g = globalThis as unknown as { electron?: unknown; __GOOSE_WEB__?: boolean;
                                        appConfig?: Map<string, string> };
  g.__GOOSE_WEB__ = true;
  // Electron's main injects `window.appConfig` (a Map of the process env it exposes to the renderer);
  // predefinedModelsUtils.ts calls window.appConfig.get('GOOSE_PREDEFINED_MODELS') and crashes when the
  // global is missing. A staff browser has no local model catalogue, so an empty Map is the truth.
  if (!g.appConfig) g.appConfig = new Map<string, string>();
  if (!g.electron) g.electron = buildElectronShim();
  return g.electron;
}
