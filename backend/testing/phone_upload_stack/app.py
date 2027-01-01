"""The real API for the phone upload harness, reached over loopback HTTP.

Everything the phone calls is the production FastAPI app from the Sync stack
(``testing.sync_cloud_tasks_stack.app``): routes, Firestore emulator, Redis and
the no-egress guard. This wrapper only

* turns ``/u/<uid>/...`` into an authenticated request, because the phone strips
  Authorization from an overridden base URL;
* logs each phone request, with virtual time, status, refusal code, the SHA-256
  of each uploaded file and the answer's job and audio receipt;
* offers ``POST /__phone/<op>`` so a scenario can seed owners and conversations,
  flip server settings and put a load balancer answer in front of the app.

An answer from ``edge`` is injected, not produced by the server. The log marks it.
"""

from __future__ import annotations

import hashlib
import json
import os
import time
import zlib
from datetime import datetime, timezone
from typing import Any

from testing.sync_cloud_tasks_stack.app import app as api

from database import conversations as conversations_db
from database import recording_sessions
from database import sync_ledger
from database._client import get_firestore_client
from database.batch_pipeline_privacy import privacy_owner_key
from utils.observability import batch_rollout
from utils.rollout import runtime_percent

if os.getenv('OMI_PHONE_STACK_GO_DIR'):
    # Cloud Run checks this Google identity token before the Go service sees a request. The service
    # itself checks the signed owner proof, which stays real here.
    from utils.batch_pipeline import go_session

    go_session.fetch_id_token = lambda *_args, **_kwargs: 'local-identity'

ADMIN_KEY = os.environ['ADMIN_KEY']
CONTROL_TOKEN = os.environ['OMI_SYNC_STACK_CONTROL_TOKEN']
_log: list[dict[str, Any]] = []
_edge: dict[str, Any] = {}


