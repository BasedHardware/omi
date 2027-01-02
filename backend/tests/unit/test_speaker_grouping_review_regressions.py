"""Independent review regressions through authority, storage and webhook sinks."""

import asyncio
import json
import zlib
from copy import deepcopy
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from testing.bounded_http import mock_post

from database import conversations as db
from models.conversation import Conversation
from models.structured import Structured
from models.transcript_segment import GROUPING_INTERNAL_FIELDS, TranscriptSegment, transcript_segment_for_client
from utils import encryption, app_integrations as apps, webhooks
from utils.conversations import speaker_grouping_storage as storage
from utils.conversations.render import (
    conversation_to_dict,
    redact_conversation_for_integration,
    redact_conversation_for_list,
)
from utils.conversations.speaker_resolution import apply_speaker_resolution
from utils.speakers.provider_partition import provider_key
from utils.stt.conversation_speakers import resolve_conversation_speakers


def segment(index, scope='live:a', speaker=None, seconds=8):
    return TranscriptSegment(
        id=str(index),
        text='private words',
        start=index * 10,
        end=index * 10 + seconds,
        speaker_id=index if speaker is None else speaker,
        speaker_id_scope=scope,
        stt_provider='soniox',
        is_user=False,
    )


def conversation(segments):
    return Conversation(
        id='c',
        created_at=datetime(2026, 10, 9, tzinfo=timezone.utc),
        started_at=None,
        finished_at=None,
        structured=Structured(),
        transcript_segments=segments,
    )


def internal_conversation(level):
    s = segment(0)
    s.assign_resolved_speaker(55, 'conversation:c')
    s.speaker_grouping_shadow = {'provider_strict': 'person:private-person', 'owner_link': 'user'}
    c = conversation([s])
    c.data_protection_level = level
    return c


@pytest.mark.parametrize('level', ['standard', 'enhanced'])
def test_storage_always_encrypts_internal_evidence_and_preserves_scoped_partition(level):
    c = internal_conversation(level)
    stored = db.encode_conversation_for_write('owner', c.model_dump(), level)
    transcript = db._reveal_json_value(stored['transcript_segments'], 'owner', True)
    assert not (set(GROUPING_INTERNAL_FIELDS) - {storage.FIELD}) & set(transcript[0])
    assert 'private-person' not in json.dumps(transcript)
    assert 'live:a' not in json.dumps(transcript)
    envelope = json.loads(encryption.decrypt(transcript[0][storage.FIELD], 'owner'))
    assert envelope['values']['provider_speaker']['scope'] == 'live:a'
    assert envelope['values']['speaker_grouping_shadow']['provider_strict'] == 'person:private-person'
    stored['data_protection_level'] = level
    restored = Conversation(**db.prepare_conversation_for_read(stored, 'owner'))
    assert provider_key(restored.transcript_segments[0]) == ('soniox\0live:a', 0)
    restored.transcript_segments[0].assign_resolved_speaker(70, 'conversation:c')
    assert provider_key(restored.transcript_segments[0]) == ('soniox\0live:a', 0)


@pytest.mark.parametrize('source,target', [('standard', 'enhanced'), ('enhanced', 'standard')])
def test_protection_migration_keeps_evidence_encrypted(source, target):
    c = internal_conversation(source)
    first = db.encode_conversation_for_write('owner', c.model_dump(), source)
    first['data_protection_level'] = source
    decoded = db.prepare_conversation_for_read(first, 'owner')
    expiry = decoded['transcript_segments'][0]['speaker_grouping_shadow_expires_at']
    migrated = db.encode_conversation_for_write('owner', decoded, target)
    migrated['data_protection_level'] = target
    rows = db._reveal_json_value(migrated['transcript_segments'], 'owner', True)
    assert 'speaker_grouping_shadow' not in rows[0] and 'provider_speaker' not in rows[0]
    restored = db.prepare_conversation_for_read(migrated, 'owner')['transcript_segments'][0]
    assert restored['speaker_grouping_shadow_expires_at'] == expiry
    assert restored['speaker_grouping_shadow'] == c.transcript_segments[0].speaker_grouping_shadow


