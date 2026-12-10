"""Generate the Go rule vectors from the Python functions this unit ports.

Run from the repository root with the backend virtualenv and no cloud credentials:

    backend/.venv/bin/python backend-go/internal/api/edge/rules/testdata/gen_vectors.py

It executes only the pure functions, lifted from their source files by name, so nothing
connects to Redis or Firestore. The route shapes in ``validation`` repeat the parameter
declarations of the Python routes; FastAPI and pydantic produce the expected errors.
Expected values are never typed by hand: change the inputs here and run it again.
"""

import ast
import json
import pathlib
import sys
from typing import Annotated, Any, Literal

ROOT = pathlib.Path(__file__).resolve().parents[6]
OUT = pathlib.Path(__file__).resolve().parent


def lift(path: str, names: set[str], namespace: dict[str, Any]) -> None:
    """Execute the named top-level definitions and assignments of one source file."""
    tree = ast.parse((ROOT / path).read_text())
    keep: list[ast.stmt] = []
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.ClassDef)) and node.name in names:
            keep.append(node)
        elif isinstance(node, ast.Assign) and any(isinstance(t, ast.Name) and t.id in names for t in node.targets):
            keep.append(node)
    found = {getattr(n, 'name', None) or n.targets[0].id for n in keep}  # type: ignore[attr-defined]
    missing = names - found
    if missing:
        raise SystemExit(f'{path}: not found: {sorted(missing)}')
    exec(compile(ast.Module(body=keep, type_ignores=[]), path, 'exec'), namespace)


def write(name: str, rows: Any) -> None:
    (OUT / name).write_text(json.dumps(rows, indent=1, sort_keys=True) + '\n')


