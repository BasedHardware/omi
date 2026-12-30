"""Exercise the manual owner through real transactions with synthetic storage."""

from copy import deepcopy
import json
import os
from typing import Any

import pytest

from routers.listen import transcripts
from database import conversations as db
from utils.manual_speaker_assignments import acknowledged_teaching, apply_manual_assignments, teaching_segment_ids
from tests.unit.fixtures.strict_firestore_transaction import StrictFirestore

os.environ.setdefault('ENCRYPTION_SECRET', 'omi_ZwB2ZNqB2HHpMK6wStk7sTpavJiPTFg7gXUHnc4tFABPU6pZ2c2DKgehtfgi4RZv')


def _flush_processor(host) -> Any:
    from types import SimpleNamespace
    from routers.listen.transcripts import TranscriptProcessor

    host.limits = SimpleNamespace(max_segment_buffer_size=8, max_photo_buffer_size=8)
    host.translation_language = None
    return TranscriptProcessor(host)


@pytest.fixture
def world(monkeypatch):
    store = StrictFirestore()
    path = ('users', 'u', 'conversations', 'c')
    segments = [
        dict(
            id=f's{i}',
            speaker='SPEAKER_00',
            speaker_id=4,
            text='Synthetic speech',
            start=i,
            end=i + 1,
            is_user=i == 0,
            person_id=None if i == 0 else 'old',
        )
        for i in range(2)
    ]
    store.rows[path] = dict(
        id='c', status='in_progress', transcript_segments=segments, client_processing={'structure': {'title': 'old'}}
    )
    store.rows[('users', 'u', 'people', 'old')] = dict(
        speech_samples=['sample'],
        speaker_embedding=[1, 0],
        speech_sample_source=dict(conversation_id='c', segment_ids=['s1']),
    )
    store.rows[('users', 'u', 'people', 'new')] = dict(name='New')
    # Keep codec real; decode the returned persisted payload in assertions.
    monkeypatch.setattr(db, 'get_firestore_client', lambda: store)
    return store, path, segments


def read(world):
    store, path, _ = world
    raw = deepcopy(store.rows[path])
    raw['transcript_segments'] = db.decode_transcript_segments_verified(
        'u', raw['transcript_segments'], raw.get('transcript_segments_compressed', False)
    )
    raw['manual_speaker_assignments'] = db.decode_manual_speaker_assignments(
        'u', raw.get('manual_speaker_assignments'), bool(raw.get('manual_speaker_assignments_compressed'))
    )
    return raw


def test_selected_edit_survives_stale_snapshot_and_preserves_append(world):
    store, path, stale = world
    appended = dict(stale[1], id='later', start=2, end=3)
    store.rows[path]['transcript_segments'].append(appended)
    raw, ids, removed, _ = db.assign_conversation_speaker('u', 'c', person_id='new', segment_ids=['s1'])
    assert ids == ['s1'] and removed == ['sample']
    assert len(raw['transcript_segments']) == 3
    assert raw['manual_speaker_assignments']['segments']['s1']['person_id'] == 'new'
    assert 'origin' not in raw['manual_speaker_assignments']['segments']['s1']
    assert raw['manual_speaker_assignments']['generation'] == 1
    assert acknowledged_teaching(raw, 'new', ['s1'])
    assert not acknowledged_teaching(raw, 'new', ['s0'])
    db.update_conversation_segments('u', 'c', stale[:2], preserve_unseen=True)
    saved = read(world)
    assert [s['id'] for s in saved['transcript_segments']] == ['s0', 's1', 'later']
    assert saved['transcript_segments'][1]['person_id'] == 'new'
    assert saved['transcript_segments'][0]['is_user'] is True
    assert store.rows[('users', 'u', 'people', 'old')]['speaker_embedding'] is None
    assert store.rows[path]['client_processing'] is db.firestore.DELETE_FIELD


