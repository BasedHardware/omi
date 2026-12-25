"""A card plays the saved sound of its device's other recording where its own words have none, each moment once."""

from datetime import timedelta
from types import SimpleNamespace
from uuid import NAMESPACE_URL, uuid5

from google.api_core.exceptions import FailedPrecondition
import pytest

from database import conversations_v3 as store
from tests.unit.test_conversations_v3_backfill import committed_rows
from tests.unit.test_conversations_v3_review import AT, builder, source  # noqa: F401
from utils.conversations import media_disclosure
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


def stored(card):
    """The card as finished in the store, and the claims its recordings then hold."""
    claims = {rid: [{'conversation_id': card['id'], **c} for c in spans] for rid, spans in card['_v3_claims'].items()}
    return {k: v for k, v in card.items() if k != '_v3_claims'} | {'status': 'completed', 'v3_unlocked': False}, claims


@pytest.fixture(autouse=True)
def unloaded(monkeypatch):
    """The recordings of that time which the pass did not load. ``None``: too many to read."""
    found = []
    monkeypatch.setattr(card_sound, 'nearby', lambda *_a: None if None in found else found)
    return found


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
    assert claimed(card, 'live') == [(20.0, 24.0)], 'the card owns the words it owned before'
    [alias] = card['audio_files']
    assert alias['id'] == str(uuid5(NAMESPACE_URL, 'live:file'))
    assert (alias['recording_id'], alias['recording_file_id']) == ('live', 'file')


async def test_the_switch_keeps_the_sound_of_the_words_only(project, monkeypatch):
    monkeypatch.setenv('CONVERSATIONS_V3_CARD_SOUND', 'off')
    [card] = await project(phone(), live())
    assert played(card) == [('live', 20.0, 24.0)]
    assert claimed(card, 'live') == [(20.0, 24.0)]


async def test_a_backfill_keeps_the_sound_of_the_words_only(builder, monkeypatch):  # noqa: F811
    """It rebuilds old conversations from their words, and its undo restores exactly those rows."""
    sources = {row['id']: row for row in (phone(), live())}
    [card] = await committed_rows(builder, monkeypatch, sources, derive=True)
    assert played(card) == [('live', 20.0, 24.0)]


async def test_a_card_that_plays_lent_sound_is_not_doubled_once_the_switch_is_off(project, monkeypatch):
    [card] = await project(phone(), live())
    finished, claims = stored(card)
    monkeypatch.setenv('CONVERSATIONS_V3_CARD_SOUND', 'off')
    again = await project(
        {**phone(), 'claims': claims['phone']}, {**live(), 'claims': claims['live']}, existing=[finished]
    )
    assert [sum(p['end'] - p['start'] for p in row['recording_pieces']) for row in again] == [60.0]


OTHER_WORDS = 'someone else entirely said this about a completely different unrelated subject'


async def grown(project, *recordings, cards):
    """A later pass over ``recordings``, with ``cards`` stored as finished."""
    rows, claims = [], {}
    for card in cards:
        row, own = stored(card)
        rows.append({**row, 'v3_rewrites': 2})
        for rid, spans in own.items():
            claims.setdefault(rid, []).extend(spans)
    return await project(*[{'claims': claims.get(r['id'], []), **r} for r in map(unclaimed, recordings)], existing=rows)


def unclaimed(row):
    return {key: value for key, value in row.items() if key != 'claims' or value}


async def test_late_words_take_their_own_sound_back_from_a_card_that_borrowed_it(project):
    first = await project(phone(), live())
    assert played(first[0]) == [('live', 0.0, 60.0)]
    late = live(words=((20, 24, LIVE_WORDS), (30, 40, OTHER_WORDS)))
    for cards in range(2):  # and the next pass changes nothing
        first = await grown(project, phone(), late, cards=first)
        borrower, owner = sorted(first, key=lambda row: row['started_at'])
        assert played(borrower) == [('live', 0.0, 30.0), ('live', 40.0, 60.0)]
        assert played(owner) == [('live', 30.0, 40.0)]


async def test_a_card_stops_playing_a_moment_that_another_recording_gave_to_a_deleted_conversation(project):
    [borrower] = await project(phone(), live())
    third = recording('third', ((30, 40, OTHER_WORDS),), sync_live_target=False)
    rows = await grown(project, phone(), live(), third, cards=[borrower])
    [borrower] = [row for row in rows if 'phone' in row['v3_recording_ids']]
    assert played(borrower) == [('live', 0.0, 30.0), ('live', 40.0, 60.0)], 'another conversation lives there'
    whole = {**borrower, 'recording_pieces': [{**borrower['recording_pieces'][0], 'end': 60.0}]}
    gone = {**third, 'claims': [], 'deleted_spans': [{'conversation_id': 'gone', 'start': at(30), 'end': at(40)}]}
    [settled] = settle([whole], phone(), live(), gone)
    assert played(settled) == [('live', 0.0, 30.0), ('live', 40.0, 60.0)], 'and so it stays once that one is deleted'


@pytest.mark.parametrize('owner', [True, False])
async def test_a_card_across_two_phone_copies_is_still_shown_whole(project, owner):
    """Its live recording has two words in the first copy: lending must not make the pause look like a hole."""
    first = recording('first', ((0, 10, 'first copy words of a synthetic plan'),), sync_live_target=False)
    second = recording('second', ((40, 60, 'second copy words after a short pause'),), sync_live_target=False)
    stream = live(words=((4, 6, 'two words'),))
    [card] = await project(first, second, stream)
    assert played(card) == [('live', 0.0, 10.0), ('live', 40.0, 60.0)]
    finished, claims = stored(card)
    rows = {row['id']: {**row, 'claims': claims[row['id']], 'v3_pending': False} for row in (first, second, stream)}
    view = media_disclosure.project_card('u', card['id'], finished, firestore_client=Store(rows), owner=owner)
    assert view is finished


