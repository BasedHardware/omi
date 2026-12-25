"""In-memory stand-ins for what a late upload talks to: Go, storage, Firestore, Redis, the switches and the clock.

The server's own code runs unchanged against them: its queries, claims, pins and settings are the real ones. A test
changes what a stand-in holds or how it behaves (``once_stored``, ``bucket.on_delete``, ``clock.skip``), never a
function of the server.
"""

import base64
from collections import Counter
from copy import deepcopy
from datetime import datetime, timezone
import io
import json
import operator
import time
from types import SimpleNamespace
import wave

import fakeredis
import google_crc32c
from google_crc32c import _crc32c
import numpy as np

from config import go_batch, reliability_experiments, rollout_cohorts
from config.request_clock import started_at
from database import _client, sync_record_wait_cache
from routers import sync as router
from tests.unit import test_record_wal_handoff as storage_fake
from tests.unit.fixtures.strict_firestore_transaction import (
    StrictFirestoreCollection,
    StrictFirestoreDocument,
    StrictFirestoreSnapshot,
    _field_mask,
)
from tests.unit.test_record_wal_handoff import UID
from utils.batch_pipeline import go_session, go_session_intake, late_rollover
from utils.other import storage
from utils.sync import provenance, upload_response_attribution

RATE = 16000
PHONE = 'ios_12345678'
SWITCH = reliability_experiments.LATE_ROLLOVER_UPLOAD_FLAG_KEY
SETTINGS = {
    'GO_BATCH_WORKERD_URL': 'https://workerd.test',
    'GO_BATCH_WORKERD_AUDIENCE': 'workerd',
    'GO_BATCH_SESSION_EDGE_KEY': 'synthetic-edge-key-synthetic-edge-key',
    'GO_BATCH_EXTERNAL_RECORD_SETTLEMENT_ENABLED': 'true',
    'CONVERSATIONS_V3': 'on',
    'CONVERSATIONS_V3_STAGE': 'list',  # neither 'beta' nor 'all', which ask Redis for the person's apps
    'CONVERSATIONS_V3_UID_ALLOWLIST': UID,
    'RECORD_REFUSED_SPEECH_MEASURE_ENABLED': 'false',
    'RECORD_WAL_DEVICE_SHADOW_ENABLED': 'false',
    'SYNC_BACKFILL_MAX_AGE_SECONDS': str(60 * 86400),  # as in deploy/runtime_env/prod.overlay.yaml
}


