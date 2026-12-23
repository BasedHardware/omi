"""Exercise transcript part publication against a loopback Firestore emulator."""

import asyncio
import os
import random
from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest
from google.api_core.exceptions import Aborted, InvalidArgument, ServiceUnavailable
from google.auth.credentials import AnonymousCredentials
from google.cloud import firestore

from testing.pipeline_lab.v3.multipart import (
    Operations,
    StaleTranscript,
    read_part,
    stage_speech,
    sweep_deleted_parts,
)
from testing.pipeline_lab.v3.multipart import _encode as encode_fixture  # pyright: ignore[reportPrivateUsage]
from utils.conversations.v3 import planner
from utils.firestore_document_size import estimate_firestore_document_bytes


@pytest.fixture
def store(monkeypatch):
    if not os.getenv('FIRESTORE_EMULATOR_HOST', '').startswith('127.0.0.1:'):
        pytest.skip('requires a loopback Firestore emulator')

    monkeypatch.setenv('CONVERSATIONS_V3_MULTIPART_WRITE_COHORT', 'all')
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


def publish(client, user, card, claim, revision, turns, **options):
    return firestore.transactional(stage_speech)(
        client.transaction(), card, claim, uid=user.id, expected_revision=revision, turns=turns, **options
    )


def write(client, user, card, revision, turns, **options):
    claim = user.collection('claims').document(f'batch-{revision}')
    spans = [{'start': segment['start'], 'end': segment['end']} for segment in turns]
    return publish(client, user, card, claim, revision, turns, recording_id=claim.id, claim_spans=spans, **options)


def page(client, user, card, revision, number):
    return firestore.transactional(read_part)(
        client.transaction(read_only=True), card, uid=user.id, expected_revision=revision, number=number
    )


def test_multipart_publication_requires_enabled_writer_and_valid_cohort(monkeypatch):
    from config.conversations_v3 import multipart_transcript_write_enabled

    monkeypatch.setenv('CONVERSATIONS_V3_MULTIPART_WRITES', 'on')
    monkeypatch.delenv('CONVERSATIONS_V3_MULTIPART_WRITE_COHORT', raising=False)
    assert not multipart_transcript_write_enabled('synthetic-pilot')
    monkeypatch.setenv('CONVERSATIONS_V3_MULTIPART_WRITE_COHORT', 'uid:synthetic-pilot,bad')
    assert not multipart_transcript_write_enabled('synthetic-pilot')
    monkeypatch.setenv('CONVERSATIONS_V3_MULTIPART_WRITE_COHORT', 'uid:synthetic-pilot')
    assert multipart_transcript_write_enabled('synthetic-pilot')
    assert not multipart_transcript_write_enabled('synthetic-control')
    monkeypatch.setenv('CONVERSATIONS_V3_MULTIPART_WRITES', 'off')
    assert not multipart_transcript_write_enabled('synthetic-pilot')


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
    assert list(map(len, baseline)) == [2, 2]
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
        {
            'conversation_id': card.id,
            'recording_id': f'batch-{index}',
            'revision': index + 1,
            'spans': [{'start': segment['start'], 'end': segment['end']}],
        }
        for index, segment in enumerate(turns)
    ]
    observed_claims = [snapshot.to_dict() for snapshot in user.collection('claims').stream()]
    assert [
        {key: value for key, value in item.items() if key != 'turns_digest'} for item in observed_claims
    ] == expected_claims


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
    spans = [{'start': 10, 'end': 11}]

    @firestore.transactional
    def insert(tx):
        assert stage_speech(
            tx,
            card,
            claim,
            uid=user.id,
            expected_revision=1,
            turns=[late],
            recording_id='late-recording',
            claim_spans=spans,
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
        recording_id='late-recording',
        claim_spans=spans,
    ) == Operations(2, 3)
    assert page(client, user, card, 2, 0)[0] == [head[0], late, head[1]]
    assert card.get().get('transcript_segments') == old_tail
    assert user.collection('claims').document('batch-0').get().to_dict() == prior_claim
    assert {key: value for key, value in claim.get().to_dict().items() if key != 'turns_digest'} == {
        'conversation_id': card.id,
        'recording_id': 'late-recording',
        'revision': 2,
        'spans': spans,
    }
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


def test_late_recording_crosses_two_sealed_parts_and_tail_with_exact_claims(store, measure_operations, monkeypatch):
    client, user, card = store
    original = [turn(start, noise_bytes=90_000) for start in (0, 40, 80)]
    card.set(encode_fixture(user.id, []))
    for revision, segment in enumerate(original):
        write(client, user, card, revision, [segment])
    first_page, _ = page(client, user, card, 3, 0)
    assert first_page == original[:1]

    late = [turn(start) for start in (10, 50, 90)]
    started = datetime(2026, 11, 29, tzinfo=timezone.utc)

    def at(offset):
        return started + timedelta(seconds=offset)

    recording_id = 'overlapping-recording'
    window = {
        'lines': [
            {
                'conversation_id': recording_id,
                'start': at(segment['start']),
                'end': at(segment['end']),
                'segment': segment,
            }
            for segment in late
        ],
        'kind': 'conversation',
        'title': 'Synthetic conversation',
        'line': '',
        'finished': True,
    }
    planned = planner.build(user.id, window, {recording_id: {}}, allocated={recording_id: [(at(20), at(40))]})
    spans = planned['_v3_claims'][recording_id]
    assert spans == [{'start': at(10), 'end': at(20)}, {'start': at(40), 'end': at(91)}]

    claim = user.collection('claims').document('late')
    api = client._firestore_api  # pyright: ignore[reportPrivateUsage]
    original_commit = api.commit

    def lose_reply(*, request, **kwargs):
        original_commit(request=request, **kwargs)
        raise ServiceUnavailable('synthetic lost commit response')

    with monkeypatch.context() as scoped:
        scoped.setattr(api, 'commit', lose_reply)
        with pytest.raises(ServiceUnavailable, match='lost commit response'):
            publish(client, user, card, claim, 3, late, recording_id=recording_id, claim_spans=spans)

    assert measure_operations(
        publish, client, user, card, claim, 3, late, recording_id=recording_id, claim_spans=spans
    ) == Operations(2, 0)
    assert {key: value for key, value in claim.get().to_dict().items() if key != 'turns_digest'} == {
        'conversation_id': card.id,
        'recording_id': recording_id,
        'revision': 4,
        'spans': spans,
    }
    with pytest.raises(StaleTranscript):
        changed = [{**late[0], 'text': 'Different speech'}, *late[1:]]
        publish(client, user, card, claim, 3, changed, recording_id=recording_id, claim_spans=spans)
    with pytest.raises(StaleTranscript):
        page(client, user, card, 3, 1)
    for number in range(3):
        assert page(client, user, card, 4, number)[0] == [original[number], late[number]]


@pytest.mark.parametrize('publication_first', [True, False])
def test_erasure_fence_and_interrupted_sweep_include_unreferenced_parts(store, publication_first):
    client, user, card = store
    card.set(encode_fixture(user.id, [turn(0, noise_bytes=90_000)]))
    sweep = firestore.transactional(sweep_deleted_parts)
    parts = card.collection('transcript_parts')
    with pytest.raises(StaleTranscript, match='erasure fence'):
        sweep(client.transaction(), card, limit=1)

    if publication_first:
        write(client, user, card, 0, [turn(80, noise_bytes=90_000)])
    parts.document('unreferenced').set(encode_fixture(user.id, [turn(10)]))
    card.update({'deleted': True})
    with pytest.raises(StaleTranscript):
        write(client, user, card, 1 if publication_first else 0, [turn(100)])
    assert not sweep(client.transaction(), card, limit=1)
    assert not card.get().to_dict().get('parts_erased')
    if publication_first:
        assert not sweep(client.transaction(), card, limit=1)
    assert sweep(client.transaction(), card, limit=1)
    assert card.get().get('parts_erased')
    assert list(parts.stream()) == []
    assert sweep(client.transaction(), card, limit=1)


