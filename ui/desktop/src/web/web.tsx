/**
 * Browser entry for the Goose team GUI.
 *
 * Deliberately almost identical to ../renderer.tsx (Desktop's own entry): same IntlProvider, same
 * ConfigProvider, same ErrorBoundary, same applyThemeTokens() before first paint, same lazy App.
 * The two differences are the seams we agreed on - install the preload shim BEFORE the app imports
 * anything that touches window.electron, and fetch the web config (which our backend owns) first.
 */
import React, { Suspense, lazy } from 'react';
import ReactDOM from 'react-dom/client';
import { IntlProvider } from 'react-intl';
import { ConfigProvider } from '../components/ConfigContext';
import { ErrorBoundary } from '../components/ErrorBoundary';
import SuspenseLoader from '../suspense-loader';
import { applyThemeTokens } from '../theme/theme-tokens';
import { currentLocale, currentMessageLocale, loadMessages } from '../i18n';
import { installElectronShim } from './preloadShim';
import { installWebChatScope } from './webChatScope';
import { installWebOpenTurns } from './webOpenTurns';
import WebTurnWatch from './WebTurnWatch';
import { installWebSubmit } from './webSubmit';
import { installWebPermissions } from './webPermissions';

// Before anything reads window.electron (theme tokens call getSetting).
installElectronShim();
// One documented entry point for automation and deep links (see webSubmit.ts).
installWebSubmit();
// the permission-card control (cow/web/prove_desktop.py) sets ask_before through the PRODUCT's own ACP
// calls, so it needs this installed before anything mounts.
installWebPermissions();
// A chat carries its model, and chats are routed by hash: tell the per-chat surfaces when that changes
// (webChatScope.ts), or the bar keeps describing the chat the person left.
installWebChatScope();
// The F5-during-a-turn claim has to be observable from a control, not inferred from the DOM
installWebOpenTurns();

// Force dark: the team box is a dark tool and Desktop's own tokens drive the palette.
try {
  if (!localStorage.getItem('theme')) localStorage.setItem('theme', 'dark');
} catch {
  /* no storage */
}
// Same as renderer.tsx: tokens on :root BEFORE first paint, so staff never see a light flash.
// (ThemeContext re-applies on mount; this only removes the pre-mount gap.)
applyThemeTokens();

interface Boot {
  apiBase: string;
  user: string;
  displayName?: string;
  workingDir?: string;
  /** The upload cap the SERVER enforces (MB). The composer quotes this same number when it refuses a
   *  big file, so the message the user reads and the rule that stops the upload cannot drift apart. */
  maxUploadMb?: number;
}

async function boot(): Promise<Boot> {
  try {
    const res = await fetch('/api/web-config', { credentials: 'same-origin' });
    if (res.ok) return (await res.json()) as Boot;
  } catch (e) {
    console.warn('[web] /api/web-config unavailable, defaulting to same origin', e);
  }
  return { apiBase: '', user: 'staff' };
}

const App = lazy(() => import('../App'));

(async () => {
  const cfg = await boot();
  (globalThis as Record<string, unknown>).__GOOSE_WEB_CONFIG__ = cfg;

  // Seed what Electron's main process would have put in window.appConfig, so Desktop's OWN paths work:
  // getInitialWorkingDir() reads GOOSE_WORKING_DIR, and with it unset the hub submits a chat with an
  // empty cwd and goose answers "cwd must be an absolute path". Our backend already knows the honest
  // value (the per-user home), so the browser build tells the app before anything asks for it.
  const ac = (globalThis as Record<string, unknown>).appConfig as Map<string, unknown> | undefined;
  if (ac && cfg.workingDir) {
    ac.set('GOOSE_WORKING_DIR', cfg.workingDir);
    ac.set('GOOSE_EXTERNAL_BACKEND', true);
  }

  // Show who is signed in, in Desktop's own sidebar style, using the identity the server decided.
  const messages = await loadMessages(currentMessageLocale);

  ReactDOM.createRoot(document.getElementById('root')!).render(
    <React.StrictMode>
      <IntlProvider locale={currentLocale} defaultLocale="en" messages={messages}>
        <Suspense fallback={SuspenseLoader()}>
          <ConfigProvider>
            <ErrorBoundary>
              <App />
              {/* A turn the gateway denies must say so instead of spinning (see webOpenTurns.ts). */}
              <WebTurnWatch />
            </ErrorBoundary>
          </ConfigProvider>
        </Suspense>
      </IntlProvider>
    </React.StrictMode>
  );
})();