def test_storage_failure_expiry_bounds_and_wrong_owner_drop_optional_evidence(monkeypatch):
    c = internal_conversation('standard')
    stored = db.encode_conversation_for_write('owner', c.model_dump())
    wrong = db.prepare_conversation_for_read(stored, 'different-owner')['transcript_segments'][0]
    assert not set(GROUPING_INTERNAL_FIELDS) & set(wrong)
    monkeypatch.setattr(storage.time, 'time', lambda: 10**12)
    expired = db.prepare_conversation_for_read(stored, 'owner')['transcript_segments'][0]
    assert 'provider_speaker' in expired and 'speaker_grouping_shadow' not in expired
    monkeypatch.setattr(encryption, 'encrypt', lambda *a: (_ for _ in ()).throw(ValueError('failed')))
    failed = db.encode_conversation_for_write('owner', c.model_dump())
    assert not set(GROUPING_INTERNAL_FIELDS) & set(json.loads(zlib.decompress(failed['transcript_segments']))[0])
    monkeypatch.undo()
    monkeypatch.setattr(storage, 'MAX_BYTES', 1)
    limited = db.encode_conversation_for_write('owner', c.model_dump())
    assert not set(GROUPING_INTERNAL_FIELDS) & set(json.loads(zlib.decompress(limited['transcript_segments']))[0])


def test_epoch_and_renumbered_partition_survive_reprocessing():
    segments = [segment(0, 'epoch:a', 43), segment(1, 'epoch:a', 44), segment(2, 'epoch:b', 43)]
    c = conversation(segments)
    vectors = {s.id: [1, 0] for s in segments}
    original = {s.id: provider_key(s) for s in segments}
    for s in segments:
        s.assign_resolved_speaker(0, 'conversation:c')
    for _ in range(2):
        stored = db.encode_conversation_for_write('owner', c.model_dump())
        stored['data_protection_level'] = 'standard'
        c = Conversation(**db.prepare_conversation_for_read(stored, 'owner'))
        keys = {s.id: provider_key(s) for s in c.transcript_segments}
        assert keys == original
        result = resolve_conversation_speakers(
            c.transcript_segments,
            vectors,
            grouping='batch_authoritative',
            provider_keys=keys,
            embedding_seconds={s.id: 8 for s in c.transcript_segments},
        )
        assert result.speaker_ids['0'] != result.speaker_ids['1']
        apply_speaker_resolution(
            c,
            result.speaker_ids,
            result.voice_identities,
            result.voice_identity_statuses,
            owner_voiceprint_available=result.owner_voiceprint_available,
        )


@pytest.mark.parametrize('fault', ['unserializable', 'plaintext_sidecar', 'encrypt_returns_plaintext'])
def test_storage_never_falls_back_to_plaintext_or_blocks_transcript(monkeypatch, fault):
    row = segment(0).model_dump()
    if fault == 'unserializable':
        row['provider_speaker'] = {'bad': object()}
    elif fault == 'plaintext_sidecar':
        row[storage.FIELD] = json.dumps(
            {'id': row['id'], 'values': {'speaker_grouping_shadow': {'owner_link': 'user'}}}
        )
    else:
        row['speaker_grouping_shadow'] = {'owner_link': 'user'}
        monkeypatch.setattr(encryption, 'encrypt', lambda payload, uid: payload)
    stored = db.encode_conversation_for_write('owner', {'transcript_segments': [row]})
    restored = json.loads(zlib.decompress(stored['transcript_segments']))[0]
    assert restored['text'] == 'private words'
    assert not set(GROUPING_INTERNAL_FIELDS) & set(restored)


@pytest.mark.parametrize('fault', ['wrong_owner', 'binding', 'plaintext', 'encryption', 'unknown_store', 'oversized'])
def test_timing_capacity_exception_still_fails_closed(monkeypatch, fault):
    rows = [
        {
            'id': str(i),
            'provider_speaker': {'id': 0, 'scope': 'final:batch:unit', 'provider': 'parakeet', 'timing_store': 'batch'},
        }
        for i in range(storage.MAX_SEGMENTS + 1)
    ]
    if fault == 'encryption':
        monkeypatch.setattr(encryption, 'encrypt', lambda payload, uid: payload)
    elif fault == 'unknown_store':
        for row in rows:
            row['provider_speaker']['timing_store'] = 'unknown'
    elif fault == 'oversized':
        for row in rows:
            row['provider_speaker']['scope'] += 'x' * storage.MAX_TIMING_BYTES
    storage.protect_segments(rows, 'owner')
    if fault == 'binding':
        for row in rows:
            row['id'] = 'different-' + row['id']
    elif fault == 'plaintext':
        for row in rows:
            if storage.FIELD in row:
                row[storage.FIELD] = encryption.decrypt(row[storage.FIELD], 'owner')
    storage.reveal_segments(rows, 'different-owner' if fault == 'wrong_owner' else 'owner')
    assert all(not set(GROUPING_INTERNAL_FIELDS) & set(row) for row in rows)


