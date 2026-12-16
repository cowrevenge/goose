#!/usr/bin/env bash
# Verify our extensions + the agent loop on LINUX, without touching anyone's model server.
#
# How: a private GOOSE_PATH_ROOT, a scripted OpenAI-compatible stub on 127.0.0.1:9999 that answers
# the first request with a tool call and the next with text, and `goose run` in auto mode. So a green
# row means: goose on Linux talked to a provider, executed a builtin tool, and finished the loop.
#
#   ./verify_extensions.sh                       # all extensions we ship
#   ./verify_extensions.sh memory chatrecall     # a subset
set -uo pipefail
export PATH=$(printf '%s' "$PATH" | tr ':' '\n' | grep -v '^/mnt/' | paste -sd:)
GOOSE="${GOOSE:-$HOME/cowgoose-target/x86_64-unknown-linux-gnu/release/goose}"
ROOT="${VERIFY_HOME:-/tmp/cow-verify}"
PORT="${STUB_PORT:-9999}"
LOG="$ROOT/stub.log"
[ -x "$GOOSE" ] || { echo "no goose binary at $GOOSE (run cow/linux/cow-goose.sh build)"; exit 2; }
rm -rf "$ROOT"; mkdir -p "$ROOT/config/custom_providers" "$ROOT/work"

cat > "$ROOT/config/custom_providers/cowstub.json" <<JSON
{
  "name": "cowstub",
  "engine": "openai",
  "display_name": "Cow stub (linux verification)",
  "api_key_env": "",
  "base_url": "http://127.0.0.1:$PORT/v1",
  "models": [{"name": "stub-model", "context_limit": 32768, "supports_vision": false,
              "reasoning": false, "request_params": null}],
  "headers": {"Authorization": "Bearer stub"},
  "supports_streaming": false,
  "requires_auth": false,
  "skip_canonical_filtering": false
}
JSON
printf 'answer with the tool call, then finish\n' > "$ROOT/config/.goosehints"

# the scripted provider
cat > "$ROOT/stub.py" <<'PY'
import json, os, sys, threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
STATE = {'n': 0}
LOG = open(os.environ.get('STUB_LOG', '/tmp/cow-verify/stub.log'), 'a', encoding='utf-8')

class H(BaseHTTPRequestHandler):
    def log_message(self, *a): pass

    def _send(self, obj, code=200):
        body = json.dumps(obj).encode()
        self.send_response(code); self.send_header('Content-Type', 'application/json')
        self.send_header('Content-Length', str(len(body))); self.end_headers(); self.wfile.write(body)

    def do_GET(self):
        if self.path.startswith('/v1/models'):
            return self._send({'object': 'list', 'data': [{'id': 'stub-model', 'object': 'model'}]})
        self._send({'ok': True})

    def do_POST(self):
        n = int(self.headers.get('Content-Length', 0))
        req = json.loads(self.rfile.read(n) or b'{}')
        STATE['n'] += 1
        msgs = req.get('messages', [])
        tools = req.get('tools') or []
        LOG.write('\n=== request %d  path=%s  tools=%d  msgs=%d\n' % (STATE['n'], self.path, len(tools), len(msgs)))
        for m in msgs[-3:]:
            LOG.write('  %s: %s\n' % (m.get('role'), json.dumps(m.get('content'))[:200]))
        LOG.flush()
        already = any(m.get('role') == 'tool' or (m.get('role') == 'toolResult') for m in msgs) \
            or any('tool_calls' in json.dumps(m) for m in msgs if m.get('role') == 'assistant')
        if tools and not already and STATE['n'] <= 2:
            forced = os.environ.get('VERIFY_TOOL', '').strip()
            names = [t.get('function', {}).get('name') for t in tools]
            if forced and forced in names:
                name = forced
                args = json.loads(os.environ.get('VERIFY_ARGS', '{}'))
            elif forced and any(n.endswith(forced) for n in names):
                # goose registers extension tools as <extension>__<tool>; allow the short name.
                name = [n for n in names if n.endswith(forced)][0]
                args = json.loads(os.environ.get('VERIFY_ARGS', '{}'))
                LOG.write('  matched forced tool %s as %s\n' % (forced, name)); LOG.flush()
            elif 'read' in names:
                name, args = 'read', {'path': 'hello.txt'}
            else:
                name = names[0]; args = {'command': 'echo cow-linux-ok'}
            LOG.write('  -> answering with tool call %s %s\n' % (name, args)); LOG.flush()
            return self._send({'id': 'x', 'object': 'chat.completion', 'model': 'stub-model',
                               'choices': [{'index': 0, 'finish_reason': 'tool_calls',
                                            'message': {'role': 'assistant', 'content': None,
                                                        'tool_calls': [{'id': 'call_1', 'type': 'function',
                                                                        'function': {'name': name,
                                                                                     'arguments': json.dumps(args)}}]}}],
                               'usage': {'prompt_tokens': 10, 'completion_tokens': 5, 'total_tokens': 15}})
        return self._send({'id': 'x', 'object': 'chat.completion', 'model': 'stub-model',
                           'choices': [{'index': 0, 'finish_reason': 'stop',
                                        'message': {'role': 'assistant', 'content': 'COW-LINUX-LOOP-OK'}}],
                           'usage': {'prompt_tokens': 10, 'completion_tokens': 5, 'total_tokens': 15}})

ThreadingHTTPServer(('127.0.0.1', int(os.environ.get('STUB_PORT', '9999'))), H).serve_forever()
PY

printf 'hello from linux\n' > "$ROOT/work/hello.txt"
export STUB_PORT=$PORT STUB_LOG=$LOG
python3 "$ROOT/stub.py" & STUB=$!
sleep 1
trap 'kill $STUB 2>/dev/null || true' EXIT

export GOOSE_PATH_ROOT=$ROOT GOOSE_DISABLE_AUTO_UPDATE=1 GOOSE_MODE=auto GOOSE_TELEMETRY_ENABLED=false
EXTS=("$@"); [ ${#EXTS[@]} -eq 0 ] && EXTS=(developer memory chatrecall computercontroller)
BUILTINS=$(IFS=,; echo "${EXTS[*]}")
echo "=== running goose on Linux with: $BUILTINS"
cd "$ROOT/work"
"$GOOSE" run --with-builtin "$BUILTINS" --provider cowstub --model stub-model \
    -t "Read hello.txt and tell me what it says" > "$ROOT/goose.out" 2>&1
RC=$?
tail -6 "$ROOT/goose.out"
echo "--- goose exit=$RC"
if grep -q "COW-LINUX-LOOP-OK" "$ROOT/goose.out" && [ $RC -eq 0 ]; then
  echo "PASS  loop completed on Linux: provider answered, tool executed, final text reached the CLI"
  RC=0
else
  echo "CHECK  see $ROOT/goose.out and $LOG"
  RC=1
fi
grep -c 'answering with tool call' "$LOG" | sed 's/^/  tool-call answers from the stub: /'
sessions=$(find "$ROOT/data/sessions" -name 'sessions.db' 2>/dev/null | head -1)
[ -n "$sessions" ] && echo "  sessions db written under the private root: $sessions"
exit $RC
