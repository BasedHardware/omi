"""Fixtures constructed from the wire formats only."""

import threading
import hashlib
import json
import os
from pathlib import Path
import fakeredis
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
from cryptography.hazmat.primitives import hashes
from types import SimpleNamespace
from unittest.mock import Mock
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

import random
import struct
import time

import pytest

from utils import second_audio_comparison as check


def pack(packets):
    return b''.join(struct.pack('<I', len(packet)) + packet for packet in packets)


@pytest.mark.parametrize('body', [b'', b'\0' * 4, pack([b'a'])[:-1], pack([b'a']) + b'x', b'\xff' * 4])
def test_invalid(body):
    with pytest.raises(check._Incomplete, match='damaged_upload'):
        check._index(body, time.monotonic() + 20, 'damaged_upload')


def test_packet_search_property():
    rng = random.Random(9435)
    alphabet = [b'a', b'b', b'c', pack([b'a']), rng.randbytes(127)]
    deadline = time.monotonic() + 20
    for _ in range(3000):
        original = rng.choices(alphabet, k=rng.randint(1, 50))
        start = rng.randrange(len(original))
        phone = original[start : rng.randint(start + 1, len(original))]
        changed = phone.copy()
        i = rng.randrange(len(phone))
        changed[i : i + rng.randrange(2)] = rng.choices(alphabet, k=rng.randrange(3))
        body = pack(original)
        offsets = check._index(body, deadline, 'read_error')
        for candidate in (phone, changed or [b'other']):
            expected = [j for j in range(len(original)) if original[j : j + len(candidate)] == candidate]
            if len(expected) > 1:
                with pytest.raises(check._Incomplete, match='ambiguous'):
                    check._locate(pack(candidate), body, offsets, deadline)
            else:
                assert check._locate(pack(candidate), body, offsets, deadline) == next(iter(expected), None)


class Bucket:
    def __init__(self, name):
        self.name = name
        self.files = {}
        self.listings = self.reads = 0

    def list_blobs(self, prefix, max_results, **kwargs):
        self.listings += 1
        return [v for k, v in self.files.items() if k.startswith(prefix)][:max_results]

    def blob(self, name):
        return self.files[name]


class Blob:
    def __init__(self, bucket, name, body, **meta):
        self.name, self.bucket, self.body = name, bucket, body
        self.size = len(body)
        self.metadata = dict(sha256=hashlib.sha256(body).hexdigest(), **meta)
        self.generation = self.metageneration = 1
        bucket.files[name] = self

    def download_as_bytes(self, if_generation_match, if_metageneration_match, **kwargs):
        self.bucket.reads += 1
        assert if_generation_match == if_metageneration_match == 1
        return self.body


def job(packets):
    return check._Job('a', 'r', 100.0, 'same', 'ios', 'short', time.monotonic() + 20, pack(packets))


@pytest.fixture
def source(monkeypatch):
    monkeypatch.setenv('BUCKET_PRIVATE_CLOUD_SYNC', 'main')
    monkeypatch.delenv('BUCKET_AUDIO_CANONICAL_REGIONAL', raising=False)
    bucket = Bucket('main')
    return bucket, SimpleNamespace(bucket=lambda name: bucket), Mock()


def add(bucket, packets, start=100.0, pause=0, session='s', encrypted=False, folder='a/r'):
    stem = f'{folder}/0/mic/{session}/{int(start*1000)}/'
    suffix = '.enc' if encrypted else ''
    media = Blob(
        bucket,
        'raw-live/' + stem + 'test.bin' + suffix,
        pack(packets),
        codec='opus',
        format='omi-wal-uint32le-opus-v1',
        source_layout='mono',
        capture_session_id=session,
        capture_start=str(start),
        capture_end=str(start + len(packets) / 50 + pause),
    )
    offset = 0
    frames = []
    for i, p in enumerate(packets):
        frames.append(
            dict(
                sequence=i,
                start=start + i / 50 + (pause if i else 0),
                samples=320,
                gap_before=0,
                byte_offset=offset,
                bytes=len(p) + 4,
                sha256=hashlib.sha256(p).hexdigest(),
            )
        )
        offset += len(p) + 4
    data = dict(
        schema='audio_custody_v1',
        media=dict(bucket=bucket.name, path=media.name, generation='1', sha256=media.metadata['sha256']),
        capture=dict(sample_rate=16000, capture_session_id=session),
        frames=frames,
    )
    manifest = Blob(bucket, 'audio-outbox/' + stem + 'timing.json' + suffix, json.dumps(data).encode())
    return media, manifest


