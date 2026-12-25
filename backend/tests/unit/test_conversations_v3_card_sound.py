"""A card plays the saved sound of its device's other recording where its own words have none, each moment once."""

from datetime import timedelta
from uuid import NAMESPACE_URL, uuid5

import pytest

from database import conversations_v3 as store
from tests.unit.test_conversations_v3_review import AT, builder, source  # noqa: F401
from utils.conversations.v3 import card_sound, service

pytestmark = pytest.mark.asyncio

COPY_WORDS = 'the copy on the phone holds every word of this synthetic plan'
LIVE_WORDS = 'only four live words'


def at(seconds):
    return AT + timedelta(seconds=seconds)


def saved(*spans, fid='file', **extra):
    """One audio file with sound in ``spans`` (seconds after AT) and silence between them."""
    absolute = [{'start': at(a).timestamp(), 'end': at(b).timestamp()} for a, b in spans]
    return {
        'id': fid,
        'chunk_timestamps': [span['start'] for span in absolute],
        'chunk_spans': absolute,
        'started_at': at(spans[0][0]),
        'duration': float(spans[-1][1] - spans[0][0]),
        **extra,
    }


def recording(rid, words, files=(), **extra):
    segments = [{'id': f'{rid}-{a}', 'text': text, 'start': a, 'end': b} for a, b, text in words]
    base = {'client_device_id': 'pendant', 'source': 'omi', 'clock': 'device', 'private_cloud_sync_enabled': True}
    return source(
        rid, finished_at=at(60), transcript_segments=segments, audio_files=list(files), claims=[], **{**base, **extra}
    )


def phone(files=(), words=((0, 60, COPY_WORDS),), **extra):
    return recording('phone', words, files, sync_live_target=False, **extra)


def live(files=None, words=((20, 24, LIVE_WORDS),), **extra):
    files = [saved((0, 60))] if files is None else files
    return recording('live', words, files, record_lane_owner='batch_live_v1', sync_live_target=True, **extra)


def played(card):
    """(recording, start, end) of every piece, in seconds after AT when each file starts at AT."""
    return [(p['recording_id'], p['start'], p['end']) for p in card['recording_pieces']]


def claimed(card, rid):
    return [
        ((c['start'] - AT).total_seconds(), (c['end'] - AT).total_seconds()) for c in card['_v3_claims'].get(rid, ())
    ]


@pytest.fixture
def project(builder, monkeypatch):  # noqa: F811
    committed, _ = builder

    async def run(*recordings, existing=()):
        rows = {row['id']: row for row in recordings}
        monkeypatch.setattr(store, 'load', lambda *a, **kw: (rows, {row['id']: row for row in existing}, []))
        await service.reconcile('u')
        return committed[-1][4]

    return run


async def test_a_card_plays_the_live_sound_under_the_words_of_the_phone_copy(project):
    [card] = await project(phone(), live())

    assert played(card) == [('live', 0.0, 60.0)]
    assert claimed(card, 'live') == [(0.0, 60.0)], 'deleting the card must delete the sound it plays'
    [alias] = card['audio_files']
    assert alias['id'] == str(uuid5(NAMESPACE_URL, 'live:file'))
    assert (alias['recording_id'], alias['recording_file_id']) == ('live', 'file')


async def test_the_switch_keeps_the_sound_of_the_words_only(project, monkeypatch):
    monkeypatch.setenv('CONVERSATIONS_V3_CARD_SOUND', 'off')
    [card] = await project(phone(), live())
    assert played(card) == [('live', 20.0, 24.0)]
    assert claimed(card, 'live') == [(20.0, 24.0)]


async def test_a_moment_saved_by_both_recordings_plays_once(project):
    [card] = await project(phone([saved((0, 60))]), live())
    assert played(card) == [('phone', 0.0, 60.0)]
    assert [af['recording_id'] for af in card['audio_files']] == ['phone']
    assert claimed(card, 'live') == [(20.0, 24.0)], 'the words keep their claim'


async def test_the_live_sound_fills_what_the_copy_lost(project):
    [card] = await project(phone([saved((0, 30), (45, 60))]), live())
    assert played(card) == [('phone', 0.0, 30.0), ('phone', 45.0, 60.0), ('live', 30.0, 45.0)]