class Go:
    """The Go service's own log: what it was sent, and what it says about it."""

    def __init__(self, rows):
        self.rows, self.pieces, self.receipts, self.sent, self.asked = rows, [], {}, [], []
        self.statuses, self.down = {}, False
        self.settings, self.settings_asked = {'version': 1, 'native_record': True, 'deletions_erase_audio': True}, 0

    def __call__(self, method, path, uid, payload=None, **options):
        assert uid == UID
        if path == '/internal/batch/session-native-ready':
            self.settings_asked += 1
            if isinstance(self.settings, Exception):
                raise self.settings
            return self.settings
        if method == 'GET':
            assert path.startswith('/internal/batch/session-status/')
            return self.statuses.get(path.rpartition('/')[2])
        body = json.loads(payload)
        if path == '/internal/batch/session-receipt':
            return {'version': 1, **body, 'receipt': self.receipts.get(body['content_id'])}
        if path == go_session.PIECES_PATH:
            self.asked.append(body)
            return None if self.down else {'version': 1, 'pieces': self.answer(body)}
        assert path == go_session.ADMISSION_PATH
        return self.admit(body, options)

    def answer(self, body):
        near = [p for p in self.pieces if p['device'] in (body['client_device_id'], '')]
        return [
            {
                'key': p['key'],
                'start': p['start'],
                'end': p['end'],
                'state': p['state'] if p['conversation'] in (body['conversation_id'], '') else 'unknown',
            }
            for p in near
            if p['start'] < body['end'] and p['end'] > body['start']
        ]

    def admit(self, body, options):
        chunks = []
        for chunk in body['chunks']:
            raw = base64.b64decode(chunk['wav'])
            with wave.open(io.BytesIO(raw)) as audio:
                pcm = audio.readframes(audio.getnframes())
            key = go_session.chunk_key(UID.encode(), raw, chunk['capture_at'])
            chunks.append(SimpleNamespace(key=key, at=chunk['capture_at'], pcm=pcm, meta=chunk['meta']))
        capture = json.loads(options.get('capture') or b'{}')
        self.sent.append(SimpleNamespace(chunks=chunks, grant=options.get('grant'), capture=capture, body=body))
        conversation = 'bss_' + chunks[0].key
        for chunk in chunks:
            end = chunk.at + len(chunk.pcm) / 2 / RATE
            self.pieces.append(
                dict(key=chunk.key, start=chunk.at, end=end, state='working', device=PHONE, conversation=conversation)
            )
        handle = go_session.upload_handle(body['chunk_keys'])
        self.receipts[body['content_id']] = dict(
            job_id=handle, status='processing', total_files=1, total_segments=1, poll_after_ms=1000, lane='fresh'
        )
        return {'version': 1, 'disposition': 'accepted', 'upload_id': handle}

    def hear(self, state='text'):
        """Go has listened to everything it was sent, and has made its conversation."""
        for piece in self.pieces:
            piece['state'] = state
            self.rows[('users', UID, 'conversations', piece['conversation'])] = dict(
                id=piece['conversation'],
                sync_batch_session_id=piece['conversation'],
                source='omi',
                client_device_id=PHONE,
                private_cloud_sync_enabled=True,
                recording=True,
                status='completed',
                created_at=datetime.fromtimestamp(piece['start'], timezone.utc),
                started_at=datetime.fromtimestamp(piece['start'], timezone.utc),
                finished_at=datetime.fromtimestamp(piece['end'], timezone.utc),
            )


class Blob(storage_fake.Blob):
    """Adds what the originals need: their metadata can change, which GCS counts, and a delete can fail."""

    def upload_from_string(self, raw, **kwargs):
        if self.bucket.on_upload:
            self.bucket.on_upload()
        if self.bucket.loses and self.bucket.loses in self.name:
            return
        super().upload_from_string(raw, **kwargs)

    def reload(self, **kwargs):
        super().reload(**kwargs)
        self.metageneration = self.bucket.rows[self.name].get('metageneration', 1)

    def patch(self, *, if_metageneration_match, **kwargs):
        row = self._matching(if_metageneration_match)
        row.update(metadata=deepcopy(self.metadata), metageneration=row.get('metageneration', 1) + 1)

    def delete(self, *, if_metageneration_match=None, **kwargs):
        if self.bucket.on_delete:
            self.bucket.on_delete(self.name)
        self._matching(if_metageneration_match)
        super().delete(**kwargs)

    def _matching(self, metageneration):
        row = self.bucket.rows.get(self.name)
        if row is None:
            raise storage_fake.NotFound('synthetic missing object')
        if metageneration is not None and metageneration != row.get('metageneration', 1):
            raise storage_fake.PreconditionFailed('synthetic metadata change')
        return row


class Bucket(storage_fake.Bucket):
    """The private bucket, which the account's real write gate guards. The hooks run before a write, a delete or a listing, and may raise.

    ``after_upload`` runs once an object is there: if that raises, only the answer is lost. ``loses`` is a part of a
    name whose writes do nothing and say so to nobody.
    """

    __module__ = 'google.cloud.storage.stand_in'  # by this the server tells a real bucket from a test's

    def __init__(self):
        super().__init__()
        self.live, self.on_upload, self.on_delete, self.on_list, self.loses = [], None, None, None, None

    def blob(self, name, generation=None):
        blob = Blob(self, name)
        if generation is not None:
            blob.generation = generation
        return blob

    def list_blobs(self, prefix, **kwargs):
        assert prefix.startswith(f'raw-live/{UID}/')
        if self.on_list:
            self.on_list()
        return iter([piece for piece in self.live if piece.name.startswith(prefix)])


