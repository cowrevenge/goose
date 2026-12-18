// The web build's admin entry point (item 6). Mounted inside the chat surface, gated by
// WEB.adminPanel, and it only shows its button when the BACKEND says you are an admin - because
// 'admin' is a role in the verified token, not something this file may decide.
import { useEffect, useState } from 'react';
import { Users } from 'lucide-react';
import WebAdminPanel from './WebAdminPanel';

export default function WebAdminLauncher() {
  const [admin, setAdmin] = useState(false);
  const [open, setOpen] = useState(false);

  useEffect(() => {
    let live = true;
    fetch('/whoami', { credentials: 'include' })
      .then((r) => (r.ok ? r.json() : { admin: false }))
      .then((j) => {
        if (live) setAdmin(Boolean(j?.admin));
      })
      .catch(() => {
        if (live) setAdmin(false);
      });
    return () => {
      live = false;
    };
  }, []);

  useEffect(() => {
    const close = () => setOpen(false);
    window.addEventListener('cow:admin-close', close);
    return () => window.removeEventListener('cow:admin-close', close);
  }, []);

  if (!admin) return null;
  return (
    <>
      {/* The Team button lives on the RIGHT of the chat bar, next to Chat files - not in the top-left
          corner. It used to sit at `left-3 top-3`, which is exactly where Desktop paints its own
          navigation-collapse button (`zIndex: Z_INDEX.HEADER`), so the two icons overlapped and the drawer
          looked buried (Shane, 18 Dec, screenshot of the sidebar header). The chat bar's right edge is
          free, it is where the other panel toggle already lives, and it does not fight Desktop's chrome. */}
      <button
        type="button"
        title="Team"
        aria-label="Team"
        data-testid="web-admin-toggle"
        onClick={() => {
          setOpen((v) => !v);
          window.dispatchEvent(new CustomEvent('cow:files-panel-close'));
        }}
        className="absolute right-16 top-3 z-30 rounded-md border border-border/60 bg-background/70 p-1.5 text-muted-foreground backdrop-blur transition-colors hover:bg-muted/70 hover:text-foreground"
      >
        <Users className="h-4 w-4" />
      </button>
      <WebAdminPanel open={open} onClose={() => setOpen(false)} />
    </>
  );
}