P = [b'a', b'b', b'c', b'd']


@pytest.mark.parametrize('pause,label', [(0, 'none'), (0.5, 'short'), (3, '1to10'), (12, 'over10')])
@pytest.mark.parametrize('split', [True, False])
def test_copy(source, pause, label, split):
    bucket, client, db = source
    if split:
        add(bucket, P[2:], 100.04 + pause)
        add(bucket, P[:2])
    else:
        add(bucket, P, pause=pause)
    j = job(P)
    assert check._compare(j, client, db) == ('same', 'equal')
    assert j.pause == label


@pytest.mark.parametrize(
    'phone,stored,reason',
    [
        ([b'x'] + P[:-1], P, 'different'),
        (P[1:] + [b'x'], P, 'different'),
        ([b'a', b'x', b'y'] + P[1:], P, 'phone_extra'),
        (P, P[:2] + [b'x'] + P[2:], 'server_extra'),
        (P[:1] + P[2:], P, 'server_extra'),
        (P[:2] + [b'b'] + P[2:], P, 'phone_extra'),
        ([b'a', b'c', b'b', b'd'], P, 'different'),
        (P[:-1] + [b'e'], P, 'different'),
        (P * 2, P, 'different'),
    ],
)
def test_different(source, phone, stored, reason):
    bucket, client, db = source
    add(bucket, stored, pause=3)
    assert check._compare(job(phone), client, db) == ('not_same', reason)


@pytest.mark.parametrize(
    'phone,stored,start,reason',
    [
        (P, P * 2, 100, 'ambiguous'),
        ([b'z'] * 2, [b'z'] * 2, 150, 'ambiguous'),
        ([b'z'] * 2, [b'z'] * 3, 100, 'ambiguous'),
        (P, P, 103, 'clock'),
    ],
)
def test_uncertain(source, phone, stored, start, reason):
    bucket, client, db = source
    add(bucket, stored, start)
    with pytest.raises(check._Incomplete, match=reason):
        check._compare(job(phone), client, db)


@pytest.mark.parametrize('folder', ['a/neighbor', 'another/r'])
def test_scope(source, folder):
    bucket, client, db = source
    add(bucket, P, folder=folder)
    add(bucket, P[:2])
    add(bucket, P[2:], 101, folder=folder)
    Blob(bucket, 'chunks/a/r/file.bin', pack(P))
    assert check._compare(job(P), client, db)[0] == 'not_same'


def test_regional(source, monkeypatch):
    bucket, client, db = source
    region = Bucket('region')
    client.bucket = {'main': bucket, 'region': region}.get
    monkeypatch.setenv('BUCKET_AUDIO_CANONICAL_REGIONAL', 'region')
    media, manifest = add(region, P)
    stream = (
        db.collection.return_value.document.return_value.collection.return_value.where.return_value.limit.return_value.stream
    )
    stream.return_value = []
    assert check._compare(job(P), client, db)[0] == 'not_same'
    receipt = dict(
        path=media.name,
        bucket='region',
        generation='1',
        sha256=media.metadata['sha256'],
        conversation_id='r',
        manifest_path=manifest.name,
        manifest_generation='1',
        manifest_sha256=manifest.metadata['sha256'],
    )
    stream.return_value = [Mock(to_dict=lambda: dict(bucket='region', path=media.name, receipt=receipt))]
    assert check._compare(job(P), client, db)[0] == 'same'
    receipt['generation'] = '2'
    with pytest.raises(check._Incomplete, match='read_error'):
        check._compare(job(P), client, db)