class Store:
    """The two batched reads of ``media_disclosure``: conversations by id, and no deletion marker."""

    def __init__(self, rows, path=()):
        self.rows, self.steps, self.id = rows, path, path[-1] if path else None

    def collection(self, name):
        return Store(self.rows, (*self.steps, name))

    document = collection

    @property
    def path(self):
        return '/'.join(self.steps)

    def get_all(self, refs, **_kwargs):
        rows = [(ref, self.rows.get(ref.id) if ref.steps[-2] == 'conversations' else None) for ref in refs]
        return [SimpleNamespace(reference=r, id=r.id, exists=d is not None, to_dict=lambda d=d: d) for r, d in rows]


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
    finished, claims = stored(card)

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
    return card_sound.settle('u', rows, {row['id']: row for row in recordings}, lines)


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


@pytest.mark.parametrize(
    'change',
    [
        {'deleted_spans': [{'conversation_id': 'gone', 'start': at(10), 'end': at(20)}]},
        {'claims': [{'conversation_id': 'stored', 'start': at(10), 'end': at(20)}]},
    ],
    ids=lambda change: next(iter(change)),
)
async def test_a_moment_taken_on_the_copy_is_not_lent_from_the_live_recording(change):
    """The owner deleted those ten seconds of the copy, or another conversation has them: the live sound stays silent."""
    [settled] = settle([card()], {**phone(), **change}, live())
    assert played(settled) == [('live', 0.0, 10.0), ('live', 20.0, 60.0)]


GONE = {'deleted_spans': [{'conversation_id': 'gone', 'start': at(10), 'end': at(20)}]}


@pytest.mark.parametrize(
    'change',
    [{'v3_audio_erased': True}, {'client_device_id': None}, {'source': 'friend'}],
    ids=lambda change: next(iter(change)),
)
async def test_a_deleted_conversation_of_another_copy_stays_silent(change):
    [settled] = settle([card()], phone(), live(), {**phone(), 'id': 'other', **GONE, **change})
    assert played(settled) == [('live', 0.0, 10.0), ('live', 20.0, 60.0)]


@pytest.mark.parametrize('device', ['pendant', None, 'mac'])
async def test_a_moment_taken_on_a_recording_that_was_not_loaded_is_not_lent(unloaded, device):
    taken = [{'conversation_id': 'living', 'start': at(40), 'end': at(50)}]
    unloaded.append({'client_device_id': device, 'claims': taken, **GONE})
    [settled] = settle([card()], phone(), live())
    free = [('live', 0.0, 10.0), ('live', 20.0, 40.0), ('live', 50.0, 60.0)]
    assert played(settled) == ([('live', 0.0, 60.0)] if device == 'mac' else free)


async def test_nothing_is_lent_when_there_are_too_many_recordings_to_check(unloaded):
    unloaded.append(None)
    row = card()
    [settled] = settle([row], phone(), live())
    assert settled is row


async def test_a_failed_read_lends_nothing_and_does_not_stop_the_pass(project, monkeypatch):
    def failed(*_a):
        raise FailedPrecondition('synthetic: the query requires an index')

    monkeypatch.setattr(card_sound, 'nearby', failed)
    [row] = await project(phone(), live())
    assert played(row) == [('live', 20.0, 24.0)]


async def test_a_pass_that_lends_nothing_reads_nothing(monkeypatch):
    monkeypatch.setattr(card_sound, 'nearby', lambda *_a: pytest.fail('an extra read'))
    lent = [{'recording_id': 'live', 'audio_file_id': 'file', 'start': 0.0, 'end': 60.0}]
    for row in (card(pieces=lent), card(rids=['phone'])):
        assert settle([row], phone(), live()) == [row]


async def test_a_card_keeps_the_sound_of_a_card_it_absorbed():
    before = [{'conversation_id': 'before', 'start': at(0), 'end': at(60)}]
    pieces = [{'recording_id': 'live', 'audio_file_id': 'file', 'start': 0.0, 'end': 60.0}]
    [kept] = settle([card(pieces=pieces, _v3_absorbed=['before'])], phone(), {**live(), 'claims': before})
    assert played(kept) == [('live', 0.0, 60.0)]
    [foreign] = settle([card(pieces=pieces)], phone(), {**live(), 'claims': before})
    assert played(foreign) == [('live', 20.0, 24.0)]


async def test_an_unreadable_deletion_lends_nothing(caplog):
    row = card()
    [settled] = settle([row], phone(), live(deleted_spans=[{'start': None, 'end': at(5)}]))
    assert settled is row
    assert 'malformed' in caplog.text


async def test_nothing_is_lent_while_a_named_recording_is_not_loaded():
    row = card(rids=['phone', 'live', 'unread'])
    [settled] = settle([row], phone(), live())
    assert settled is row


async def test_a_copy_that_cannot_say_where_its_sound_is_silences_nothing(project):
    unknown = saved((0, 20), (40, 60))
    unknown.pop('chunk_spans')
    [card] = await project(phone([unknown]), live())
    assert played(card) == [('phone', 0.0, 20.0), ('phone', 24.0, 60.0), ('live', 20.0, 24.0)]


async def test_a_moment_that_two_cards_claim_is_lent_to_neither():
    half = {'phone': [{'start': at(30), 'end': at(60)}], 'live': [{'start': at(40), 'end': at(44)}]}
    first, second = settle([card('first'), card('second', claims=half)], phone(), live())
    assert played(first) == [('live', 0.0, 30.0)]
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
