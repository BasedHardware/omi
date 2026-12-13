# Regenerates golden.json from Python's real notification functions. Run from backend/:
#   OMI_ENV_STAGE=local .venv/bin/python -I ../backend-go/internal/adapters/pushdfcm/testdata/generate.py \
#     > ../backend-go/internal/adapters/pushdfcm/testdata/golden.json
#
# plain_text: utils.notification_text.to_plain_text over hand-picked and seeded random inputs.
# batches: utils.notifications.send_notification driven through the real firebase_admin
# send_each against a local FCM stand-in. Each token names a scripted response; the golden
# keeps every request firebase_admin sent, the success count and the tokens it removed.
import http.server
import json
import os
import random
import sys
import threading

os.environ.setdefault('ENCRYPTION_SECRET', 'omi-test-secret-0123456789abcdefghijklmnop')
sys.path.insert(0, os.getcwd())

import firebase_admin  # noqa: E402
import google.oauth2.credentials  # noqa: E402
from firebase_admin import credentials, messaging  # noqa: E402

import utils.notifications as notifications  # noqa: E402
from utils.notification_text import to_plain_text  # noqa: E402

out = {}

# --- to_plain_text -------------------------------------------------------------------------
cases = [
    '', ' ', 'plain', '**US President**: Joe', '*a*', '***x***', '****x****', '** x**', '*a* *b*',
    '__a__', 'snake_case_name', 'a _b_ c', '\\_x_', '_x_y', '_é_', '___x___', '_ _', '__',
    '~~gone~~', '~~ x~~', '`code`', '``a`b``', '```py\nprint(1)\n```', 'a\n\n```\nb',
    '# Title\nbody', '   ### h3', '####### seven', '> quote\n>> nested', '---', '* * *', '_ _ _',
    '- a\n- b\n+ c\n* d', '  - indented', '[link](http://x.y/(a)) tail', '![img](u "t") x',
    '[a](b c)', 'a\n\n\n\nb', '\x1c lead', '\xa0nbsp\xa0', 'emoji 😀 **bold** ✨',
    'mixed *it* and **bold** and ~~s~~ and `c` [l](u)', '*unclosed', 'x * y * z', '2*3*4',
    '_a_b_', 'a__b__c', '**a\nb**', '* \n*', '　**x**　', '\t-\tbullet',
]
rng = random.Random(20261210)
alphabet = ['*', '_', '~', '`', '#', '>', '-', '+', '[', ']', '(', ')', '!', ' ', '\n', 'a', 'b', '\\',
            '"', 'é', '\xa0', '\x1c', '1', '.', '\t', '😀']
for _ in range(4000):
    cases.append(''.join(rng.choice(alphabet) for _ in range(rng.randint(0, 24))))
out['plain_text'] = [[c, to_plain_text(c)] for c in cases]

# --- FCM batches ---------------------------------------------------------------------------
SCRIPTS = {
    'ok': [(200, {}, '{"name": "projects/demo-proj/messages/1"}')],
    'unregistered': [(404, {}, json.dumps({'error': {'code': 404, 'message': 'Requested entity was not found.',
        'status': 'NOT_FOUND', 'details': [{'@type': 'type.googleapis.com/google.firebase.fcm.v1.FcmError',
                                            'errorCode': 'UNREGISTERED'}]}}))],
    'invalid': [(400, {}, json.dumps({'error': {'code': 400, 'message': 'not a valid FCM registration token',
        'status': 'INVALID_ARGUMENT', 'details': [{'@type': 'type.googleapis.com/google.firebase.fcm.v1.FcmError',
                                                   'errorCode': 'INVALID_ARGUMENT'}]}}))],
    'mismatch': [(403, {}, json.dumps({'error': {'code': 403, 'message': 'SenderId mismatch',
        'status': 'PERMISSION_DENIED', 'details': [{'@type': 'type.googleapis.com/google.firebase.fcm.v1.FcmError',
                                                    'errorCode': 'SENDER_ID_MISMATCH'}]}}))],
    'bare404': [(404, {}, 'nope')],
    'status_unregistered': [(400, {}, '{"error": {"status": "UNREGISTERED", "message": "x"}}')],
    'status_invalid_token': [(400, {}, '{"error": {"status": "INVALID_REGISTRATION_TOKEN"}}')],
    'status_not_found_on_400': [(400, {}, '{"error": {"status": "NOT_FOUND"}}')],
    'quota': [(429, {}, '{"error": {"status": "RESOURCE_EXHAUSTED", "message": "quota"}}')],
    'quota_retry_after': [(429, {'Retry-After': '0'}, '{"error": {"status": "RESOURCE_EXHAUSTED"}}'),
                          (200, {}, '{"name": "m"}')],
    'error_null': [(400, {}, '{"error": null}')],
    'flaky500': [(500, {}, '{}'), (200, {}, '{"name": "m"}')],
    'always503': [(503, {'Retry-After': '0'}, '{"error": {"status": "UNAVAILABLE"}}')] * 6,
    'always500_404body': [(500, {}, '{"error": {"status": "NOT_FOUND"}}')] * 6,
    'teapot': [(418, {}, '')],
    'unregistered_on_400': [(400, {}, json.dumps({'error': {'status': 'INVALID_ARGUMENT', 'details': [
        {'@type': 'type.googleapis.com/google.firebase.fcm.v1.FcmError', 'errorCode': 'UNREGISTERED'}]}}))],
    'quota_detail': [(429, {}, json.dumps({'error': {'details': [
        {'@type': 'type.googleapis.com/google.firebase.fcm.v1.FcmError', 'errorCode': 'QUOTA_EXCEEDED'}]}}))],
    'other_detail_type': [(404, {}, json.dumps({'error': {'status': 'PERMISSION_DENIED', 'details': [
        {'@type': 'type.googleapis.com/google.rpc.BadRequest', 'errorCode': 'UNREGISTERED'}]}}))],
    'not_json_ok': [(200, {}, 'not json')],
}
attempts = {}
requests_seen = []
lock = threading.Lock()