def test_whole_speaker_default_and_newer_selected_override(world):
    raw, *_ = db.assign_conversation_speaker('u', 'c', person_id='new', speaker_id=4)
    assert all(s['person_id'] == 'new' and not s['is_user'] for s in raw['transcript_segments'])
    assert not raw['manual_speaker_assignments'].get('segments')
    assert raw['manual_speaker_assignments']['speakers']['4']['person_id'] == 'new'
    assert acknowledged_teaching(raw, 'new', ['s0', 's1'])
    db.assign_conversation_speaker('u', 'c', is_user=True, segment_ids=['s0'])
    added = dict(world[2][0], id='future')
    db.update_conversation_segments('u', 'c', [*world[2], added])
    saved = read(world)
    assert saved['transcript_segments'][0]['is_user'] is True
    assert saved['transcript_segments'][1]['person_id'] == 'new'
    assert saved['transcript_segments'][2]['person_id'] == 'new'
    assert saved['manual_speaker_assignments']['generation'] == 2
    assert saved['manual_speaker_assignments']['segments']['s0']['is_user'] is True
    assert not acknowledged_teaching(saved, 'new', ['s0'])


@pytest.mark.parametrize(
    'selector,error',
    [
        ({'segment_index': -1}, LookupError),
        ({'segment_ids': ['s0', 'missing']}, ValueError),
        ({'segment_ids': ['#index:0']}, ValueError),
        ({'speaker_id': 9}, LookupError),
    ],
)
def test_invalid_selection_is_atomic(world, selector, error):
    before = deepcopy(world[0].rows)
    with pytest.raises(error):
        db.assign_conversation_speaker('u', 'c', person_id='new', **selector)
    assert world[0].rows == before


def test_legacy_completed_index_and_missing_person(world):
    world[0].rows[world[1]]['status'] = 'completed'
    world[0].rows[world[1]]['transcript_segments'][0].pop('id')
    raw, ids, _, before = db.assign_conversation_speaker('u', 'c', person_id='new', segment_ids=['#index:0'])
    assert before[0]['is_user'] and before[0]['id'] == ids[0]
    assert ids[0] and raw['transcript_segments'][0]['person_id'] == 'new'
    with pytest.raises(LookupError):
        db.assign_conversation_speaker('u', 'c', person_id='foreign', segment_index=0)
    world[0].rows[world[1]]['deleted'] = True
    with pytest.raises(LookupError):
        db.assign_conversation_speaker('u', 'c', person_id='new', segment_index=0)


def test_bridged_speaker_assignment_uses_donor_segment_ids(world):
    store, survivor_path, original = world
    donor_path = ('users', 'u', 'conversations', 'donor')
    store.rows[donor_path] = dict(
        id='donor',
        deleted=True,
        sync_merged_into='c',
        transcript_segments=[dict(original[1], speaker_id=4)],
    )
    store.rows[survivor_path]['transcript_segments'] = [
        dict(original[0], speaker_id=4),
        dict(original[1], speaker_id=12),
    ]

    raw, resolved, _, _ = db.assign_conversation_speaker('u', 'donor', person_id='new', speaker_id=4)

    assert raw['id'] == 'c'
    assert resolved == ['s1']
    assert raw['transcript_segments'][0]['person_id'] is None
    assert raw['transcript_segments'][1]['person_id'] == 'new'
    assert store.rows[donor_path]['deleted'] is True


def test_bridged_assignment_prefers_shipped_app_segment_ids_over_stale_speaker_number(world):
    store, survivor_path, original = world
    store.rows[('users', 'u', 'conversations', 'donor')] = dict(
        id='donor', deleted=True, sync_merged_into='c', transcript_segments=[dict(original[1], speaker_id=7)]
    )
    store.rows[survivor_path]['transcript_segments'] = [
        dict(original[0], speaker_id=4),
        dict(original[1], speaker_id=12),
    ]

    raw, resolved, _, _ = db.assign_conversation_speaker(
        'u', 'donor', person_id='new', speaker_id=4, segment_ids=['s1']
    )

    assert resolved == ['s1']
    assert raw['transcript_segments'][0]['person_id'] is None
    assert raw['transcript_segments'][1]['person_id'] == 'new'


def test_bridged_assignment_rejects_missing_or_deleted_survivor(world):
    store, survivor_path, original = world
    donor_path = ('users', 'u', 'conversations', 'donor')
    store.rows[donor_path] = dict(
        id='donor',
        deleted=True,
        sync_merged_into='c',
        transcript_segments=[dict(original[1], id='lost')],
    )
    with pytest.raises(ValueError, match='no longer'):
        db.assign_conversation_speaker('u', 'donor', person_id='new', speaker_id=4)
    store.rows[survivor_path]['deleted'] = True
    with pytest.raises(LookupError):
        db.assign_conversation_speaker('u', 'donor', person_id='new', speaker_id=4)