def static_map_vectors() -> None:
    import hashlib
    import math
    from typing import List, Literal, Optional, Tuple

    ns: dict[str, Any] = {
        'math': math,
        'json': json,
        'hashlib': hashlib,
        'List': List,
        'Tuple': Tuple,
        'Optional': Optional,
        'Literal': Literal,
    }
    lift(
        'backend/utils/static_map.py',
        {
            '_MAX_AXIS_PX',
            '_PIN_PRECISION',
            '_MAX_PINS',
            '_CACHE_VERSION',
            '_DARK_STYLES',
            '_LIGHT_STYLES',
            '_STYLES',
            '_SCALE',
            '_TILE_PX',
            '_STREET_ZOOM',
            '_FIT_MARGIN_PX',
            '_MAX_SIN_LATITUDE',
            'MapTheme',
            'MalformedPinsError',
            'PinsDoNotFitError',
            'parse_pins',
            '_world',
            '_wrapped',
            '_from_world',
            'frame_pins',
            'pin_pixels',
            'build_static_map_url',
            '_effective_dimensions',
            '_cache_key',
        },
        ns,
    )

    pin_inputs = [
        '37.7749,-122.4194',
        '37.77494,-122.41945|37.77496,-122.41941',
        '1,1|1,1|2,2',
        '2,2|1,1',
        ' 12.5 , 7 ',
        '+1.5,-0',
        '-0.00001,0.00004',
        '1e1,1E-1',
        '1_0,2_0.5_5',
        '.5,5.',
        '90,180|-90,-180',
        '90.00001,0',
        '0,180.1',
        'nan,0',
        'inf,0',
        '-infinity,0',
        '1e999,0',
        '',
        '|',
        '1,2|',
        '1,2,3',
        '1',
        'a,b',
        '1,',
        '1__0,2',
        '_1,2',
        '1_,2',
        '0x10,2',
        '1e,2',
        '1.2.3,4',
        '12.34565,0.00005',
        '0.12345,0.99995',
        '45.123449999,45.12345',
        '2.675,1.005',
        '\t3\n,\r4\x0b',
        '--1,2',
        '+-1,2',
        '1 0,2',
        '|'.join(f'{i},{i}' for i in range(60)),
        '|'.join(f'{i},{i}' for i in range(50)) + '|bad',
        '|'.join(f'{i},{i}' for i in range(49)) + '|bad',
        '5,5|4,9|4,-9|-3,0',
    ]
    rows = []
    for raw in pin_inputs:
        try:
            pins = ns['parse_pins'](raw)
        except ns['MalformedPinsError']:
            rows.append({'input': raw, 'ok': False})
            continue
        payload = json.dumps({'v': 4, 'pins': sorted(pins), 'w': 320, 'h': 200, 'theme': 'dark'}, sort_keys=True)
        rows.append(
            {
                'input': raw,
                'ok': True,
                'pins': [[repr(lat), repr(lng)] for lat, lng in pins],
                'payload': payload,
                'key': ns['_cache_key'](pins, 320, 200, 'dark'),
            }
        )
    write('pins.json', rows)

    dims = [(w, h) for w in (64, 65, 320, 639, 640, 641, 800, 999, 1279, 1280) for h in (64, 200, 640, 641, 1000, 1280)]
    write('dims.json', [{'w': w, 'h': h, 'out': list(ns['_effective_dimensions'](w, h))} for w, h in dims])

    frames = [
        ([(37.7749, -122.4194)], 320, 200),
        ([(37.7749, -122.4194), (37.7849, -122.4094)], 320, 200),
        ([(37.7749, -122.4194), (40.7128, -74.006)], 320, 200),
        ([(37.7749, -122.4194), (40.7128, -74.006)], 640, 640),
        ([(-33.8688, 151.2093), (51.5074, -0.1278)], 640, 400),
        ([(0.0, 179.9), (0.0, -179.9)], 320, 200),
        ([(10.0, 179.0), (12.0, -178.0), (11.0, 178.5)], 400, 300),
        ([(0.0, 0.0), (0.0, 180.0)], 320, 200),
        ([(0.0, -90.0), (0.0, 90.0)], 320, 200),
        ([(0.0, -180.0), (0.0, 0.0), (0.0, 180.0)], 640, 640),
        ([(85.0, 0.0), (-85.0, 0.0)], 64, 64),
        ([(90.0, 0.0), (-90.0, 10.0)], 640, 640),
        ([(89.9999, 0.0)], 64, 64),
        ([(1.0, 1.0), (1.0001, 1.0001)], 64, 64),
        ([(1.0, 1.0), (1.01, 1.0)], 64, 64),
        ([(48.8566, 2.3522), (48.8606, 2.3376), (48.853, 2.3499), (48.8738, 2.295)], 640, 426),
        ([(0.0, 0.0), (0.0, 120.0), (0.0, -120.0)], 640, 640),
        ([(-0.0, -0.0), (0.0001, 0.0001)], 320, 200),
    ]
    rows = []
    for pins, width, height in frames:
        row: dict[str, Any] = {'pins': [[repr(a), repr(b)] for a, b in pins], 'w': width, 'h': height}
        try:
            center, zoom = ns['frame_pins'](pins, width, height)
        except ns['PinsDoNotFitError']:
            row['fits'] = False
            rows.append(row)
            continue
        row['fits'] = True
        row['zoom'] = zoom
        row['center'] = [f'{center[0]:.6f}', f'{center[1]:.6f}']
        row['pixels'] = [[round(x), round(y)] for x, y in ns['pin_pixels'](pins, center, zoom, width, height)]
        row['url_dark'] = ns['build_static_map_url'](pins, width, height, 'KEY', 'dark')
        row['url_light'] = ns['build_static_map_url'](pins, width, height, 'KEY', 'light')
        rows.append(row)
    write('frames.json', rows)

    floats = [0.0, -0.0, 1.0, -1.5, 0.0001, 0.00001, 123456789.125, 1e16, 1e15, 1.5e-7, 37.7749, 1e22, 5e-324, 0.1]
    write('float_repr.json', [{'bits': float(v).hex(), 'repr': repr(float(v))} for v in floats])