def _timing_rows(units):
    return [
        {
            'id': str(i),
            'text': 'retained transcript',
            'provider_speaker': {
                'id': i % 2,
                'scope': f'final:batch:unit{unit}',
                'provider': 'parakeet',
                'timing_store': 'batch',
            },
        }
        for i, unit in enumerate(units)
    ]


def test_timing_markers_are_deduplicated_and_totally_bounded():
    count = storage.MAX_TIMING_UNITS
    rows = _timing_rows([0] * 10 + list(range(1, count + 2)))
    expected = {row['id']: dict(row['provider_speaker']) for row in rows[:-2]}
    storage.protect_segments(rows, 'owner')
    markers = [row[storage.FIELD] for row in rows if storage.FIELD in row]
    assert len(markers) == count
    assert sum(len(value) for value in markers) <= storage.MAX_TIMING_TOTAL_ENCODED_BYTES
    assert sum(len(encryption.decrypt(value, 'owner').encode()) for value in markers) <= storage.MAX_TIMING_TOTAL_BYTES
    assert all('provider_speaker' not in row and row['text'] == 'retained transcript' for row in rows)
    # An opaque rewrite and a decoded rewrite must retain exactly the admitted units.
    for _ in range(2):
        storage.protect_segments(rows, 'owner')
        assert sum(storage.FIELD in row for row in rows) == count
        storage.reveal_segments(rows, 'owner')
        assert {row['id']: row['provider_speaker'] for row in rows if 'provider_speaker' in row} == expected
    assert all('provider_speaker' not in row for row in rows[-2:])


@pytest.mark.parametrize('budget', ['MAX_TIMING_TOTAL_BYTES', 'MAX_TIMING_TOTAL_ENCODED_BYTES'])
def test_timing_marker_aggregate_byte_overflow_drops_evidence_without_failing_write(monkeypatch, budget):
    rows = _timing_rows(range(storage.MAX_SEGMENTS + 1))
    monkeypatch.setattr(storage, budget, 1024)
    storage.protect_segments(rows, 'owner')
    markers = [row[storage.FIELD] for row in rows if storage.FIELD in row]
    assert 0 < len(markers) < len(rows)
    if budget == 'MAX_TIMING_TOTAL_BYTES':
        assert sum(len(encryption.decrypt(value, 'owner').encode()) for value in markers) <= 1024
    else:
        assert sum(len(value) for value in markers) <= 1024
    storage.reveal_segments(rows, 'owner')
    assert sum('provider_speaker' in row for row in rows) == len(markers)
    assert all(row['text'] == 'retained transcript' for row in rows)


@pytest.mark.parametrize('budget', ['MAX_TIMING_UNITS', 'MAX_TIMING_TOTAL_BYTES', 'MAX_TIMING_TOTAL_ENCODED_BYTES'])
def test_timing_read_path_enforces_aggregate_limits_and_ignores_duplicate_units(monkeypatch, budget):
    rows = _timing_rows(range(storage.MAX_SEGMENTS + 1))
    # Build authenticated markers independently of the writer to test read admission.
    for row in rows:
        provider = row.pop('provider_speaker')
        envelope = {
            'id': row['id'],
            'timing_unit': {
                'scope': provider['scope'],
                'timing_store': provider['timing_store'],
                'segments': {row['id']: {'id': provider['id'], 'provider': provider['provider']}},
            },
        }
        row[storage.FIELD] = encryption.encrypt(json.dumps(envelope), 'owner')
    first = rows[0][storage.FIELD]
    # Authenticated duplicate scope with another anchor cannot consume a second unit slot.
    duplicate = json.loads(encryption.decrypt(first, 'owner'))
    duplicate['id'] = 'duplicate'
    duplicate['timing_unit']['segments'] = {'duplicate': {'id': 0, 'provider': 'parakeet'}}
    rows.insert(1, {'id': 'duplicate', storage.FIELD: encryption.encrypt(json.dumps(duplicate), 'owner')})
    limit = 2 if budget == 'MAX_TIMING_UNITS' else 1024
    monkeypatch.setattr(storage, budget, limit)
    storage.reveal_segments(rows, 'owner')
    assert 'provider_speaker' in rows[0]
    assert 'provider_speaker' not in rows[1]
    restored = [row for row in rows if 'provider_speaker' in row]
    assert 0 < len(restored) < len(rows) - 1
    if budget == 'MAX_TIMING_UNITS':
        assert len(restored) == limit