def test_silent_flush_retries_dirty_write_and_publishes_acknowledged_identity(world):
    import asyncio
    from types import SimpleNamespace
    from unittest.mock import AsyncMock
    from models.transcript_segment import TranscriptSegment
    from routers.listen import transcripts
    from unittest.mock import patch

    async def exercise():
        snapshot = dict(
            id='c',
            transcript_segments=[dict(segment, person_id=None) for segment in deepcopy(world[2])],
        )
        calls = []

        async def persist(fn, *args, **kwargs):
            calls.append(True)
            return False if len(calls) == 1 else args[2]

        processor = _flush_processor(
            SimpleNamespace(
                request=SimpleNamespace(uid='u'),
                state=SimpleNamespace(active=True, speaker_map_dirty=True),
                persistence=SimpleNamespace(call=persist),
                speakers=SimpleNamespace(
                    speaker_to_person={}, segment_assignments={'s1': 'new'}, segment_identity_status={}
                ),
            )
        )
        processor.cache = SimpleNamespace(
            get=AsyncMock(return_value=snapshot),
            protection_level='standard',
            update_segments=lambda conversation_id, segments: None,
        )
        processor._deliver_segments = AsyncMock()
        with patch.object(
            transcripts,
            'deserialize_conversation',
            lambda data: SimpleNamespace(
                id='c', transcript_segments=[TranscriptSegment(**s) for s in data['transcript_segments']]
            ),
        ):
            await processor.flush_speaker_assignments('c')
            assert processor.host.state.speaker_map_dirty
            assert processor._flush_failures == 1
            assert processor._flush_backoff_until > 0
            processor._deliver_segments.assert_not_awaited()
            await processor.flush_speaker_assignments('c')
        assert not processor.host.state.speaker_map_dirty
        delivered = processor._deliver_segments.call_args.args[0]
        assert any(item['id'] == 's1' and item['person_id'] == 'new' for item in delivered)
        assert len(delivered) < len(snapshot['transcript_segments']) + 1

    asyncio.run(exercise())


def test_interleaved_flush_retries_newer_speaker_decision(monkeypatch):
    import asyncio
    from types import SimpleNamespace
    from models.transcript_segment import SpeakerIdentityStatus, TranscriptSegment

    async def exercise():
        stored = [dict(id='s', speaker_id=1, text='Synthetic speech', start=0, end=6, is_user=False)]
        entered = asyncio.Event()
        release = asyncio.Event()
        writes = []

        async def load(_conversation_id, *, force_refresh=False):
            return {'id': 'c', 'transcript_segments': deepcopy(stored)}

        async def persist(_fn, _uid, _cid, segments, **_kwargs):
            writes.append(deepcopy(segments))
            if len(writes) == 1:
                entered.set()
                await release.wait()
            stored[:] = deepcopy(segments)
            return deepcopy(segments)

        state = SimpleNamespace(active=False, speaker_map_dirty=True, speaker_map_version=1)
        speakers = SimpleNamespace(
            speaker_to_person={1: ('user', 'User')},
            segment_assignments={},
            segment_identity_status={},
            voice_identity_status={1: SpeakerIdentityStatus.user},
        )
        host = SimpleNamespace(
            request=SimpleNamespace(uid='u'),
            state=state,
            speakers=speakers,
            persistence=SimpleNamespace(call=persist),
        )
        processor = _flush_processor(host)
        processor.cache = SimpleNamespace(
            get=load, protection_level='standard', update_segments=lambda conversation_id, segments: None
        )
        monkeypatch.setattr(
            transcripts,
            'deserialize_conversation',
            lambda data: SimpleNamespace(
                id='c', transcript_segments=[TranscriptSegment(**raw) for raw in data['transcript_segments']]
            ),
        )
        task = asyncio.create_task(processor.flush_speaker_assignments('c'))
        await entered.wait()
        speakers.speaker_to_person.clear()
        speakers.voice_identity_status[1] = SpeakerIdentityStatus.ambiguous
        state.speaker_map_version += 1
        state.speaker_map_dirty = True
        release.set()
        await task

        assert len(writes) == 2
        assert writes[0][0]['is_user'] is True
        assert writes[1][0]['is_user'] is False
        assert stored[0]['speaker_identity_status'] == 'ambiguous'
        assert state.speaker_map_dirty is False

    asyncio.run(exercise())


