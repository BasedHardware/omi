"""Record Python's final form of each upload 503 that Go also builds (SCA-10562).

Run offline from a backend/ that has utils/sync/upload_retry_mark.py, with PYTHONPATH=.
and that tree's name as the only argument.
"""

import json
import sys
from pathlib import Path
from unittest.mock import patch

from fastapi import APIRouter, FastAPI, Request
from fastapi.responses import JSONResponse, Response
from fastapi.testclient import TestClient

from utils.multipart import MultipartMaxPartSizeRoute, max_part_size
from utils.sync import upload_retry_mark as mark

NOW = 1800000000
HOUR = 3600
SYNC, SPARSE = '/v2/sync-local-files', '/v2/capture-receipts/upload'
IOS = {'X-App-Platform': 'ios', 'X-App-Build': '1898'}
ANDROID = {'X-App-Platform': 'android', 'X-App-Build': '1901'}


def aged(hours):
    return f'audio_omi_pcm16_16000_1_fs160_{int(NOW - hours * HOUR)}.bin'


OLD, FRESH = aged(71), aged(0.1)
# Go's own answers. The Go test checks these against Go's builders.
ORIGINALS = {
    'unavailable': (
        503,
        {'Retry-After': '30'},
        {'code': 'sync_batch_unavailable', 'detail': 'Sync is temporarily unavailable; retain local audio'},
    ),
    'cutover': (
        503,
        {'Retry-After': '60'},
        {
            'code': 'sync_ledger_fence_cutover',
            'detail': 'Sync is briefly pausing safely; local audio was not consumed',
        },
    ),
    'backfill_paused': (
        503,
        {'Retry-After': '3600', 'X-Omi-Rate-Limit-Reason': 'backfill_capacity'},
        {'code': 'backfill_capacity', 'detail': 'Historical recovery is paused; local audio was not consumed'},
    ),
    'daily_cap': (
        503,
        {'Retry-After': '57600', 'X-Omi-Rate-Limit-Reason': 'backfill_capacity'},
        {'code': 'backfill_capacity', 'detail': 'Daily historical recovery limit reached; local audio was not consumed'},
    ),
    'gate': (503, {}, {'detail': {'code': 'account_deletion_state_unavailable', 'retryable': True}}),
    'auth': (503, {}, {'detail': 'Authorization temporarily unavailable'}),
    'empty': (503, {}, None),
    'wait': (503, {'Retry-After': 'Fri, 15 Jan 2027 08:00:30 GMT'}, {'code': mark.CODE, 'retry_after_seconds': 30}),
    'pending_conflict': (409, {'Retry-After': '1'}, {'code': mark.CODE}),
    'fair_use': (429, {'Retry-After': '42', 'X-Omi-Rate-Limit-Reason': 'fair_use'}, {'code': 'fair_use_restricted'}),
}
KEEP = {'retry-after', 'x-omi-record-retry', 'x-omi-rate-limit-reason'}

cases = []


class Marks:
    def __init__(self):
        self.seen = []

    def labels(self, **labels):
        self.seen.append(labels)
        return self

    def inc(self):
        pass


def record(name, original, names, client=IOS, path=SYNC):
    status, headers, body = ORIGINALS[original]

    @max_part_size(1 << 20)
    async def endpoint(request: Request):
        if body is None:
            return Response(status_code=status, headers=headers)
        return JSONResponse(status_code=status, headers=headers, content=body)

    app = FastAPI()
    router = APIRouter(route_class=MultipartMaxPartSizeRoute)
    router.add_api_route(path, endpoint, methods=['POST'])
    app.include_router(router)
    marks = Marks()
    # A text field keeps the body multipart when there is no file.
    parts = [('note', (None, b'x'))] + [('files', (n, b'audio')) for n in names]
    with patch.object(mark, 'MARKS', marks), patch.object(mark.time, 'time', return_value=NOW):
        out = TestClient(app).post(path, headers=client, files=parts)
    label = marks.seen[0] if marks.seen else {}
    cases.append(
        dict(
            name=name,
            path=path,
            original=original,
            files=names,
            request=client,
            status=out.status_code,
            headers={k: v for k, v in out.headers.items() if k in KEEP},
            body=out.json() if out.content else None,
            outcome=label.get('outcome', ''),
            client=label.get('client', ''),
        )
    )


for original in ORIGINALS:
    for path in (SYNC, SPARSE):
        for client in (IOS, ANDROID):
            where = f'{original} {path} {client["X-App-Platform"]}'
            record(f'{where} old', original, [OLD], client, path)
            record(f'{where} fresh', original, [FRESH], client, path)
    record(f'{original} other client', original, [OLD], {})

NAMES = {
    'just under the limit': [f'audio_{NOW - 71 * HOUR + 1}.bin'],
    'at the limit': [f'audio_{NOW - 71 * HOUR}.bin'],
    'one old file': [FRESH, OLD],
    'all fresh': [FRESH, aged(1), aged(70)],
    'future': [aged(-1)],
    'zero': ['audio_0.bin'],
    'negative': ['audio_-1800000000.bin'],
    'no time': ['untimed.bin'],
    'no underscore': [f'{NOW - 60}.bin'],
    'no extension': [f'audio_{NOW - 60}'],
    'milliseconds': [f'audio_{(NOW - 60) * 1000}.bin'],
    'old milliseconds': [f'audio_{(NOW - 72 * HOUR) * 1000}.bin'],
    'fraction': [f'audio_{NOW - 60}.25.bin'],
    'exponent': ['audio_1.79999999e9.bin'],
    'overflow': ['a_1e1000005.bin'],
    'large exponent': ['audio_1e9999999999.bin'],
    'past year 9999': ['audio_253402300800000.bin'],
    'not a number': ['audio_nan.bin'],
    'infinite': ['audio_inf.bin'],
    'clock run': [f'audio_omi_clkerun1_{NOW - 60}.bin'],
    'clock run elsewhere': [f'audio_clkerun1_x_{NOW - 60}.bin'],
    'directory': [f'a_b/{NOW - 60}.bin'],
    'no names': [],
}
for name, names in NAMES.items():
    record(name, 'unavailable', names)

CLIENTS = {
    'platform only': ('ios', None),
    'build only': (None, '1898'),
    'ios before': ('ios', '1897'),
    'android before': ('android', '1900'),
    'android with the ios build': ('android', '1898'),
    'macos': ('macos', '1901'),
    'later': ('ios', '1910'),
    'case and spaces': (' iOS ', ' 1898 '),
    'leading zero': ('ios', '01898'),
    'version': ('ios', '1.0.619+1898'),
    'signed': ('ios', '-1898'),
    'nine digits': ('ios', '9' * 9),
    'ten digits': ('ios', '9' * 10),
}
for name, (platform, build) in CLIENTS.items():
    headers = {'X-App-Platform': platform, 'X-App-Build': build}
    record(f'client {name}', 'unavailable', [OLD], {k: v for k, v in headers.items() if v is not None})

probes = []
with patch.object(mark, 'MARKS', Marks()), patch.object(mark.time, 'time', return_value=NOW):
    for names in ([OLD], [FRESH], [FRESH, OLD], ['untimed.bin'], []):
        probes.append(dict(files=names, upload=mark.must_upload([{'name': n} for n in names])))

out = dict(source=sys.argv[1], now=NOW, originals=ORIGINALS, cases=cases, probes=probes)
Path(__file__).with_name('retry_mark.json').write_text(json.dumps(out, indent=1) + '\n')