def _decode(value: Any) -> Any:
    """``{"$ts": seconds}`` is a timestamp, ``{"$del": true}`` a field deletion."""
    if isinstance(value, dict):
        if set(value) == {'$ts'}:
            return datetime.fromtimestamp(value['$ts'], timezone.utc)
        return {key: _decode(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_decode(item) for item in value]
    return value


def _seed_user(args: dict) -> None:
    user = get_firestore_client().collection('users').document(args['uid'])
    user.set(
        {
            'id': args['uid'],
            'language': 'en',
            'private_cloud_sync_enabled': True,
            'data_protection_level': 'enhanced',
            'transcription_preferences': {'uses_custom_stt': False},
            'subscription': {'plan': 'basic', 'status': 'active'},
            **_decode(args.get('fields') or {}),
        }
    )
    user.collection('fair_use_state').document('current').set({'stage': 'none'})


def _seed_conversation(args: dict) -> None:
    """A server recording for ``conversation_id``, through the production encoder."""
    uid, conversation_id = args['uid'], args['conversation_id']
    start = datetime.fromtimestamp(args['start'], timezone.utc)
    end = datetime.fromtimestamp(args['end'], timezone.utc)
    row = {
        'id': conversation_id,
        'created_at': start,
        'started_at': start,
        'finished_at': end,
        'source': 'omi',
        'language': 'en',
        'structured': {
            'title': '',
            'overview': '',
            'emoji': '',
            'category': 'other',
            'action_items': [],
            'events': [],
        },
        'transcript_segments': [],
        'private_cloud_sync_enabled': True,
        'status': 'completed',
        'discarded': False,
        'is_locked': False,
        'data_protection_level': 'enhanced',
        **_decode(args.get('fields') or {}),
    }
    encoded = conversations_db.encode_conversation_for_write(uid, row, level='enhanced')
    client = get_firestore_client()
    client.collection('users').document(uid).collection('conversations').document(conversation_id).set(encoded)


def _owner_row(uid: str) -> Any:
    owners = get_firestore_client().collection(os.environ['BATCH_PIPELINE_NAMESPACE'] + '_owners')
    return owners.document(privacy_owner_key(uid))


def _update_rows(kind: str, uid: str, fields: dict, drop: list[str]) -> int:
    client = get_firestore_client()
    if kind == 'jobs':
        namespace = os.environ['BATCH_PIPELINE_NAMESPACE']
        intakes = client.collection(namespace + '_intakes').where('owner_id', '==', uid).stream()
        segments = [segment for intake in intakes for segment in intake.to_dict()['segment_ids']]
        found = [client.collection(namespace + '_jobs').document(segment).get() for segment in segments]
    else:
        found = list(sync_ledger.sync_content_ledger_ref(client, uid, 'x').parent.stream())
    for snapshot in found:
        snapshot.reference.set(
            {**{key: value for key, value in snapshot.to_dict().items() if key not in drop}, **fields}
        )
    return len(found)


def _control(op: str, args: dict) -> Any:
    client = get_firestore_client()
    if op == 'user':
        return _seed_user(args)
    if op == 'conversation':
        return _seed_conversation(args)
    if op == 'bind_session':
        return str(
            recording_sessions.create_or_get_recording_session(
                args['uid'], args['recording_session_id'], args['conversation_id']
            ).get('conversation_id')
        )
    if op == 'owner_pin':
        _owner_row(args['uid']).set(_decode(args['fields']), merge=True)
        return None
    if op == 'owner':
        row = _owner_row(args['uid']).get().to_dict() or {}
        return {key: row.get(key) for key in ('batch_engine', 'batch_engine_epoch')}
    if op == 'intake_counts':
        # Which engine took each upload since the start, and why Python kept it.
        samples = [sample for metric in batch_rollout.INTAKE.collect() for sample in metric.samples]
        return {
            ' '.join(sample.labels[key] for key in ('engine', 'outcome', 'reason') if sample.labels[key]): sample.value
            for sample in samples
            if sample.name.endswith('_total') and sample.value
        }
    if op in ('jobs', 'content'):
        # Changes every job row, or every content receipt, of one owner.
        return _update_rows(op, args['uid'], _decode(args['fields']), args.get('drop', []))
    if op == 'doc_update':
        client.document(args['path']).set(_decode(args['fields']), merge=True)
        return None
    if op == 'doc_delete':
        client.document(args['path']).delete()
        return None
    if op == 'docs':
        return [snapshot.id for snapshot in client.collection(args['path']).stream()]
    if op == 'settings':
        for key, value in args.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
        return None
    if op == 'go_intake':
        # The two operator documents: the intake switch and the owner percent.
        cohorts = client.collection('rollout_cohorts')
        cohorts.document('go-batch-intake').set({'schema_version': 1, 'environment': 'prod', 'open': args['open']})
        percents = {'batch-pipeline': 100, 'legacy-sync': 100, 'go-batch-bucket-percent': args['percent']}
        cohorts.document('_ramp').set(
            {
                'schema_version': 1,
                'revision': int(time.monotonic() * 1000),
                'envs': {'prod': {'percents': percents, 'legacy_sync': 'dark'}},
            }
        )
        # Both are cached on the monotonic clock, which the phone's clock does not move.
        runtime_percent._cache.invalidate()
        runtime_percent._go_intake.expires = runtime_percent._go_intake.valid_until = float('-inf')
        return None
    if op == 'edge':
        _edge.clear()
        _edge.update(args)
        return None
    if op == 'log':
        rows = list(_log)
        _log.clear()
        return rows
    raise ValueError(f'unknown op {op}')


async def _reply(send, status: int, body: bytes, headers: dict[str, str] | None = None) -> None:
    raw = [(b'content-type', b'application/json'), (b'content-length', str(len(body)).encode())]
    raw += [(key.lower().encode(), str(value).encode()) for key, value in (headers or {}).items()]
    await send({'type': 'http.response.start', 'status': status, 'headers': raw})
    await send({'type': 'http.response.body', 'body': body})


async def _read(receive) -> bytes:
    body = b''
    while True:
        message = await receive()
        body += message.get('body', b'')
        if not message.get('more_body'):
            return body


def _is_upload(scope) -> bool:
    return scope['method'] == 'POST' and scope['path'] == '/v2/sync-local-files'


def _edge_matches(scope) -> bool:
    """``on``: ``upload`` (default), ``poll`` for job status reads, or ``all``."""
    on = _edge.get('on', 'upload')
    if on == 'all':
        return True
    if on == 'poll':
        return scope['method'] == 'GET' and scope['path'].startswith('/v2/sync-local-files/')
    return _is_upload(scope)


async def app(scope, receive, send):
    if scope['type'] != 'http':
        return await api(scope, receive, send)
    path = scope['path']
    if path.startswith('/__phone/'):
        token = dict(scope['headers']).get(b'x-omi-sync-stack-control', b'').decode()
        if token != CONTROL_TOKEN:
            return await _reply(send, 403, b'{}')
        from utils.executors import db_executor, run_blocking

        args = json.loads(await _read(receive) or b'{}')
        try:
            result = await run_blocking(db_executor, _control, path.removeprefix('/__phone/'), args)
        except Exception as error:  # The scenario prints it; synthetic data only.
            return await _reply(send, 500, json.dumps({'error': repr(error)}).encode())
        return await _reply(send, 200, json.dumps({'result': result}).encode())
    if not path.startswith('/u/'):
        return await api(scope, receive, send)

    _, _, uid, rest = path.split('/', 3)
    headers = [(key, value) for key, value in scope['headers'] if key != b'authorization']
    headers.append((b'authorization', f'Bearer {ADMIN_KEY}{uid}'.encode()))
    scope = {**scope, 'path': f'/{rest}', 'raw_path': f'/{rest}'.encode(), 'headers': headers}
    entry = {'at': time.time(), 'method': scope['method'], 'path': f'/{rest}', 'uid': uid, 'injected': False}
    names: list[str] = []
    entry['files'] = names
    _log.append(entry)
    if _edge and _edge_matches(scope):
        body = await _read(receive)
        names += _filenames(body)
        reply = _edge.get('body', '').encode()
        entry.update(
            status=_edge['status'], code=_code(reply), injected=True, digests=_digests(body), **_receipt(reply)
        )
        return await _reply(send, _edge['status'], _edge.get('body', '').encode(), _edge.get('headers'))

    seen = b''

    async def spy_receive():
        nonlocal seen
        message = await receive()
        if _is_upload(scope):
            seen += message.get('body', b'')
            if not message.get('more_body'):
                names.extend(_filenames(seen))
                entry['digests'] = _digests(seen)
                seen = b''
        return message

    answer = b''

    async def spy_send(message):
        nonlocal answer
        if message['type'] == 'http.response.start':
            entry['status'] = message['status']
            entry['headers'] = {
                key.decode(): value.decode()
                for key, value in message['headers']
                if key.lower() in (b'retry-after', b'x-omi-record-retry', b'x-omi-sync-disabled')
            }
        elif message['type'] == 'http.response.body':
            answer += message.get('body', b'')
            if not message.get('more_body'):
                entry['code'] = _code(answer)
                entry.update(_receipt(answer))
                if scope['method'] == 'GET':
                    entry['job'] = entry['path'].rsplit('/', 1)[-1]
        await send(message)

    await api(scope, spy_receive, spy_send)


def _filenames(body: bytes) -> list[str]:
    return [part.split(b'"', 1)[0].decode() for part in body.split(b'filename="')[1:]]


def _digests(body: bytes) -> list[str]:
    """The SHA-256 of each file part. The body starts with its own multipart boundary."""
    boundary = b'\r\n' + body.split(b'\r\n', 1)[0]
    parts = (b'\r\n' + body).split(boundary)
    files = [part.split(b'\r\n\r\n', 1) for part in parts if b'filename="' in part.split(b'\r\n\r\n', 1)[0]]
    return [hashlib.sha256(content).hexdigest() for _, content in files]


def _receipt(body: bytes) -> dict[str, Any]:
    """The job, its status and the audio receipt. ``None`` when the two places that carry one disagree."""
    if body[:2] == b'\x1f\x8b':
        body = zlib.decompressobj(31).decompress(body)
    try:
        value = json.loads(body)
    except ValueError:
        return {}
    if not isinstance(value, dict):
        return {}
    result = value.get('result')
    places = [value, result] if isinstance(result, dict) else [value]
    receipts = {place['audio_disposition'] for place in places if place.get('audio_disposition') is not None}
    failed = any(place.get('failed_segments') for place in places)
    return {
        'job': value.get('job_id'),
        'job_status': value.get('status'),
        'receipt': receipts.pop() if len(receipts) == 1 and not failed else None,
    }


def _code(body: bytes) -> str | None:
    if body[:2] == b'\x1f\x8b':
        body = zlib.decompressobj(31).decompress(body)
    try:
        value = json.loads(body)
    except ValueError:
        return body[:80].decode('utf-8', 'replace') or None
    if not isinstance(value, dict):
        return None
    detail = value.get('detail')
    if isinstance(detail, dict):
        value = detail
    return str(value.get('code') or value.get('status') or detail or '')[:120] or None