def test_silence_flush_payload_is_proportional_to_changed_identities():
    import asyncio
    from types import SimpleNamespace
    from unittest.mock import AsyncMock, patch
    from models.transcript_segment import TranscriptSegment
    from routers.listen import transcripts

    async def exercise():
        segments = [
            dict(
                id=f's{i}',
                speaker='SPEAKER_00',
                speaker_id=0,
                text='Synthetic speech',
                start=i,
                end=i + 1,
                is_user=False,
                person_id=None,
            )
            for i in range(500)
        ]
        raw = dict(id='c', transcript_segments=segments)

        async def persist(fn, *args, **kwargs):
            return args[2]

        processor = _flush_processor(
            SimpleNamespace(
                request=SimpleNamespace(uid='u'),
                state=SimpleNamespace(active=True, speaker_map_dirty=True),
                persistence=SimpleNamespace(call=persist),
                speakers=SimpleNamespace(
                    speaker_to_person={}, segment_assignments={'s7': 'new'}, segment_identity_status={}
                ),
            )
        )
        processor.cache = SimpleNamespace(
            get=AsyncMock(return_value=raw),
            protection_level='standard',
            update_segments=lambda conversation_id, segments: None,
        )
        processor._deliver_segments = AsyncMock()
        with patch.object(
            transcripts,
            'deserialize_conversation',
            lambda data: SimpleNamespace(
                id='c', transcript_segments=[TranscriptSegment(**s) for s in data['transcript_segments']]
            ),
        ):
            await processor.flush_speaker_assignments('c')
        delivered = processor._deliver_segments.call_args.args[0]
        assert len(delivered) <= 2
        assert any(item['id'] == 's7' and item['person_id'] == 'new' for item in delivered)

    asyncio.run(exercise())


def test_socket_cannot_teach_without_persisted_manual_receipt(world):
    import asyncio
    from types import SimpleNamespace
    from unittest.mock import AsyncMock
    from routers.listen.receiver import ListenReceiver

    async def exercise():
        receiver: Any = object.__new__(ListenReceiver)
        sent = []

        tasks = []

        def spawn(coro, **kwargs):
            tasks.append(asyncio.create_task(coro))

        receiver.host = SimpleNamespace(
            state=SimpleNamespace(current_conversation_id='c', speaker_map_dirty=False),
            speakers=SimpleNamespace(segment_assignments={}),
            transcripts=SimpleNamespace(cache=SimpleNamespace(get=AsyncMock(return_value=read(world)))),
            private_cloud_sync_enabled=True,
            send_speaker_sample_request=AsyncMock(side_effect=lambda **kwargs: sent.append(kwargs)),
            spawn=spawn,
        )
        payload = dict(person_id='new', segment_ids=['s1'])
        await receiver._handle_speaker_assigned(payload)
        assert not tasks
        raw, *_ = db.assign_conversation_speaker('u', 'c', person_id='new', segment_ids=['s1'])
        receiver.host.transcripts.cache.get.return_value = raw
        await receiver._handle_speaker_assigned(payload)
        await asyncio.gather(*tasks)
        assert sent == [dict(person_id='new', conv_id='c', segment_ids=['s1'])]
        assert receiver.host.state.speaker_map_dirty

    asyncio.run(exercise())


def test_legacy_wire_id_targets_the_same_stored_segment(world):
    from datetime import datetime, timezone
    from models.conversation import Conversation

    raw = world[0].rows[world[1]]
    raw['transcript_segments'][0].pop('id')
    wire = Conversation(
        id='c',
        created_at=datetime.now(timezone.utc),
        started_at=None,
        finished_at=None,
        structured={},
        transcript_segments=raw['transcript_segments'],
    )
    target = wire.transcript_segments[0].id
    saved, ids, *_ = db.assign_conversation_speaker('u', 'c', person_id='new', segment_ids=[target])
    assert ids == [target]
    assert saved['transcript_segments'][0]['id'] == target
    assert saved['transcript_segments'][0]['person_id'] == 'new'


