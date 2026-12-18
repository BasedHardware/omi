"""Synthetic loopback probes for the uncovered SCA-2520 write paths."""

import asyncio
from datetime import datetime, timedelta, timezone
import os
import random
import time
from typing import Any
from unittest.mock import patch
from uuid import uuid4

import pytest
from google.api_core.exceptions import InvalidArgument
from google.auth.credentials import AnonymousCredentials
from google.cloud import firestore

from database import conversations, conversations_v3, conversations_v3_leases, conversations_v3_processing
from database import transcript_multipart, transcript_pointer
from database.conversations_v3_row_codec import guard_staged
from database.summary_processing import claim_from_snapshot
from utils.conversations import lifecycle
from utils.conversations.v3 import created
from utils.conversations.summary_delivery import PROCESS_CONTEXT
from utils.firestore_document_size import FIRESTORE_MAX_DOCUMENT_BYTES, estimate_firestore_document_bytes
from testing.pipeline_lab.v3.multipart import _encode as encode_fixture  # pyright: ignore[reportPrivateUsage]

AT = datetime(2026, 1, 1, tzinfo=timezone.utc)
LIMIT = FIRESTORE_MAX_DOCUMENT_BYTES


def padded(row, ref, size):
    row = {**row, 'synthetic_padding_a': b'', 'synthetic_padding_b': b''}
    length = size - estimate_firestore_document_bytes(row, ref.path)
    return {**row, 'synthetic_padding_a': b'x' * (length // 2), 'synthetic_padding_b': b'x' * (length - length // 2)}


def emulator_accepts(ref, row):
    try:
        ref.set(row)
    except InvalidArgument as exc:
        assert 'size' in str(exc).lower(), 'unexpected Firestore rejection'
        return False
    return True


def max_seed_size(ref, row):
    lower, upper = LIMIT - 1024, LIMIT + 1024
    assert emulator_accepts(ref, padded(row, ref, lower))
    assert not emulator_accepts(ref, padded(row, ref, upper))
    while upper - lower > 1:
        middle = (lower + upper) // 2
        if emulator_accepts(ref, padded(row, ref, middle)):
            lower = middle
        else:
            upper = middle
    return lower


def claim_probe(client, user):
    ref = user.collection('conversations').document('claim')
    row = {'status': 'processing', 'source': 'external_integration'}
    edge = max_seed_size(ref, row)
    for delta in (-1, 0, 1):
        candidate = padded(row, ref, LIMIT + delta)
        try:
            guard_staged(candidate, ref.path)
        except InvalidArgument:
            assert delta > 0
        else:
            assert delta <= 0
        accepted = emulator_accepts(ref, candidate)
        assert accepted == (LIMIT + delta <= edge)
    for delta in (-1, 0, 1):
        assert emulator_accepts(ref, padded(row, ref, edge + delta)) == (delta <= 0)

    assert emulator_accepts(ref, padded(row, ref, edge))
    before = ref.get()
    context = {'owner': 'synthetic-summary-worker', 'lease_until': time.time() + 120}
    token = PROCESS_CONTEXT.set(context)
    try:
        assert claim_from_snapshot(client, user.id, ref.id, {**before.to_dict(), 'updated_at': before.update_time})
        assert context['claimed'] and ref.get().get('summary_processing_owner') == context['owner']
        assert not claim_from_snapshot(client, user.id, ref.id, {**before.to_dict(), 'updated_at': before.update_time})
        check_metadata(user, ref, before)
    finally:
        PROCESS_CONTEXT.reset(token)


def integration_create_probe(client, user):
    ref = user.collection('conversations').document('integration-create')
    transcript = [
        {'start': float(offset), 'end': float(offset + 1), 'text': random.Random(offset).randbytes(220_000).hex()}
        for offset in (0, 4, 8)
    ]
    row = {
        'id': ref.id,
        'source': 'external_integration',
        'status': 'completed',
        'started_at': AT,
        'created_at': AT,
        'finished_at': AT + timedelta(seconds=12),
        'discarded': False,
        'data_protection_level': 'enhanced',
        'transcript_segments': transcript,
        'structured': {'title': 'Synthetic title', 'overview': 'Synthetic notes'},
    }
    # Disable the separate object-store pointer, which is outside this local proof.
    with (
        patch.object(conversations, 'db', client),
        patch.object(transcript_pointer.config, 'write_admitted', return_value=False),
        patch.object(lifecycle, 'observe_completed_conversation_shape'),
        patch.object(conversations, 'invalidate_people_stats_cache'),
        patch.object(conversations, '_sync_conversation_search_index'),
    ):
        control = {**row, 'transcript_segments': transcript[:1]}
        assert lifecycle.create_completed_conversation(user.id, control, idempotent=True)
        observed = conversations.get_conversation(user.id, ref.id, firestore_client=client)
        assert observed is not None
        assert observed['transcript_segments'][0]['text'] == transcript[0]['text']
        ref.delete()
        assert lifecycle.create_completed_conversation(user.id, row, idempotent=True)
        assert not lifecycle.create_completed_conversation(user.id, row, idempotent=True)
        with patch.dict(
            os.environ, {'CONVERSATION_HEADROOM_WRITES': 'off', 'CONVERSATIONS_V3_MULTIPART_WRITES': 'off'}
        ):
            got = conversations.get_conversation(user.id, ref.id, firestore_client=client)
            assert got is not None
            assert [turn['text'] for turn in got['transcript_segments']] == [turn['text'] for turn in transcript]


def long_turn():
    return {'id': 'one', 'is_user': False, 'start': 0.0, 'end': 1.0, 'text': random.Random(24).randbytes(342000).hex()}


def speech_claim_probe(client, user):
    ref = user.collection('conversations').document('claim')
    row = {
        'id': ref.id,
        'source': 'external_integration',
        'status': 'processing',
        'data_protection_level': 'enhanced',
        **encode_fixture(user.id, [long_turn()]),
    }
    ref.set(row)
    before = ref.get()
    token = PROCESS_CONTEXT.set({'owner': 'worker', 'lease_until': time.time() + 120})
    try:
        assert claim_from_snapshot(client, user.id, ref.id, {**row, 'updated_at': before.update_time})
        assert ref.get().get('summary_processing_owner') == 'worker'
        check_speech(user, ref)
    finally:
        PROCESS_CONTEXT.reset(token)


def check_speech(user, ref):
    with patch.dict(os.environ, {'CONVERSATION_HEADROOM_WRITES': 'off', 'CONVERSATIONS_V3_MULTIPART_WRITES': 'off'}):
        assert transcript_multipart.is_multipart(ref.get().get('transcript_segments'))
        got = conversations_v3.decode_row(user.id, ref.get())
        assert got is not None
        assert got['transcript_segments'][0]['text'] == long_turn()['text']
        return got


def speech_source_probe(client, user):
    source_claim_probe(client, user, speech=True)


def source_claim_probe(client, user, speech=False):
    source = user.collection('conversations').document('recording')
    card = source.parent.document('derived')
    row = {
        'id': source.id,
        'status': 'completed',
        'recording': True,
        'v3_pending': True,
        'v3_pending_since': AT,
        'started_at': AT,
        'finished_at': AT + timedelta(seconds=1),
        'created_at': AT,
        'data_protection_level': 'enhanced',
        'claims': [],
        **encode_fixture(user.id, [{'id': 'line', 'text': 'Synthetic input', 'start': 0.0, 'end': 1.0}]),
    }
    if speech:
        row.update(encode_fixture(user.id, [long_turn()]))
        source.set(row)
    else:
        edge = max_seed_size(source, row)
        assert emulator_accepts(source, padded(row, source, edge - 512))
    before = source.get()
    recording: Any = conversations_v3.recording_input(user.id, before)
    assert recording is not None and recording['transcript_segments'][0]['text'] == (
        long_turn()['text'] if speech else 'Synthetic input'
    )
    token = conversations_v3_leases.acquire(user.id, 'builder', firestore_client=client)
    spans = [{'start': AT + timedelta(milliseconds=i), 'end': AT + timedelta(seconds=1)} for i in range(200)]
    derived = {
        'id': card.id,
        'v3_derived': True,
        'status': 'completed',
        'created_at': AT,
        'started_at': AT,
        'finished_at': AT + timedelta(seconds=1),
        'v3_recording_ids': [source.id],
        '_v3_claims': {source.id: spans},
    }
    conversations_v3.commit_projection(
        user.id, token, {source.id: recording}, {}, [derived], [], firestore_client=client
    )
    assert card.get().exists
    assert source.get().get('claims') == [{'conversation_id': card.id, **span} for span in spans]
    if speech:
        check_speech(user, source)
    else:
        check_metadata(user, source, before)


def speech_notes_probe(client, user):
    notes_probe(client, user, speech=True)


def notes_probe(client, user, speech=False):
    ref = user.collection('conversations').document('notes')
    row = {
        'status': 'completed',
        'v3_derived': True,
        'created_at': AT,
        'started_at': AT,
        'finished_at': AT,
        'data_protection_level': 'enhanced',
        **encode_fixture(user.id, []),
    }
    if speech:
        segments = [long_turn()]
        row.update(
            conversations.encode_conversation_for_write(
                user.id, {'transcript_segments': segments}, 'enhanced', allow_offload=False
            )
        )
        assert LIMIT - 32768 < estimate_firestore_document_bytes(row, ref.path) < LIMIT
        ref.set(row)
    else:
        ref.set(padded(row, ref, LIMIT - 4096))
    token = conversations_v3_leases.acquire(user.id, 'summary-' + ref.id, firestore_client=client)
    before = ref.get()
    overview = 'x' * (40000 if speech else 12000)
    assert conversations_v3_processing.store_summary(
        user.id,
        ref.id,
        token,
        before.update_time,
        {'title': 'Synthetic', 'overview': overview},
        AT,
        firestore_client=client,
    )
    if speech:
        assert transcript_multipart.is_multipart(ref.get().get('transcript_segments'))
    else:
        check_metadata(user, ref, before)
    assert ref.get().get('v3_created_pending')
    with patch.dict(
        os.environ, {'CONVERSATION_HEADROOM_WRITES': 'off', 'CONVERSATIONS_V3_MULTIPART_WRITES': 'off'}
    ), patch.object(created, 'trigger_external_integrations') as send, patch.object(created, 'enqueue'):
        assert asyncio.run(created.deliver(user.id)) == 1
        assert asyncio.run(created.deliver(user.id)) == 0
        send.assert_awaited_once()
        assert send.await_args is not None
        assert send.await_args.args[1].structured.overview == overview
        if speech:
            assert send.await_args.args[1].transcript_segments[0].text == long_turn()['text']
        assert send.await_args.kwargs['idempotency_key'] == created.idempotency_key(ref.id)
    assert not ref.get().get('v3_created_pending')


def lifecycle_probe(client, user):
    for mode in ('reprocess', 'finalize', 'create'):
        ref = user.collection('conversations').document(mode)
        row = {
            'id': ref.id,
            'source': 'external_integration',
            'status': 'completed' if mode == 'reprocess' else 'processing',
            'created_at': AT,
            'started_at': AT,
            'finished_at': AT + timedelta(seconds=1),
            'data_protection_level': 'enhanced',
            'transcript_segments': [long_turn()],
        }
        if mode != 'create':
            seed = conversations.encode_conversation_for_write(user.id, row, 'enhanced', allow_offload=False)
            assert LIMIT - 32768 < estimate_firestore_document_bytes(seed, ref.path) < LIMIT
            ref.set(seed)

        overview = 'x' * 40000
        row.update(status='completed', structured={'title': 'Synthetic notes', 'overview': overview})
        with (
            patch.object(transcript_pointer.config, 'write_admitted', return_value=False),
            patch.object(conversations, '_sync_conversation_search_index'),
            patch.object(conversations, 'stop_quiet_check_for_conversation'),
            patch.object(conversations.summary_delivery, 'emit_result'),
        ):
            if mode == 'reprocess':
                assert conversations.persist_processing_result_with_lifecycle(user.id, row)
            else:
                conversations.upsert_conversation_with_lifecycle(user.id, row)
        got = check_speech(user, ref)
        assert got['structured']['overview'] == overview


def oversized_turn_probe(client, user):
    ref = user.collection('conversations').document('single-turn')
    token = conversations_v3_leases.acquire(user.id, 'builder', firestore_client=client)
    row: dict[str, Any] = {
        'id': ref.id,
        'status': 'completed',
        'v3_derived': True,
        'created_at': AT,
        'started_at': AT,
        'finished_at': AT + timedelta(seconds=1),
        'data_protection_level': 'enhanced',
        'transcript_segments': [
            {
                'id': 'one-turn',
                'start': 0.0,
                'end': 1.0,
                'text': random.Random(2520).randbytes(470_000).hex(),
            }
        ],
    }
    conversations_v3.commit_projection(user.id, token, {}, {}, [row], [], firestore_client=client)
    with patch.dict(os.environ, {'CONVERSATION_HEADROOM_WRITES': 'off', 'CONVERSATIONS_V3_MULTIPART_WRITES': 'off'}):
        decoded = conversations_v3.decode_row(user.id, ref.get())
        assert decoded is not None
        assert len(decoded['transcript_segments']) == 1
        assert decoded['transcript_segments'][0]['text'] == row['transcript_segments'][0]['text']


def check_metadata(user, ref, before):
    with patch.dict(os.environ, {'CONVERSATION_HEADROOM_WRITES': 'off', 'CONVERSATION_BINARY_EXTENSIONS': ''}):
        row = conversations.prepare_conversation_for_read(ref.get().to_dict(), user.id)
        assert row is not None
        for key in ('synthetic_padding_a', 'synthetic_padding_b'):
            assert row[key] == before.get(key)


@pytest.mark.parametrize(
    'probe',
    [
        claim_probe,
        speech_claim_probe,
        integration_create_probe,
        source_claim_probe,
        speech_source_probe,
        notes_probe,
        speech_notes_probe,
        lifecycle_probe,
        oversized_turn_probe,
    ],
)
def test_headroom(probe, monkeypatch):
    if not os.getenv('FIRESTORE_EMULATOR_HOST', '').startswith('127.0.0.1:'):
        pytest.skip('loopback emulator required')
    client = firestore.Client(project='demo-headroom', credentials=AnonymousCredentials())
    user = client.collection('users').document(uuid4().hex)
    monkeypatch.setenv('CONVERSATIONS_V3_MULTIPART_WRITES', 'on')
    monkeypatch.setenv('CONVERSATIONS_V3_MULTIPART_WRITE_COHORT', 'all')
    monkeypatch.setenv('CONVERSATION_HEADROOM_WRITES', 'on')
    monkeypatch.delenv('CONVERSATION_BINARY_EXTENSIONS', raising=False)
    if probe in (claim_probe, source_claim_probe, notes_probe):
        monkeypatch.setenv('CONVERSATION_BINARY_EXTENSIONS', 'synthetic_padding_a,synthetic_padding_b')
    monkeypatch.setattr(conversations, 'db', client)
    monkeypatch.setattr(conversations_v3, 'get_firestore_client', lambda: client)
    monkeypatch.setattr(transcript_multipart, 'get_data_plane_firestore_client', lambda: client)
    monkeypatch.setattr(conversations, 'invalidate_people_stats_cache', lambda *_: None)
    monkeypatch.setattr(conversations, '_delete_conversation_search_index', lambda *_: None)
    try:
        probe(client, user)
        for ref in user.collection('conversations').list_documents():
            conversations.delete_conversation(user.id, ref.id)
            assert not ref.get().exists
            assert not list(ref.collection(transcript_multipart.COLLECTION).list_documents())
    finally:
        client.close()
