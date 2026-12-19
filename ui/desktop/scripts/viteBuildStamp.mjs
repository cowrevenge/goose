/**
 * The build stamp both Desktop and the web bundle carry.
 *
 * Shane, 20 Dec: 'they need a version number in settings, about, so you know if we are actually making
 * changes. I have no idea what desktop version we are running now'. Measured: his installed exe and ours
 * both report FileVersion 1.63.0 and the bundled goose binary reports nothing, so the version number alone
 * cannot answer 'which build is this'. The commit and the build time can, and they exist only at build
 * time - so they are injected here, in one place, for both vite configs.
 *
 * It must never break a build: git may be missing (a CI tarball, a detached checkout), so every lookup
 * degrades to 'unknown' rather than throwing, and the renderer shows 'unknown' rather than an empty string.
 */
import { execSync } from 'child_process';

function git(args) {
  try {
    return execSync(`git ${args}`, { encoding: 'utf-8', cwd: process.cwd() }).trim();
  } catch {
    return '';
  }
}

export function buildStamp(appVersion) {
  return {
    app: appVersion || 'unknown',
    commit: git('rev-parse --short HEAD') || 'unknown',
    branch: git('rev-parse --abbrev-ref HEAD') || 'unknown',
    builtAt: new Date().toISOString(),
    dirty: git('status --porcelain') !== '',
  };
}

/** The vite `define` entry: a JSON string, so the renderer never has to parse a live value. */
export function buildStampDefine(appVersion) {
  return JSON.stringify(buildStamp(appVersion));
}