@pytest.mark.parametrize('fence', [None, 'source_changed', 'account_deletion', 'target_deleted', 'abort'])
def test_real_projection_fences_cover_part_and_claim_writes(store, monkeypatch, fence):
    from google.cloud.firestore_v1.transaction import Transaction

    from database import conversations_v3, conversations_v3_leases
    from database.account_deletion_marker import account_deletion_document
    from utils.conversations.v3 import Conflict

    client, owner, _ = store
    uid = owner.id
    coll = conversations_v3.user_conversations(client, uid)
    card, source = coll.document('real-projection-card'), coll.document('recording')
    part = card.collection('transcript_parts').document('0')
    started = datetime(2026, 11, 29, tzinfo=timezone.utc)
    claim_spans = [
        {'start': started + timedelta(seconds=10), 'end': started + timedelta(seconds=20)},
        {'start': started + timedelta(seconds=40), 'end': started + timedelta(seconds=91)},
    ]
    original_claim = {'conversation_id': 'other-card', 'start': started, 'end': started + timedelta(seconds=5)}
    source.set({'recording': True, 'status': 'completed', 'v3_pending': True, 'claims': [original_claim]})
    recording = conversations_v3.recording_input(uid, source.get())
    planned = {
        'id': card.id,
        'status': 'completed',
        'v3_derived': True,
        'created_at': started,
        'started_at': started,
        'finished_at': started + timedelta(seconds=91),
        'data_protection_level': 'enhanced',
        'transcript_segments': [turn(80)],
        'v3_recording_ids': [source.id],
        '_v3_claims': {source.id: claim_spans},
    }
    token = conversations_v3_leases.acquire(uid, 'builder', firestore_client=client)
    assert token

    original_set = Transaction.set
    staged = []

    def set_card_and_part(tx, ref, data, *args, **kwargs):
        if ref.path != card.path:
            return original_set(tx, ref, data, *args, **kwargs)
        # Lab adapter for the proposed commit hook. No serving call site uses this.
        tx.create(part, encode_fixture(uid, [turn(0)]))
        staged.append(ref.id)
        original_set(tx, ref, {**data, 'sealed_parts': 1, 'transcript_revision': 1}, *args, **kwargs)
        if fence == 'abort':
            raise RuntimeError('synthetic abort after staging')

    monkeypatch.setattr(Transaction, 'set', set_card_and_part)
    if fence == 'source_changed':
        source.update({'deleted': True})
    elif fence == 'account_deletion':
        account_deletion_document(uid, firestore_client=client).set({'wipe_status': 'queued'})
    elif fence == 'target_deleted':
        # A fresh plan loses to a tombstone created before the transaction.
        coll.parent.collection('deleted_conversations').document(card.id).set({'deleted': True})

    def commit():
        return conversations_v3.commit_projection(
            uid, token, {source.id: recording}, {}, [planned], [], firestore_client=client
        )

    if fence is None:
        assert commit() == set()
        assert staged == [card.id]
        assert part.get().exists and card.get().get('transcript_revision') == 1
        assert source.get().get('claims') == [
            original_claim,
            *[{'conversation_id': card.id, **span} for span in claim_spans],
        ]
    elif fence == 'abort':
        with pytest.raises(RuntimeError, match='abort after staging'):
            commit()
        assert staged == [card.id]
        assert not part.get().exists and not card.get().exists
        assert source.get().get('claims') == [original_claim]
    else:
        with pytest.raises(Conflict, match=fence):
            commit()
        assert staged == []
        assert not part.get().exists
        assert source.get().get('claims') == [original_claim]


def test_serving_decoder_reads_complete_manifest_with_writer_off(store, monkeypatch):
    from database import conversations, transcript_multipart, transcript_pointer

    client, synthetic, _ = store
    owner = client.collection('users').document(synthetic.id)
    card = owner.collection('conversations').document('multipart-serving')
    collection = card.collection(transcript_multipart.COLLECTION)
    first, second, tail = turn(0), turn(10), turn(30)
    # Providers can reuse an ID. Independent part decoding keeps each sidecar attached to its own turn.
    second['id'] = first['id']

    def write_part(segment):
        blob = encode_fixture(owner.id, [segment])['transcript_segments']
        key = transcript_multipart.part_id(blob)
        collection.document(key).set({'blob': blob})
        return key

    first_id, second_id = write_part(first), write_part(second)
    manifest = {
        'format': transcript_multipart.FORMAT,
        'conversation_id': card.id,
        'parts': [first_id, second_id],
        'tail': encode_fixture(owner.id, [tail])['transcript_segments'],
    }
    monkeypatch.setattr(transcript_multipart, 'get_data_plane_firestore_client', lambda: client)
    monkeypatch.setattr(transcript_pointer.config, 'read_enabled', lambda: False)
    try:
        assert conversations.decode_transcript_segments_verified(owner.id, manifest, True) == [first, second, tail]

        replacement = {**first, 'text': 'Late corrected turn'}
        replacement_id = write_part(replacement)
        current = {**manifest, 'parts': [replacement_id, second_id]}
        assert conversations.decode_transcript_segments_verified(owner.id, current, True) == [
            replacement,
            second,
            tail,
        ]
        assert conversations.decode_transcript_segments_verified(owner.id, manifest, True) == [first, second, tail]

        collection.document(second_id).delete()
        transcript_pointer.clear_memo()
        with pytest.raises(transcript_pointer.TranscriptPointerFetchError):
            conversations.decode_transcript_segments_verified(owner.id, current, True)
    finally:
        transcript_pointer.clear_memo()


@pytest.mark.parametrize('second_batch', [False, True])
def test_serving_projection_publishes_parts_and_claims_together(store, monkeypatch, second_batch):
    from database import (
        conversations,
        conversations_v3,
        conversations_v3_leases,
        transcript_multipart,
        transcript_part_retirement,
        transcript_pointer,
    )
    from utils.conversations.v3 import Conflict

    client, synthetic, _ = store
    uid = synthetic.id
    coll = conversations_v3.user_conversations(client, uid)
    source = coll.document('oversized-recording')
    card = coll.document('oversized-conversation')
    transcript = [turn(start, noise_bytes=220_000) for start in (0, 100, 200, 300)]
    source.set({'status': 'completed', 'recording': True, 'v3_pending': True})
    recording = conversations_v3.recording_input(uid, source.get())
    started = datetime(2026, 11, 29, tzinfo=timezone.utc)
    claims = [
        {'start': started, 'end': started + timedelta(seconds=101)},
        {'start': started + timedelta(seconds=200), 'end': started + timedelta(seconds=301)},
    ]
    row = {
        'id': card.id,
        'status': 'completed',
        'v3_derived': True,
        'created_at': started,
        'started_at': started,
        'finished_at': claims[-1]['end'],
        'data_protection_level': 'enhanced',
        'transcript_segments': transcript,
        'v3_recording_ids': [source.id],
        '_v3_claims': {source.id: claims},
    }
    token = conversations_v3_leases.acquire(uid, 'builder', firestore_client=client)
    assert token
    monkeypatch.setenv('CONVERSATIONS_V3_MULTIPART_WRITES', 'on')
    monkeypatch.setattr(transcript_multipart, 'get_data_plane_firestore_client', lambda: client)

    rows = [row]
    if second_batch:
        monkeypatch.setattr(conversations_v3, 'BATCH_ROW_BYTES', 1)
        rows.append(
            {
                **row,
                'id': 'another-conversation',
                'transcript_segments': [turn(500)],
                'v3_recording_ids': [],
                '_v3_claims': {},
            }
        )
    assert (
        conversations_v3.commit_projection(uid, token, {source.id: recording}, {}, rows, [], firestore_client=client)
        == set()
    )
    if second_batch:
        assert coll.document('another-conversation').get().exists
    raw = card.get().to_dict()
    manifest = transcript_multipart.Manifest.parse(raw['transcript_segments'])
    assert len(manifest.parts) == 3
    assert sorted(part.id for part in card.collection(transcript_multipart.COLLECTION).list_documents()) == sorted(
        manifest.parts
    )
    assert source.get().get('claims') == [{'conversation_id': card.id, **span} for span in claims]
    assert source.get().get('v3_pending') is False

    prior = conversations_v3.decode_row(uid, card.get())
    late = turn(10)
    late_transcript = [transcript[0], late, *transcript[1:]]
    late_with_link = {**late, 'recurring_voice_id': 'synthetic-revocable-link'}
    assert (
        conversations_v3.commit_projection(
            uid,
            token,
            {source.id: conversations_v3.recording_input(uid, source.get())},
            {card.id: prior},
            [{**row, 'transcript_segments': [transcript[0], late_with_link, *transcript[1:]]}],
            [],
            firestore_client=client,
        )
        == set()
    )
    changed = card.get().get('transcript_segments')
    assert changed['parts'][1:] == list(manifest.parts[1:])
    assert changed['parts'][0] != manifest.parts[0]
    part_documents = card.collection(transcript_multipart.COLLECTION)
    retirement = part_documents.document(transcript_part_retirement.MARKER_ID).get().to_dict()
    assert retirement is not None
    assert set(retirement['parts']) == {manifest.parts[0]}
    assert retirement[transcript_part_retirement.DUE_FIELD] == retirement['parts'][manifest.parts[0]]
    assert len(list(part_documents.list_documents())) == 5
    assert card.get().get(transcript_part_retirement.TRACKED_FIELD) == transcript_part_retirement.live_fingerprint(
        frozenset(changed['parts'])
    )
    assert source.get().get('claims') == [{'conversation_id': card.id, **span} for span in claims]

    monkeypatch.setenv('CONVERSATIONS_V3_MULTIPART_WRITES', 'off')
    try:
        decoded = conversations.decode_transcript_segments_verified(uid, raw['transcript_segments'], True)
        for actual, expected in zip(decoded, transcript, strict=True):
            assert {field: actual[field] for field in expected} == expected
        latest = conversations.decode_transcript_segments_verified(uid, changed, True)
        assert all('recurring_voice_id' not in segment for segment in latest)
        for actual, expected in zip(latest, late_transcript, strict=True):
            assert {field: actual[field] for field in expected} == expected
        decoded_row = conversations_v3.decode_row(uid, card.get())
        assert (
            conversations_v3.commit_projection(
                uid,
                token,
                {source.id: conversations_v3.recording_input(uid, source.get())},
                {card.id: decoded_row},
                [{**row, 'title': 'Metadata edit', 'transcript_segments': decoded_row['transcript_segments']}],
                [],
                firestore_client=client,
            )
            == set()
        )
        assert card.get().get('transcript_segments') == changed
        assert card.get().get('title') == 'Metadata edit'

        monkeypatch.setenv('CONVERSATIONS_V3_MULTIPART_WRITES', 'on')
        edits = [{**late_transcript[0], 'person_id': 'synthetic-speaker'}, *late_transcript[1:]]
        assert conversations.update_conversation_segments(
            uid,
            card.id,
            edits,
            segment_update_fields=('person_id',),
            firestore_client=client,
        )
        updated = card.get().get('transcript_segments')
        assert transcript_multipart.is_multipart(updated)
        assert updated['parts'][0] != changed['parts'][0]
        assert updated['parts'][1:] == changed['parts'][1:]
        queue = part_documents.document(transcript_part_retirement.MARKER_ID).get().to_dict()
        assert queue is not None
        assert set(queue['parts']) == {manifest.parts[0], changed['parts'][0]}
        decoded = conversations.decode_transcript_segments_verified(uid, updated, True)
        assert decoded[0]['person_id'] == 'synthetic-speaker'
        assert source.get().get('claims') == [{'conversation_id': card.id, **span} for span in claims]
        source.update({'v3_pending': True})
        observed = card.get()
        with pytest.raises(Conflict, match='v3_multipart_budget'):
            conversations_v3.commit_projection(
                uid,
                token,
                {source.id: conversations_v3.recording_input(uid, source.get())},
                {card.id: conversations_v3.decode_row(uid, observed)},
                [
                    {
                        **row,
                        'backfilled': True,
                        'v3_backfill_run': 'synthetic-undo-lineage',
                        'transcript_segments': edits,
                    }
                ],
                [],
                firestore_client=client,
            )
        assert card.get().update_time == observed.update_time
        assert source.get().get('v3_pending') is True
    finally:
        transcript_pointer.clear_memo()