class Query:
    """One collection's rows, filtered, ordered and projected as Firestore does."""

    OPERATORS = {
        '==': operator.eq,
        '>=': operator.ge,
        '<=': operator.le,
        '>': operator.gt,
        '<': operator.lt,
        'in': lambda value, among: value in among,
    }

    def __init__(self, collection, filters=(), order=(), fields=None, count=None):
        self.collection, self.filters, self.order, self.fields, self.count = collection, filters, order, fields, count

    @property
    def name(self):
        return self.collection._path[-1]

    def _with(self, **changes):
        parts = ('filters', 'order', 'fields', 'count')
        return Query(self.collection, **{part: changes.get(part, getattr(self, part)) for part in parts})

    def where(self, *args, filter=None):
        field, sign, value = args or (filter.field_path, filter.op_string, filter.value)
        return self._with(filters=(*self.filters, (field, self.OPERATORS[sign], value)))

    def order_by(self, field, direction='ASCENDING'):
        return self._with(order=(*self.order, (field, direction == 'DESCENDING')))

    def select(self, fields):
        return self._with(fields=tuple(fields))

    def limit(self, count):
        return self._with(count=count)

    def stream(self, transaction=None, **kwargs):
        database, path = self.collection._database, self.collection._path
        if transaction is not None:
            transaction._assert_read_allowed()
        database.on_query(self)
        needed = [field for field, *_ in (*self.filters, *self.order)]
        found = [
            (key, row)
            for key, row in sorted(database.rows.items())
            # A row without the field, or with None in it, is in no index entry that a range could meet.
            if key[:-1] == path
            and all(row.get(field) is not None for field in needed)
            and all(sign(row[field], value) for field, sign, value in self.filters)
        ]
        for field, descending in reversed(self.order):
            found.sort(key=lambda item: item[1][field], reverse=descending)
        for key, row in found[: self.count]:
            kept = row if self.fields is None else _field_mask(row, list(self.fields))
            snapshot = StrictFirestoreSnapshot(deepcopy(kept))
            snapshot.reference = StrictFirestoreDocument(database, key)
            yield snapshot

    def get(self, **kwargs):
        return list(self.stream(**kwargs))


class Document(StrictFirestoreDocument):
    def collection(self, name):
        return Collection(self._database, (*self.path, name))


class Collection(StrictFirestoreCollection):
    def document(self, name):
        return Document(self._database, (*self._path, name))

    def where(self, *args, filter=None):
        return Query(self).where(*args, filter=filter)

    def order_by(self, *args, **kwargs):
        return Query(self).order_by(*args, **kwargs)

    def stream(self, **kwargs):
        return Query(self).stream(**kwargs)


class Clock:
    """The request's own clock. ``skip`` lets time pass without waiting for it."""

    def __init__(self):
        self.ahead = 0.0

    def skip(self, seconds):
        self.ahead += seconds

    def monotonic(self):
        return time.monotonic() + self.ahead


class Keys:
    """The Redis keys of one kind of claim."""

    def __init__(self, redis, pattern):
        self.redis, self.pattern = redis, pattern

    def __len__(self):
        return len(self.redis.keys(self.pattern))

    def clear(self):
        for key in self.redis.keys(self.pattern):
            self.redis.delete(key)


def loud(pcm):
    """Stands in for the speech model: any loud sample makes the whole stretch speech."""
    samples = np.frombuffer(pcm, dtype='<i2')
    found = len(samples) and np.abs(samples.astype(int)).max() > 500
    return [{'start': 0.0, 'end': len(samples) / RATE}] if found else []


def answers():
    """The route's own count of its answers: (status, reason, branch)."""
    found = Counter()
    for sample in next(iter(upload_response_attribution.RESPONSES.collect())).samples:
        if sample.name.endswith('_total'):
            found[tuple(sample.labels[key] for key in ('status', 'reason', 'branch'))] += int(sample.value)
    return found