@pytest.mark.parametrize('fault', [None, 'wrong_key', 'cut'])
def test_encrypted(source, fault):
    # test.sh supplies the dummy secret before importing the server module.
    bucket, client, db = source
    secret = os.environ['ENCRYPTION_SECRET'].encode() if fault != 'wrong_key' else b'x' * 32
    key = HKDF(algorithm=hashes.SHA256(), length=32, salt=b'a', info=b'user-data-encryption').derive(secret)
    cipher = AESGCM(key)

    def segment(body):
        nonce = os.urandom(12)
        data = nonce + cipher.encrypt(nonce, body, None)
        return struct.pack('>I', len(data)) + data

    media, manifest = add(bucket, P, encrypted=True)
    for blob in (media, manifest):
        mid = len(blob.body) // 2
        first = segment(blob.body[:mid])
        blob.body = first + segment(blob.body[mid:])
        if blob is media and fault == 'cut':
            blob.body = first
        blob.size = len(blob.body)
    if fault:
        with pytest.raises(check._Incomplete, match='hash_mismatch' if fault == 'cut' else 'decrypt_error'):
            check._compare(job(P), client, db)
    else:
        assert check._compare(job(P), client, db)[0] == 'same'


@pytest.mark.parametrize(
    'fault', ['truncate', 'wrong_hash', 'missing', 'timing', 'read', 'replaced', 'deleted', 'timeout', 'large']
)
def test_fail_closed(source, fault):
    bucket, client, db = source
    media, manifest = add(bucket, P)
    j = job(P)
    if fault == 'truncate':
        media.body = media.body[:-1]
        media.size -= 1
        media.metadata['sha256'] = hashlib.sha256(media.body).hexdigest()
    elif fault == 'wrong_hash':
        media.metadata['sha256'] = '0' * 64
    elif fault == 'missing':
        del bucket.files[manifest.name]
    elif fault == 'timing':
        manifest.body = manifest.body.replace(b'"bytes": 5', b'"bytes": 6')
        manifest.metadata['sha256'] = hashlib.sha256(manifest.body).hexdigest()
    elif fault == 'timeout':
        j.deadline = 0
    elif fault == 'large':
        media.size = 65 * 1024**2
    else:
        media.download_as_bytes = Mock(side_effect=OSError(fault))
    with pytest.raises((check._Incomplete, OSError)):
        check._compare(j, client, db)


def test_random_answers(source):
    bucket, client, db = source
    rng = random.Random(123)
    for _ in range(500):
        bucket.files.clear()
        packets = rng.choices(P, k=rng.randint(3, 24))
        add(bucket, packets)
        start = rng.randrange(len(packets) - 1)
        phone = packets[start : rng.randint(start + 2, len(packets))]
        if rng.randrange(2):
            i = rng.randrange(len(phone))
            phone[i : i + rng.randrange(2)] = rng.choices(P, k=rng.randrange(3))
        count = sum(packets[i : i + len(phone)] == phone for i in range(len(packets)))
        expected = 'no_answer' if len(set(phone)) == 1 or count > 1 else 'same' if count else 'not_same'
        try:
            actual = check._compare(job(phone), client, db)[0]
        except check._Incomplete as exc:
            assert str(exc) == 'ambiguous'
            actual = 'no_answer'
        assert actual == expected


def test_distinct_and_global_cap():

    server = fakeredis.FakeServer()
    clients = [fakeredis.FakeRedis(server=server) for _ in range(2)]
    j = job(P)
    for i in range(10):
        client = clients[i % 2]
        status, secret, token = check._reserve(j, client, 2)
        assert status == (1 if i == 0 else 0)
        check._count(client, j, secret, token, 'same', 'equal')
    assert client.hget(check._KEY + 'counts', 'same/same') == b'1'
    assert 0 < client.ttl(check._KEY + 'answered') <= 90 * 86400
    assert check._reserve(job(P[::-1]), clients[1], 2)[0] == 1
    assert check._reserve(job(P * 2), clients[0], 2)[0] == -1