async def test_a_copy_whose_sound_lands_later_takes_over_from_the_live_sound(project):
    [card] = await project(phone(), live())
    finished = {**card, 'status': 'completed', 'v3_unlocked': False}
    claims = {
        rid: [{'conversation_id': card['id'], **span} for span in card['_v3_claims'][rid]] for rid in ('phone', 'live')
    }
    finished.pop('_v3_claims')

    [again] = await project(
        {**phone(), 'claims': claims['phone']}, {**live(), 'claims': claims['live']}, existing=[finished]
    )
    assert again['recording_pieces'] == card['recording_pieces']
    assert again['audio_files'] == card['audio_files']
    assert again['_v3_claims'] == card['_v3_claims']

    [later] = await project(
        {**phone([saved((0, 60))]), 'claims': claims['phone']},
        {**live(), 'claims': claims['live']},
        existing=[finished],
    )
    assert played(later) == [('phone', 0.0, 60.0)]
    assert claimed(later, 'live') == [(0.0, 60.0)], 'sound the card once played stays its own'


def card(cid='card', rids=('phone', 'live'), claims=None, pieces=(), **extra):
    whole = [{'start': AT, 'end': at(60)}]
    return {
        'id': cid,
        'started_at': AT,
        'finished_at': at(60),
        'v3_recording_ids': list(rids),
        'recording_pieces': list(pieces),
        'audio_files': [],
        '_v3_claims': {'phone': whole, 'live': [{'start': at(20), 'end': at(24)}]} if claims is None else claims,
        **extra,
    }


def settle(rows, *recordings, lines=()):
    return card_sound.settle(rows, {row['id']: row for row in recordings}, lines)


@pytest.mark.parametrize(
    'change',
    [
        {'client_device_id': 'mac'},
        {'client_device_id': None},
        {'source': 'phone'},
        {'clock': 'imported'},
        {'capture_time_trust': 'untrusted'},
        {'deleted': True},
        {'sync_merged_into': 'other'},
        {'v3_audio_erased': True},
        {'is_locked': True},
        {'pre_pairing_quarantined': True},
        {'private_cloud_sync_enabled': False},
        {'data_protection_level': 'enhanced'},
        {'audio_files': []},
        {'audio_files': [{'id': 'file', 'duration': 60, 'chunk_spans': [{'start': 'broken'}], 'chunk_timestamps': []}]},
    ],
    ids=lambda change: next(iter(change)),
)
async def test_sound_that_cannot_stand_in_is_not_lent(change):
    row = card()
    [settled] = settle([row], phone(), {**live(), **change})
    assert settled is row


async def test_only_a_recording_the_card_names_is_lent():
    row = card(rids=['phone'], claims={'phone': [{'start': AT, 'end': at(60)}]})
    assert settle([row], phone(), live()) == [row]


async def test_sound_of_another_conversation_unplaced_words_and_deleted_spans_is_not_lent():
    planned = card('planned', ['live'], {'live': [{'start': at(0), 'end': at(5)}]})
    stored = {'conversation_id': 'stored', 'start': at(10), 'end': at(15)}
    owner = {**live(), 'claims': [stored], 'deleted_spans': [{'start': at(30), 'end': at(35)}]}
    unplaced = {'conversation_id': 'live', 'start': at(50), 'end': at(55)}
    settled, other = settle([card(), planned], phone(), owner, lines=[unplaced])
    assert other is planned
    assert played(settled) == [('live', 5.0, 10.0), ('live', 15.0, 30.0), ('live', 35.0, 50.0), ('live', 55.0, 60.0)]


async def test_two_cards_of_one_moment_do_not_both_get_the_sound():
    first, second = settle([card('first'), card('second')], phone(), live())
    assert played(first) == [('live', 0.0, 20.0), ('live', 24.0, 60.0)]
    assert played(second) == []


async def test_two_devices_keep_their_own_sound():
    pieces = [{'recording_id': rid, 'audio_file_id': 'file', 'start': 0.0, 'end': 60.0} for rid in ('phone', 'live')]
    row = card(pieces=pieces)
    [settled] = settle([row], phone([saved((0, 60))]), live(client_device_id='mac'))
    assert settled is row


async def test_an_overlap_shorter_than_the_clocks_agree_is_left_alone():
    pieces = [
        {'recording_id': 'phone', 'audio_file_id': 'file', 'start': 0.0, 'end': 30.5},
        {'recording_id': 'live', 'audio_file_id': 'file', 'start': 30.0, 'end': 60.0},
    ]
    row = card(pieces=pieces)
    [settled] = settle([row], phone([saved((0, 30.5))]), live())
    assert settled is row


async def test_malformed_sound_keeps_the_card_as_planned(caplog):
    row = card()
    broken = saved((0, 60), duration='long')
    [settled] = settle([row], phone(), live([broken]))
    assert settled is row
    assert 'malformed' in caplog.text