def test_multipart_standard_storage_survives_protection_migration_and_final_pass(
    store, monkeypatch, measure_operations
):
    from database import conversations, conversations_v3, conversations_v3_leases, transcript_multipart
    from database import owner_identity_availability, speaker_assignment_effects, speaker_resolution_updates
    from database import transcript_part_retirement
    from database import transcript_pointer
    from models.transcript_segment import TranscriptSegment
    from utils.other.list_budget import ListReadBudget, ListReadBudgetExhausted

    client, synthetic, _ = store
    uid = synthetic.id
    card = conversations_v3.user_conversations(client, uid).document('multipart-final-pass')
    segments = [
        TranscriptSegment(
            id=f'turn-{start}',
            start=start,
            end=start + 1,
            text=turn(start, noise_bytes=220_000)['text'],
            is_user=False,
        )
        for start in range(0, 110, 10)
    ]
    started = datetime(2026, 11, 29, tzinfo=timezone.utc)
    row = {
        'id': card.id,
        'status': 'completed',
        'v3_derived': True,
        'created_at': started,
        'started_at': started,
        'finished_at': started + timedelta(seconds=101),
        'data_protection_level': 'standard',
        'transcript_segments': [segment.model_dump() for segment in segments],
        'v3_recording_ids': [],
        '_v3_claims': {},
    }
    token = conversations_v3_leases.acquire(uid, 'builder', firestore_client=client)
    assert token
    monkeypatch.setenv('CONVERSATIONS_V3_MULTIPART_WRITES', 'on')
    monkeypatch.setattr(transcript_multipart, 'get_data_plane_firestore_client', lambda: client)
    monkeypatch.setattr(conversations, 'db', client)
    monkeypatch.setattr(conversations, 'authoritative_for', lambda _uid: True)
    monkeypatch.setattr(conversations, 'invalidate_people_stats_cache', lambda _uid: None)
    assert conversations_v3.commit_projection(uid, token, {}, {}, [row], [], firestore_client=client) == set()

    manifest = card.get().get('transcript_segments')
    parts = card.collection(transcript_multipart.COLLECTION)
    assert manifest['body_codec'] == transcript_multipart.ENCRYPTED_BODY_CODEC
    assert isinstance(manifest['tail'], bytes)
    assert len(manifest['parts']) == len(segments) - 1
    encrypted = [parts.document(key).get().get('blob') for key in manifest['parts']]
    assert all(isinstance(blob, bytes) for blob in encrypted)
    parsed = transcript_multipart.Manifest.parse(manifest)
    with monkeypatch.context() as moved:
        moved.setattr(transcript_multipart.Manifest, 'load_encoded', lambda *_a, **_kw: [*encrypted, parsed.tail])
        with pytest.raises(transcript_multipart.InvalidMultipartTranscript, match='decryption failed'):
            list(parsed.decode('wrong-owner'))
        moved_manifest = transcript_multipart.Manifest.parse({**manifest, 'conversation_id': 'wrong-card'})
        with pytest.raises(transcript_multipart.InvalidMultipartTranscript, match='decryption failed'):
            list(moved_manifest.decode(uid))
        illegal_body = encrypted[0][:-1] + bytes([encrypted[0][-1] ^ 1])
        moved.setattr(
            transcript_multipart.Manifest,
            'load_encoded',
            lambda *_a, **_kw: [illegal_body, *encrypted[1:], parsed.tail],
        )
        with pytest.raises(transcript_multipart.InvalidMultipartTranscript, match='decryption failed'):
            list(parsed.decode(uid))
    with pytest.raises(transcript_multipart.InvalidMultipartTranscript, match='body codec'):
        transcript_multipart.Manifest.parse({**manifest, 'body_codec': 'unsupported'})
    try:
        snapshot = card.get().to_dict()

        def read_with_budget(max_documents):
            budget = ListReadBudget(deadline_monotonic=float('inf'), max_documents=max_documents)
            return conversations.prepare_conversation_for_read(snapshot, uid, read_budget=budget), budget.docs_scanned

        def under_budget():
            with pytest.raises(ListReadBudgetExhausted, match='documents'):
                read_with_budget(len(manifest['parts']) - 1)
            return Operations(0, 0)

        assert measure_operations(under_budget) == Operations(0, 0)

        def exact_budget():
            readable, reads = read_with_budget(len(manifest['parts']))
            assert [s['id'] for s in readable['transcript_segments']] == [s.id for s in segments]
            return Operations(reads, 0)

        assert measure_operations(exact_budget) == Operations(len(manifest['parts']), 0)
        old_shape = {key: value for key, value in manifest.items() if key != 'body_codec'}
        card.update({'transcript_segments': old_shape})
        with pytest.raises(transcript_multipart.InvalidMultipartTranscript, match='protection cannot be verified'):
            conversations.migrate_conversations_level_batch(uid, [card.id], 'enhanced')
        assert card.get().get('data_protection_level') == 'standard'
        card.update({'transcript_segments': manifest})

        conversations.migrate_conversations_level_batch(uid, [card.id], 'enhanced')
        migrated = card.get()
        assert migrated.get('data_protection_level') == 'enhanced'
        assert migrated.get('transcript_segments') == manifest
        assert not parts.document(transcript_part_retirement.MARKER_ID).get().exists
        expected = conversations.firestore_revision_datetime(migrated.update_time)
        with monkeypatch.context() as slow:
            now = [0.0]
            original_get = firestore.DocumentReference.get

            def slow_parent(reference, *args, **kwargs):
                snapshot = original_get(reference, *args, **kwargs)
                if reference.path == card.path and kwargs.get('transaction') is not None:
                    now[0] += transcript_multipart.READ_ATTEMPT_SECONDS
                return snapshot

            def fail_child_read():
                pytest.fail('a slow transaction parent must consume the multipart read deadline')

            transcript_pointer.clear_memo()
            slow.setattr(transcript_multipart, 'monotonic', lambda: now[0])
            slow.setattr(transcript_multipart, 'get_data_plane_firestore_client', fail_child_read)
            slow.setattr(firestore.DocumentReference, 'get', slow_parent)
            with pytest.raises(transcript_pointer.MultipartPointerReadExpired):
                conversations.promote_final_pass_if_current(
                    uid, card.id, segments, expected_updated_at=expected, clock_offset=0, firestore_client=client
                )
        assert card.get().update_time == migrated.update_time

        full_rewrite = [
            segment.model_copy(update={'speaker_id': 7, 'speaker_label_source': 'auto'}) for segment in segments
        ]
        assert not conversations.promote_final_pass_if_current(
            uid, card.id, full_rewrite, expected_updated_at=expected, clock_offset=0, firestore_client=client
        )
        assert card.get().update_time == migrated.update_time
        assert not parts.document(transcript_part_retirement.MARKER_ID).get().exists

        proposed = [full_rewrite[0], *segments[1:]]
        monkeypatch.setenv('CONVERSATIONS_V3_MULTIPART_WRITES', 'off')
        assert not conversations.promote_final_pass_if_current(
            uid, card.id, proposed, expected_updated_at=expected, clock_offset=0, firestore_client=client
        )
        assert (
            conversations.update_conversation_segments(
                uid, card.id, [segment.model_dump() for segment in proposed], firestore_client=client
            )
            is False
        )
        assert card.get().update_time == migrated.update_time
        assert not parts.document(transcript_part_retirement.MARKER_ID).get().exists
        monkeypatch.setenv('CONVERSATIONS_V3_MULTIPART_WRITES', 'on')
        assert conversations.promote_final_pass_if_current(
            uid, card.id, proposed, expected_updated_at=expected, clock_offset=0, firestore_client=client
        )
        current = card.get()
        replacement = current.get('transcript_segments')
        marker = parts.document(transcript_part_retirement.MARKER_ID).get()
        assert marker.update_time == current.update_time
        assert set(marker.get('parts')) == {manifest['parts'][0]}
        assert replacement['parts'][1:] == manifest['parts'][1:]
        assert replacement['tail'] == manifest['tail']
        assert parts.document(replacement['parts'][0]).get().update_time == current.update_time
        decoded = conversations.decode_transcript_segments_verified(uid, replacement, True)
        assert [(s['id'], s['text'], s['speaker_id']) for s in decoded] == [
            (segment.id, segment.text, segment.speaker_id) for segment in proposed
        ]
        assert not conversations.promote_final_pass_if_current(
            uid, card.id, proposed, expected_updated_at=expected, clock_offset=0, firestore_client=client
        )
        assert card.get().update_time == current.update_time
        assert parts.document(transcript_part_retirement.MARKER_ID).get().update_time == marker.update_time

        monkeypatch.setattr(speaker_resolution_updates, 'get_firestore_client', lambda: client)
        monkeypatch.setattr(owner_identity_availability, 'observe_safely', lambda *_: None)
        edit = [decoded[0], {**decoded[1], 'speaker_id': 8}, *decoded[2:]]
        assert speaker_resolution_updates.persist_speaker_resolution_if_current(
            uid,
            {'id': card.id, 'transcript_segments': edit},
            expected_updated_at=conversations.firestore_revision_datetime(current.update_time),
        )
        repaired = card.get()
        after_repair = repaired.get('transcript_segments')
        marker = parts.document(transcript_part_retirement.MARKER_ID).get()
        assert marker.update_time == repaired.update_time
        assert set(marker.get('parts')) == set(manifest['parts'][:2])
        assert after_repair['parts'][0] == replacement['parts'][0]
        assert after_repair['parts'][1] != replacement['parts'][1]
        assert after_repair['parts'][2:] == replacement['parts'][2:]
        assert after_repair['tail'] == replacement['tail']
        assert conversations.decode_transcript_segments_verified(uid, after_repair, True)[1]['speaker_id'] == 8

        target = segments[2]
        assert (
            conversations.materialize_translation(
                uid, card.id, target.id, 'wrong source', 'fr', 'Translated synthetic speech', firestore_client=client
            )
            is None
        )
        assert card.get().update_time == repaired.update_time
        translated = conversations.materialize_translation(
            uid, card.id, target.id, target.text, 'fr', 'Translated synthetic speech', firestore_client=client
        )
        assert translated['translations'] == [{'lang': 'fr', 'text': 'Translated synthetic speech'}]
        localized = card.get()
        marker = parts.document(transcript_part_retirement.MARKER_ID).get()
        assert marker.update_time == localized.update_time
        manifest_after_translation = localized.get('transcript_segments')
        assert set(marker.get('parts')) == set(manifest['parts'][:3])
        assert manifest_after_translation['parts'][:2] == after_repair['parts'][:2]
        assert manifest_after_translation['parts'][3:] == after_repair['parts'][3:]
        assert manifest_after_translation['tail'] == after_repair['tail']

        person = card.parent.parent.collection('people').document('synthetic-speaker')
        person.set({'name': 'Synthetic speaker'})
        monkeypatch.setattr(speaker_assignment_effects, 'record_assignment_commit', lambda *_: None)
        _, resolved, _, _ = conversations.assign_conversation_speaker(
            uid,
            card.id,
            person_id=person.id,
            segment_ids=[segments[0].id],
            segment_only=True,
            use_for_speech_training=False,
            evidence_source='card',
            firestore_client=client,
        )
        assert resolved == [segments[0].id]
        assigned = card.get()
        assignment_receipt = conversations.decode_manual_speaker_assignments(
            uid, assigned.get('manual_speaker_assignments'), assigned.get('manual_speaker_assignments_compressed')
        )
        assert assignment_receipt['label_evidence'][person.id]['kinds'] == ['card_picks']
        assert assigned.get('transcript_segments')['parts'][1:] == manifest_after_translation['parts'][1:]
        assert parts.document(transcript_part_retirement.MARKER_ID).get().update_time == assigned.update_time
        speaker = person.get()
        assert speaker.update_time == assigned.update_time
        assert speaker.get('label_evidence')['card_picks'] == 1
    finally:
        transcript_pointer.clear_memo()


