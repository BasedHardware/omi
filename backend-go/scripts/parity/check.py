"""Independently check dynamic fields and classify strict apiddiff failures."""
from collections import Counter
from datetime import datetime, timezone
from http.client import HTTPConnection
import json
from pathlib import Path
import sys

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
            conn.request('GET', case['path'], headers=case['headers'])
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
        elif case['path'] == '/v1/proactivity/feed' and difference == ['/server_time: string value']:
            stamp = body['server_time']
            if not stamp.endswith('Z') or not before <= datetime.fromisoformat(stamp) <= after:
                return False
        else:
            return False
    return True


for observation in report['results']:
    case = cases[observation['case'] - 1]
    diff = observation.get('differences')
    py, go = observation['python'], observation['go']
    if not diff:
        totals['match'] += 1
    elif (case['path'] == '/v1/frame-requests/status/malformed0' and py['status'] == 500 and go['status'] == 503
          and diff == ['status', 'media_type', 'body']
          and 'MalformedDocError: malformed Firestore document path=users/parity-malformed/frame_requests/malformed0'
          in (out / 'python-api.log').read_text()):
        totals['python_bug'] += 1
    elif diff in (['/runtime_implementation: string value'], ['/server_time: string value']) and dynamic(case, diff):
        totals['dynamic'] += 1
    else:
        totals['unresolved'] += 1
print('API', dict(totals), 'uncovered', report['uncovered'])
gateway = json.loads((out / 'gateway.json').read_text())
print('Gateway', {name: row['match'] for name, row in gateway.items()})
if totals['unresolved'] or report['uncovered'] or len(report['results']) != len(cases):
    raise SystemExit(1)