def test_locked_conversation_and_all_selectors_invalidate_through_real_owner(world):
    store, path, _ = world
    store.rows[path]['is_locked'] = True
    with pytest.raises(PermissionError):
        db.assign_conversation_speaker('u', 'c', person_id='new', segment_ids=['s1'])
    store.rows[path]['is_locked'] = False
    selectors: tuple[dict[str, Any], ...] = (
        dict(segment_index=0),
        dict(segment_ids=['s1']),
        dict(speaker_id=4),
    )
    for kwargs in selectors:
        store.rows[path]['client_processing'] = {'structure': {'title': 'old'}}
        db.assign_conversation_speaker('u', 'c', person_id='new', **kwargs)
        assert store.rows[path]['client_processing'] is db.firestore.DELETE_FIELD


def test_apply_returns_input_when_receipt_has_no_decisions():
    segments = [{'id': 's0', 'person_id': None, 'speaker_id': 0}]
    assert apply_manual_assignments(segments, {}) is segments
    assert apply_manual_assignments(segments, {'generation': 1}) is segments


def test_apply_copies_only_segments_whose_identity_changes():
    labeled = {
        'id': 's0',
        'speaker_id': 0,
        'person_id': 'new',
        'is_user': False,
        'speaker_identity_status': 'not_user',
        'speaker_label_source': 'manual',
    }
    unlabeled = {'id': 's1', 'speaker_id': 0, 'person_id': None, 'is_user': False}
    receipt = {'speakers': {'0': {'generation': 1, 'person_id': 'new', 'is_user': False}}}
    result = apply_manual_assignments([labeled, unlabeled], receipt)
    assert result[0] is labeled
    assert result[1] is not unlabeled
    assert result[1]['person_id'] == 'new'


def test_whole_speaker_receipt_stays_constant_size_for_thousands_of_segments(world):
    store, path, _ = world
    store.rows[path]['transcript_segments'] = [
        dict(
            id=f's{i}',
            speaker='SPEAKER_00',
            speaker_id=4,
            text='Synthetic speech',
            start=i,
            end=i + 1,
            is_user=False,
            person_id=None,
        )
        for i in range(3000)
    ]
    raw, *_ = db.assign_conversation_speaker('u', 'c', person_id='new', speaker_id=4)
    receipt = raw['manual_speaker_assignments']
    blob = json.dumps(receipt, separators=(',', ':'))
    assert len(blob) < 256
    assert not receipt.get('segments')
    assert receipt['speakers']['4']['person_id'] == 'new'
    stored = store.rows[path]['manual_speaker_assignments']
    stored_size = len(stored) if isinstance(stored, (bytes, str)) else len(json.dumps(stored))
    assert stored_size < 2048


def test_enhanced_receipt_has_no_plaintext_person_id(world):
    # A distinctive id, not a three-letter one: the stored value is base64 ciphertext
    # and a short literal like "new" turns up in it by chance roughly once in a hundred
    # runs, which reddened main on 2026-10-20 (Backend unit shard 2/6).
    person_id = 'person-9a41c7d2-5f0b-4f43-9d27-1b2f6f4e8a11'
    store, path, _ = world
    store.rows[('users', 'u', 'people', person_id)] = dict(name='Ada')
    store.rows[path]['data_protection_level'] = 'enhanced'
    raw, *_ = db.assign_conversation_speaker('u', 'c', person_id=person_id, speaker_id=4)
    assert raw['manual_speaker_assignments']['speakers']['4']['person_id'] == person_id
    stored = store.rows[path]['manual_speaker_assignments']
    assert isinstance(stored, str)
    assert person_id not in stored
    assert 'person_id' not in stored
    decoded = read(world)
    assert decoded['manual_speaker_assignments']['speakers']['4']['person_id'] == person_id
    assert acknowledged_teaching(decoded, person_id, ['s0', 's1'])


def test_speaker_wide_teaching_candidates_are_longest_first_and_bounded():
    durations = [1.0, 9.0, 3.0, 7.0, 2.0, 4.0]
    segments: list[dict[str, Any]] = [
        dict(
            id=f's{i}',
            speaker='SPEAKER_00',
            speaker_id=4,
            text='Synthetic speech',
            start=0,
            end=duration,
            is_user=False,
            person_id='new',
        )
        for i, duration in enumerate(durations)
    ]
    resolved = [segment['id'] for segment in segments]
    assert resolved == [f's{i}' for i in range(6)]
    assert teaching_segment_ids(segments, resolved) == ['s1', 's3', 's5']


