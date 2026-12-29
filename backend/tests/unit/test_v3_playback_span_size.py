"""Closed cards keep their exact playback windows while the inline size check tries compact spans."""

import random
from copy import deepcopy
from datetime import timedelta

import pytest

from database import record_projection_rebuild as projection
from database import conversations, conversations_v3 as store, conversations_v3_leases as leases
from database import (
    conversations_v3_row_codec as codec,
    conversations_v3_write_equality as equality,
    transcript_multipart,
)
from database.conversations import _prepare_conversation_for_write as real_prepare
from models.playback_spans import pack_audio_file, unpack_audio_file
from tests.unit.test_conversations_v3_claim_growth import T0, UID, owners_import, path, strict  # noqa: F401
from utils.conversations.v3 import Conflict, planner, service, size_check
from utils.firestore_document_size import estimate_firestore_document_bytes
from utils.other.storage import compute_audio_files_fingerprint


def card(target):
    rng = random.Random(42)
    files = []
    for i in range(4):
        start = T0 + timedelta(seconds=i * 6000)
        stamps = [start.timestamp() + j * 5.0 for j in range(1200)]
        files.append(
            dict(
                id=f'f{i}',
                started_at=start,
                duration=6000.0,
                uid=UID,
                conversation_id='source',
                chunk_timestamps=stamps,
                chunk_spans=[dict(start=t, end=t + 5.0) for t in stamps],
            )
        )
    prior = dict(
        id='card',
        status='completed',
        started_at=T0,
        finished_at=T0 + timedelta(seconds=24000),
        v3_derived=True,
        v3_recording_ids=['source'],
        metadata='',
        structured={'title': 'Synthetic'},
    )
    source = dict(
        id='source',
        status='completed',
        started_at=T0,
        finished_at=prior['finished_at'],
        recording=True,
        audio_files=files,
    )
    lines = []
    for i in range(192):
        seg = dict(id=str(i), text=rng.randbytes(2200).hex(), start=i * 125.0, end=(i + 1) * 125.0, is_user=True)
        lines.append(
            dict(
                conversation_id='source',
                start=T0 + timedelta(seconds=seg['start']),
                end=T0 + timedelta(seconds=seg['end']),
                segment=seg,
            )
        )
    window = dict(finished=True, lines=lines, kind='conversation', title='Synthetic', line='')
    row = planner.build(UID, window, {'source': source}, prior)
    encoded = codec.encode_row(UID, row, prior, allow_offload=False)
    size = size_check._measure(UID, row, prior, encoded)[2]
    assert size <= target
    row['metadata'] = 'm' * (target - size)
    return row, prior, source, window


@pytest.mark.parametrize('target', [900_000, 940_000, 1_054_000, 1_400_000])
def test_card_size_and_multipart(monkeypatch, target):
    row, prior, _, _ = card(target)
    monkeypatch.setenv('PLAYBACK_SPAN_READER_VERSION', 'z1')
    plain = codec.encode_row(UID, row, prior, allow_offload=False)
    assert size_check._measure(UID, row, prior, plain)[2] == target
    # One encode: protected fields and Home versions can change on each encryption.
    monkeypatch.setattr(size_check, 'encode_row', lambda *args, **kwargs: plain)
    encoded, field, size = size_check.sizes(UID, row, prior)
    assert len(plain['recording_pieces']) == 4
    assert encoded['recording_pieces'] == plain['recording_pieces']
    if target <= size_check.DOCUMENT_LIMIT:
        assert encoded is plain and encoded['audio_files'] == row['audio_files']
        return
    assert size < target
    assert [unpack_audio_file(f) for f in encoded['audio_files']] == plain['audio_files']
    assert compute_audio_files_fingerprint(encoded['audio_files']) == compute_audio_files_fingerprint(
        plain['audio_files']
    )
    assert size_check.storable(field, size) == (target != 1_400_000)
    existing = {'card': prior}
    assert size_check.check(UID, [row], existing) == (set(), {'card'} if target == 1_400_000 else set())
    assert size_check.check(UID, [row], existing, multipart=True) == (set(), set())
    candidate = transcript_multipart.prepare_write(UID, row, prior, row[codec.CHECKED_ENCODING])
    assert bool(candidate and candidate['writes']) == (target == 1_400_000)


def test_audio_storage_equality():
    plain = dict(chunk_timestamps=[1.0], chunk_spans=[dict(start=1.0, end=2.0)])
    before = {'audio_files': [pack_audio_file(plain)]}
    assert equality.same_conversation(UID, before, {'audio_files': [plain]})
    assert not equality.same_conversation(UID, before, {'audio_files': [dict(plain, duration=2)]})
    assert not equality.same_conversation(UID, before, {'audio_files': [dict(plain, chunk_spans='z1:bad')]})
    assert not equality.same_conversation(
        UID, before, {'audio_files': [dict(plain, chunk_spans=[dict(start=1, end=2)])]}
    )