def flag_vectors() -> None:
    import hashlib
    from dataclasses import dataclass, field, replace
    from typing import Any, Mapping

    ns: dict[str, Any] = {
        'hashlib': hashlib,
        'dataclass': dataclass,
        'field': field,
        'replace': replace,
        'Any': Any,
        'Mapping': Mapping,
        'RECEIPT_LONG_POLL_FLAG_KEY': 'receipt_long_poll',
    }
    lift('backend/database/omi_flags.py', {'FLAG_PLATFORMS', 'InvalidFlagPlatformsError', 'parse_platforms'}, ns)
    lift(
        'backend/utils/omi_flags.py',
        {
            '_LONG_SCALE',
            'MOBILE_BATCH_UPLOAD_HOLD',
            'LEGACY_RECEIPT_FINISHED_NOTE_FLAG_KEY',
            'FlagRule',
            'Resolved',
            'Snapshot',
            'rollout_hash',
            'evaluate',
            '_build_number',
            'resolve_surface',
        },
        ns,
    )
    source = (ROOT / 'backend/config/reliability_experiments.py').read_text()
    assert "RECEIPT_LONG_POLL_FLAG_KEY = 'receipt_long_poll'" in source

    pairs = [
        ('simple-flag', 'uid-test-1'),
        ('simple-flag', 'uid-test-2'),
        ('receipt_long_poll', 'uid-test-1'),
        ('mobile-batch-upload-hold', 'uid-test-abc'),
        ('k', ''),
        ('', 'u'),
        ('ключ', 'uid-test-ü'),
    ] + [('rollout', f'uid-test-{i}') for i in range(40)]
    write(
        'rollout_hash.json',
        [
            {
                'key': k,
                'uid': u,
                'hex15': hashlib.sha1(f'{k}.{u}'.encode('utf-8'), usedforsecurity=False).hexdigest()[:15],
                'bucket': repr(ns['rollout_hash'](k, u)),
            }
            for k, u in pairs
        ],
    )

    docs = {
        'a-on': {'active': True, 'rollout_percentage': 100, 'surfaces': ['mobile', 'macos']},
        'b-off': {'active': False, 'rollout_percentage': 100, 'surfaces': ['mobile']},
        'c-half': {
            'active': True,
            'rollout_percentage': 50,
            'surfaces': ['mobile'],
            'variant': 'test',
            'payload': '{"n":1}',
        },
        'd-allow': {'active': True, 'rollout_percentage': 0, 'allow_uids': ['uid-test-1'], 'surfaces': ['mobile']},
        'e-deny': {'active': True, 'rollout_percentage': 100, 'deny_uids': ['uid-test-1'], 'surfaces': ['mobile']},
        'f-ios': {'active': True, 'rollout_percentage': 100, 'platforms': ['ios'], 'surfaces': ['mobile']},
        'g-web': {'active': True, 'rollout_percentage': 100, 'surfaces': ['web-app']},
        'h-truthy': {'active': 1, 'rollout_percentage': 100, 'surfaces': ['mobile']},
        'i-empty-variant': {
            'active': True,
            'rollout_percentage': 100,
            'variant': '',
            'payload': '',
            'surfaces': ['mobile'],
        },
        'j-over': {'active': True, 'rollout_percentage': 250, 'surfaces': ['mobile']},
        'k-negative': {'active': True, 'rollout_percentage': -5, 'surfaces': ['mobile']},
        'l-tiny': {'active': True, 'rollout_percentage': 0.5, 'surfaces': ['mobile']},
        'mobile-batch-upload-hold': {'active': True, 'rollout_percentage': 100, 'surfaces': ['mobile']},
        'receipt_long_poll': {'active': True, 'rollout_percentage': 30, 'surfaces': ['mobile', 'macos']},
        'receipt_finished_note': {'active': True, 'rollout_percentage': 100, 'surfaces': ['mobile']},
        'z-no-surface': {'active': True, 'rollout_percentage': 100},
    }
    rules = {key: ns['FlagRule'].from_doc(key, doc) for key, doc in docs.items()}
    ns['snapshot'] = lambda: ns['Snapshot'](7, rules)

    class Env:
        value: str | None = None

        @staticmethod
        def getenv(_name: str) -> str | None:
            return Env.value

    ns['os'] = Env
    requests = []
    for uid in ('uid-test-1', 'uid-test-2', 'uid-test-17'):
        for surface in ('mobile', 'macos', 'web-app', 'windows'):
            for platform in (None, 'ios', 'android', 'IOS'):
                for build, minimum in ((None, None), ('120', '100'), ('99', '100'), ('100', '100'), ('abc', '100')):
                    requests.append((uid, surface, platform, build, minimum))
    for build, minimum in (('0100', '100'), ('1', '0'), ('5', ''), ('５', '1'), ('9' * 30, '9' * 29), ('1', '00')):
        requests.append(('uid-test-1', 'mobile', 'ios', build, minimum))
    rows = []
    for uid, surface, platform, build, minimum in requests:
        Env.value = minimum
        version, resolved = ns['resolve_surface'](uid, surface, platform, app_build=build)
        rows.append(
            {
                'uid': uid,
                'surface': surface,
                'platform': platform,
                'build': build,
                'min_build': minimum,
                'buckets': {key: repr(ns['rollout_hash'](key, uid)) for key in docs},
                'version': version,
                'flags': [[key, r.enabled, r.variant, r.payload] for key, r in resolved.items()],
            }
        )
    write('resolve.json', {'docs': docs, 'requests': rows})


