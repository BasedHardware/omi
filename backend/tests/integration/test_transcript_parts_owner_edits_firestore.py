"""What Go stored in parts keeps working in Python with its own switch off: edits, merges and late words (SCA-2520)."""

import random
from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock

import pytest
from google.cloud.firestore_v1 import FieldFilter

from database import transcript_multipart, transcript_part_retirement
from tests.integration.test_conversation_batch_purge_emulator import plane  # noqa: F401

pytestmark = pytest.mark.integration
AT = datetime(2026, 12, 20, 15, tzinfo=timezone.utc)


def lines(start, count, size):
    return [
        {
            'id': f'line-{start + i}',
            'start': start + i,
            'end': start + i + 0.5,
            'text': random.Random(start + i).randbytes(size).hex(),
            'speaker': 'SPEAKER_00',
            'speaker_id': 0,
            'is_user': False,
        }
        for i in range(count)
    ]


def store(plane, cid, turns, *, parts, merge=False, **fields):
    from database import conversations

    ref = plane.client.document(f'users/{plane.uid}/conversations/{cid}')
    begin = AT + timedelta(seconds=turns[0]['start'])
    row = {
        'id': cid,
        'status': 'completed',
        'source': 'omi',
        'created_at': begin,
        'started_at': begin,
        'finished_at': AT + timedelta(seconds=turns[-1]['end']),
        'structured': {'title': 'Synthetic', 'overview': 'Synthetic'},
        'data_protection_level': 'standard',
        'transcript_segments': [
            {**turn, 'start': turn['start'] - turns[0]['start'], 'end': turn['end'] - turns[0]['start']}
            for turn in turns
        ],
        **fields,
    }
    if not parts:
        ref.set(conversations.encode_conversation_for_write(plane.uid, row))
        return ref
    candidate = transcript_multipart.prepare_write(plane.uid, row, {}, row, prepared=True)
    live = transcript_part_retirement.live_ids(candidate['manifest'], cid=cid)
    ref.set(
        {
            **row,
            'transcript_segments': candidate['manifest'],
            'transcript_segments_compressed': True,
            'transcript_parts_present': True,
            transcript_part_retirement.TRACKED_FIELD: transcript_part_retirement.live_fingerprint(live),
        },
        merge=merge,
    )
    for key, blob in candidate['writes'].items():
        ref.collection(transcript_multipart.COLLECTION).document(key).set({'blob': blob})
    return ref


def texts(plane, cid):
    from database import conversations

    return [s['text'] for s in conversations.get_conversation(plane.uid, cid)['transcript_segments']]


@pytest.fixture(autouse=True)
def switch_off(monkeypatch):
    monkeypatch.setenv('CONVERSATIONS_V3_MULTIPART_WRITES', 'off')


def test_a_text_edit_reads_back_with_every_other_line(plane):  # noqa: F811
    from database import conversations

    turns = lines(0, 12, 60_000)
    ref = store(plane, 'long', turns, parts=True)
    assert len(ref.get().get('transcript_segments')['parts']) > 1
    before = texts(plane, 'long')
    assert before == [turn['text'] for turn in turns]

    conversations.update_conversation_segment_text(plane.uid, 'long', 'line-7', 'corrected words')

    assert texts(plane, 'long') == [*before[:7], 'corrected words', *before[8:]]


@pytest.mark.parametrize('size,fits', [(40_000, True), (90_000, False)])
def test_a_merge_keeps_every_line(plane, monkeypatch, size, fits):  # noqa: F811
    """The merged conversation is a new one, stored whole. Past Firestore's limit the merge fails and both stay."""
    from utils import notification_dispatch
    from utils.conversations import merge_conversations

    monkeypatch.setattr(merge_conversations, '_copy_audio_chunks_for_merge', lambda *_a, **_kw: [])
    monkeypatch.setattr(merge_conversations, 'delete_conversation_audio_files', MagicMock())
    merged = MagicMock()
    monkeypatch.setattr(notification_dispatch, 'dispatch_merge_completed', merged)
    store(plane, 'long', lines(0, 16, size), parts=True)
    store(plane, 'short', lines(40, 3, 100), parts=False)
    long, short = texts(plane, 'long'), texts(plane, 'short')

    merge_conversations.perform_merge_async(plane.uid, ['long', 'short'], reprocess=False)

    rows = {row.id: row for row in plane.client.collection(f'users/{plane.uid}/conversations').stream()}
    assert merged.called is fits
    if fits:
        (cid,) = rows
        assert texts(plane, cid) == long + short
    else:
        assert rows.keys() == {'long', 'short'}
        assert (texts(plane, 'long'), texts(plane, 'short')) == (long, short)
    assert all(row.get('status') == 'completed' for row in rows.values())


@pytest.mark.asyncio
async def test_the_builder_places_late_words_of_a_recording_in_parts(plane, monkeypatch):  # noqa: F811
    """Go stores only a recording in parts. Its conversations are cut far below the limit and stay whole documents."""
    from database import conversations, transcript_pointer
    from tests.integration.test_conversations_v3_locked_closure_cost_firestore import one_pass

    monkeypatch.setenv('CONVERSATIONS_V3_TASKS_URL', 'https://tasks.example.test')
    monkeypatch.setenv('FIRST_WEEK_SUMMARY_GUARANTEE_ENABLED', 'false')
    owner = plane.client.document(f'users/{plane.uid}')
    source = {'recording': True, 'v3_pending': True, 'v3_pending_since': AT, 'finished_at': AT + timedelta(hours=2)}

    def speech(starts):
        turns = [{**turn, 'end': turn['start'] + 5} for start in starts for turn in lines(start, 1, 60_000)]
        return [{**turn, 'text': ' '.join(turn['text'][i : i + 6] for i in range(0, 120_000, 6))} for turn in turns]

    first, late = speech(range(0, 6000, 200)), speech(range(100, 6000, 1000))
    for turns in (first, sorted(first + late, key=lambda turn: turn['start'])):
        transcript_pointer.clear_memo()
        ref = store(plane, 'recording', turns, parts=True, merge=True, **source)
        assert (
            sum(len(part.get('blob')) for part in ref.collection('transcript_parts').stream() if part.get('blob'))
            > 2**20
        )
        await one_pass(plane.client, owner, outline_every=None)

        assert ref.get().get('v3_pending') is False
        placed = []
        for card in owner.collection('conversations').where(filter=FieldFilter('v3_derived', '==', True)).stream():
            stored = card.get('transcript_segments')
            assert not transcript_multipart.is_multipart(stored) and len(stored) < 2**19
            placed += conversations.decode_transcript_segments_verified(plane.uid, stored, True)
        assert sorted(line['text'] for line in placed) == sorted(turn['text'] for turn in turns)
