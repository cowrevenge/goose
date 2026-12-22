/**
 * Settings > Memories - the page where a person can see and fix what goose knows about them.
 *
 * Why this exists as a page at all (Shane's spec, 20 Dec): the memory files are read from disk and sent to
 * the model EVERY turn, so what is in them is not a note, it is an instruction. If a staff member cannot see
 * that file they cannot correct it, and 'it keeps doing the thing I told it not to do last week' becomes
 * unsolvable. Three scopes, each with its bytes against its cap, are listed by the server (/api/memories) -
 * the caps are the SERVER's numbers (8 KB person, 4 KB chat, 4 KB rules) so the message a person reads is
 * the rule that actually refuses their save.
 *
 * Two behaviours that are the whole point, both asserted in __tests__/WebMemoriesPanel.test.tsx:
 *  - a refused save keeps what they typed (the server says 'nothing was saved', so the textarea must too);
 *  - a FULL file says so before they type, not after they lose work.
 *
 * It is mounted on the web surface, where the memory files live on our box; Desktop's own memories are local
 * to that machine and go through a different seam.
 */
import { useCallback, useEffect, useState } from 'react';
import { defineMessages, useIntl } from '../i18n';
import { Button } from '../components/ui/button';

const i18n = defineMessages({
  title: { id: 'webMemories.title', defaultMessage: 'Memories' },
  intro: {
    id: 'webMemories.intro',
    defaultMessage:
      'What goose knows about you and about this chat. These files are sent with every message, so correcting one here changes the next answer.',
  },
  autocaptureOn: {
    id: 'webMemories.autocaptureOn',
    defaultMessage:
      'goose also keeps a short automatic note of what you asked in this chat (lines starting with - [auto]).',
  },
  autocaptureOff: {
    id: 'webMemories.autocaptureOff',
    defaultMessage:
      'The automatic note is switched off; only what goose decides to write is stored.',
  },
  save: { id: 'webMemories.save', defaultMessage: 'Save' },
  saving: { id: 'webMemories.saving', defaultMessage: 'Saving…' },
  saved: { id: 'webMemories.saved', defaultMessage: 'Saved' },
  reload: { id: 'webMemories.reload', defaultMessage: 'Reload' },
  empty: { id: 'webMemories.empty', defaultMessage: '(nothing stored yet)' },
  full: { id: 'webMemories.full', defaultMessage: 'full' },
});

export interface MemoryRow {
  scope: string;
  path: string | null;
  bytes: number;
  cap: number;
  full: boolean;
  text: string;
  exists: boolean;
}

const SCOPE_LABEL: Record<string, string> = {
  user: 'About you',
  chat: 'About this chat',
  rules: 'When goose should write',
};

/** Which chat this tab is about: the hash the chat view puts there (#/pair?resumeSessionId=...).
 *  Read locally instead of importing the preload shim, so this component does not drag the web transport
 *  into any bundle that renders it - a settings page should not depend on how the chat talks to the box. */
export function sessionFromHash(hash: string = ''): string {
  const m = /[?&]resumeSessionId=([^&]+)/.exec(hash || '');
  if (!m) return '';
  try {
    return decodeURIComponent(m[1]);
  } catch {
    return m[1];
  }
}