def test_conflicting_timing_stamps_within_a_unit_drop_the_entire_unit():
    rows = _timing_rows([0] * (storage.MAX_SEGMENTS + 1))
    rows[-1]['provider_speaker']['timing_store'] = 'sync'
    storage.protect_segments(rows, 'owner')
    assert all(storage.FIELD not in row and row['text'] == 'retained transcript' for row in rows)


@pytest.mark.parametrize('level', ['standard', 'enhanced'])
def test_public_raw_dictionary_projections_remove_all_internal_fields(level):
    c = internal_conversation(level)
    raw = c.model_dump()
    raw['transcript_segments'][0][storage.FIELD] = 'encrypted-internal-sidecar'
    for sink in (redact_conversation_for_integration, redact_conversation_for_list):
        result = sink(deepcopy(raw))
        assert not set(GROUPING_INTERNAL_FIELDS) & set(result['transcript_segments'][0])
    assert not set(GROUPING_INTERNAL_FIELDS) & set(conversation_to_dict(c)['transcript_segments'][0])
    assert not set(GROUPING_INTERNAL_FIELDS) & set(transcript_segment_for_client(raw['transcript_segments'][0]))


@pytest.mark.asyncio
@pytest.mark.parametrize('level', ['standard', 'enhanced'])
async def test_actual_app_and_developer_webhook_payloads_are_public(monkeypatch, level):
    monkeypatch.setattr(apps, 'as_sent', lambda uid, conversation, **_: conversation)
    monkeypatch.setattr(webhooks, 'as_sent', lambda uid, conversation, **_: conversation)
    c = internal_conversation(level)
    stored = db.encode_conversation_for_write('owner', c.model_dump(), level)
    stored['data_protection_level'] = level
    c = Conversation(**db.prepare_conversation_for_read(stored, 'owner'))
    payloads = []

    async def blocking(executor, fn, *args, **kwargs):
        return fn(*args, **kwargs)

    async def post(*args, **kwargs):
        payloads.append(kwargs['build_json']() if 'build_json' in kwargs else kwargs['json'])
        return SimpleNamespace(status_code=200, json=lambda: {})

    cb = MagicMock()
    cb.allow_request.return_value = True
    monkeypatch.setattr(apps, 'run_blocking', blocking)
    app = SimpleNamespace(
        id='app',
        name='Synthetic app',
        uid='owner',
        enabled=True,
        triggers_on_conversation_creation=lambda: True,
        triggers_realtime=lambda: True,
        external_integration=SimpleNamespace(webhook_url='https://synthetic.example/hook'),
    )
    monkeypatch.setattr(apps, 'get_available_apps', lambda _uid, **_kwargs: [app])
    monkeypatch.setattr(apps, 'is_app_webhook_disabled', lambda _: False)
    monkeypatch.setattr(apps, 'record_app_webhook_success', lambda _: None)
    monkeypatch.setattr(apps, 'safe_request_target', lambda url: (url, {'headers': {}, 'extensions': {}}))
    monkeypatch.setattr(apps, 'get_webhook_circuit_breaker', lambda _: cb)
    monkeypatch.setattr(apps, 'get_webhook_semaphore', lambda: asyncio.Semaphore(1))
    monkeypatch.setattr(apps, 'send_bounded', mock_post)
    monkeypatch.setattr(apps, 'get_pinned_delivery_client', lambda: SimpleNamespace(post=post))
    monkeypatch.setattr(apps, 'get_pinned_keepalive_client', lambda _host='': SimpleNamespace(post=post))
    await apps.trigger_external_integrations('owner', c, require_delivery=True)
    monkeypatch.setattr(webhooks, 'run_blocking', blocking)
    monkeypatch.setattr(webhooks, 'user_webhook_status_db', lambda *a: True)
    monkeypatch.setattr(webhooks, 'get_user_webhook_db', lambda *a: 'https://synthetic.example/hook')
    monkeypatch.setattr(webhooks, 'record_dev_webhook_success', lambda *a: None)
    monkeypatch.setattr(webhooks, 'populate_speaker_names', lambda *a: None)
    monkeypatch.setattr(webhooks, 'populate_folder_names', lambda *a: None)
    monkeypatch.setattr(webhooks, 'get_webhook_circuit_breaker', lambda _: cb)
    monkeypatch.setattr(webhooks, '_post_dev_webhook', post)
    await webhooks.conversation_created_webhook('owner', c)
    monkeypatch.setenv('MENTOR_PIPELINE', 'off')
    raw_segments = [s.model_dump() for s in c.transcript_segments]
    raw_segments[0][storage.FIELD] = 'encrypted-internal-sidecar'
    await apps.trigger_realtime_integrations('owner', raw_segments, c.id)
    await webhooks.realtime_transcript_webhook('owner', raw_segments)
    assert len(payloads) == 4
    for payload in payloads:
        rows = payload.get('transcript_segments', payload.get('segments'))
        assert not set(GROUPING_INTERNAL_FIELDS) & set(rows[0])
        assert 'private-person' not in json.dumps(payload)
        assert rows[0]['text'] == 'private words'
    assert raw_segments[0]['speaker_grouping_shadow']


