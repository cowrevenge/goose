/**
 * The build stamp line, shown at the bottom of Settings on every tab (and therefore on all three surfaces:
 * Desktop Windows, Desktop Linux, and the web bundle - it is one shared component).
 *
 * Shane, 20 Dec: 'goose - alll (they need a version number in settings, about), so you know if we are
 * actually making changes. I have no idea what desktop version we are running now'. Measured before this
 * existed: C:\Goose\Goose.exe and our own out\Goose-win32-x64\Goose.exe both report FileVersion 1.63.0, and
 * the goose binary next to them reports no version at all - so the version number could not answer the
 * question, only the commit and the build time can.
 *
 * The goose CORE version comes from the live ACP handshake (a different binary with its own release), so it
 * is fetched and never implied by the app version. If the handshake has not answered, the line still renders
 * with 'unknown' - a version display that silently disappears is worse than one that admits it does not know.
 */
import { useEffect, useState } from 'react';
import { getAcpInitializeResponse } from '../../acp/acpConnection';
import { formatBuildInfo, getBuildInfo } from '../../lib/buildInfo';

export default function BuildInfoLine() {
  const [gooseCore, setGooseCore] = useState<string | null>(null);
  const [text, setText] = useState<string>(() => formatBuildInfo(null));

  useEffect(() => {
    let alive = true;
    const refresh = () => setText(formatBuildInfo(gooseCore));
    refresh();
    if (gooseCore === null) {
      // best effort: no ACP (or an older server that omits serverInfo) must not break Settings
      getAcpInitializeResponse()
        .then((res) => {
          if (!alive) return;
          // typed loosely on purpose: an older server may omit serverInfo entirely, and a type error here
          // must never be allowed to take the version line down with it
          const info = (res as { serverInfo?: { version?: string; name?: string } } | undefined)
            ?.serverInfo;
          const v = info?.version || info?.name || '';
          setGooseCore(v ? String(v) : 'reported none');
        })
        .catch(() => {
          if (alive) setGooseCore('unknown');
        });
    }
    return () => {
      alive = false;
    };
  }, [gooseCore]);

  const info = getBuildInfo();
  return (
    <div
      data-testid="build-version-info"
      data-commit={info.commit}
      data-built-at={info.builtAt}
      data-goose-core={gooseCore ?? ''}
      className="border-t border-border/60 px-6 py-2 text-[11px] text-muted-foreground"
      title={`${info.branch}${info.dirty ? ' (dirty tree)' : ''}`}
    >
      {text}
      {info.branch !== 'unknown' ? <span className="opacity-70"> · {info.branch}</span> : null}
      {info.dirty ? <span className="italic opacity-80"> · from a modified tree</span> : null}
    </div>
  );
}
