"""Independently check dynamic fields and classify strict apiddiff failures."""

import base64
from collections import Counter
import hmac
from datetime import datetime, timezone
from http.client import HTTPConnection
import json
import os
from pathlib import Path
import sys
from urllib.parse import urlencode
import re

out = Path(sys.argv[1])
report = json.loads((out / 'api.json').read_text())
cases = json.loads((out / 'cases').read_text())
totals = Counter()
generated = (out / 'inputs.json').exists()
if generated:
    from read_goldens import record

    record(out, (out / 'replay-auth').read_text(), cases, report)


def send(conn, case):
    query = urlencode(case.get('query') or {}, doseq=True)
    conn.putrequest('GET', case['path'] + ('?' + query if query else ''))
    for name, values in case['headers'].items():
        for value in values if isinstance(values, list) else [values]:
            conn.putheader(name, value.encode())
    conn.endheaders()


def maintenance_notice():
    """Require the fixture banner from apid, so its default policy cannot pass parity. The
    update policy is graduated: Python has no arm to compare."""
    expected = {'id': 'parity-maintenance-notice', 'active': True, 'severity': 'banner', 'can_dismiss': True}
    conn = HTTPConnection('127.0.0.1', 18102, timeout=10)
    try:
        conn.request('GET', '/v2/desktop/update-policy')
        reply = conn.getresponse()
        body = json.loads(reply.read()) if reply.status == 200 else {}
    finally:
        conn.close()
    match = isinstance(body, dict) and all(body.get(key) == value for key, value in expected.items())
    print(f'Maintenance notice /v2/desktop/update-policy go: HTTP {reply.status}, banner match={match}')
    return match


def graduated_routes():
    """Routes whose Python handler is deleted (deploy/apid/README.md, Graduated routes)."""
    deploy = Path(__file__).resolve().parents[2] / 'deploy' / 'apid'
    waves = json.loads((deploy / 'waves.json').read_text())
    routes = {(r['method'], r['pattern']) for w in waves['waves'] for r in w['routes'] if r.get('graduated')}
    canary = json.loads((deploy / 'canary.json').read_text())
    if canary.get('graduated'):
        routes.add((canary['method'], canary['path']))
    return routes


def dynamic(case, difference):
    """Reprobe the differing field. Never drop a key from the original comparison."""
    if case['path'] not in ('/', '/health', '/v1/telemetry/client/aggregates', '/v1/goals/item0'):
        return False
    for port, runtime in [(18080, 'python'), (18102, 'go')]:
        conn = HTTPConnection('127.0.0.1', port, timeout=10)
        try:
            before = datetime.now(timezone.utc)
            send(conn, case)
            reply = conn.getresponse()
            body = json.loads(reply.read())
            after = datetime.now(timezone.utc)
        finally:
            conn.close()
        if reply.status != 200:
            return False
        if case['path'] in ('/', '/health') and difference == ['/runtime_implementation: string value']:
            if body['runtime_implementation'] != runtime:
                return False
            continue
        fields = {
            '/v1/telemetry/client/aggregates': ['generated_at'],
            '/v1/goals/item0': ['created_at', 'updated_at'],
        }.get(case['path'])
        if not fields or difference != [f'/{field}: string value' for field in fields]:
            return False
        times = {body[field] for field in fields}
        stamp = times.pop()
        if times or not re.fullmatch(r'.+T\d\d:\d\d:\d\d(?:\.\d{6})?Z', stamp):
            return False
        if not before <= datetime.fromisoformat(stamp) <= after:
            return False
    return True


def python_bug(case, observation):
    if case['path'] == '/v1/conversations/hidden-noise-counts' and observation['python']['status'] == 500:
        return (
            len(case['query'].get('tz', '')) > 255
            and observation['go']['status'] == 400
            and 'OSError: [Errno 36] File name too long' in (out / 'python-api.log').read_text()
        )
    # Match only the malformed fixture and the documented error signature.
    bugs = {
        (273, '/v2/chat-sessions/item0'): (200, "('response', 'updated_at')"),
        (292, '/v1/goals/item0/detail'): (200, '2 validation errors for GoalResponse'),
        (308, '/v1/staged-tasks'): (200, "('response', 'items', 0, 'created_at')"),
        (300, '/v1/frame-requests/status/malformed0'): (
            503,
            'MalformedDocError: malformed Firestore document path=users/parity-malformed/frame_requests/malformed0',
        ),
    }
    expected = bugs.get((observation['case'], case['path']))
    return (
        expected
        and observation['python']['status'] == 500
        and observation['go']['status'] == expected[0]
        and observation['differences'] == ['status', 'media_type', 'body']
        and expected[1] in (out / 'python-api.log').read_text()
    )


