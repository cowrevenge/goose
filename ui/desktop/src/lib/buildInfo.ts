/**
 * The build stamp: what version this is, from which commit, and when it was built.
 *
 * Shane, 20 Dec: 'goose - alll (they need a version number in settings, about), so you know if we are
 * actually making changes. I have no idea what desktop version we are running now'. Measured reason: the
 * exe he runs (C:\Goose\Goose.exe) and the one we produce (out\Goose-win32-x64\Goose.exe) both report
 * FileVersion 1.63.0, and the bundled goose binary reports NO version at all - so a swapped build is
 * indistinguishable from an old one by eye, and 'did my change land?' has no answer in the product.
 *
 * Three parts, and each one can be unknown without hiding the others:
 *   - app version from package.json (what version line we are on),
 *   - the git commit and build time, injected by the vite configs at BUILD time (this is the part that
 *     distinguishes two builds that share a version number),
 *   - the goose core version, supplied by the caller from the live ACP handshake (it is a different binary
 *     with its own release, so it must never be implied by the app version).
 *
 * It is deliberately a pure function of its inputs so a unit test can prove the stamp renders even when a
 * value is missing - an About box that silently disappears is how version displays rot.
 */
import packageJson from '../../package.json';

export type BuildInfo = {
  app: string;
  commit: string;
  branch: string;
  builtAt: string;
  dirty: boolean;
  source: 'vite' | 'fallback';
};

type Injected = Partial<{
  app: string;
  commit: string;
  branch: string;
  builtAt: string;
  dirty: boolean;
}>;

const UNKNOWN = 'unknown';

function injected(): Injected {
  try {
    // The vite configs define this as a JSON string, so a missing define is a missing key - not a crash.
    const raw = (import.meta as unknown as { env?: Record<string, string | undefined> }).env
      ?.VITE_GOOSE_BUILD_INFO;
    if (!raw) return {};
    const parsed = JSON.parse(raw) as Injected;
    return parsed && typeof parsed === 'object' ? parsed : {};
  } catch {
    return {};
  }
}

export function getBuildInfo(): BuildInfo {
  const i = injected();
  const hasCommit = typeof i.commit === 'string' && i.commit.length > 0;
  return {
    app: i.app || packageJson.version || UNKNOWN,
    commit: hasCommit ? String(i.commit) : UNKNOWN,
    branch: i.branch || UNKNOWN,
    builtAt: i.builtAt || UNKNOWN,
    dirty: i.dirty === true,
    source: hasCommit ? 'vite' : 'fallback',
  };
}

/**
 * One human line for Settings and About.
 * 'Goose 1.63.0 (7e62d562) · built 2026-12-20 00:41 UTC · goose core 1.63.0'
 * Anything missing shows as 'unknown' rather than dropping out of the sentence.
 */
export function formatBuildInfo(gooseCore?: string | null): string {
  const b = getBuildInfo();
  const built =
    b.builtAt === UNKNOWN
      ? 'built unknown'
      : `built ${b.builtAt.replace('T', ' ').replace(/\.\d+Z$/, ' UTC')}`;
  const core = gooseCore && gooseCore.trim() ? gooseCore.trim() : 'unknown';
  return `Goose ${b.app} (${b.commit}) · ${built} · goose core ${core}`;
}

/**
 * The line Help > About Goose shows. Same stamp, minus the goose-core tail: the About menu is built in the
 * MAIN process, which has no ACP handshake to ask the backend what it is - and inventing a core version from
 * the app version would be a lie, since they are separate binaries with separate releases. So the menu says
 * what it knows, and Settings (which does have the handshake) says the rest.
 */
export function formatBuildStampLine(): string {
  const b = getBuildInfo();
  const built =
    b.builtAt === UNKNOWN
      ? 'built unknown'
      : `built ${b.builtAt.replace('T', ' ').replace(/\.\d+Z$/, ' UTC')}`;
  return `Goose ${b.app}  |  branch ${b.branch}  commit ${b.commit}${b.dirty ? ' (dirty)' : ''}  |  ${built}`;
}

