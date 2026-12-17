#!/usr/bin/env bash
# Read-only probe: what do OUR OWN instruments say about an Extensions switch?
# Written because the browser control reported 'switch never changed the file' and there are three
# independent suspects: the click (page), the ACP method (worker), the home we read (this gateway).
# Each has its own print below, so the answer is not a guess about which one is wrong.
set -u
G=http://127.0.0.1:3281

echo "== workers: the home each goose worker was started with =="
curl -s "$G/gateway/healthz" | python3 -c '
import sys, json
d = json.load(sys.stdin)
w = d.get("workers") or {}
print("  workers:", len(w))
for k, v in w.items():
    print("   ", k, "port", v.get("port"), "alive", v.get("alive"), "pid", v.get("pid"),
          "home", v.get("home"))
print("  goose:", d.get("goose"))
'

echo "== RPC_STAMPS: what the browser actually asked the worker for =="
curl -s "$G/gateway/debug-rpc" | python3 -c '
import sys, json
d = json.load(sys.stdin)
print("  recorded:", len(d))
ext = [r for r in d if "xtension" in str(r.get("method", ""))]
print("  extension-method calls:", len(ext))
for r in ext[-10:]:
    print("   ", r)
if not ext:
    print("   (none) -> the switch click never produced an ACP call; the failure is page-side")
print("  last 6 of anything:")
for r in d[-6:]:
    print("   ", r.get("user"), r.get("profile"), r.get("method"), r.get("config_id"),
          str(r.get("value"))[:24])
'

echo "== per-home config: what the worker homes actually say =="
curl -s "$G/gateway/debug-extensions?user=staff01" | python3 -c '
import sys, json
d = json.load(sys.stdin)
homes = d.get("homes") or {}
print("  user:", d.get("user"), "homes:", len(homes))
for name, v in homes.items():
    ext = v.get("extensions") or {}
    dev = ext.get("developer")
    on = sorted(k for k, e in ext.items() if e.get("enabled"))
    print("   profile=%s exists=%s path=%s" % (name, v.get("exists"), v.get("path")))
    print("     developer=%s" % (dev,))
    print("     extensions named=%d enabled=%d -> %s" % (len(ext), len(on), on[:8]))
    if v.get("error"):
        print("     ERROR:", v.get("error"))
'

echo "== LIVE: what the WORKER itself reports over ACP (its own protocol, not our file) =="
PROF=${PROFILE:-Fast}
curl -s "$G/gateway/debug-extensions-live?user=staff01&profile=$PROF" > /tmp/live.json
python3 -c '
import json
d = json.load(open("/tmp/live.json"))
print("  port", d.get("port"), "home", d.get("home"), "error", d.get("error"))
for r in d.get("replies") or []:
    reply = r.get("reply") or {}
    exts = ((reply.get("result") or {}).get("extensions"))
    print("  method", r.get("method"), "waited", r.get("waited_s"))
    if exts is None:
        print("     no extensions in reply:", str(reply)[:160])
        continue
    gear = []
    for e in exts:
        x = e.get("extension") or {}
        t = x.get("type")
        b = x.get("bundled")
        # ExtensionItem:99 shows the Configure gear unless builtin or bundled - which is what staff must
        # NOT get (it opens the env-var modal). Anything on this list is a leak to decide about.
        if t != "builtin" and not b:
            gear.append(e.get("configKey"))
    print("     entries=%d enabled=%d gear-would-show=%s"
          % (len(exts), sum(1 for e in exts if e.get("enabled")), gear))
    for e in exts:
        x = e.get("extension") or {}
        print("       %-22s %-8s bundled=%-5s enabled=%s"
              % (e.get("configKey"), x.get("type"), x.get("bundled"), e.get("enabled")))
'

echo "== the real files, straight from disk (sudo, because /srv/goose-web is 0750) =="
sudo sh -c 'ls -l /srv/goose-web/homes/ 2>&1 | head -12'
for h in staff01 staff01__Fast staff01__Flash staff01__Deep; do
  echo "-- $h"
  sudo sh -c "test -f /srv/goose-web/homes/$h/config/config.yaml && grep -A2 -E '^extensions:|^  developer:' /srv/goose-web/homes/$h/config/config.yaml | head -12 || echo '   (no config.yaml)'"
done
echo "DONE"