def validation_vectors() -> None:
    from fastapi import FastAPI, Query
    from fastapi.testclient import TestClient
    from pydantic import BaseModel, ConfigDict
    from urllib.parse import parse_qsl
    from uuid import UUID

    app = FastAPI()

    class OutcomeRequest(BaseModel):
        # backend/models/proactivity.py ProactivityOutcomeRequest
        model_config = ConfigDict(extra='forbid')
        event_id: UUID
        action: Literal[
            'shown',
            'opened',
            'accepted',
            'thumbs_up',
            'replied',
            'thumbs_down',
            'producer_disabled',
            'dismissed',
            'timeout',
        ]
        surface: Literal['ios', 'android', 'macos', 'windows']
        channel: Literal['feed', 'push']

    @app.get('/v1/static-map')
    def static_map(
        pins: str = Query(...),
        width: int = Query(..., ge=64, le=1280),
        height: int = Query(..., ge=64, le=1280),
        theme: Annotated[Literal['light', 'dark'], Query()] = 'dark',
    ):
        return {'pins': pins, 'width': width, 'height': height, 'theme': theme}

    @app.get('/v1/proactivity/feed')
    def feed(limit: int = Query(20, ge=1, le=50), cursor: str = Query('', max_length=1024)):
        return {'limit': limit, 'cursor_len': len(cursor)}

    @app.get('/v1/jit/knowledge-ledger/mirror-snapshot')
    def mirror(cursor: str | None = None, page_size: int = Query(50)):
        return {'cursor': cursor, 'page_size': page_size}

    @app.get('/v1/frame-requests/temporary/{request_id}/image')
    def frame(request_id: str, account_generation: int | None = None):
        return {'request_id': request_id, 'account_generation': account_generation}

    @app.get('/v1/flags')
    def flags(surface: Literal['macos', 'mobile', 'web-app', 'windows'] = Query(...)):
        return {'surface': surface}

    @app.post('/v1/proactivity/items/{item_id}/outcomes')
    def outcome(item_id: str, data: OutcomeRequest):
        return {'item_id': item_id, 'event_id': str(data.event_id)}

    client = TestClient(app)

    def errors(response: Any) -> Any:
        if response.status_code != 422:
            return None
        return [
            {'loc': e['loc'], 'type': e['type'], 'msg': e['msg'], 'input': e.get('input')}
            for e in response.json()['detail']
        ]

    gets = [
        '/v1/static-map?pins=1,1&width=320&height=200',
        '/v1/static-map?pins=1,1&width=320&height=200&theme=light',
        '/v1/static-map?pins=1,1&width=320&height=200&theme=blue',
        '/v1/static-map?pins=1,1&width=320&height=200&theme=',
        '/v1/static-map',
        '/v1/static-map?pins=&width=64&height=1280',
        '/v1/static-map?pins=1,1&width=63&height=1281',
        '/v1/static-map?pins=1,1&width=abc&height=1.5',
        '/v1/static-map?pins=1,1&width=64.0&height=%2064%20',
        '/v1/static-map?pins=1,1&width=1_000&height=%2B64',
        '/v1/static-map?pins=1,1&width=0x40&height=64',
        '/v1/static-map?pins=1,1&width=&height=64',
        '/v1/static-map?pins=1,1&width=64&width=100&height=64',
        '/v1/static-map?pins=a&pins=b&width=64&height=64',
        '/v1/static-map?pins=1,1&width=1e2&height=64',
        '/v1/static-map?pins=1,1&width=99999999999999999999999&height=64',
        '/v1/static-map?pins=1,1&width=-64&height=064',
        '/v1/static-map?pins=1,1&width=64.5&height=64.00',
        '/v1/static-map?pins=1,1&width=64.&height=.0',
        '/v1/static-map?pins=1,1&width=6_4&height=64_',
        '/v1/static-map?pins=1,1&width=%EF%BC%96%EF%BC%94&height=64',
        '/v1/static-map?pins=1,1&width=true&height=64',
        '/v1/static-map?pins=1,1&width=100&height=100&theme=dark&theme=light',
        '/v1/proactivity/feed',
        '/v1/proactivity/feed?limit=1&cursor=abc',
        '/v1/proactivity/feed?limit=0',
        '/v1/proactivity/feed?limit=51',
        '/v1/proactivity/feed?limit=x',
        '/v1/proactivity/feed?limit=',
        '/v1/proactivity/feed?cursor=' + 'c' * 1024,
        '/v1/proactivity/feed?cursor=' + 'c' * 1025,
        '/v1/proactivity/feed?cursor=' + '%C3%BC' * 1024,
        '/v1/proactivity/feed?limit=0&cursor=' + 'c' * 1025,
        '/v1/jit/knowledge-ledger/mirror-snapshot',
        '/v1/jit/knowledge-ledger/mirror-snapshot?cursor=old&page_size=25',
        '/v1/jit/knowledge-ledger/mirror-snapshot?page_size=abc',
        '/v1/jit/knowledge-ledger/mirror-snapshot?page_size=-3',
        '/v1/jit/knowledge-ledger/mirror-snapshot?page_size=',
        '/v1/frame-requests/temporary/old-request/image',
        '/v1/frame-requests/temporary/old-request/image?account_generation=2',
        '/v1/frame-requests/temporary/old-request/image?account_generation=two',
        '/v1/frame-requests/temporary/old-request/image?account_generation=',
        '/v1/flags',
        '/v1/flags?surface=mobile',
        '/v1/flags?surface=web-app',
        '/v1/flags?surface=ios',
        '/v1/flags?surface=',
        '/v1/flags?surface=mobile&surface=macos',
        '/v1/flags?surface=MOBILE',
    ]
    get_rows = []
    for url in gets:
        response = client.get(url)
        path, _, query = url.partition('?')
        pairs = [list(pair) for pair in parse_qsl(query, keep_blank_values=True)]
        get_rows.append(
            {'url': url, 'path': path, 'query': pairs, 'status': response.status_code, 'errors': errors(response)}
        )

    good = {'event_id': '6f1c2a54-3f0e-4a57-9a3e-2b1f0c9d8e7a', 'action': 'shown', 'surface': 'ios', 'channel': 'feed'}
    bodies: list[tuple[str, str | None]] = [
        (json.dumps(good), 'application/json'),
        (json.dumps({**good, 'event_id': '6F1C2A543F0E4A579A3E2B1F0C9D8E7A'}), 'application/json'),
        (json.dumps({**good, 'event_id': '{6f1c2a54-3f0e-4a57-9a3e-2b1f0c9d8e7a}'}), 'application/json'),
        (json.dumps({**good, 'event_id': 'urn:uuid:6f1c2a54-3f0e-4a57-9a3e-2b1f0c9d8e7a'}), 'application/json'),
        (json.dumps({**good, 'event_id': '6f1c2a54-3f0e-4a57-9a3e-2b1f0c9d8e7'}), 'application/json'),
        (json.dumps({**good, 'event_id': '6f1c2a543f0e-4a57-9a3e-2b1f0c9d8e7a'}), 'application/json'),
        (json.dumps({**good, 'event_id': 'not-a-uuid'}), 'application/json'),
        (json.dumps({**good, 'event_id': 12}), 'application/json'),
        (json.dumps({**good, 'event_id': None}), 'application/json'),
        (json.dumps({**good, 'action': 'clicked'}), 'application/json'),
        (json.dumps({**good, 'action': 5}), 'application/json'),
        (json.dumps({**good, 'surface': 'web'}), 'application/json'),
        (json.dumps({**good, 'channel': 'email'}), 'application/json'),
        (json.dumps({**good, 'extra': 1}), 'application/json'),
        (json.dumps({**good, 'b': 1, 'a': 2}), 'application/json'),
        (json.dumps({'action': 'shown'}), 'application/json'),
        (json.dumps({}), 'application/json'),
        (
            json.dumps({'event_id': 'x', 'action': 'y', 'surface': 'z', 'channel': 'w', 'more': True}),
            'application/json',
        ),
        ('[]', 'application/json'),
        ('"text"', 'application/json'),
        ('null', 'application/json'),
        ('5', 'application/json'),
        ('{"event_id":', 'application/json'),
        ('not json', 'application/json'),
        ('', 'application/json'),
        ('', None),
        (json.dumps(good), None),
        (json.dumps(good), 'text/plain'),
        (json.dumps(good), 'application/json; charset=utf-8'),
        (json.dumps(good), 'application/vnd.api+json'),
        (json.dumps(good) + ' ', 'application/json'),
        (
            '{"event_id":"6f1c2a54-3f0e-4a57-9a3e-2b1f0c9d8e7a","action":"shown","surface":"ios","channel":"feed","channel":"push"}',
            'application/json',
        ),
    ]
    post_rows = []
    for body, content_type in bodies:
        headers = {'content-type': content_type} if content_type else {}
        response = client.post('/v1/proactivity/items/item-1/outcomes', content=body.encode(), headers=headers)
        post_rows.append(
            {'body': body, 'content_type': content_type, 'status': response.status_code, 'errors': errors(response)}
        )
    write('validation.json', {'get': get_rows, 'post': post_rows})


def trend_vectors() -> None:
    ns: dict[str, Any] = {}
    lift(
        'backend/models/trend.py',
        {
            'ceo_options',
            'company_options',
            'software_product_options',
            'hardware_product_options',
            'ai_product_options',
            'valid_items',
        },
        ns,
    )
    write('trend_items.json', sorted(ns['valid_items']))


def main() -> None:
    static_map_vectors()
    trend_vectors()
    flag_vectors()
    validation_vectors()
    print('wrote', ', '.join(sorted(p.name for p in OUT.glob('*.json'))), file=sys.stderr)


if __name__ == '__main__':
    main()
