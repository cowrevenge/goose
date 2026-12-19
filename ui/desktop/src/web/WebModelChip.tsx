/**
 * The composer's model chip for the team web build.
 *
 * Desktop shows `provider / model` from its own provider catalogue. Staff have no providers to choose -
 * they have OUR three profiles, whose endpoints live in profiles.yaml on the server - so the web build
 * shows `sg.gs/<model>` and lists what our backend says is available. Same DropdownMenu primitives and
 * the same text classes as the rest of the bar, so it reads as Desktop.
 *
 * Nothing here knows a host or a port: /api/profiles returns name, hint, availability and a server-made
 * label (prove_backend.py has an arm asserting the endpoint never leaks hosts). Selecting one asks the
 * backend to change our profile, drops the cached ACP connection info and re-dials the socket, so the
 * NEXT message is answered by that model - the worker itself was started with that profile's
 * OPENAI_HOST/GOOSE_MODEL by gateway.py.
 */
import { useCallback, useEffect, useState } from 'react';
import { Cpu, LoaderCircle } from 'lucide-react';
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
} from '../components/ui/dropdown-menu';
import { reconnectAcpAfterSystemResume } from '../acp/acpConnection';
import { cn } from '../utils';
import { invalidateWebProfileContext } from './webContextLimit';
import { currentChatSessionId, webProfilesUrl } from './preloadShim';
import { WEB_CHAT_CHANGED_EVENT } from './webChatScope';

interface ProfileEntry {
  name: string;
  hint?: string;
  available?: boolean;
  reason?: string | null;
  label?: string;
  active?: boolean;
  /** tokens; what the profile's vLLM server was started with. Read by the composer's counter
   *  (webContextLimit.ts) - a count, not an endpoint, so it is allowed on this endpoint. */
  context?: number;
}

export function WebModelChip({ disabled }: { disabled?: boolean }) {
  const [profiles, setProfiles] = useState<ProfileEntry[]>([]);
  const [active, setActive] = useState<string>('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    try {
      const res = await fetch(webProfilesUrl(), { credentials: 'same-origin' });
      if (!res.ok) {
        setError(`profiles unavailable (${res.status})`);
        return;
      }
      const data = (await res.json()) as { profiles?: ProfileEntry[]; default?: string };
      const list = Array.isArray(data.profiles) ? data.profiles : [];
      setProfiles(list);
      const chosen = list.find((p) => p.active) || list.find((p) => p.name === data.default) || list[0];
      if (chosen) setActive(chosen.name);
      setError(null);
    } catch (e) {
      setError(e instanceof Error ? e.message : 'could not read /api/profiles');
    }
  }, []);

  useEffect(() => {
    void load();
    const again = () => {
      void load();
    };
    // The bar describes the CHAT, so opening another chat must re-read it. webChatScope turns a hash
    // change into this event (and drops the cached profile context with it); a switch made elsewhere
    // announces itself with the profile event. Without these the label survives a chat change and the
    // page lies about the model it is talking to (measured 20 Dec).
    window.addEventListener(WEB_CHAT_CHANGED_EVENT, again);
    window.addEventListener('cowweb:profile-changed', again);
    return () => {
      window.removeEventListener(WEB_CHAT_CHANGED_EVENT, again);
      window.removeEventListener('cowweb:profile-changed', again);
    };
  }, [load]);

  const pick = async (name: string) => {
    if (busy || name === active) return;
    setBusy(true);
    setError(null);
    try {
      const res = await fetch('/api/profile', {
        method: 'POST',
        credentials: 'same-origin',
        headers: { 'Content-Type': 'application/json' },
        // the CHAT is what carries a model. Sending the session lets the backend move this chat's record,
        // so the click is not silently undone by the binding the server keeps for the chat.
        body: JSON.stringify({ profile: name, session: currentChatSessionId() }),
      });
      if (!res.ok) {
        const t = await res.text();
        setError(t.slice(0, 120) || `switch failed (${res.status})`);
        return;
      }
      setActive(name);
      // The context window belongs to the model we just switched to, so the counter must re-read it.
      invalidateWebProfileContext();
      window.dispatchEvent(new CustomEvent('cowweb:profile-changed', { detail: { profile: name } }));
      // The socket carries the profile (gateway starts one worker per user+profile), so re-dial it.
      const shim = (window as unknown as {
        electron?: { __resetAcpConnectionInfo?: () => void };
      }).electron;
      shim?.__resetAcpConnectionInfo?.();
      reconnectAcpAfterSystemResume();
    } catch (e) {
      setError(e instanceof Error ? e.message : 'switch failed');
    } finally {
      setBusy(false);
    }
  };

  const current = profiles.find((p) => p.name === active);
  const label = current?.label || (active ? `sg.gs/${active.toLowerCase()}` : 'sg.gs/model');

  return (
    <DropdownMenu onOpenChange={(open) => open && void load()}>
      <DropdownMenuTrigger
        data-testid="web-model-chip"
        disabled={disabled || busy}
        title={error ?? 'Model'}
        className={cn(
          'flex items-center gap-1 text-xs text-text-primary/70 hover:text-text-primary transition-colors',
          (disabled || busy) && 'opacity-50 cursor-not-allowed'
        )}
      >
        {busy ? (
          <LoaderCircle className="mr-1 h-4 w-4 flex-shrink-0 animate-spin" />
        ) : (
          <Cpu className="mr-1 h-4 w-4 flex-shrink-0" />
        )}
        <span className="truncate max-w-[220px]">{label}</span>
      </DropdownMenuTrigger>
      <DropdownMenuContent side="top" align="start" className="w-72 text-sm">
        <h6 className="text-xs text-text-primary mt-2 mb-1 ml-2">Model</h6>
        {profiles.length === 0 && (
          <p className="px-2 pb-2 text-xs text-text-secondary">{error ?? 'No models listed'}</p>
        )}
        {profiles.map((p) => (
          <DropdownMenuItem
            key={p.name}
            data-testid={`web-model-${p.name}`}
            disabled={p.available === false}
            title={p.available === false ? p.reason ?? 'unavailable' : p.hint}
            onSelect={() => void pick(p.name)}
            className={cn(p.available === false && 'opacity-50')}
          >
            <span className="truncate">{p.label || `sg.gs/${p.name.toLowerCase()}`}</span>
            {p.hint ? (
              <span className="ml-2 truncate text-xs text-text-secondary">{p.hint}</span>
            ) : null}
            {p.name === active && <span className="ml-auto text-xs text-text-secondary">✓</span>}
          </DropdownMenuItem>
        ))}
      </DropdownMenuContent>
    </DropdownMenu>
  );
}

export default WebModelChip;