@pytest.mark.parametrize('legacy', [False, True])
def test_lifecycle_writers_preserve_or_commit_multipart_processing(store, monkeypatch, legacy):
    from inspect import unwrap

    from database import conversations, conversations_v3, conversations_v3_fence, conversations_v3_leases
    from database import transcript_multipart, transcript_part_retirement, transcript_pointer
    from database.account_deletion_marker import account_deletion_document

    client, synthetic, _ = store
    uid = synthetic.id
    user = client.collection('users').document(uid)
    card = user.collection('conversations').document('multipart-processing')
    summary = user.collection('conversation_v3_leases').document('summary-' + card.id)
    deletion = account_deletion_document(uid, firestore_client=client)
    turns = [turn(start, noise_bytes=220_000) for start in range(0, 100, 10)]
    now = datetime.now(timezone.utc)
    row = {
        'id': card.id,
        'status': 'completed',
        'v3_derived': True,
        'created_at': now,
        'started_at': now,
        'finished_at': now + timedelta(seconds=91),
        'data_protection_level': 'enhanced',
        'transcript_segments': turns,
        'v3_recording_ids': [],
        '_v3_claims': {},
    }
    token = conversations_v3_leases.acquire(uid, 'builder', firestore_client=client)
    assert token
    summary.set({'token': 'summary-proof', 'until': now + timedelta(minutes=3)})
    monkeypatch.setenv('CONVERSATIONS_V3_MULTIPART_WRITES', 'on')
    monkeypatch.setattr(transcript_multipart, 'get_data_plane_firestore_client', lambda: client)
    monkeypatch.setattr(conversations, 'db', client)
    monkeypatch.setattr(conversations, '_sync_conversation_search_index', lambda *_a: None)
    monkeypatch.setattr(conversations, 'invalidate_people_stats_cache', lambda _uid: None)
    monkeypatch.setattr(conversations, 'stop_quiet_check_for_conversation', lambda *_a, **_kw: None)
    assert conversations_v3.commit_projection(uid, token, {}, {}, [row], [], firestore_client=client) == set()
    manifest = card.get().get('transcript_segments')
    parts = card.collection(transcript_multipart.COLLECTION)
    marker = parts.document(transcript_part_retirement.MARKER_ID)
    fresh = conversations.decode_transcript_segments_verified(uid, manifest, True)

    def persist(title, segments=None, *, notes_only=False):
        payload = {'id': card.id, 'structured': {'title': 'Synthetic summary', 'overview': title}}
        if notes_only:
            payload['_notes_identity'] = {'frame_count': 2}
        if segments is not None:
            payload['transcript_segments'] = segments
        encoded = conversations.encode_conversation_for_write(uid, payload, 'enhanced', allow_offload=False)
        if legacy:
            unwrap(conversations.upsert_conversation_with_lifecycle)(uid, encoded)
            return True
        with conversations_v3_fence.writer(uid, card.id, 'summary-proof'):
            result = unwrap(conversations.persist_processing_result_with_lifecycle)(uid, encoded)
            if not result:
                assert conversations_v3_fence.persistence_declined().transient
            return result

    def refuse(title, segments):
        if legacy:
            with pytest.raises(transcript_multipart.InvalidMultipartTranscript):
                persist(title, segments)
        else:
            assert not persist(title, segments)

    try:
        monkeypatch.setenv('CONVERSATIONS_V3_MULTIPART_WRITES', 'off')
        assert persist('Metadata while writer is off')
        assert persist('Metadata with Notes identity while writer is off', notes_only=True)
        assert card.get().get('notes_screen_frame_count') == 2
        assert card.get().get('transcript_segments') == manifest
        assert persist('Unchanged speech while writer is off', fresh)
        stable = card.get()
        assert stable.get('transcript_segments') == manifest
        assert not marker.get().exists
        changed_speaker = [{**fresh[0], 'speaker_id': 8}, *fresh[1:]]
        refuse('Changed speech while writer is off', changed_speaker)
        assert card.get().update_time == stable.update_time
        assert not marker.get().exists

        monkeypatch.setenv('CONVERSATIONS_V3_MULTIPART_WRITES', 'on')
        deletion.set({'wipe_status': 'pending_deletion'})
        refuse('Cannot publish while account is deleting', changed_speaker)
        assert card.get().update_time == stable.update_time
        assert not marker.get().exists
        deletion.delete()

        card.update({'is_locked': True})
        locked = card.get()
        refuse('Cannot publish on a locked card', changed_speaker)
        assert card.get().update_time == locked.update_time
        assert not marker.get().exists
        card.update({'is_locked': False})

        baseline = card.get()
        refuse('Over budget', [{**segment, 'speaker_id': 9} for segment in fresh])
        assert card.get().update_time == baseline.update_time
        assert not marker.get().exists

        assert persist('One speaker changed', changed_speaker)
        committed = card.get()
        after = committed.get('transcript_segments')
        row = conversations.prepare_conversation_for_read(committed.to_dict(), uid)
        assert row['structured']['overview'] == 'One speaker changed'
        assert after['parts'][1:] == manifest['parts'][1:]
        assert after['tail'] == manifest['tail']
        assert after['parts'][0] != manifest['parts'][0]
        assert marker.get().update_time == committed.update_time
        assert set(marker.get().get('parts')) == {manifest['parts'][0]}
        assert conversations.decode_transcript_segments_verified(uid, after, True)[0]['speaker_id'] == 8

        card.update({'has_transcript_corrections': True})
        assert persist('Notes after a correction', fresh)
        assert card.get().get('transcript_segments') == after
        assert marker.get().update_time == committed.update_time
    finally:
        transcript_pointer.clear_memo()