class Handler(http.server.BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_POST(self):
        body = self.rfile.read(int(self.headers['Content-Length']))
        data = json.loads(body)
        token = data['message']['token']
        with lock:
            n = attempts.get(token, 0)
            attempts[token] = n + 1
            requests_seen.append({'path': self.path, 'format': self.headers.get('X-GOOG-API-FORMAT-VERSION'),
                                  'content_type': self.headers.get('Content-Type'),
                                  'authorization': self.headers.get('Authorization'), 'body': data})
        script = SCRIPTS[token.split('#')[0]]
        status, headers, text = script[min(n, len(script) - 1)]
        payload = text.encode()
        self.send_response(status)
        for k, v in headers.items():
            self.send_header(k, v)
        self.send_header('Content-Type', 'application/json')
        self.send_header('Content-Length', str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)


http.server.ThreadingHTTPServer.request_queue_size = 512  # send_each opens one connection per token at once
server = http.server.ThreadingHTTPServer(('127.0.0.1', 0), Handler)
threading.Thread(target=server.serve_forever, daemon=True).start()
messaging._MessagingService.FCM_URL = 'http://127.0.0.1:%d/v1/projects/{0}/messages:send' % server.server_port


class Static(credentials.Base):
    def get_credential(self):
        return google.oauth2.credentials.Credentials(token='test-token')


firebase_admin.initialize_app(Static(), {'projectId': 'demo-proj'})

removed = []
notifications.account_deletion_blocks_user_work = lambda uid: False
notifications.notification_db.remove_bulk_tokens = lambda tokens: removed.extend(tokens)
notifications._emit_tokens_invalidated = lambda uid, count: None
codes = {}
_real_send = notifications._send_messages


def _capture_send(messages):
    response = _real_send(messages)
    for message, result in zip(messages, response.responses):
        codes[message.token] = 'OK' if result.success else result.exception.code
    return response


notifications._send_messages = _capture_send

batches = [
    ('uid-1', 'Webhook says', 'hello **there** _friend_', ['ok#1']),
    ('uid-2', 'Developer Webhook Auto-Disabled', 'Your realtime transcript webhook failed 100 times.',
     ['ok#a', 'unregistered#b', 'invalid#c', 'mismatch#d', 'bare404#e', 'status_unregistered#f',
      'status_invalid_token#g', 'status_not_found_on_400#h', 'quota#i', 'teapot#j', 'unregistered_on_400#k',
      'quota_detail#l', 'other_detail_type#m']),
    ('uid-3', 'Webhook says', '# done\n- one\n- two', ['flaky500#a', 'always503#b', 'always500_404body#c']),
    ('uid-4', 'é 😀', '', ['ok#x', 'unregistered#y']),
    ('uid-5', 'Webhook says', 'abort the batch', ['unregistered#p', 'not_json_ok#q']),
    ('uid-6', 'Webhook says', 'quota then ok', ['quota_retry_after#a', 'unregistered#b']),
    ('uid-7', 'Webhook says', 'a malformed error aborts the batch', ['unregistered#a', 'error_null#b']),
]
out['batches'] = []
for uid, title, body, tokens in batches:
    removed.clear()
    codes.clear()
    attempts.clear()
    requests_seen.clear()
    count = notifications._send_to_user(uid, notifications._generate_notification_tag(uid, title, to_plain_text(body)),
                                        notification=messaging.Notification(title=title, body=to_plain_text(body)),
                                        tokens=list(tokens))
    out['batches'].append({
        'uid': uid, 'title': title, 'body': body, 'tokens': tokens, 'success': count,
        'removed': sorted(removed), 'attempts': dict(sorted(attempts.items())), 'codes': dict(sorted(codes.items())),
        'requests': sorted(requests_seen, key=lambda r: (r['body']['message']['token'], json.dumps(r['body']))),
    })
out['scripts'] = {name: [[status, headers, text] for status, headers, text in script] for name, script in SCRIPTS.items()}
server.shutdown()
print(json.dumps(out, indent=1, ensure_ascii=False, sort_keys=True))