def list_headers(case):
    """apiddiff compares no X-Omi headers. Compare the capture poll's page headers, and require
    Go's next cursor to carry Python's signature scheme and payload, `issued` aside."""
    replies = {}
    for port in (18080, 18102):
        conn = HTTPConnection('127.0.0.1', port, timeout=10)
        try:
            send(conn, case)
            reply = conn.getresponse()
            reply.read()
            replies[port] = {k.lower(): v for k, v in reply.getheaders() if k.lower().startswith('x-omi-')}
        finally:
            conn.close()
    py, go = replies[18080], replies[18102]
    cursors = [headers.pop('x-omi-next-cursor', None) for headers in (py, go)]
    if py != go or (cursors[0] is None) != (cursors[1] is None):
        print('Header mismatch', py.keys(), go.keys())
        return False
    if cursors[0] is None:
        return True
    payloads = []
    for token in cursors:
        packed = base64.urlsafe_b64decode(token + '=' * (-len(token) % 4))
        secret = os.environ['ENCRYPTION_SECRET'].encode()
        if not hmac.compare_digest(packed[:32], hmac.digest(secret, b'conversation-list-cursor-v1:' + packed[32:], 'sha256')):
            print('Cursor signature mismatch', token)
            return False
        payload = json.loads(packed[32:])
        payloads.append((abs(payload.pop('issued') - datetime.now(timezone.utc).timestamp()) < 60, payload))
    if payloads[0] != payloads[1] or not payloads[0][0]:
        print('Cursor payload mismatch', payloads)
        return False
    return True


graduated = graduated_routes()
headers_ok = True
for index, case in enumerate(cases, 1):
    if case['path'] == '/v1/conversations' and not list_headers(case):
        print('Header difference', index)
        headers_ok = False
for observation in report['results']:
    case = cases[observation['case'] - 1]
    diff = observation.get('differences')
    py, go = observation['python'], observation['go']
    if generated and 429 in (py['status'], go['status']):
        print('Throttled', observation)
        totals['unresolved'] += 1
    elif not diff:
        totals['match'] += 1
    elif (
        (case.get('method', 'GET'), report['routes'][observation['route_index']]['path']) in graduated
        and py['status'] in (401, 403, 404, 405, 422)
        and go['status'] < 500
    ):
        # Python refuses a path it no longer serves (or another route takes it): nothing to compare.
        totals['graduated'] += 1
    elif python_bug(case, observation):
        totals['python_bug'] += 1
    elif py['status'] == go['status'] == 200 and dynamic(case, diff):
        totals['dynamic'] += 1
    elif (
        generated
        and case['path'].startswith('/v2/sync-local-files/bp_go_')
        and (py['status'], go['status']) == (503, 404)
    ):
        totals['workerd_identity'] += 1
    elif generated and go['status'] == 503 and py['status'] in (200, 404, 422):
        print('Go refusal', observation)
        totals['go_gap'] += 1
    else:
        print('Unresolved', observation)
        totals['unresolved'] += 1
print('API', dict(totals), 'uncovered', report['uncovered'])
if (out / 'gateway.json').exists():
    gateway = json.loads((out / 'gateway.json').read_text())
    print('Gateway', {name: row['match'] for name, row in gateway.items()})
notice_ok = os.environ.get('PARITY_MAINTENANCE_NOTICE') != '1' or maintenance_notice()
if (
    not notice_ok
    or not headers_ok
    or totals['go_gap']
    or totals['unresolved']
    or report['uncovered']
    or len(report['results']) != len(cases)
):
    raise SystemExit(1)
