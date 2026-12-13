"""Drive both gateways against one loopback OpenAI-compatible HTTP server."""

import http.client
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import threading

calls = []
reply = dict(
    id='chatcmpl-fake',
    object='chat.completion',
    created=1,
    model='provider-model',
    choices=[dict(index=0, message=dict(role='assistant', content='synthetic answer'), finish_reason='stop')],
    usage=dict(prompt_tokens=11, completion_tokens=7, total_tokens=18),
)


class Provider(BaseHTTPRequestHandler):
    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
        calls.append([self.path, self.headers.get('Authorization'), self.headers.get_content_type(), body])
        stream = body.get('stream')
        self.send_response(200)
        self.send_header('Content-Type', 'text/event-stream' if stream else 'application/json')
        self.end_headers()
        if stream:
            chunk = dict(
                reply,
                object='chat.completion.chunk',
                choices=[dict(index=0, delta=dict(content='synthetic answer'), finish_reason='stop')],
            )
            self.wfile.write(('data: ' + json.dumps(chunk) + '\n\ndata: [DONE]\n\n').encode())
        else:
            self.wfile.write(json.dumps(reply, separators=(',', ':')).encode())


def observe(port, body, headers):
    calls.clear()
    with_http = http.client.HTTPConnection('127.0.0.1', port, timeout=20)
    with_http.request('POST', '/v1/chat/completions', json.dumps(body), headers)
    response = with_http.getresponse()
    data = response.read().decode()
    selected = {
        k.lower(): v
        for k, v in response.getheaders()
        if k.lower() in ('content-type', 'cache-control', 'www-authenticate', 'retry-after')
        or k.lower().startswith('x-omi-')
    }
    with_http.close()
    return dict(status=response.status, headers=selected, body=data, upstream=calls.copy())


base = dict(model='omi:auto:chat-structured', messages=[dict(role='user', content='hi')], max_completion_tokens=32)
auth = {
    'Authorization': 'Bearer fake-parity-token',
    'X-Omi-Service-Caller': 'backend',
    'X-Omi-User-Uid': 'parity-single',
    'Content-Type': 'application/json',
    'X-Omi-Request-Id': '7d1f5c0a-93a1-4a52-8a41-0c2f6f1f3b10',
}
envelope = auth | {
    'X-Omi-Proactivity-Item': 'f' * 32,
    'X-Omi-Proactivity-Call': auth['X-Omi-Request-Id'],
    'X-Omi-Proactivity-Producer': 'unknown',
    'X-Omi-Proactivity-Step': 'gate',
    'X-Omi-Llm-Feature': 'proactivity_v2_unknown',
}
results = {}
with HTTPServer(('127.0.0.1', 18089), Provider) as server:
    threading.Thread(target=server.serve_forever, daemon=True).start()
    for name, body, headers in [
        ('completion', base, auth),
        ('stream-refused', dict(base, stream=True), auth),
        ('stream', dict(base, model='omi:auto:conv-structure', stream=True), auth),
        ('token', base, auth | {'Authorization': 'Bearer wrong'}),
        ('caller', base, auth | {'X-Omi-Service-Caller': ''}),
        ('invalid-item', base, envelope | {'X-Omi-Proactivity-Item': 'A' * 32}),
        ('disabled-producer', base, envelope),
        ('unknown', dict(base, model='omi:auto:unknown-lane'), auth),
    ]:
        py, go = [observe(port, body, headers) for port in (18081, 18104)]
        results[name] = dict(python=py, go=go, match=py == go)
    server.shutdown()
print(json.dumps(results, indent=2))
expected = {
    'completion': 200,
    'stream': 200,
    'stream-refused': 400,
    'token': 401,
    'caller': 403,
    'unknown': 404,
    'invalid-item': 400,
    'disabled-producer': 400,
}
for name, status in expected.items():
    result = results[name]
    if (
        not result['match']
        or result['python']['status'] != status
        or len(result['python']['upstream']) != int(status == 200)
    ):
        raise SystemExit(1)
if 'data: [DONE]' not in results['stream']['python']['body']:
    raise SystemExit(1)
