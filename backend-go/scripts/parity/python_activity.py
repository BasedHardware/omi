"""Which apid routes record user activity in Python: cmd/apid/python_activity.json.

Python records `record_user_platform` and `record_client_device` in its auth dependencies
`get_current_user_uid` and `get_current_user_uid_no_byok_validation`
(backend/utils/other/endpoints.py), except on the two paths that dependency skips. This walks
the real FastAPI dependency graph of every route apid declares (cmd/apid/testdata/routes.jsonl)
and writes one row per route: the dependency that records, or null. A graduated route
(deploy/apid/README.md, Graduated routes) has no Python handler to walk: its row is kept.

Run from backend-go (no emulator or credential is used; the app is only imported):
  ENCRYPTION_SECRET=<32+ chars> ADMIN_KEY=<any> GOOGLE_CLOUD_PROJECT=demo-activity \
    ../backend/.venv/bin/python scripts/parity/python_activity.py
"""

import inspect
import json
import os
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(HERE.parent / 'backend'))
os.chdir(HERE.parent / 'backend')

from fastapi.routing import APIRoute  # noqa: E402

from main import app  # noqa: E402
from utils.other import endpoints  # noqa: E402

RECORDERS = (endpoints.get_current_user_uid, endpoints.get_current_user_uid_no_byok_validation)
SOURCE = inspect.getsource(endpoints._resolve_current_user_uid)
# The paths get_current_user_uid serves without recording (its literal set).
SKIPPED = set(re.findall(r"'(/v1/[a-z/-]+)'", SOURCE.split('in {', 1)[1].split('}', 1)[0]))
assert SKIPPED == {'/v1/telemetry/fleet', '/v1/users/client-state'}, SKIPPED
# get_current_user_uid_no_byok_validation records on every path.
assert 'in {' not in inspect.getsource(endpoints.get_current_user_uid_no_byok_validation)


def recorder(dependant) -> str | None:
    if dependant.call in RECORDERS:
        return dependant.call.__name__
    for sub in dependant.dependencies:
        found = recorder(sub)
        if found:
            return found
    return None


def shape(path: str) -> str:
    return re.sub(r'\{[^}]*\}', '{}', path)


python = {}
for route in app.routes:
    if isinstance(route, APIRoute):
        for method in route.methods:
            found = recorder(route.dependant)
            if found == 'get_current_user_uid' and route.path in SKIPPED:
                found = None
            python.setdefault((method, shape(route.path)), set()).add(found)

out = HERE / 'cmd/apid/python_activity.json'
waves = json.loads((HERE / 'deploy/apid/waves.json').read_text())
canary = json.loads((HERE / 'deploy/apid/canary.json').read_text())
graduated = {(r['method'], r['pattern']) for w in waves['waves'] for r in w['routes'] if r.get('graduated')}
if canary.get('graduated'):
    graduated.add((canary['method'], canary['path']))
recorded = {(r['method'], r['path']): r for r in map(json.loads, out.read_text().splitlines())}

rows = []
for line in (HERE / 'cmd/apid/testdata/routes.jsonl').read_text().splitlines():
    r = json.loads(line)
    if (r['method'], r['path']) in graduated:
        rows.append(recorded[r['method'], r['path']])
        continue
    key = (r['method'], shape(r['path']))
    if key not in python and r['method'] == 'HEAD':
        key = ('GET', key[1])  # FastAPI serves HEAD from the GET route
    found = python.get(key)
    if found is None:
        rows.append({'method': r['method'], 'path': r['path'], 'python': 'absent', 'records': None})
        continue
    assert len(found) == 1, (key, found)
    rows.append({'method': r['method'], 'path': r['path'], 'python': 'served', 'records': found.pop()})

out.write_text(''.join(json.dumps(r, sort_keys=True) + '\n' for r in rows))
print(f'{len(rows)} apid routes: {sum(1 for r in rows if r["records"])} record in Python, '
      f'{sum(1 for r in rows if r["python"] == "served" and not r["records"])} do not, '
      f'{sum(1 for r in rows if r["python"] == "absent")} absent from Python')
