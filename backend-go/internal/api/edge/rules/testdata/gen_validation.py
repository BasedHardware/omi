"""Query and body validation vectors, produced by FastAPI and pydantic themselves.

Run through gen_vectors.py. Expected values are never typed by hand."""

import json
from typing import Annotated, Any, Literal

from lift import lift, write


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