def test_assignment_records_label_evidence_once_per_conversation(world):
    store, path, _ = world
    store.rows[path]['transcript_segments'][1]['speaker_match_source'] = 'live_embedding'
    db.assign_conversation_speaker('u', 'c', person_id='new', segment_ids=['s1'])
    new = store.rows[('users', 'u', 'people', 'new')]['label_evidence']
    old = store.rows[('users', 'u', 'people', 'old')]['label_evidence']
    assert new['manual_labels'] == 1 and new['counted'] == ['manual_labels:c'] and new['last_labeled_at']
    # The automatic match to "old" was moved away: a correction for that person.
    assert old['auto_corrected'] == 1 and 'last_labeled_at' not in old
    # A repeated assignment in the same conversation does not count again.
    db.assign_conversation_speaker('u', 'c', person_id='new', speaker_id=4)
    assert store.rows[('users', 'u', 'people', 'new')]['label_evidence']['manual_labels'] == 1


def test_card_answer_confirming_an_automatic_match_is_a_card_confirm(world):
    store, path, _ = world
    store.rows[path]['transcript_segments'][1]['speaker_match_source'] = 'sync_embedding'
    db.assign_conversation_speaker('u', 'c', person_id='old', segment_ids=['s1'], evidence_source='card')
    assert store.rows[('users', 'u', 'people', 'old')]['label_evidence']['card_confirms'] == 1


def test_relabeling_away_retracts_the_conversations_positive_evidence(world):
    store, _, _ = world
    db.assign_conversation_speaker('u', 'c', person_id='new', segment_ids=['s1'])
    db.assign_conversation_speaker('u', 'c', person_id='old', segment_ids=['s1'])
    assert store.rows[('users', 'u', 'people', 'new')]['label_evidence']['manual_labels'] == 0
    assert store.rows[('users', 'u', 'people', 'old')]['label_evidence']['manual_labels'] == 1


def test_card_and_manual_labels_in_one_conversation_do_not_double_count(world):
    store, path, segments = world
    segments.append(dict(segments[1], id='s2', speaker_id=5, person_id=None))
    store.rows[path]['transcript_segments'] = segments
    db.assign_conversation_speaker('u', 'c', person_id='new', segment_ids=['s1'], evidence_source='card')
    db.assign_conversation_speaker('u', 'c', person_id='new', segment_ids=['s2'])
    evidence = store.rows[('users', 'u', 'people', 'new')]['label_evidence']
    assert evidence.get('manual_labels') == 1
    assert evidence.get('card_picks', 0) == 0


def test_correction_never_recreates_evidence_for_a_deleted_person(world):
    store, _, _ = world
    del store.rows[('users', 'u', 'people', 'old')]
    db.assign_conversation_speaker('u', 'c', person_id='new', segment_ids=['s1'])
    assert ('users', 'u', 'people', 'old') not in store.rows
    assert store.rows[('users', 'u', 'people', 'new')]['label_evidence']['manual_labels'] == 1


@pytest.mark.parametrize(
    'source,automatic,counter',
    [
        ('card', False, 'card_picks'),
        ('card', True, 'card_confirms'),
        ('manual', True, 'auto_confirmed'),
    ],
)
def test_reviewed_evidence_is_retracted_for_every_positive_source(world, source, automatic, counter):
    store, path, _ = world
    if automatic:
        store.rows[path]['transcript_segments'][1]['speaker_match_source'] = 'sync_embedding'
        db.assign_conversation_speaker('u', 'c', person_id='old', segment_ids=['s1'], evidence_source=source)
        person_id = 'old'
        other = 'new'
    else:
        db.assign_conversation_speaker('u', 'c', person_id='new', segment_ids=['s1'], evidence_source=source)
        person_id = 'new'
        other = 'old'
    evidence_path = ('users', 'u', 'people', person_id)
    assert store.rows[evidence_path]['label_evidence'][counter] == 1
    db.assign_conversation_speaker('u', 'c', person_id=other, segment_ids=['s1'])
    assert store.rows[evidence_path]['label_evidence'][counter] == 0
    assert read(world)['manual_speaker_assignments']['label_evidence'][person_id]['kinds'] == []


