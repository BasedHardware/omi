"""Verify volatile response timestamps separately without changing strict results."""
import json
import os
import re
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlencode
from urllib.request import Request, urlopen

cases = json.loads((Path(os.environ['PARITY_DIR']) / 'cases').read_text())
report = json.loads(Path(sys.argv[1]).read_text())
checked = 0
for result in report['results']:
    case = cases[result['case'] - 1]
    fields = {
        '/v1/telemetry/client/aggregates': ['generated_at'],
        '/v1/goals/{goal_id}': ['created_at', 'updated_at'],
    }.get(report['routes'][result['route_index']]['path'])
    if not fields or result.get('differences') != [f'/{field}: string value' for field in fields]:
        continue
    for port in (18101, 18102):
        url = f"http://127.0.0.1:{port}{case['path']}?{urlencode(case['query'])}"
        start = datetime.now(timezone.utc)
        with urlopen(Request(url, headers=case['headers']), timeout=10) as response:
            data = json.load(response)
        end = datetime.now(timezone.utc)
        times = {data[field] for field in fields}
        stamp = times.pop()
        if times or not re.fullmatch(r'.+T\d\d:\d\d:\d\d(?:\.\d{6})?Z', stamp):
            raise ValueError(f"Case {result['case']} on {port} has inconsistent UTC timestamps")
        if not start - timedelta(microseconds=1) <= datetime.fromisoformat(stamp) <= end:
            raise ValueError(f"Case {result['case']} on {port} is outside the request window")
    checked += 1
print(f'Both servers generated current timestamps for {checked} strict mismatches')