@pytest.mark.parametrize('level', ['standard', 'enhanced'])
def test_transcript_stored_by_the_deleted_grouping_shadow_still_loads_and_resaves(level):
    """Rows written while the shadow ran keep its predictions inside the sidecar; nothing rewrites them."""
    predictions = {'provider_strict': 'person:private-person', 'owner_link': 'user'}
    partition = {'id': 43, 'scope': 'epoch:a', 'provider': 'soniox'}
    expiry = storage.time.time() + 3600
    row = segment(0).model_dump(mode='json')
    values = {
        'provider_speaker': partition,
        'speaker_grouping_shadow': predictions,
        'speaker_grouping_shadow_expires_at': expiry,
    }
    row[storage.FIELD] = encryption.encrypt(json.dumps({'id': row['id'], 'values': values}), 'owner')
    plain = json.dumps([row])
    old = {
        'transcript_segments': (
            encryption.encrypt(zlib.compress(plain.encode()).hex(), 'owner')
            if level == 'enhanced'
            else zlib.compress(plain.encode())
        ),
        'transcript_segments_compressed': True,
        'data_protection_level': level,
    }
    original = deepcopy(old)

    loaded = db.prepare_conversation_for_read(old, 'owner')
    assert old == original
    for resaved in (
        loaded,
        {'transcript_segments': conversation(loaded['transcript_segments']).model_dump()['transcript_segments']},
    ):
        stored = db.encode_conversation_for_write('owner', deepcopy(resaved), level)
        stored['data_protection_level'] = level
        again = db.prepare_conversation_for_read(stored, 'owner')['transcript_segments'][0]
        assert again['text'] == 'private words'
        assert again['provider_speaker'] == partition
        assert again['speaker_grouping_shadow'] == predictions
        assert again['speaker_grouping_shadow_expires_at'] == expiry
    assert 'speaker_grouping_shadow' not in transcript_segment_for_client(loaded['transcript_segments'][0])


def test_original_scoped_partition_survives_rewrite_and_text_repair_cannot_certify_it():
    s = segment(0)
    key = provider_key(s)
    s.assign_resolved_speaker(55, 'conversation:c')
    restored = TranscriptSegment(**s.model_dump())
    restored.assign_resolved_speaker(70, 'conversation:c')
    assert provider_key(restored) == key
    assert 'provider_speaker' not in restored.model_dump(mode='json')
    assert 'provider_speaker' not in transcript_segment_for_client(restored.model_dump())
    assert provider_key(segment(1, 'conversation:c')) is None
    s._clear_audio_evidence()
    assert provider_key(s) is None
    a, b = segment(0), segment(1)
    a.text, b.text = 'This is an incomplete thought', 'little addition'
    a.start, a.end = 0, 2
    b.start, b.end = 2, 3
    combined = TranscriptSegment.combine_segments([], [a, b]).segments
    assert len(combined) == 1
    assert provider_key(combined[0]) is None
    assert combined[0].provider_speaker['id'] == -1