def test_range_assignment_preserves_history_and_future_cluster_segments(world):
    _, _, segments = world
    # First label the cluster; a range correction must cover only the second segment.
    db.assign_conversation_speaker('u', 'c', person_id='old', speaker_id=4)
    raw, ids, *_ = db.assign_conversation_speaker('u', 'c', person_id='new', speaker_id=4, time_range=(1, 2))
    assert ids == ['s1']
    assert [s['person_id'] for s in raw['transcript_segments']] == ['old', 'new']
    saved = read(world)
    assert saved['manual_speaker_assignments']['speakers']['4']['person_id'] == 'old'
    assert saved['manual_speaker_assignments']['segments']['s1']['person_id'] == 'new'
    future = dict(segments[1], id='future', start=2, end=3, person_id=None)
    applied = apply_manual_assignments([future], saved['manual_speaker_assignments'])
    assert applied[0]['person_id'] == 'old'
    # A later legacy whole-cluster edit still replaces selected overrides.
    raw, ids, *_ = db.assign_conversation_speaker('u', 'c', is_user=True, speaker_id=4)
    assert ids == ['s0', 's1']
    assert all(s['is_user'] for s in raw['transcript_segments'])
    assert 'segments' not in raw['manual_speaker_assignments']


def test_range_rejection_does_not_clear_other_segments_in_same_cluster(world):
    db.assign_conversation_speaker('u', 'c', is_user=True, speaker_id=4)
    raw, ids, *_ = db.assign_conversation_speaker(
        'u',
        'c',
        speaker_id=4,
        time_range=(1, 2),
        rejection={'kind': 'not_me'},
    )
    assert ids == ['s1']
    assert [s['is_user'] for s in raw['transcript_segments']] == [True, False]
    assert read(world)['manual_speaker_assignments']['segments']['s1']['segment_only'] is True


@pytest.mark.parametrize('time_range', [(0, 0), (2, 1), (-1, 1), (0, float('inf')), (float('nan'), 3)])
def test_invalid_assignment_range_never_writes(world, time_range):
    store, _, _ = world
    before = deepcopy(store.rows)
    with pytest.raises(ValueError, match='range'):
        db.assign_conversation_speaker('u', 'c', person_id='new', speaker_id=4, time_range=time_range)
    assert store.rows == before


def test_range_excludes_segments_crossing_its_boundary(world):
    store, path, _ = world
    with pytest.raises(LookupError):
        db.assign_conversation_speaker('u', 'c', person_id='new', speaker_id=4, time_range=(0.5, 1.5))
    assert 'manual_speaker_assignments' not in store.rows[path]


def test_merged_donor_range_selects_using_original_offsets(world):
    store, path, original = world
    store.rows[('users', 'u', 'conversations', 'donor')] = dict(
        id='donor', deleted=True, sync_merged_into='c', transcript_segments=deepcopy(original)
    )
    store.rows[path]['transcript_segments'] = [
        dict(s, start=s['start'] + 100, end=s['end'] + 100, speaker_id=9) for s in original
    ]
    raw, ids, *_ = db.assign_conversation_speaker('u', 'donor', person_id='new', speaker_id=4, time_range=(1, 2))
    assert ids == ['s1']
    assert raw['transcript_segments'][0]['person_id'] is None
    assert raw['transcript_segments'][1]['person_id'] == 'new'


def _matcher_with_manual_mapping():
    """A real SpeakerMatcher whose voice 4 carries a live manual mapping."""
    from types import SimpleNamespace as _NS

    from routers.listen.speakers import SpeakerMatcher

    matcher: Any = SpeakerMatcher(_NS())
    matcher.speaker_to_person[4] = ('old', 'Old Name')
    matcher._mapping_origin[4] = 'manual'
    matcher.voice_candidates[4] = ['p9']
    matcher._suggested_person[4] = 'p9'
    matcher.segment_identity_status = {'s0': object(), 's1': object()}
    matcher.segment_assignments = {}
    return matcher


