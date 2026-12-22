// Team (admin) panel - item 6, Shane 2026-12-18:
//   "build admin panel on the left side of admin that shows all users, and clicking users shows
//    session/chat names lilst, and can open that session. with stats of sorts"
//
// It is a LEFT drawer, deliberately not a page: an admin should still see the app they administer, and
// the Desktop look stays intact. Three panes grow as you click: people -> their chats -> the chat's
// transcript.
//
// What the data is, and what it is not:
//   * Everything comes from three admin-gated routes (/api/admin/users, /sessions, /messages). The
//     server decides "admin" from the goose-admins ROLE IN THE VERIFIED TOKEN - this component only
//     ever gets here because that check passed, and a 403 is shown as a 403 rather than a blank panel.
//   * Opening a chat is READ-ONLY on purpose (recorded in backend.py): loading another person's session
//     into your own worker would run their agent under your browser and blur who did what. The banner
//     says whose conversation you are reading, so nobody mistakes it for their own chat.
import { useCallback, useEffect, useState } from 'react';
import { FolderOpen, RefreshCw, Users, X } from 'lucide-react';

const fmtBytes = (n: number) => {
  if (!n) return '0 B';
  const units = ['B', 'KB', 'MB', 'GB'];
  let i = 0;
  let v = n;
  while (v >= 1024 && i < units.length - 1) {
    v /= 1024;
    i += 1;
  }
  return `${v >= 10 || i === 0 ? Math.round(v) : v.toFixed(1)} ${units[i]}`;
};

const when = (iso?: string | null) => {
  if (!iso) return 'never';
  const t = Date.parse(iso);
  if (Number.isNaN(t)) return iso;
  const diff = Date.now() - t;
  if (diff < 90 * 1000) return 'just now';
  if (diff < 3600 * 1000) return `${Math.round(diff / 60000)} min ago`;
  if (diff < 24 * 3600 * 1000) return `${Math.round(diff / 3600000)} h ago`;
  return new Date(t).toLocaleDateString();
};

type Person = {
  user: string;
  sessions: number;
  messages: number;
  chats: number;
  files: number;
  bytes: number;
  last_at?: string | null;
  jobs?: number;
};

type Chat = {
  id: string;
  name?: string;
  description?: string;
  updated_at?: string;
  created_at?: string;
  provider_name?: string;
  goose_mode?: string;
  working_dir?: string;
  messages?: number;
};

type Turn = { role?: string; created_timestamp?: string; text?: string; tokens?: number };

