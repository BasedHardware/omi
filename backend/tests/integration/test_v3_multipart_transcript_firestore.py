"""Exercise transcript part publication against a loopback Firestore emulator."""

import os
import random
from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest
from google.api_core.exceptions import InvalidArgument
from google.auth.credentials import AnonymousCredentials
from google.cloud import firestore

from testing.pipeline_lab.v3.multipart import Operations, StaleTranscript, read_part, stage_speech
from testing.pipeline_lab.v3.multipart import _encode as encode_fixture  # pyright: ignore[reportPrivateUsage]
from utils.conversations.v3 import planner
from utils.firestore_document_size import estimate_firestore_document_bytes


@pytest.fixture
def store():
    if not os.getenv('FIRESTORE_EMULATOR_HOST', '').startswith('127.0.0.1:'):
        pytest.skip('requires a loopback Firestore emulator')

    client = firestore.Client(project='demo-v3-multipart', credentials=AnonymousCredentials())
    user = client.collection('synthetic_owners').document(uuid4().hex)
    card = user.collection('conversations').document('one-card')
    try:
        yield client, user, card
    finally:
        client.close()


@pytest.fixture
def measure_operations(store, monkeypatch):
    """Count requested document operations at the real Firestore RPC boundary."""
    client, _, _ = store
    api = client._firestore_api  # pyright: ignore[reportPrivateUsage]
    original_get, original_commit = api.batch_get_documents, api.commit
    reads, writes = 0, 0

    def get(*, request, **kwargs):
        nonlocal reads
        reads += len(request['documents'])
        return original_get(request=request, **kwargs)

    def commit(*, request, **kwargs):
        nonlocal writes
        writes += len(request['writes'])
        return original_commit(request=request, **kwargs)

    monkeypatch.setattr(api, 'batch_get_documents', get)
    monkeypatch.setattr(api, 'commit', commit)

    def measure(operation, *args, **kwargs):
        before = Operations(reads, writes)
        result = operation(*args, **kwargs)
        assert (result if isinstance(result, Operations) else result[1]) == Operations(
            reads - before.reads, writes - before.writes
        )
        return result

    return measure


def turn(start, *, noise_bytes=0):
    text = random.Random(start).randbytes(noise_bytes).hex() if noise_bytes else 'Synthetic speech'
    return {
        'id': f'turn-{start}',
        'start': start,
        'end': start + 1,
        'text': text,
        'provider_speaker': {
            'provider': 'synthetic',
            'unit': f'unit-{start}',
            'label': f'speaker-{start}',
            'timing_store': 'synthetic-batch',
        },
    }


def write(client, user, card, revision, turns, **options):
    claim = user.collection('claims').document(f'batch-{revision}')
    return firestore.transactional(stage_speech)(
        client.transaction(), card, claim, uid=user.id, expected_revision=revision, turns=turns, **options
    )


def page(client, user, card, revision, number):
    return firestore.transactional(read_part)(
        client.transaction(read_only=True), card, uid=user.id, expected_revision=revision, number=number
    )