def test_socket_rejection_clears_speaker_wide_inference_map(world):
    """A winning not_a_person exclusion must retire speaker_to_person.

    Otherwise process_speaker_assigned_segments falls back to the stale map
    for each newly arriving segment of the rejected speaker, relabeling
    future media speech after the exclusion.
    """
    import asyncio
    from types import SimpleNamespace
    from unittest.mock import AsyncMock
    from routers.listen.receiver import ListenReceiver

    async def exercise():
        receiver: Any = object.__new__(ListenReceiver)

        def spawn_task(coro, **kwargs):
            raise AssertionError('no task may spawn for a rejection')

        receiver.host = SimpleNamespace(
            state=SimpleNamespace(current_conversation_id='c', speaker_map_dirty=False),
            speakers=_matcher_with_manual_mapping(),
            transcripts=SimpleNamespace(cache=SimpleNamespace(get=AsyncMock(return_value=read(world)))),
            private_cloud_sync_enabled=True,
            send_speaker_sample_request=AsyncMock(),
            spawn=spawn_task,
        )
        # The speaker was already recognized earlier in the live session, then
        # the user excluded the voice ("Not a person") from another surface.
        db.assign_conversation_speaker('u', 'c', speaker_id=4, rejection={'kind': 'not_a_person', 'person_id': None})
        receiver.host.transcripts.cache.get.return_value = read(world)

        await receiver._handle_speaker_assigned(dict(person_id=None, segment_ids=['s1'], assign_type='not_a_person'))

        assert 4 not in receiver.host.speakers.speaker_to_person
        assert 4 in receiver.host.speakers.voice_identity_status  # retracted to no_match, not deleted
        # Full matcher state retires with the mapping: a leftover manual
        # _mapping_origin would block future automatic matches for a restored
        # voice (manual-origin guard in _publish_decisions), and stale
        # candidates/suggestions would resurface the rejected label.
        assert 4 not in receiver.host.speakers._mapping_origin
        assert 4 not in receiver.host.speakers.voice_candidates
        assert 4 not in receiver.host.speakers._suggested_person
        # Segment-level status for the rejected speaker's segments is dropped
        # (s0/s1 both belong to speaker 4), not left stale.
        assert 's0' not in receiver.host.speakers.segment_identity_status
        assert 's1' not in receiver.host.speakers.segment_identity_status
        assert receiver.host.state.speaker_map_dirty

    asyncio.run(exercise())


def test_socket_rejection_clears_per_segment_assignments(world):
    """A winning whole-voice rejection must drop per-segment person mappings.

    A segment that already carries a segment_assignments entry but is absent
    from the socket payload (e.g. it arrived while the exclusion PATCH was in
    flight) keeps its stale mapping otherwise, and
    process_speaker_assigned_segments prefers segment_assignments over
    speaker_to_person — later persistence would relabel that segment despite
    the winning rejection.
    """
    import asyncio
    from types import SimpleNamespace
    from unittest.mock import AsyncMock
    from routers.listen.receiver import ListenReceiver

    async def exercise():
        matcher = _matcher_with_manual_mapping()
        # s0 belongs to speaker 4 but is NOT in the payload below: its
        # pre-existing per-segment mapping must still retire with the voice.
        matcher.segment_assignments = {'s0': 'old', 'unrelated': 'keep'}
        receiver: Any = object.__new__(ListenReceiver)

        receiver.host = SimpleNamespace(
            state=SimpleNamespace(current_conversation_id='c', speaker_map_dirty=False),
            speakers=matcher,
            transcripts=SimpleNamespace(cache=SimpleNamespace(get=AsyncMock(return_value=read(world)))),
            private_cloud_sync_enabled=True,
            send_speaker_sample_request=AsyncMock(),
            spawn=lambda coro, **kwargs: asyncio.ensure_future(coro),
        )
        db.assign_conversation_speaker('u', 'c', speaker_id=4, rejection={'kind': 'not_a_person', 'person_id': None})
        receiver.host.transcripts.cache.get.return_value = read(world)

        await receiver._handle_speaker_assigned(dict(person_id=None, segment_ids=['s1'], assign_type='not_a_person'))

        # Every by_id segment owned by the rejected speaker loses its mapping;
        # segments of other speakers keep theirs.
        assert 's0' not in matcher.segment_assignments
        assert 'unrelated' in matcher.segment_assignments

    asyncio.run(exercise())
