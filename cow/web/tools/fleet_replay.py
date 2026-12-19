"""Do the model servers respond, and what do they actually say? (replies printed verbatim)

Asked plainly: 'check that the servers respond. and replay HERE. saying their replay.' A chat on the web app
sits at 'Thinking...' with 'goose is working on it...', which has at least three possible owners - the model
server, the gateway's per-user queue, or the app - so this asks each fleet server directly over its own OpenAI
-compatible endpoint. Nothing in the app is involved: if a server answers here and the chat is still spinning,
the fault is upstream of the model and we know where to look.

Every server gets the SAME short instruction with a per-server marker, so an answer that names the marker is
proof the reply came from that server right now (not a cache, not a shared router answering for all of them).

Run: python tools/fleet_replay.py            (per-server timeout 150s; Deep queues, so it can be slow)
"""
import json
import os
import time
import urllib.error
import urllib.request

FLEET = [
    ('Fast', 'qwen4-35b-a3b', 'http://10.58.1.2:8000'),
    ('Deep', 'qwen3.8-27b', 'http://10.58.1.1:8000'),
    ('Flash', 'qwen3.8-flash-next', 'http://10.24.1.1:8000'),
]
APP = [('web', 'http://10.0.0.93:3280/healthz'),
       ('gateway', 'http://10.0.0.93:3281/healthz')]
TIMEOUT = int(os.environ.get('TMO', '150'))


def post_chat(base, model, prompt):
    url = base.rstrip('/') + '/v1/chat/completions'
    body = json.dumps({'model': model,
                       'messages': [{'role': 'user', 'content': prompt}],
                       # 64 tokens was too small once the thinking parser is on: every token went to
                       # reasoning and 'content' came back null, which read as an empty server.
                       'max_tokens': 256, 'temperature': 0}).encode()
    req = urllib.request.Request(url, data=body, method='POST',
                                 headers={'Content-Type': 'application/json'})
    t0 = time.time()
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
            raw = r.read().decode('utf-8', 'replace')
            return r.status, raw, round(time.time() - t0, 1), None
    except urllib.error.HTTPError as e:
        return e.code, (e.read().decode('utf-8', 'replace') if e.fp else ''), round(time.time() - t0, 1), 'HTTPError'
    except Exception as e:
        return None, '', round(time.time() - t0, 1), repr(e)[:160]


def extract(raw):
    """Every field a vLLM reasoning server can answer in. content:null with reasoning_content filled is the
    normal shape when the thinking parser is on, so printing only 'content' measures NOTHING and makes a
    live server look empty (it cost me a round)."""
    try:
        j = json.loads(raw or '{}')
        ch = (j.get('choices') or [{}])[0]
        msg = ch.get('message') or {}
        parts = []
        for key in ('content', 'reasoning', 'reasoning_content'):
            v = msg.get(key)
            if isinstance(v, str) and v.strip():
                parts.append(f'{key}={v.strip()!r}')
        if not parts:
            parts.append(f'(empty) finish={ch.get("finish_reason")} usage={j.get("usage")}')
        return ' | '.join(parts)
    except Exception:
        return f'(unparsable) {raw[:220]}'


def get(url):
    t0 = time.time()
    try:
        with urllib.request.urlopen(url, timeout=30) as r:
            return r.status, round(time.time() - t0, 1), ''
    except Exception as e:
        return None, round(time.time() - t0, 1), repr(e)[:120]


def main():
    down = []
    print('=== model servers: same question, verbatim replies')
    for profile, model, base in FLEET:
        marker = f'{profile.upper()}-OK-{int(time.time())}'
        prompt = (f'Reply with exactly two words then the token {marker}. '
                  'Say READY first. Nothing else.')
        print(f'\n--- {profile}  {model}  {base}')
        st, raw, secs, err = post_chat(base, model, prompt)
        if st == 200:
            said = extract(raw)
            names_marker = marker in said
            print(f'  HTTP {st} in {secs}s   marker_in_reply={names_marker}')
            print(f'  REPLY: {said!r}')
            if not names_marker:
                print(f'  NOTE: it answered but did not repeat the token; raw head={raw[:180]!r}')
        else:
            down.append(profile)
            print(f'  HTTP {st} in {secs}s  error={err}')
            print(f'  BODY: {(raw or "")[:300]!r}')
            continue
        # /v1/models as a second, cheaper fact about the same server
        try:
            with urllib.request.urlopen(base.rstrip('/') + '/v1/models', timeout=20) as r:
                j = json.loads(r.read().decode() or '{}')
            ids = [m.get('id') for m in (j.get('data') or [])][:4]
            print(f'  /v1/models: {r.status} {ids}')
        except Exception as e:
            print(f'  /v1/models: FAILED {e!r}')

    print('\n=== the app itself (so a spinning chat can be attributed)')
    for name, url in APP:
        st, secs, err = get(url)
        print(f'  {name:8} {url}  -> {st} in {secs}s {err}')
        if st not in (200, 302, 307):
            down.append(name)

    print()
    if down:
        print('VERDICT SERVERS NOT ALL ANSWERING:', down)
        return 1
    print('VERDICT SERVERS RESPONDING')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