def connect(world, client, monkeypatch, request):
    """Put every stand-in in its place and return them. ``world`` and ``client`` come from the shared fixtures."""
    database = world.client
    case = SimpleNamespace(rows=database.rows, clock=Clock(), minutes=True, left=None, arrival=None)
    case.go, case.bucket = Go(case.rows), Bucket()
    case.live = case.bucket.live
    case.redis_server = fakeredis.FakeServer()
    case.redis = fakeredis.FakeRedis(server=case.redis_server)
    case.claims = Keys(case.redis, 'sync:late_rollover:v1:*')
    pipeline = case.redis.pipeline

    def claims(**kwargs):
        if case.on_claim:
            case.on_claim()
        return pipeline(**kwargs)

    case.redis.pipeline = claims
    case.accounts = Keys(case.redis, 'sync:late_rollover:account:*')
    monkeypatch.setattr(go_session, '_call', case.go)
    monkeypatch.setattr(storage, '_get_storage_client', lambda: SimpleNamespace(bucket=lambda name: case.bucket))
    # The same checksum, compiled. The package falls back to Python without pkg_resources, which our lock lacks,
    # and that took up to nine tenths of a test's CPU time.
    monkeypatch.setattr(google_crc32c, 'value', _crc32c.value)
    monkeypatch.setattr(_client, '_firestore_client', database)
    monkeypatch.setattr(_client, '_data_plane_firestore_client', database)
    monkeypatch.setattr(sync_record_wait_cache, '_marker_redis', case.redis)
    monkeypatch.setattr(late_rollover, 'time', case.clock)
    monkeypatch.setattr(late_rollover, '_go_erases_until', float('-inf'))
    monkeypatch.setattr(late_rollover, 'offline_pcm_speech_segments', loud)
    # The synthetic rows are those of the dev namespace, and only production sends recordings to Go.
    monkeypatch.setattr(go_batch, 'production_session_cohort', lambda: True)
    monkeypatch.setattr(go_session_intake, 'production_session_cohort', lambda: True)
    # The shared fixture answers for one Android phone.
    matches = provenance.capture_matches_server_conversation
    monkeypatch.setattr(router, '_capture_matches_server_conversation', matches)

    def allowance(*args, **kwargs):
        reason = 'paid' if case.minutes else 'plan_allowance_exhausted'
        return SimpleNamespace(managed=case.minutes, reason=reason, remaining_seconds=case.left, go_published_seconds=0)

    monkeypatch.setattr(router, 'has_transcription_credits', lambda *args, **kwargs: case.minutes)
    monkeypatch.setattr(router, 'resolve_transcription_allowance', allowance)
    for name, value in SETTINGS.items():
        monkeypatch.setenv(name, value)

    case.switches, case.asked_switches = {SWITCH}, []

    def switched_on(name, uid):
        case.asked_switches.append(name)
        return name in case.switches

    reliability_experiments.configure_resolver(switched_on)
    # Nobody is in a stored cohort, so the lists in the environment decide.
    nobody = lambda uid, name, **legacy: rollout_cohorts.legacy_membership(uid, name, **legacy)
    rollout_cohorts.configure_resolvers(nobody, lambda name: (), None, None)
    rollout_cohorts.configure_runtime_percent(lambda name, default: 100.0, lambda uid: 'dark', lambda: True)
    request.addfinalizer(lambda: reliability_experiments.configure_resolver(None))
    request.addfinalizer(lambda: rollout_cohorts.configure_resolvers(None, None, None, None))
    request.addfinalizer(lambda: rollout_cohorts.configure_runtime_percent(None, None, None))

    waiting, case.queried, case.on_claim = [], [], None

    def on_query(query):
        case.queried.append(query)
        if waiting and case.bucket.attempts > waiting[0][0]:
            waiting.pop(0)[1]()

    def once_stored(change):
        """Run ``change`` once the next files are in the bucket, before the server looks at anything again."""
        waiting.append((case.bucket.attempts, change))

    database.collection = lambda name: Collection(database, (name,))
    database.on_query, case.once_stored = on_query, once_stored

    async def owner():
        started_at.set(case.arrival)  # as the HTTP middleware does
        return UID

    client.app.dependency_overrides[router.auth.get_current_user_uid] = owner
    return case