# Three full builds of a nearly full card take over 1 s of CPU in CI, so the unit guardrails job runs that case.
@pytest.mark.parametrize('target', [pytest.param(900_000, marks=pytest.mark.slow), 1_054_000])
def test_repeat_builds_reuse_the_stored_card(strict, monkeypatch, target):
    monkeypatch.setattr(conversations, '_prepare_conversation_for_write', real_prepare)
    monkeypatch.setenv('PLAYBACK_SPAN_READER_VERSION', 'z1')
    row, prior, source, window = card(target)
    if target <= size_check.DOCUMENT_LIMIT:
        # The first build inherited compact aliases. The next two see a plain source with identical times.
        row['audio_files'] = [pack_audio_file(f) for f in row['audio_files']]
    strict.rows[path('card')] = prior
    strict.rows[path('source')] = source
    guards = []

    def guard(data, name):
        guards.append(codec.staged_sizes(data, name))
        codec.guard_staged(data, name)

    monkeypatch.setattr(store, 'guard_staged', guard)
    for attempt in range(3):
        if attempt:
            if attempt == 2:
                monkeypatch.setenv('PLAYBACK_PACK_SPANS_ENABLED', 'false')
            prior = codec.decode_row(UID, strict.document('/'.join(path('card'))).get())
            row = planner.build(UID, window, {'source': strict.rows[path('source')]}, prior)
        existing = {'card': {**prior, '_v3_revision': 1}}
        sources = {'source': {**deepcopy(strict.rows[path('source')]), '_v3_revision': 1}}
        token = leases.acquire(UID, 'builder', firestore_client=strict)
        assert size_check.check(UID, [row], existing) == (set(), set())
        checked = row[codec.CHECKED_ENCODING]
        first_tx = len(strict.transactions)
        store.commit_projection(UID, token, sources, existing, [row], [], firestore_client=strict)
        stored = strict.rows[path('card')]
        if attempt and target <= size_check.DOCUMENT_LIMIT:
            assert stored['audio_files'] != checked['audio_files']
            assert [unpack_audio_file(f) for f in stored['audio_files']] == checked['audio_files']
        else:
            assert stored['audio_files'] == checked['audio_files']
        assert stored['recording_pieces'] == checked['recording_pieces']
        assert stored['transcript_segments'] == checked['transcript_segments']
        if not attempt:
            assert guards == [size_check._measure(UID, row, prior, checked)[1:]]
        assert len(guards) == 1
        if attempt:
            assert not [
                ref
                for tx in strict.transactions[first_tx:]
                for ref, _ in tx.sets + tx.updates
                if ref[2] == 'conversations'
            ]
        leases.release(UID, 'builder', token, firestore_client=strict)


def test_only_growth_needs_new_packing(monkeypatch):
    row, prior, _, _ = card(1_054_000)
    monkeypatch.delenv('PLAYBACK_SPAN_READER_VERSION', raising=False)
    assert size_check.sizes(UID, row, prior)[2] == 1_054_000
    prior['audio_files'] = [pack_audio_file(f) for f in row['audio_files']]
    assert size_check.sizes(UID, row, prior)[2] < codec.HARD_DOCUMENT_LIMIT
    row['transcript_segments'] = row['transcript_segments'][:10]
    shorter, _, size = size_check.sizes(UID, row, prior)
    assert size < size_check.DOCUMENT_LIMIT and shorter['audio_files'] == row['audio_files']


def test_refuse_inexact_card_packing(monkeypatch):
    row, prior, _, _ = card(940_000)
    monkeypatch.setenv('PLAYBACK_SPAN_READER_VERSION', 'z1')
    monkeypatch.setattr(projection, 'pack_audio_file', lambda f: dict(f, chunk_spans='z1:bad'))
    before = projection.PACK_MISMATCH._value.get()
    with pytest.raises(Conflict, match='recording_decode_unavailable'):
        size_check.check(UID, [row], {'card': prior}, multipart=True)
    assert codec.CHECKED_ENCODING not in row
    assert projection.PACK_MISMATCH._value.get() == before + 1


@pytest.mark.parametrize('multipart', [False, True])
def test_oversize_keeps_original_disposition(strict, monkeypatch, multipart):
    monkeypatch.setattr(conversations, '_prepare_conversation_for_write', real_prepare)
    monkeypatch.setenv('PLAYBACK_SPAN_READER_VERSION', 'z1')
    monkeypatch.setenv('CONVERSATIONS_V3_MULTIPART_WRITES', 'on' if multipart else 'off')
    monkeypatch.setenv('CONVERSATIONS_V3_MULTIPART_WRITE_COHORT', 'all')
    monkeypatch.setattr(
        store,
        'estimate_firestore_document_bytes',
        lambda data, parts: estimate_firestore_document_bytes(data, '/'.join(parts)),
    )
    row, prior, source, _ = card(1_400_000)
    strict.rows[path('card')] = prior
    strict.rows[path('source')] = dict(source, v3_pending=True)
    token = leases.acquire(UID, 'builder', firestore_client=strict)
    existing = {'card': {**prior, '_v3_revision': 1}}
    sources = {'source': {**strict.rows[path('source')], '_v3_revision': 1}}
    size_check.check(UID, [row], existing, multipart=multipart)
    if multipart:
        service._commit(UID, token, sources, existing, [row], [])
        stored = strict.rows[path('card')]
        assert transcript_multipart.is_multipart(stored['transcript_segments'])
        assert stored['audio_files'] == row[codec.CHECKED_ENCODING]['audio_files']
    else:
        with pytest.raises(Conflict, match='document_too_large'):
            service._commit(UID, token, sources, existing, [row], [])
        assert strict.rows[path('card')] == prior
        assert strict.rows[path('source')]['v3_pending']