def test_retry_no_answer():

    client = fakeredis.FakeRedis(decode_responses=True)
    j = job(P)
    for answer in ('no_answer', 'no_answer', 'same'):
        status, secret, token = check._reserve(j, client, 400)
        assert status == 1
        check._count(client, j, secret, token, answer, 'timeout' if answer == 'no_answer' else 'equal')
    assert client.hget(check._KEY + 'counts', 'same/no_answer') == '1'
    assert client.hget(check._KEY + 'counts', 'same/same') == '1'


@pytest.mark.parametrize('why', ['busy', 'shutdown', 'timeout', 'dropped'])
def test_drop_accounting(monkeypatch, why):
    monkeypatch.setattr(check, '_control', lambda: dict(same=100, cap=400))
    monkeypatch.setattr(check, '_slot', threading.Lock())
    monkeypatch.setattr(check, '_active', None)
    if why == 'busy':
        check._slot.acquire()
    elif why == 'dropped':
        monkeypatch.setattr(check.threading.Thread, 'start', Mock(side_effect=RuntimeError('private')))
    else:
        monkeypatch.setattr(check.threading.Thread, 'start', lambda self: None)

    def values():
        return [
            check._ATTEMPTS.labels('same', 'no_answer', why, k, v)._value.get()
            for k, v in check._groups(job(P)).items()
        ]

    before = values()
    check.offer_second_comparison(pack(P), 'a', 'r', 100, 'same', 'ios')
    if why in ('shutdown', 'timeout'):
        j = check._active
        if why == 'shutdown':
            check._shutdown()
        else:
            check._finish(j, 'no_answer', 'timeout')
        assert j.upload == b''
        assert not check._finish(j, 'same', 'equal')
    assert values() == [x + 1 for x in before]


def test_unsafe_answer_latches_even_if_redis_count_fails(monkeypatch, source, caplog):

    bucket, client, db = source
    add(bucket, P[:2])
    db.document.return_value.get.return_value.to_dict.return_value = dict(mode='on')
    monkeypatch.setattr(check, 'get_firestore_client', lambda: db)
    monkeypatch.setattr(check.storage, 'Client', lambda: client)
    monkeypatch.setattr(check, 'request_deadline_redis_client', fakeredis.FakeRedis)
    monkeypatch.setattr(check, '_count', Mock(side_effect=RuntimeError('private')))
    monkeypatch.setattr(check, '_slot', threading.Lock())
    check._slot.acquire()
    j = job(P)
    monkeypatch.setattr(check, '_active', j)
    monkeypatch.setattr(check.firestore, 'transactional', lambda fn: fn)
    check._run(j, 400)
    assert db.transaction.return_value.set.call_args.args[1]['stopped'] is True
    assert not check._slot.locked() and not j.upload
    assert 'private' not in caplog.text


def test_control(monkeypatch):
    db = Mock()
    monkeypatch.setattr(check, 'get_firestore_client', lambda: db)
    monkeypatch.setattr(check, '_config', (0, None))
    control = dict(mode='on', same_percent=20, not_same_percent=5, daily_cap=400)
    for row in (None, {}, dict(control, stopped=True), dict(control, daily_cap=401), control):
        db.document.return_value.get.return_value.to_dict.return_value = row
        check._refreshing.acquire()
        check._refresh()
        assert bool(check._control()) == (row == control)


def test_alert():

    root = Path(__file__).resolve().parents[2] / 'charts/monitoring'

    def read(path):
        return next(a for a in json.loads(path.read_text()) if a['uid'] == 'omi-second-audio-disagreement')

    alert = read(root / 'alert-rules.json')
    assert alert == read(root / 'alerts/backend-sync.json')
    assert not alert['isPaused']
    assert 'disagreements' in str(alert) and 'stop_failed' in str(alert)