def test_retirement_sweep_caps_deletes_and_preserves_live_or_renewed_parts(store, measure_operations):
    from database import transcript_multipart, transcript_part_retirement as retirement
    from database.account_deletion_marker import account_deletion_document

    client, synthetic, _ = store
    uid = synthetic.id
    card = client.collection('users').document(uid).collection('conversations').document('retirement')
    collection = card.collection(transcript_multipart.COLLECTION)
    marker = collection.document(retirement.MARKER_ID)
    deletion = account_deletion_document(uid, firestore_client=client)
    now = datetime.now(timezone.utc)
    old = now - retirement.GRACE - timedelta(minutes=1)
    live, renewed = 'f' * 64, 'e' * 64
    inactive = [f'{index:064x}' for index in range(retirement.MAX_PARTS_PER_MARKER + 2)]
    outbound = [*inactive, live, renewed]
    card.set(
        {
            retirement.TRACKED_FIELD: retirement.live_fingerprint(frozenset({live})),
            'transcript_segments': {
                'format': transcript_multipart.FORMAT,
                'conversation_id': card.id,
                'parts': [live],
                'tail': encode_fixture(uid, [turn(30)])['transcript_segments'],
            },
        }
    )
    for key in outbound:
        collection.document(key).set({'blob': b'synthetic'})
    marker.set({'parts': dict.fromkeys(outbound, old), retirement.DUE_FIELD: old})

    @firestore.transactional
    def retire_again(tx):
        retirement.plan_marker(tx, card, frozenset({renewed})).stage(tx)
        return Operations(1, 1)

    def sweep(expected_deleted, expected_writes):
        assert retirement.sweep_due_parts(now, firestore_client=client) == expected_deleted
        # The counter hooks BatchGet and Commit. Discovery is a separately bounded query.
        return Operations(4, expected_writes)

    try:
        measure_operations(retire_again, client.transaction())
        updated = marker.get().to_dict()
        assert updated is not None
        assert updated['parts'][renewed] > old
        assert updated[retirement.DUE_FIELD] == old

        @firestore.transactional
        def exceed_cap(tx):
            extra = frozenset(f'{number + 1000:064x}' for number in range(retirement.MAX_QUEUED_PARTS))
            retirement.plan_marker(tx, card, extra).stage(tx)

        with pytest.raises(transcript_multipart.InvalidMultipartTranscript, match='queue is full'):
            exceed_cap(client.transaction())
        assert marker.get().to_dict() == updated

        card.update({retirement.TRACKED_FIELD: retirement.live_fingerprint(frozenset())})
        measure_operations(sweep, 0, 0)
        card.update({retirement.TRACKED_FIELD: retirement.live_fingerprint(frozenset({live}))})

        deletion.set({'wipe_status': 'pending_deletion'})
        measure_operations(sweep, 0, 0)
        deletion.delete()

        measure_operations(sweep, retirement.MAX_PARTS_PER_MARKER, retirement.MAX_PARTS_PER_MARKER + 1)
        measure_operations(sweep, 2, 3)
        assert collection.document(live).get().exists
        assert collection.document(renewed).get().exists
        updated = marker.get().to_dict()
        assert updated is not None
        assert set(updated['parts']) == {renewed}

        exactly_full = inactive[: retirement.MAX_PARTS_PER_MARKER]
        for key in exactly_full:
            collection.document(key).set({'blob': b'synthetic'})
        marker.set({'parts': dict.fromkeys(exactly_full, old), retirement.DUE_FIELD: old})
        measure_operations(sweep, retirement.MAX_PARTS_PER_MARKER - 1, retirement.MAX_PARTS_PER_MARKER)
        assert set(marker.get().get('parts')) == {exactly_full[-1]}
        measure_operations(sweep, 1, 2)
        assert not marker.get().exists
    finally:
        deletion.delete()
        client.recursive_delete(card)


@pytest.mark.parametrize('commit_receipt', ['no_commit', 'unknown_commit', 'success'])
def test_retirement_sweep_resumes_across_clients_when_markers_share_a_due_time(
    store, measure_operations, monkeypatch, commit_receipt
):
    from database import transcript_multipart, transcript_part_retirement as retirement
    from database.account_deletion_marker import account_deletion_document

    client, synthetic, _ = store
    uid = synthetic.id
    conversations = client.collection('users').document(uid).collection('conversations')
    checkpoint = client.collection(retirement.CHECKPOINT_COLLECTION).document(retirement.CHECKPOINT_ID)
    stamp = datetime(2000, 1, 1, tzinfo=timezone.utc)
    now = stamp + retirement.GRACE
    key = '1' * 64
    cards = [conversations.document(f'page-{i:02}') for i in range(retirement.MAX_MARKERS_PER_SWEEP + 1)]
    for ref in cards:
        collection = ref.collection(transcript_multipart.COLLECTION)
        collection.document(retirement.MARKER_ID).set({'parts': {key: stamp}, retirement.DUE_FIELD: stamp})
        collection.document(key).set({'blob': b'synthetic'})
    # The first page has no parents. It must advance without deleting anything.
    healthy = cards[-1]
    healthy.set({retirement.TRACKED_FIELD: retirement.live_fingerprint(frozenset())})
    marker = healthy.collection(transcript_multipart.COLLECTION).document(retirement.MARKER_ID)
    child = marker.parent.document(key)
    deletion = account_deletion_document(uid, firestore_client=client)

    def sweep(expected):
        assert retirement.sweep_due_parts(now, firestore_client=client) == 0
        return expected

    try:
        checkpoint.set({'due_at': stamp, 'sealed_ref': 'invalid'})
        measure_operations(sweep, Operations(1, 1))
        assert checkpoint.get().to_dict() == {}
        # A transaction with a rejected or unacknowledged checkpoint commit
        # never starts marker transactions, even when the commit did land.
        if commit_receipt != 'success':
            api = client._firestore_api  # pyright: ignore[reportPrivateUsage]
            commit = api.commit

            def lose_checkpoint_receipt(*, request, **kwargs):
                if any(write.update.name.endswith(checkpoint.path) for write in request['writes']):
                    if commit_receipt == 'no_commit':
                        raise Aborted('synthetic discovery contention')
                    commit(request=request, **kwargs)
                    raise ServiceUnavailable('synthetic discovery commit loss')
                return commit(request=request, **kwargs)

            with monkeypatch.context() as isolated:
                isolated.setattr(api, 'commit', lose_checkpoint_receipt)
                original_marker = retirement._sweep_marker  # pyright: ignore[reportPrivateUsage]
                attempted = []
                isolated.setattr(
                    retirement, '_sweep_marker', lambda *args: attempted.append(args) or original_marker(*args)
                )
                assert retirement.sweep_due_parts(now, firestore_client=client) == 0
                assert attempted == []
            assert bool(checkpoint.get().to_dict()) == (commit_receipt == 'unknown_commit')

        if not checkpoint.get().to_dict():
            measure_operations(sweep, Operations(1 + 3 * retirement.MAX_MARKERS_PER_SWEEP, 1))
        saved = checkpoint.get().to_dict()
        assert set(saved) == {'due_at', 'sealed_ref'}
        assert saved['due_at'] == stamp
        assert uid not in saved['sealed_ref'] and 'page-' not in saved['sealed_ref']
        assert child.get().exists

        # A different client takes the page after the durable checkpoint.
        other = firestore.Client(project=client.project, credentials=AnonymousCredentials())
        try:
            deletion.set({'wipe_status': 'pending_deletion'})
            assert retirement.sweep_due_parts(now, firestore_client=other) == 0
            assert checkpoint.get().to_dict() == {}
            assert child.get().exists
            deletion.delete()
            measure_operations(sweep, Operations(1 + 3 * retirement.MAX_MARKERS_PER_SWEEP, 1))
            assert retirement.sweep_due_parts(now, firestore_client=other) == 1
        finally:
            other.close()

        assert checkpoint.get().to_dict() == {}
        assert not marker.get().exists and not child.get().exists
        measure_operations(sweep, Operations(1 + 3 * retirement.MAX_MARKERS_PER_SWEEP, 1))
        measure_operations(sweep, Operations(1, 1))  # Empty next page clears a nonempty checkpoint.
        assert checkpoint.get().to_dict() == {}
        # A page with no due documents also causes no empty checkpoint write.
        assert measure_operations(
            lambda: Operations(1, retirement.sweep_due_parts(stamp, firestore_client=client))
        ) == Operations(1, 0)
    finally:
        checkpoint.delete()
        deletion.delete()
        for ref in cards:
            collection = ref.collection(transcript_multipart.COLLECTION)
            collection.document(key).delete()
            collection.document(retirement.MARKER_ID).delete()
            ref.delete()


