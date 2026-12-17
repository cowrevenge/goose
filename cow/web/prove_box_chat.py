"""End-to-end proof of the team GUI ON THE REAL BOX with REAL models (no stub).

Run from Windows against the box over the LAN: it proves the browser's whole path -
  browser -> backend /api/* -> (per-user goose serve worker) -> vLLM
and that the browser never sees a model endpoint. Nothing here talks to goose or vLLM directly;
the only URL this script knows is the backend's.

Arms (each can say NO):
  healthz / whoami(dev identity) / profiles-hide-endpoints / session-created / prompt-accepted /
  stream-to-done(real marker from a real model) / history-from-goose / session-listed
Long-run rule check: the stream is opened AFTER the prompt was accepted, so the tab could close and
the job would still run; we re-attach from seq 0 like a browser would.
"""
import argparse
import json
import ssl
import sys
import time
import urllib.error
import urllib.request

MARKER = "PINEAPPLE-REAL-731"
LEAK = ("10.58.", "10.24.", ":8000", '"host"', '"model"', "vllm", "qwen")


def req(url, method="GET", body=None, timeout=30, stream=False):
    data = json.dumps(body).encode() if body is not None else None
    r = urllib.request.Request(url, data=data, method=method,
                              headers={"Content-Type": "application/json", "Accept": "*/*"})
    try:
        resp = urllib.request.urlopen(r, timeout=timeout, context=ssl._create_unverified_context())
        return resp.status, resp
    except urllib.error.HTTPError as e:
        return e.code, e
    except Exception as e:
        return 0, e


def text_of(resp):
    try:
        return resp.read().decode("utf-8", "replace")
    except Exception:
        return ""


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default="http://10.0.0.93:3280")
    ap.add_argument("--profile", default="Flash", help="Fast | Deep | Flash")
    ap.add_argument("--deadline", type=int, default=420, help="seconds to wait for a real model answer")
    a = ap.parse_args()
    B = a.base.rstrip("/")
    checks = []

    def note(label, ok, detail=""):
        checks.append((label, bool(ok), str(detail)[:220]))
        print(f"  {'PASS' if ok else 'FAIL':4s} {label:28s} {str(detail)[:120]}", flush=True)

    print(f"== box proof {B}  profile={a.profile}  (nothing but this URL is contacted)")

    code, r = req(f"{B}/healthz")
    note("healthz", code == 200, f"{code} {text_of(r)[:60]}")

    code, r = req(f"{B}/whoami")
    body = text_of(r)
    note("whoami = dev identity", code == 200 and "staff01" in body, f"{code} {body[:80]}")

    code, r = req(f"{B}/api/profiles")
    body = text_of(r)
    leaked = [k for k in LEAK if k in body]
    names_ok = all(n in body for n in ('"Fast"', '"Deep"', '"Flash"'))
    note("profiles list", code == 200 and names_ok, f"{code} names visible")
    note("profiles hide endpoints", not leaked, f"leaked={leaked}" if leaked else "no host/model/port/vendor")

    code, r = req(f"{B}/api/sessions", "POST", {"profile": a.profile})
    body = text_of(r)
    sid = None
    try:
        sid = json.loads(body).get("session_id")
    except Exception:
        pass
    note("session created", code in (200, 201) and bool(sid), f"{code} session={sid}")
    if not sid:
        print(f"VERDICT BOX CHAT BROKEN (no session): {body[:200]}")
        sys.exit(1)

    code, r = req(f"{B}/api/sessions/{sid}/prompt", "POST",
                  {"text": f"Reply with exactly {MARKER} and nothing else. No tools."})
    body = text_of(r)
    job = jstate = None
    try:
        j = json.loads(body)
        job, jstate = j.get("job_id"), j.get("state")
    except Exception:
        pass
    note("prompt accepted", code in (200, 201, 202) and bool(job), f"{code} job={job} state={jstate}")
    if not job:
        print(f"VERDICT BOX CHAT BROKEN (no job): {body[:200]}")
        sys.exit(1)

    # re-attach from zero like a browser that was closed and reopened
    print(f"  .. streaming from job {job} (real model; the first turn also builds that user's goose home)")
    got, done, events, errs, err_field = [], False, 0, [], None
    t0 = time.time()
    try:
        st, resp = req(f"{B}/api/jobs/{job}/stream?from=0", timeout=a.deadline, stream=True)
        if st != 200:
            note("stream opened", False, f"HTTP {st} {text_of(resp)[:80]}")
        else:
            while time.time() - t0 < a.deadline:
                line = resp.readline()
                if not line:
                    break
                s = line.decode("utf-8", "replace").strip()
                if not s.startswith("data:"):
                    continue                      # ': ping' heartbeats are expected, not failures
                try:
                    ev = json.loads(s[5:].strip())
                except Exception:
                    continue
                events += 1
                # the exact shape backend.py writes: {'seq':n,'event':'update','update':{...}}
                if ev.get("event") == "done":
                    done, err_field = True, ev.get("error")
                    break
                upd = ev.get("update") or {}
                if isinstance(upd, dict) and upd.get("sessionUpdate") in ("agent_message_chunk",
                                                                          "agentMessageChunk"):
                    got.append((upd.get("content") or {}).get("text") or "")
    except Exception as e:
        errs.append(repr(e)[:120])
    answer = "".join(got)
    note("stream produced events", events > 0, f"events={events} {errs}")
    note("real model said the marker", MARKER in answer, f"answer={answer[:100]!r}")
    note("stream reached done", done, f"done={done} error={err_field} after {time.time()-t0:.0f}s")

    code, r = req(f"{B}/api/sessions/{sid}/messages", timeout=120)
    body = text_of(r)
    note("history restored from goose", code == 200 and MARKER in body,
         f"{code} marker_in_history={MARKER in body}")

    code, r = req(f"{B}/api/sessions", timeout=60)
    note("session listed", code == 200 and sid in text_of(r), f"{code}")

    bad = [c for c in checks if not c[1]]
    print("=" * 46)
    print("VERDICT BOX CHAT WORKS" if not bad else f"VERDICT BOX CHAT BROKEN ({len(bad)} failed)")
    sys.exit(0 if not bad else 1)


if __name__ == "__main__":
    main()