export function WebMemoriesPanel({ sessionId }: { sessionId?: string }) {
  const intl = useIntl();
  // never blank because a caller forgot to pass it: the chat view is the source of truth for 'which chat'
  const sid =
    sessionId || sessionFromHash(typeof window !== 'undefined' ? window.location?.hash || '' : '');
  const [rows, setRows] = useState<MemoryRow[]>([]);
  const [autocapture, setAutocapture] = useState<boolean>(true);
  const [drafts, setDrafts] = useState<Record<string, string>>({});
  const [errors, setErrors] = useState<Record<string, string>>({});
  const [savedAt, setSavedAt] = useState<Record<string, number>>({});
  const [busy, setBusy] = useState<string | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);

  const url = useCallback(
    () => `/api/memories${sid ? `?session=${encodeURIComponent(sid)}` : ''}`,
    [sid]
  );

  const load = useCallback(async () => {
    setLoadError(null);
    try {
      const res = await fetch(url(), { credentials: 'same-origin' });
      if (!res.ok) {
        setLoadError(`could not read the memories (${res.status})`);
        return;
      }
      const body = (await res.json()) as { memories?: MemoryRow[]; autocapture?: boolean };
      const list = Array.isArray(body.memories) ? body.memories : [];
      setRows(list);
      setDrafts((d) => {
        const next = { ...d };
        for (const r of list) if (next[r.scope] === undefined) next[r.scope] = r.text ?? '';
        return next;
      });
      setAutocapture(body.autocapture !== false);
    } catch (e) {
      setLoadError(String(e).slice(0, 120));
    }
  }, [url]);

  useEffect(() => {
    void load();
  }, [load]);

  const save = async (scope: string) => {
    setBusy(scope);
    setErrors((e) => ({ ...e, [scope]: '' }));
    try {
      const res = await fetch('/api/memories', {
        method: 'POST',
        credentials: 'same-origin',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ scope, content: drafts[scope] ?? '', session: sid || undefined }),
      });
      const body = (await res.json().catch(() => ({}))) as { error?: string; saved?: number };
      if (!res.ok) {
        // the server refused it, so the DRAFT stays exactly as it is - the person must not lose the text
        // they just typed while being told it did not fit. That is the difference between a cap and a trap.
        setErrors((e) => ({ ...e, [scope]: body.error || `save failed (${res.status})` }));
        return;
      }
      setSavedAt((s) => ({ ...s, [scope]: Date.now() }));
      void load();
    } catch (err) {
      setErrors((prev) => ({ ...prev, [scope]: String(err).slice(0, 140) }));
    } finally {
      setBusy(null);
    }
  };

  return (
    <div className="space-y-6 pb-8" data-testid="web-memories-panel">
      <p className="text-sm text-text-secondary" data-testid="web-memories-intro">
        {intl.formatMessage(i18n.intro)}
      </p>
      <p className="text-xs text-text-tertiary" data-testid="web-memories-autocapture">
        {autocapture
          ? intl.formatMessage(i18n.autocaptureOn)
          : intl.formatMessage(i18n.autocaptureOff)}
      </p>
      {loadError ? (
        <p className="text-sm text-red-500" role="alert" data-testid="web-memories-load-error">
          {loadError}
        </p>
      ) : null}
      {rows.map((r) => {
        const draft = drafts[r.scope] ?? r.text ?? '';
        const pct = r.cap > 0 ? Math.min(100, Math.round((r.bytes / r.cap) * 100)) : 0;
        return (
          <section
            key={r.scope}
            className="rounded-lg border border-border-primary p-4 space-y-2"
            data-testid={`web-memories-row-${r.scope}`}
          >
            <header className="flex items-center justify-between gap-3">
              <div>
                <h3 className="text-sm font-medium">{SCOPE_LABEL[r.scope] || r.scope}</h3>
                <p
                  className="text-xs text-text-tertiary"
                  data-testid={`web-memories-path-${r.scope}`}
                >
                  {r.path || 'unknown'}
                </p>
              </div>
              <span
                className="text-xs text-text-secondary"
                data-testid={`web-memories-bytes-${r.scope}`}
                data-full={r.full ? 'true' : 'false'}
              >
                {r.bytes} / {r.cap} bytes
                {r.full ? ` (${intl.formatMessage(i18n.full)})` : ` · ${pct}%`}
              </span>
            </header>
            <textarea
              className="w-full min-h-[140px] rounded border border-border-primary bg-transparent p-2 font-mono text-xs"
              data-testid={`web-memories-text-${r.scope}`}
              value={draft}
              placeholder={r.exists ? '' : intl.formatMessage(i18n.empty)}
              onChange={(e) => setDrafts((d) => ({ ...d, [r.scope]: e.target.value }))}
            />
            {errors[r.scope] ? (
              <p
                className="text-sm text-red-500"
                role="alert"
                data-testid={`web-memories-error-${r.scope}`}
              >
                {errors[r.scope]}
              </p>
            ) : null}
            <div className="flex items-center gap-3">
              <Button
                size="sm"
                onClick={() => void save(r.scope)}
                disabled={busy === r.scope}
                data-testid={`web-memories-save-${r.scope}`}
              >
                {busy === r.scope ? intl.formatMessage(i18n.saving) : intl.formatMessage(i18n.save)}
              </Button>
              {savedAt[r.scope] ? (
                <span
                  className="text-xs text-green-600"
                  data-testid={`web-memories-saved-${r.scope}`}
                >
                  {intl.formatMessage(i18n.saved)}
                </span>
              ) : null}
              <Button
                variant="ghost"
                size="sm"
                onClick={() => void load()}
                data-testid={`web-memories-reload-${r.scope}`}
              >
                {intl.formatMessage(i18n.reload)}
              </Button>
            </div>
          </section>
        );
      })}
    </div>
  );
}

export default WebMemoriesPanel;