def test_inline_evidence_overflow_selects_parts(store):
    from database import transcript_multipart
    from database.conversations_v3_row_codec import CHECKED_ENCODING
    from utils.conversations.v3 import size_check

    _, owner, card = store
    row = {
        'id': card.id,
        'data_protection_level': 'enhanced',
        'transcript_segments': [turn(offset) for offset in range(300)],
    }
    over, hard = size_check.check(owner.id, [row], {}, multipart=True)
    assert not over and not hard
    encoded = row[CHECKED_ENCODING]
    assert len(encoded['transcript_segments']) < transcript_multipart.INLINE_TARGET
    assert transcript_multipart.prepare_write(owner.id, row, {}, encoded)['writes']


def test_post_root_account_erasure_removes_orphan_parts(store, monkeypatch):
    from database import transcript_multipart, transcript_part_retirement, user_data_deletion
    from database._client import delete_collection_recursive

    client, synthetic, _ = store
    uid = synthetic.id
    card = client.collection('users').document(uid).collection('conversations').document('missing-parent')
    collection = card.collection(transcript_multipart.COLLECTION)
    collection.document('former-version').set({'blob': encode_fixture(uid, [turn(0)])['transcript_segments']})
    collection.document(transcript_part_retirement.MARKER_ID).set({'parts': {}})
    assert not card.get().exists
    monkeypatch.setenv('SPEAKER_EVIDENCE_ERASURE_CHECK_ENABLED', 'off')

    user_data_deletion._sweep_speaker_evidence(  # pyright: ignore[reportPrivateUsage]
        uid, client, delete_collection_recursive
    )
    assert list(collection.list_documents()) == []


def test_background_load_defers_unmatched_multipart_parts(store, monkeypatch):
    from database import conversations_v3, conversations_v3_leases, transcript_multipart, transcript_pointer

    client, synthetic, _ = store
    uid = synthetic.id
    coll = conversations_v3.user_conversations(client, uid)
    card = coll.document('cold-multipart')
    at = datetime(2026, 11, 29, tzinfo=timezone.utc)
    heads, tail = [turn(offset) for offset in range(9)], turn(10)
    keys = []
    for head in heads:
        blob = encode_fixture(uid, [head])['transcript_segments']
        key = transcript_multipart.part_id(blob)
        card.collection(transcript_multipart.COLLECTION).document(key).set({'blob': blob})
        keys.append(key)
    card.set(
        {
            'v3_derived': True,
            'started_at': at,
            'finished_at': at + timedelta(seconds=11),
            'status': 'in_progress',
            'data_protection_level': 'enhanced',
            'transcript_segments_compressed': True,
            'transcript_segments': {
                'format': transcript_multipart.FORMAT,
                'conversation_id': card.id,
                'parts': keys,
                'tail': encode_fixture(uid, [tail])['transcript_segments'],
                'decoded_sizes': [4096] * (len(keys) + 1),
            },
        }
    )
    conversations_v3_leases.lease_ref(client, uid, 'builder').set({'open_id': card.id})
    monkeypatch.setenv('CONVERSATIONS_V3_MULTIPART_WRITES', 'on')
    monkeypatch.setattr(conversations_v3, 'account_deletion_blocks_user_work', lambda *_: False)
    monkeypatch.setattr(transcript_multipart, 'get_data_plane_firestore_client', lambda: client)
    original_get_all = client.get_all
    part_reads = []

    def track_get_all(references, *args, **kwargs):
        references = list(references)
        part_reads.extend(ref.path for ref in references if ref.parent.id == transcript_multipart.COLLECTION)
        return original_get_all(references, *args, **kwargs)

    monkeypatch.setattr(client, 'get_all', track_get_all)
    try:
        recordings, existing, _ = conversations_v3.load(uid, pending_limit=0, firestore_client=client)
        assert not recordings
        assert card.id in existing
        assert not part_reads
        conversations_v3.hydrate_multipart_candidates(uid, existing, [])
        newer = at + timedelta(hours=1)
        conversations_v3.hydrate_multipart_candidates(uid, existing, [{'lines': [{'start': newer, 'end': newer}]}])
        assert not part_reads

        conversations_v3.hydrate_multipart_candidates(uid, existing, [{'lines': [{'start': at, 'end': at}]}])
        assert len(part_reads) == len(keys)
        assert existing[card.id]['transcript_segments'] == [*heads, tail]
    finally:
        transcript_pointer.clear_memo()


