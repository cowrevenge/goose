#!/usr/bin/env python3
"""A stub OpenAI-compatible model, so the web stack can be proved without a GPU or a real provider.

This is an instrument, not a product: it exists so that 'the browser chat works end to end on Linux'
can be answered with a known answer instead of a model's mood. It answers with a string the control
asserts on, and it echoes the last user message so the proof shows the prompt really crossed the
gateway (a stub that ignores the prompt would pass even if the request body were dropped).

Serves exactly what goose's openai provider uses:
  GET  /v1/models
  POST /v1/chat/completions      (non-stream JSON, and SSE when the request asks for stream)
Everything else 404s loudly rather than returning HTML that would confuse the provider.
"""
import json
import os
import sys
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

MARK = 'COW-WEBAPP-OK'
PORT = int(sys.argv[1]) if len(sys.argv) > 1 else 9099
CALLS = []          # every completion request, for --report


def reply_text(messages):
    last = ''
    for m in messages:
        if m.get('role') == 'user':
            c = m.get('content')
            if isinstance(c, list):      # content parts
                c = ' '.join(p.get('text', '') for p in c if isinstance(p, dict))
            last = c or ''
    return f'{MARK} gateway-echo={last[:80]!r}'


class Handler(BaseHTTPRequestHandler):
    protocol_version = 'HTTP/1.1'

    def log_message(self, *a):
        pass

    def _json(self, code, obj):
        body = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header('Content-Type', 'application/json')
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path.startswith('/v1/models'):
            return self._json(200, {'object': 'list', 'data': [
                {'id': 'cowtest', 'object': 'model', 'owned_by': 'cow'}]})
        if self.path == '/calls':
            return self._json(200, {'n': len(CALLS), 'last': CALLS[-3:]})
        return self._json(404, {'error': {'message': f'stub has no {self.path}'}})

    def do_POST(self):
        n = int(self.headers.get('Content-Length') or 0)
        raw = self.rfile.read(n) if n else b'{}'
        try:
            req = json.loads(raw or b'{}')
        except Exception as e:
            return self._json(400, {'error': {'message': f'bad json: {e}'}})
        if not self.path.startswith('/v1/chat/completions'):
            return self._json(404, {'error': {'message': f'stub has no {self.path}'}})

        msgs = req.get('messages') or []
        CALLS.append({'t': time.time(), 'model': req.get('model'),
                      'stream': bool(req.get('stream')), 'messages': len(msgs)})
        text = reply_text(msgs)
        # A knob so a control can test the concurrency cap: a fast stub finishes before the third
        # request even lands, and the arm then reports 'nothing queued' without ever being able to fail.
        if 'SLOW-9' in json.dumps(msgs):
            time.sleep(float(os.environ.get('STUB_SLOW_SECS', '6')))
        cid = f'chatcmpl-stub-{len(CALLS)}'

        if not req.get('stream'):
            return self._json(200, {
                'id': cid, 'object': 'chat.completion', 'created': int(time.time()),
                'model': req.get('model') or 'cowtest',
                'choices': [{'index': 0, 'message': {'role': 'assistant', 'content': text},
                             'finish_reason': 'stop'}],
                'usage': {'prompt_tokens': 10, 'completion_tokens': 10, 'total_tokens': 20}})

        self.send_response(200)
        self.send_header('Content-Type', 'text/event-stream')
        self.send_header('Cache-Control', 'no-cache')
        self.send_header('Transfer-Encoding', 'chunked')
        self.end_headers()

        def emit(obj):
            payload = f'data: {json.dumps(obj)}\n\n'.encode()
            self.wfile.write(f'{len(payload):x}\r\n'.encode() + payload + b'\r\n')
            self.wfile.flush()

        def chunk(delta, finish=None):
            emit({'id': cid, 'object': 'chat.completion.chunk', 'created': int(time.time()),
                  'model': req.get('model') or 'cowtest',
                  'choices': [{'index': 0, 'delta': delta, 'finish_reason': finish}]})

        chunk({'role': 'assistant'})
        for i in range(0, len(text), 16):          # many small deltas: proves streaming reaches the UI
            chunk({'content': text[i:i + 16]})
            time.sleep(0.01)
        chunk({}, finish='stop')
        self.wfile.write(b'0\r\n\r\n')
        self.wfile.flush()


def main():
    print(f'[fake-llm] listening on {PORT}, answers contain {MARK!r}', flush=True)
    ThreadingHTTPServer(('127.0.0.1', PORT), Handler).serve_forever()


if __name__ == '__main__':
    sys.exit(main())