export default function WebAdminPanel({ open, onClose }: { open: boolean; onClose: () => void }) {
  const [people, setPeople] = useState<Person[] | null>(null);
  const [totals, setTotals] = useState<{ total_bytes: number; total_sessions: number } | null>(
    null
  );
  const [who, setWho] = useState<string>('');
  const [chats, setChats] = useState<Chat[] | null>(null);
  const [sid, setSid] = useState<string>('');
  const [turns, setTurns] = useState<Turn[] | null>(null);
  const [error, setError] = useState<string>('');
  const [busy, setBusy] = useState(false);

  const get = useCallback(async (path: string) => {
    const r = await fetch(path, { credentials: 'include' });
    if (r.status === 401) throw new Error('sign in again');
    if (r.status === 403) throw new Error('not an admin (needs the goose-admins role)');
    if (!r.ok) throw new Error(`${path} -> ${r.status}`);
    return r.json();
  }, []);

  const loadPeople = useCallback(async () => {
    setBusy(true);
    setError('');
    try {
      const d = await get('/api/admin/users');
      setPeople(d.users || []);
      setTotals({ total_bytes: d.total_bytes || 0, total_sessions: d.total_sessions || 0 });
    } catch (e) {
      setError(String((e as Error)?.message || e));
      setPeople([]);
    } finally {
      setBusy(false);
    }
  }, [get]);

  const loadChats = useCallback(
    async (user: string) => {
      setWho(user);
      setSid('');
      setTurns(null);
      setChats(null);
      setError('');
      setBusy(true);
      try {
        const d = await get(`/api/admin/sessions?user=${encodeURIComponent(user)}`);
        setChats(d.sessions || []);
      } catch (e) {
        setError(String((e as Error)?.message || e));
        setChats([]);
      } finally {
        setBusy(false);
      }
    },
    [get]
  );

  const loadChat = useCallback(
    async (user: string, id: string) => {
      setSid(id);
      setTurns(null);
      setError('');
      setBusy(true);
      try {
        const d = await get(
          `/api/admin/messages?user=${encodeURIComponent(user)}&session=${encodeURIComponent(id)}`
        );
        setTurns(d.messages || []);
      } catch (e) {
        setError(String((e as Error)?.message || e));
        setTurns([]);
      } finally {
        setBusy(false);
      }
    },
    [get]
  );

  useEffect(() => {
    if (open && people === null) void loadPeople();
  }, [open, people, loadPeople]);

  if (!open) return null;

  return (
    <aside
      data-testid="web-admin-panel"
      // Above the layout's header chrome, not below it. AppLayout paints the navigation-collapse button
      // at `zIndex: Z_INDEX.HEADER` (100) in the top-left corner - exactly where this drawer's header
      // lives - so at `z-40` that little button sat ON TOP of 'Team', its count, and the Refresh/Close
      // buttons (Shane's screenshot, 18 Dec: 'the admin panel is hidden by the collapse button'). 101
      // clears the header and stays under everything that must outrank a drawer: POPOVER 9999,
      // OVERLAY 10000, DROPDOWN_ABOVE_OVERLAY 10001 (components/Layout/constants.ts).
      className="absolute left-0 top-0 z-[101] flex h-full w-[380px] max-w-[92vw] flex-col border-r border-border/60 bg-background/95 backdrop-blur supports-[backdrop-filter]:bg-background/80"
    >
      <header className="flex items-center gap-2 border-b border-border/60 px-3 py-2">
        <Users className="h-4 w-4 text-muted-foreground" />
        <span className="text-sm font-medium">Team</span>
        {totals ? (
          <span className="ml-auto text-[11px] text-muted-foreground">
            {totals.total_sessions} chats · {fmtBytes(totals.total_bytes)}
          </span>
        ) : null}
        <button
          type="button"
          title="Refresh"
          aria-label="Refresh the team list"
          data-testid="web-admin-refresh"
          onClick={() => (who ? void loadChats(who) : void loadPeople())}
          className="rounded-md border border-border/60 p-1 text-muted-foreground hover:bg-muted/60"
        >
          <RefreshCw className={`h-3.5 w-3.5 ${busy ? 'animate-spin' : ''}`} />
        </button>
        <button
          type="button"
          title="Close"
          aria-label="Close the team panel"
          data-testid="web-admin-close"
          onClick={onClose}
          className="rounded-md border border-border/60 p-1 text-muted-foreground hover:bg-muted/60"
        >
          <X className="h-3.5 w-3.5" />
        </button>
      </header>

      {error ? (
        <div
          data-testid="web-admin-error"
          className="border-b border-border/60 bg-destructive/10 px-3 py-2 text-xs"
        >
          {error}
        </div>
      ) : null}

      {/* people */}
      <div className="max-h-[30%] shrink-0 overflow-y-auto border-b border-border/60">
        {!people ? (
          <div className="px-3 py-3 text-xs text-muted-foreground">loading people…</div>
        ) : people.length === 0 ? (
          <div className="px-3 py-3 text-xs text-muted-foreground">
            no one has used this box yet
          </div>
        ) : (
          <ul>
            {people.map((p) => (
              <li key={p.user}>
                <button
                  type="button"
                  data-testid={`web-admin-user-${p.user}`}
                  onClick={() => void loadChats(p.user)}
                  className={`flex w-full items-center gap-2 px-3 py-2 text-left text-sm hover:bg-muted/60 ${
                    who === p.user ? 'bg-muted/70' : ''
                  }`}
                >
                  <span className="truncate font-medium">{p.user}</span>
                  <span className="ml-auto shrink-0 text-[11px] text-muted-foreground">
                    {p.sessions} chats · {p.messages} msgs · {p.files} files ({fmtBytes(p.bytes)}) ·{' '}
                    {when(p.last_at)}
                  </span>
                </button>
              </li>
            ))}
          </ul>
        )}
      </div>

      {/* their chats */}
      {who ? (
        <div className="max-h-[30%] shrink-0 overflow-y-auto border-b border-border/60">
          <div className="px-3 pb-1 pt-2 text-[11px] uppercase tracking-wide text-muted-foreground">
            {who}&apos;s chats
          </div>
          {!chats ? (
            <div className="px-3 py-2 text-xs text-muted-foreground">loading…</div>
          ) : chats.length === 0 ? (
            <div className="px-3 py-2 text-xs text-muted-foreground">no chats stored</div>
          ) : (
            <ul>
              {chats.map((c) => (
                <li key={c.id}>
                  <button
                    type="button"
                    data-testid={`web-admin-chat-${c.id}`}
                    onClick={() => void loadChat(who, c.id)}
                    className={`flex w-full items-start gap-2 px-3 py-1.5 text-left text-sm hover:bg-muted/60 ${
                      sid === c.id ? 'bg-muted/70' : ''
                    }`}
                  >
                    <FolderOpen className="mt-0.5 h-3.5 w-3.5 shrink-0 text-muted-foreground" />
                    <span className="min-w-0 flex-1">
                      <span className="block truncate">{c.name || c.description || c.id}</span>
                      <span className="block truncate text-[11px] text-muted-foreground">
                        {c.messages ?? 0} messages · {when(c.updated_at || c.created_at)}
                        {c.provider_name ? ` · ${c.provider_name}` : ''}
                      </span>
                    </span>
                  </button>
                </li>
              ))}
            </ul>
          )}
        </div>
      ) : null}

      {/* the transcript */}
      <div className="min-h-0 flex-1 overflow-y-auto">
        {who && sid ? (
          <>
            <div
              data-testid="web-admin-transcript-banner"
              className="sticky top-0 border-b border-border/60 bg-muted/40 px-3 py-1.5 text-[11px] text-muted-foreground"
            >
              read-only · this is <b>{who}</b>&apos;s conversation, not yours · this view is logged
            </div>
            {!turns ? (
              <div className="px-3 py-3 text-xs text-muted-foreground">loading…</div>
            ) : turns.length === 0 ? (
              <div className="px-3 py-3 text-xs text-muted-foreground">
                no messages in this chat
              </div>
            ) : (
              <ol className="px-3 py-2">
                {turns.map((t, i) => (
                  <li
                    key={i}
                    data-testid={`web-admin-turn-${i}`}
                    className={`mb-2 rounded-md border border-border/50 p-2 text-sm ${
                      t.role === 'assistant' ? 'bg-muted/30' : ''
                    }`}
                  >
                    <div className="mb-1 text-[11px] uppercase tracking-wide text-muted-foreground">
                      {t.role || 'message'}
                    </div>
                    <div className="whitespace-pre-wrap break-words">{t.text || ''}</div>
                  </li>
                ))}
              </ol>
            )}
          </>
        ) : (
          <div className="px-3 py-3 text-xs text-muted-foreground">
            pick a person, then one of their chats.
          </div>
        )}
      </div>
    </aside>
  );
}