def test_multipart_detail_cursor_tracks_transcript_and_skips_stale_children(store, measure_operations, monkeypatch):
    from fastapi import HTTPException

    from database import conversations, review_store, transcript_multipart, transcript_pointer
    from database.account_deletion_marker import account_deletion_document
    from routers import mcp as rest
    from utils.mcp_server.detail_cursors import encode_detail_cursor
    from utils.mcp_server.errors import ToolExecutionError
    from utils.mcp_server.handlers import conversations as detail
    from utils.mcp_server.handlers import transcripts as search

    client, synthetic, _ = store
    uid = synthetic.id
    owner = client.collection('users').document(uid)
    card = owner.collection('conversations').document('multipart-pages')
    legacy_overlay = owner.collection('transcript_corrections').document(card.id)
    account_marker = account_deletion_document(uid, firestore_client=client)
    children = card.collection(transcript_multipart.COLLECTION)
    monkeypatch.setattr(conversations, 'get_firestore_client', lambda: client)
    monkeypatch.setattr(transcript_multipart, 'get_data_plane_firestore_client', lambda: client)

    def part(segment):
        blob = encode_fixture(uid, [segment])['transcript_segments']
        key = transcript_multipart.part_id(blob)
        children.document(key).set({'blob': blob})
        return key

    options = {'conversation_id': card.id, 'max_segments': 1, 'format': 'segments'}

    def read(expected_reads, cursor=None, error=None, *, concurrent_writes=0):
        transcript_pointer.clear_memo()
        arguments = {**options, **({'cursor': cursor} if cursor is not None else {})}

        def operation():
            if error:
                with pytest.raises(ToolExecutionError, match=error):
                    detail.get_conversation_by_id(uid, arguments)
                return None, Operations(expected_reads, concurrent_writes)
            return detail.get_conversation_by_id(uid, arguments), Operations(expected_reads, concurrent_writes)

        return measure_operations(operation)[0]

    first, tail = turn(0), turn(30)
    key = part(first)
    manifest = {
        'format': transcript_multipart.FORMAT,
        'conversation_id': card.id,
        'parts': [key],
        'tail': encode_fixture(uid, [tail])['transcript_segments'],
    }
    now = datetime.now(timezone.utc)
    card.set(
        {
            'status': 'completed',
            'created_at': now,
            'started_at': now,
            'finished_at': now + timedelta(seconds=31),
            'data_protection_level': 'enhanced',
            'structured': {'title': 'Original title'},
            'transcript_segments': manifest,
            'transcript_segments_compressed': True,
        }
    )
    try:
        unavailable = 'Transcript revision is temporarily unavailable'
        get_all = client.get_all

        def delayed_stream(clock, *, after_parent):
            def get(references, **kwargs):
                is_parent = all(ref.parent == card.parent for ref in references)
                for snapshot in get_all(references, **kwargs):
                    if is_parent == after_parent:
                        clock[0] += 31.0
                        if not is_parent:
                            assert kwargs['retry'] is None
                            assert 0 < kwargs['timeout'] <= 30.0
                    yield snapshot

            return get

        for after_parent, expected_reads in ((True, 1), (False, 2)):
            with monkeypatch.context() as stage:
                clock = [100.0]
                stage.setattr(transcript_multipart, 'monotonic', lambda: clock[0])
                stage.setattr(client, 'get_all', delayed_stream(clock, after_parent=after_parent))
                read(expected_reads, error=unavailable)

        with monkeypatch.context() as stage:
            clock = [100.0]
            stage.setattr(transcript_multipart, 'monotonic', lambda: clock[0])
            read(4)
            deadline = transcript_multipart.ReadDeadline.start()
            clock[0] += 30.0

            def expired_memo():
                with transcript_multipart.use_read_deadline(deadline):
                    with pytest.raises(transcript_pointer.TranscriptPointerFetchError, match='deadline expired'):
                        transcript_pointer.resolve_pointer(uid, manifest)
                return Operations(0, 0)

            measure_operations(expired_memo)

        def after_child_fetch(change):
            def get(references, **kwargs):
                yield from get_all(references, **kwargs)
                if all(ref.parent == children for ref in references):
                    change()

            return get

        with monkeypatch.context() as stage:
            stage.setattr(client, 'get_all', after_child_fetch(lambda: card.update({'is_locked': True})))
            read(4, error='paid plan is required', concurrent_writes=1)
        card.update({'is_locked': False})

        with monkeypatch.context() as stage:
            stage.setattr(
                client, 'get_all', after_child_fetch(lambda: account_marker.set({'wipe_status': 'pending_deletion'}))
            )
            read(4, error='Conversation not found', concurrent_writes=1)
        account_marker.delete()

        page = read(4)
        cursor = page['next_cursor']
        assert cursor
        previous_revision = card.get().update_time
        card.update({'structured.title': 'Updated title', 'structured.overview': 'Updated notes'})
        assert card.get().update_time != previous_revision
        continued = read(4, cursor)
        assert [turn['id'] for turn in continued['conversation']['transcript_segments']] == [tail['id']]

        max_segments, max_chars = detail._conversation_fetch_bounds(options)
        filters = detail._detail_filters(options, card.id, max_segments, max_chars)
        old_cursor = encode_detail_cursor(
            uid=uid,
            filters=filters,
            position={'offset': 1, 'char_offset': 0},
            revision=previous_revision.isoformat(),
        )
        restart = 'Discard previous pages and restart'
        read(1, old_cursor, restart)

        key = part({**first, 'speaker_id': 77})
        manifest['parts'] = [key]
        card.update({'transcript_segments': manifest})
        read(1, cursor, restart)
        cursor = read(4)['next_cursor']
        assert cursor

        manifest['tail'] = encode_fixture(uid, [{**tail, 'text': 'Corrected tail'}])['transcript_segments']
        card.update({'transcript_segments': manifest})
        read(1, cursor, restart)
        cursor = read(4)['next_cursor']
        assert cursor

        correction = {
            'segment_id': tail['id'],
            'segment_index': 1,
            'start': tail['start'],
            'before': 'Corrected tail',
            'after': 'Overlay edit',
            'kind': 'transcript',
            'undone': False,
        }
        active_overlay = review_store.encode_doc(uid, {'source': [correction]})
        undone_overlay = review_store.encode_doc(uid, {'source': [{**correction, 'undone': True}]})
        card.update({'has_transcript_corrections': True, 'transcript_correction_overlay': active_overlay})
        read(1, cursor, restart)
        cursor = read(4)['next_cursor']
        assert read(4, cursor)['conversation']['transcript_segments'][0]['text'] == 'Overlay edit'
        card.update({'transcript_correction_overlay': undone_overlay})
        read(1, cursor, restart)

        legacy_overlay.set(active_overlay)
        card.update({'transcript_correction_overlay': firestore.DELETE_FIELD})
        cursor = read(5)['next_cursor']
        assert read(5, cursor)['conversation']['transcript_segments'][0]['text'] == 'Overlay edit'
        legacy_overlay.set(undone_overlay)
        read(2, cursor, restart)
        cursor = read(5)['next_cursor']
        assert read(5, cursor)['conversation']['transcript_segments'][0]['text'] == 'Corrected tail'
        assert card.get().get('transcript_segments') == manifest

        card.update({'has_transcript_corrections': firestore.DELETE_FIELD})
        cursor = read(4)['next_cursor']
        card.update({'is_locked': True})
        read(1, cursor, 'paid plan is required')
        card.update({'is_locked': False})
        children.document(key).delete()
        read(2, error=unavailable)
        read(2, cursor, unavailable)

        def unavailable_rest_detail():
            transcript_pointer.clear_memo()
            with pytest.raises(HTTPException, match=unavailable) as error:
                asyncio.run(rest.get_conversation_by_id(card.id, uid=uid))
            assert error.value.status_code == 503
            assert 'Retry-After' in (error.value.headers or {})
            return Operations(2, 0)

        def unavailable_search():
            transcript_pointer.clear_memo()
            with pytest.raises(ToolExecutionError, match=unavailable) as error:
                search.search_transcripts(uid, {'conversation_id': card.id, 'query': 'tail', 'timezone': 'UTC'})
            assert error.value.code == -32603
            return Operations(2, 0)

        measure_operations(unavailable_rest_detail)
        measure_operations(unavailable_search)

        card.update({'transcript_segments': {**manifest, 'parts': ['invalid']}})
        read(1, error=unavailable)
        card.update({'transcript_segments': encode_fixture(uid, [first, tail])['transcript_segments']})
        read(1, cursor, restart)
        assert read(1)['next_cursor']

        card.update({'deleted': True})
        read(1, cursor, 'Conversation not found')
    finally:
        transcript_pointer.clear_memo()
        legacy_overlay.delete()
        account_marker.delete()
        client.recursive_delete(card)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    'late_offsets,expire_handoff', [((), False), ((110,), False), ((110, 210), False), ((110,), True)]
)
async def test_cold_builder_replay_multipart_document_operations(store, monkeypatch, late_offsets, expire_handoff):
    """Count children fetched by a settled card's source replay and late arrivals."""
    from database import _client, conversations as codec, conversations_v3, transcript_multipart, transcript_pointer
    from tests.integration.test_conversations_v3_locked_closure_cost_firestore import one_pass
    from utils.mcp_server.errors import ToolExecutionError
    from utils.mcp_server.handlers.conversations import get_conversation_by_id

    _, synthetic, _ = store
    client = _client.get_firestore_client()
    started = datetime.now(timezone.utc) - timedelta(hours=1)
    turns = [turn(offset, noise_bytes=12_000) for offset in (0, 100, 200, 300)]
    monkeypatch.setenv('CONVERSATIONS_V3_SKIP_UNCHANGED_WRITES', 'on')
    monkeypatch.setenv('CONVERSATIONS_V3_TASKS_URL', 'https://tasks.example.test')
    monkeypatch.setenv('FIRST_WEEK_SUMMARY_GUARANTEE_ENABLED', 'false')
    monkeypatch.setattr(transcript_multipart, 'get_data_plane_firestore_client', lambda: client)
    # The same transcript must fit inline in the control arm.
    monkeypatch.setattr(transcript_multipart, 'INLINE_TARGET', 32 * 1024)
    monkeypatch.setattr(transcript_multipart, '_SEGMENTS_PER_PART', 1)
    requested_parts = []
    real_get_all = client.get_all

    def count_parts(references, *args, **kwargs):
        documents = list(references)
        requested_parts.extend(ref.id for ref in documents if ref.parent.id == transcript_multipart.COLLECTION)
        return real_get_all(documents, *args, **kwargs)

    monkeypatch.setattr(client, 'get_all', count_parts)

    async def replay(mode):
        monkeypatch.setenv('CONVERSATIONS_V3_MULTIPART_WRITES', mode)
        owner = client.collection('users').document(f'{synthetic.id}-{mode}')
        conversations = owner.collection('conversations')
        source = conversations.document('multipart-replay-recording')
        source.set(
            {
                'id': source.id,
                'started_at': started,
                'finished_at': started + timedelta(seconds=301),
                'created_at': started,
                'source': 'omi',
                'status': 'completed',
                'recording': True,
                'data_protection_level': 'enhanced',
                'transcript_segments': turns,
                'v3_pending': True,
                'v3_pending_since': started,
            }
        )
        try:
            first = await one_pass(client, owner, outline_every=None)
            cards = [doc for doc in conversations.stream() if doc.id != source.id]
            assert len(cards) == 1, first
            card = cards[0]
            stored = card.get('transcript_segments')
            assert transcript_multipart.is_multipart(stored) == (mode == 'on')
            claims = source.get().get('claims')
            assert claims
            assert source.get().get('v3_pending') is False
            paging = {'conversation_id': card.id, 'max_segments': 1}
            cursor = None
            if late_offsets:
                cursor = get_conversation_by_id(owner.id, paging)['next_cursor']
                assert cursor
            requested_parts.clear()
            transcript_pointer.clear_memo()
            pending = {'v3_pending': True, 'v3_pending_since': started}
            if late_offsets:
                pending['transcript_segments'] = sorted(
                    [*turns, *(turn(offset) for offset in late_offsets)], key=lambda segment: segment['start']
                )
            source.update(pending)
            if expire_handoff:
                hydrate = conversations_v3.hydrate_multipart_candidates
                clock = [100.0]

                def pause(*args, **kwargs):
                    clock[0] += 30.0
                    return hydrate(*args, **kwargs)

                with monkeypatch.context() as stage:
                    stage.setattr(transcript_multipart, 'monotonic', lambda: clock[0])
                    stage.setattr(conversations_v3, 'hydrate_multipart_candidates', pause)
                    with pytest.raises(transcript_multipart.MultipartReadExpired):
                        await one_pass(client, owner, outline_every=None)
                assert not requested_parts
                assert source.get().get('v3_pending') is True
                assert source.get().get('claims') == claims
                assert card.reference.get().update_time == card.update_time
                return None, ()

            result = await one_pass(client, owner, outline_every=None)
            child_reads = tuple(requested_parts)
            assert source.get().get('claims') == claims, result
            assert source.get().get('v3_pending') is False, result
            current = card.reference.get()
            if late_offsets:
                previous_parts = transcript_multipart.Manifest.parse(stored).parts
                assert child_reads == tuple(previous_parts[offset // 100] for offset in late_offsets), result
                current_parts = transcript_multipart.Manifest.parse(current.get('transcript_segments')).parts
                assert set(previous_parts) <= set(current_parts)
                assert len(current_parts) == len(previous_parts) + len(late_offsets)
                decoded = codec.decode_transcript_segments_verified(owner.id, current.get('transcript_segments'), True)
                assert [line['id'] for line in decoded] == [line['id'] for line in pending['transcript_segments']]
                with pytest.raises(ToolExecutionError, match='Discard previous pages and restart'):
                    get_conversation_by_id(owner.id, {**paging, 'cursor': cursor})
                assert get_conversation_by_id(owner.id, paging)['next_cursor']
            else:
                assert current.update_time == card.update_time, result
            return result, child_reads
        finally:
            transcript_pointer.clear_memo()
            client.recursive_delete(owner)

    multipart, multipart_children = await replay('on')
    if expire_handoff:
        return
    if late_offsets:
        return
    inline, inline_children = await replay('off')
    assert not inline_children
    assert not multipart_children, multipart
    assert multipart['reads'] == inline['reads']
    assert multipart['writes'] == inline['writes']
    print({'inline': inline, 'multipart': multipart, 'multipart_child_reads': len(multipart_children)})


@pytest.mark.parametrize(
    ('mode', 'block'),
    [
        ('standard', None),
        ('enhanced', None),
        ('standard', 'target_deleted'),
        ('standard', 'owner_changed'),
        ('standard', 'two_batches'),
        ('standard', 'partly_deleted'),
        ('standard', 'disabled'),
        ('standard', {'status': 'in_progress'}),
        ('standard', {'pre_pairing_quarantined': True}),
        ('standard', {'home_hidden_reason': 'pre_account_untrusted_capture'}),
        ('standard', {'v3_audio_purge_pending': True}),
        ('standard', {'record_audio_removal_pending': True}),
        ('standard', {'home_hidden': True}),
        ('standard', {'is_locked': True}),
        ('standard', {'visibility': 'public'}),
        ('standard', {'v3_backfill_run': 'later'}),
        ('enhanced', {'sync_content_revision': 2}),
    ],
)
def test_closed_pilot_publication_and_legacy_detail(store, monkeypatch, mode, block):
    from database._client import delete_collection_recursive
    from database import user_data_deletion
    from utils.conversations.v3 import Conflict
    from database import (
        conversations,
        conversations_v3,
        conversations_v3_leases,
        transcript_multipart,
        transcript_pointer,
    )
    from models.conversation import Conversation
    from utils.conversations.v3 import size_check

    client, synthetic, _ = store
    uid = synthetic.id
    coll = conversations_v3.user_conversations(client, uid)
    source, card = coll.document('closed-source'), coll.document('closed-card')
    started = datetime(2026, 11, 29, tzinfo=timezone.utc)
    times = {'started_at': started, 'finished_at': started + timedelta(seconds=192)}
    claims = [{'conversation_id': card.id, 'start': started, 'end': times['finished_at']}]
    prior = dict(
        times,
        id=card.id,
        created_at=started,
        status='completed',
        v3_derived=True,
        structured={},
        v3_recording_ids=[source.id],
        data_protection_level=mode,
        transcript_segments=[],
    )
    card.set(prior)
    source.set(dict(times, status='completed', recording=True, v3_pending=True, claims=claims))
    noise = 3500 if mode == 'standard' else 1750
    speech = [
        dict(id=str(i), start=i, end=i + 1, text=random.Random(i).randbytes(noise).hex(), is_user=False)
        for i in range(192)
    ]
    row = dict(prior, transcript_segments=speech, metadata='m' * (370 * 1024))
    existing = {card.id: conversations_v3.decode_row(uid, card.get())}
    recordings = {source.id: conversations_v3.recording_input(uid, source.get())}
    token = conversations_v3_leases.acquire(uid, 'builder', firestore_client=client)
    monkeypatch.setattr(transcript_multipart, 'get_data_plane_firestore_client', lambda: client)
    monkeypatch.setenv('CONVERSATIONS_V3_MULTIPART_WRITE_COHORT', f'uid:{uid}')
    monkeypatch.setenv('CONVERSATIONS_V3_MULTIPART_WRITES', 'closed')
    size_check.check(uid, [row], existing)
    assert transcript_multipart.DOCUMENT_OVERFLOW in row

    rows = [row]

    def commit():
        return conversations_v3.commit_projection(uid, token, recordings, existing, rows, [], firestore_client=client)

    if block:
        before = card.get().update_time
        conflict = None
        if isinstance(block, dict):
            conflict = 'source_changed'
            # Change the real source after planning, without refreshing the builder snapshot.
            source.update(block)
        elif block == 'two_batches':
            conflict = 'v3_multipart_budget'
            rows.append(dict(prior, id='second-card'))
            monkeypatch.setattr(conversations_v3, 'BATCH_ROW_BYTES', 1)
        elif block == 'target_deleted':
            conflict = 'target_deleted'
            coll.parent.collection('deleted_conversations').document(card.id).set({'deleted': True})
        elif block == 'owner_changed':
            row['_v3_claims'] = {source.id: [{'start': started, 'end': started + timedelta(seconds=20)}]}
        elif block == 'partly_deleted':
            source.update({'deleted_spans': [{'start': started, 'end': started + timedelta(seconds=20)}]})
            recordings[source.id] = conversations_v3.recording_input(uid, source.get())
        else:
            monkeypatch.setenv('CONVERSATIONS_V3_MULTIPART_WRITES', 'off')
        source_before = source.get().update_time
        with pytest.raises(Conflict if conflict else InvalidArgument, match=conflict or 'maximum allowed size'):
            commit()
        assert source.get().update_time == source_before
        assert card.get().update_time == before
        assert not coll.document('second-card').get().exists
        assert source.get().get('claims') == claims and source.get().get('v3_pending')
        assert list(card.collection(transcript_multipart.COLLECTION).stream()) == []
        return
    assert commit() == set()
    raw = card.get().to_dict()
    assert transcript_multipart.Manifest.parse(raw['transcript_segments']).parts
    assert source.get().get('claims') == claims
    assert source.get().get('v3_pending') is False
    changed = [{**speech[0], 'person_id': 'assigned'}, *speech[1:]]
    assert conversations.update_conversation_segments(
        uid, card.id, changed, segment_update_fields=('person_id',), firestore_client=client
    )
    monkeypatch.setenv('CONVERSATIONS_V3_MULTIPART_WRITES', 'off')
    transcript_pointer.clear_memo()
    detail = conversations.get_conversation(uid, card.id, firestore_client=client)
    assert detail is not None
    wire = Conversation(**detail).model_dump(mode='json')
    assert [segment['text'] for segment in wire['transcript_segments']] == [segment['text'] for segment in speech]
    assert wire['transcript_segments'][0]['person_id'] == 'assigned'
    assert 'transcript_parts_present' not in wire
    assert source.get().get('claims') == claims

    # Rootless erasure retries must cover both live and retired generations.
    parts = card.collection(transcript_multipart.COLLECTION)
    assert list(parts.list_documents())
    card.delete()
    user_data_deletion._sweep_speaker_evidence(  # pyright: ignore[reportPrivateUsage]
        uid, client, delete_collection_recursive
    )
    assert list(parts.list_documents()) == []
    assert source.get().exists