def test_long_transcript_keeps_one_card_with_bounded_reads_and_writes(store, measure_operations):
    client, user, card = store
    card.set({'title': 'Synthetic card', **encode_fixture(user.id, [])})
    turns = [turn(start, noise_bytes=110_000) for start in (0, 100, 200, 300)]
    start = datetime(2026, 11, 29, tzinfo=timezone.utc)
    lines = [
        {
            'segment': segment,
            'start': start + timedelta(seconds=segment['start']),
            'end': start + timedelta(seconds=segment['end']),
        }
        for segment in turns
    ]
    baseline = planner._capped(lines, size_cap=True)  # pyright: ignore[reportPrivateUsage]
    assert list(map(len, baseline)) == [1, 1, 1, 1]
    whole = encode_fixture(user.id, turns)
    assert estimate_firestore_document_bytes(whole, card.path) > 1_048_576

    assert measure_operations(write, client, user, card, 0, []) == Operations(0, 0)
    assert measure_operations(write, client, user, card, 0, turns[:1]) == Operations(1, 2)
    assert measure_operations(write, client, user, card, 1, turns[1:2]) == Operations(1, 3)
    assert measure_operations(write, client, user, card, 2, turns[2:3]) == Operations(1, 3)
    assert measure_operations(write, client, user, card, 3, turns[3:]) == Operations(1, 3)
    assert list(user.collection('conversations').list_documents()) == [card]
    assert card.get().get('sealed_parts') == 3
    assert measure_operations(write, client, user, card, 4, []) == Operations(0, 0)

    combined = []
    for number in range(4):
        segments, operations = measure_operations(page, client, user, card, 4, number)
        assert operations == Operations(2 if number < 3 else 1, 0)
        combined.extend(segments)
    assert combined == [line['segment'] for window in baseline for line in window]
    expected_claims = [
        {'conversation_id': card.id, 'start': segment['start'], 'end': segment['end']} for segment in turns
    ]
    assert [snapshot.to_dict() for snapshot in user.collection('claims').stream()] == expected_claims


def test_late_insert_retries_atomically_and_keeps_other_parts(store, measure_operations):
    client, user, card = store
    head = [turn(0, noise_bytes=45_000), turn(20, noise_bytes=45_000)]
    tail = [turn(80, noise_bytes=90_000)]
    card.set({'title': 'Synthetic card', **encode_fixture(user.id, head)})
    assert write(client, user, card, 0, tail) == Operations(1, 3)
    card.update({'status': 'completed'})
    late = turn(10)
    claim = user.collection('claims').document('late')
    prior_claim = user.collection('claims').document('batch-0').get().to_dict()
    old_tail = card.get().get('transcript_segments')

    @firestore.transactional
    def insert(tx):
        assert stage_speech(
            tx, card, claim, uid=user.id, expected_revision=1, turns=[late], sealed_part=0
        ) == Operations(2, 3)
        # A second create with the same precondition forces commit to reject
        # the staged writes. The retry must still see the old revision.
        tx.create(claim, {'conversation_id': card.id})

    with pytest.raises(InvalidArgument, match='Cannot insert then insert'):
        insert(client.transaction(max_attempts=1))
    assert card.get().get('transcript_revision') == 1
    assert not claim.get().exists
    assert page(client, user, card, 1, 0)[0] == head

    assert measure_operations(
        firestore.transactional(stage_speech),
        client.transaction(),
        card,
        claim,
        uid=user.id,
        expected_revision=1,
        turns=[late],
        sealed_part=0,
    ) == Operations(2, 3)
    assert page(client, user, card, 2, 0)[0] == [head[0], late, head[1]]
    assert card.get().get('transcript_segments') == old_tail
    assert user.collection('claims').document('batch-0').get().to_dict() == prior_claim
    assert claim.get().to_dict() == {'conversation_id': card.id, 'start': 10, 'end': 11}
    with pytest.raises(StaleTranscript):
        page(client, user, card, 1, 0)


def test_oversized_atomic_turn_and_deleted_card_keep_claim_pending(store):
    client, user, card = store
    card.set(encode_fixture(user.id, []))
    with pytest.raises(ValueError, match='byte budget'):
        write(client, user, card, 0, [turn(0, noise_bytes=1_000)], part_bytes=1_000)
    assert 'transcript_revision' not in card.get().to_dict()
    assert not user.collection('claims').document('batch-0').get().exists
    card.update({'deleted': True})
    with pytest.raises(StaleTranscript):
        write(client, user, card, 0, [turn(0)])
    with pytest.raises(StaleTranscript):
        page(client, user, card, 0, 0)


def test_missing_part_fails_closed(store):
    client, user, card = store
    card.set({'sealed_parts': 1, **encode_fixture(user.id, [turn(45)])})
    with pytest.raises(StaleTranscript, match='sealed transcript data missing'):
        page(client, user, card, 0, 0)
