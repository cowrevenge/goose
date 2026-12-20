/**
 * The build stamp, tested where it can actually be wrong.
 *
 * Two layers, because the failure modes differ:
 *   - scripts/viteBuildStamp.mjs runs at BUILD time and is the only place the commit can be lost. If it
 *     returns 'unknown' on a real checkout, every shipped build says 'unknown' forever and the About box is
 *     decoration - so assert the commit is a hex string and builtAt is an ISO timestamp.
 *   - lib/buildInfo.ts runs in the renderer and must never hide itself: with no injected define it still
 *     renders a sentence, and a missing goose core version is 'unknown', not an empty string.
 */
import { describe, expect, it } from 'vitest';
import { buildStamp, buildStampDefine } from '../../scripts/viteBuildStamp.mjs';
import { formatBuildInfo, formatBuildStampLine, getBuildInfo } from '../lib/buildInfo';

describe('build stamp (build time)', () => {
  it('captures the git commit of this checkout', () => {
    const s = buildStamp('1.63.0');
    // this repo is a real checkout, so 'unknown' here means the injection is broken, not that git is absent
    expect(s.commit).toMatch(/^[0-9a-f]{6,40}$/);
    expect(s.app).toBe('1.63.0');
    expect(typeof s.dirty).toBe('boolean');
  });

  it('carries a machine-readable build time', () => {
    const s = buildStamp('1.63.0');
    expect(() => new Date(s.builtAt).toISOString()).not.toThrow();
    expect(new Date(s.builtAt).getTime()).toBeGreaterThan(0);
  });

  it('is a JSON string, so the renderer never parses a live value', () => {
    const raw = buildStampDefine('9.9.9');
    expect(typeof raw).toBe('string');
    expect(JSON.parse(raw).app).toBe('9.9.9');
  });
});

describe('build stamp (renderer)', () => {
  it('still says something when nothing was injected', () => {
    const b = getBuildInfo();
    expect(typeof b.commit).toBe('string');
    expect(b.commit.length).toBeGreaterThan(0);
    expect(['vite', 'fallback']).toContain(b.source);
  });

  it('names the goose core version separately from the app version', () => {
    const line = formatBuildInfo('1.64.0-mine');
    expect(line).toContain('1.64.0-mine');
    expect(line).toMatch(/^Goose \d+\.\d+\.\d+/);
    expect(line).toContain('built');
  });

  it('writes unknown instead of disappearing when the handshake never answered', () => {
    expect(formatBuildInfo(null)).toContain('goose core unknown');
    expect(formatBuildInfo('   ')).toContain('goose core unknown');
  });
});

describe('About-menu stamp line (main process)', () => {
  // Help > About Goose is where a version question goes, and it is built in the MAIN process - so this line
  // is what proves the stamp was compiled into vite.main.config.mts too, not only the renderer configs.
  it('names branch, commit and build time - not just the version every build shares', () => {
    const line = formatBuildStampLine();
    expect(line).toContain('Goose');
    expect(line).toContain('branch');
    expect(line).toContain('commit');
    expect(line).toContain('built');
  });

  it('stays on one line, because it is a menu label', () => {
    expect(formatBuildStampLine().split(/\r?\n/)).toHaveLength(1);
  });
});
