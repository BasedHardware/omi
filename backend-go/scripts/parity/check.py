"""Independently check dynamic fields and classify strict apiddiff failures."""

from collections import Counter
from datetime import datetime, timezone
from http.client import HTTPConnection
import json
from pathlib import Path
import sys
from urllib.parse import urlencode
import re

out = Path(sys.argv[1])
report = json.loads((out / 'api.json').read_text())
cases = json.loads((out / 'cases').read_text())
totals = Counter()


def dynamic(case, difference):
    """Reprobe the differing field. Never drop a key from the original comparison."""
    for port, runtime in [(18080, 'python'), (18102, 'go')]:
        conn = HTTPConnection('127.0.0.1', port, timeout=10)
        try:
            before = datetime.now(timezone.utc)
            query = urlencode(case.get('query') or {})
            conn.request('GET', case['path'] + ('?' + query if query else ''), headers=case['headers'])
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
            '/v1/proactivity/feed': ['server_time'],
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
    # Match only the malformed fixture and the documented error signature.
    bugs = {
        (268, '/v2/chat-sessions/item0'): (200, "('response', 'updated_at')"),
        (286, '/v1/goals/item0/detail'): (200, '2 validation errors for GoalResponse'),
        (302, '/v1/staged-tasks'): (200, "('response', 'items', 0, 'created_at')"),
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


for observation in report['results']:
    case = cases[observation['case'] - 1]
    diff = observation.get('differences')
    py, go = observation['python'], observation['go']
    if not diff:
        totals['match'] += 1
    elif python_bug(case, observation):
        totals['python_bug'] += 1
    elif py['status'] == go['status'] == 200 and dynamic(case, diff):
        totals['dynamic'] += 1
    else:
        print('Unresolved', observation)
        totals['unresolved'] += 1
print('API', dict(totals), 'uncovered', report['uncovered'])
if (out / 'gateway.json').exists():
    gateway = json.loads((out / 'gateway.json').read_text())
    print('Gateway', {name: row['match'] for name, row in gateway.items()})
if totals['unresolved'] or report['uncovered'] or len(report['results']) != len(cases):
    raise SystemExit(1)
