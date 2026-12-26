"""A card plays the saved sound of its device's other recording where its own words have none, each moment once."""

from datetime import timedelta
from types import SimpleNamespace
from uuid import NAMESPACE_URL, uuid5

from google.api_core.exceptions import FailedPrecondition, RetryError
import pytest

from database import conversations_v3 as store
from database import recording_cuts
from tests.unit.fixtures.card_cut import cut_card
from tests.unit.fixtures.strict_firestore_transaction import StrictFirestore, StrictFirestoreSnapshot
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
    base = {**base, 'finished_at': at(60)}
    return source(rid, transcript_segments=segments, audio_files=list(files), claims=[], **{**base, **extra})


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
def versions(monkeypatch):
    """A cut names the version of each recording it read."""
    monkeypatch.setattr(StrictFirestoreSnapshot, 'update_time', AT, raising=False)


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


def settle(rows, *recordings, lines=(), existing=()):
    loaded = {row['id']: row for row in recordings}
    return card_sound.settle('u', rows, loaded, lines, {row['id']: row for row in existing})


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


@pytest.fixture(params=['no index', 'retried too long', 'timed out', 'too many'])
def unread(request, monkeypatch):
    """The read of nearby recordings gives no answer. Returns how often it was asked."""
    asked = []
    failure = {
        'no index': FailedPrecondition('synthetic: the query requires an index'),
        'retried too long': RetryError('synthetic', None),
        'timed out': TimeoutError('synthetic'),
    }.get(request.param)

    def answer(*_a):
        asked.append(1)
        if failure is not None:
            raise failure

    monkeypatch.setattr(card_sound, 'nearby', answer)
    return asked


async def test_a_failed_read_lends_nothing_and_does_not_stop_the_pass(project, unread):
    [row] = await project(phone(), live())
    assert played(row) == [('live', 20.0, 24.0)]
    assert unread


@pytest.mark.parametrize('fid', ['file', 'replaced'])
async def test_a_failed_read_keeps_the_sound_the_card_already_played(unread, fid):
    """The planner gives an open card, or one whose file was replaced, only the sound of its own words again."""
    before = saved((0, 60), recording_id='live', recording_file_id='file')
    lent = [{'recording_id': 'live', 'audio_file_id': 'file', 'start': 0.0, 'end': 50.0}]
    stored_card = card(pieces=lent, audio_files=[before])
    own = [{'recording_id': 'live', 'audio_file_id': fid, 'start': 20.0, 'end': 24.0}]
    now = live([saved((0, 60), fid=fid)])
    [settled] = settle([card(pieces=own)], phone(), now, existing=[stored_card])
    assert played(settled) == [('live', 0.0, 50.0)]
    gone = {**now, 'deleted_spans': [{'conversation_id': 'gone', 'start': at(5), 'end': at(10)}]}
    [settled] = settle([card(pieces=own)], phone(), gone, existing=[stored_card])
    assert played(settled) == [('live', 0.0, 5.0), ('live', 10.0, 50.0)], 'a moment deleted since is not kept'


async def test_a_pass_waits_for_a_failing_read_once(monkeypatch):
    asked = []

    def failed(*_a):
        asked.append(1)
        raise TimeoutError

    monkeypatch.setattr(card_sound, 'nearby', failed)
    half = {'phone': [{'start': at(30), 'end': at(60)}], 'live': [{'start': at(40), 'end': at(44)}]}
    other = {'phone': [{'start': at(0), 'end': at(30)}], 'live': [{'start': at(20), 'end': at(24)}]}
    settle([card('first', claims=other), card('second', claims=half)], phone(), live())
    assert asked == [1]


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


UNREADABLE = {'deleted_spans': [{'conversation_id': 'gone', 'start': None, 'end': at(5)}]}


async def test_an_unreadable_deletion_silences_the_time_of_its_recording(unloaded):
    third = {**recording('third', (), started_at=at(30), finished_at=at(40)), **UNREADABLE}
    free = [('live', 0.0, 30.0), ('live', 40.0, 60.0)]
    [settled] = settle([card()], phone(), live(), third)
    assert played(settled) == free
    unloaded.append(third)
    [settled] = settle([card()], phone(), live())
    assert played(settled) == free
    row = card()
    assert settle([row], phone(), live(**UNREADABLE)) == [row]


@pytest.mark.parametrize('switch', ['on', 'off'])
async def test_a_deleted_moment_is_returned_beside_a_bad_row_and_with_the_switch_off(monkeypatch, switch):
    monkeypatch.setenv('CONVERSATIONS_V3_CARD_SOUND', switch)
    lent = [{'recording_id': 'live', 'audio_file_id': 'file', 'start': 0.0, 'end': 60.0}]
    bad = {**recording('mac', (), client_device_id='mac'), **UNREADABLE}
    gone = {**phone(), 'deleted_spans': [{'conversation_id': 'gone', 'start': at(30), 'end': at(40)}]}
    [settled] = settle([card(pieces=lent)], gone, live(), bad)
    assert played(settled) == [('live', 0.0, 30.0), ('live', 40.0, 60.0)]


async def test_lent_sound_never_reaches_into_a_neighbour_by_a_rounded_edge():
    start, end = timedelta(seconds=0.0004), timedelta(seconds=30.0006)
    [settled] = settle([card(claims={'phone': [{'start': AT + start, 'end': AT + end}], 'live': []})], phone(), live())
    assert played(settled) == [('live', 0.001, 30.0)]
    [again] = settle([settled], phone(), live())
    assert again is settled


@pytest.mark.parametrize('neighbour', ['touching', 'another device'])
async def test_deleting_a_card_with_lent_sound_leaves_its_living_neighbour_whole(project, monkeypatch, neighbour):
    """The neighbour names the recording that lent the sound, so a deletion there would take its title and lines."""
    if neighbour == 'touching':
        cut = 60.0006
        rows = [
            phone(words=((0, cut, COPY_WORDS), (cut, 90, OTHER_WORDS)), finished_at=at(90)),
            live([saved((0, 90))], words=((20, 24, LIVE_WORDS), (70, 74, 'four words more here')), finished_at=at(90)),
        ]
        spans = {'gone': (0, cut), 'kept': (cut, 90)}
        claims = {
            'phone': {'gone': (0, cut), 'kept': (cut, 90)},
            'live': {'gone': (20, 24), 'kept': (70, 74)},
        }
    else:
        rows = [
            phone(),
            live([saved((0, 99))], words=((20, 24, LIVE_WORDS), (90, 94, 'four words more here')), finished_at=at(99)),
            recording('mac', ((28, 99, OTHER_WORDS),), client_device_id='mac', started_at=at(28), finished_at=at(99)),
        ]
        spans = {'gone': (0, 60), 'kept': (28, 99)}
        claims = {'phone': {'gone': (0, 60)}, 'live': {'gone': (20, 24), 'kept': (90, 94)}, 'mac': {'kept': (28, 99)}}
    recordings = {
        row['id']: {
            **row,
            'recording': True,
            'v3_pending': False,
            'claims': [
                {'conversation_id': cid, 'start': at(a), 'end': at(b)} for cid, (a, b) in claims[row['id']].items()
            ],
        }
        for row in rows
    }
    cards = {
        cid: card(
            cid,
            [rid for rid in claims if cid in claims[rid]],
            {rid: [{'start': at(a), 'end': at(b)} for a, b in [own[cid]]] for rid, own in claims.items() if cid in own},
            started_at=at(a),
            finished_at=at(b),
            v3_derived=True,
            structured={'title': 'A title', 'overview': 'An overview'},
            transcript_segments=[{'id': 'line', 'text': 'a line', 'start': 0.0, 'end': b - a}],
        )
        for cid, (a, b) in spans.items()
    }
    [borrower] = card_sound.settle('u', [cards['gone']], recordings, (), {})
    assert max(end for _, _, end in played(borrower)) >= 60.0, 'it plays lent sound up to its last word'
    path = lambda *steps: ('users', 'u', *steps)
    client = StrictFirestore()
    client.rows.update({path('conversations', rid): row for rid, row in recordings.items()})
    client.rows[path('conversations', 'kept')] = cards['kept']
    client.rows[path('conversations', 'gone')] = borrower
    client.rows[path('deleted_conversations', 'gone')] = {'conversation_id': 'gone'}
    monkeypatch.setattr(store.firestore, 'transactional', lambda body: body)
    cut_card('u', borrower, firestore_client=client)

    after = {rid: client.rows[path('conversations', rid)] for rid in recordings}
    assert after['live']['deleted_spans'], 'the lent sound outside the neighbour went'
    view = media_disclosure.project_card('u', 'kept', cards['kept'], firestore_client=Store(after), owner=True)
    assert view is cards['kept']


@pytest.mark.parametrize(
    'claim, marked', [((10, 10), [(9.999, 10.001)]), ((None, 10), []), ((10, None), []), ((12, 10), [])]
)
async def test_a_claim_that_names_no_lasting_time_hides_no_neighbour(monkeypatch, claim, marked):
    """One instant word on a recording that a living conversation shares: only a mark that lasts leaves that one whole."""
    when = lambda second: None if second is None else at(second)
    held = lambda cid, a, b: {'conversation_id': cid, 'start': when(a), 'end': when(b)}
    cards = {
        cid: card(cid, ['phone'], {'phone': []}, started_at=at(a), finished_at=at(b), v3_derived=True)
        | {
            'structured': {'title': 'A title', 'overview': 'An overview'},
            'transcript_segments': [{'id': 'line', 'text': 'a line', 'start': 0.0, 'end': float(b - a)}],
        }
        for cid, a, b in (('gone', 10, 10), ('kept', 40, 50))
    }
    shared = {**phone(), 'recording': True, 'v3_pending': False}
    path = lambda *steps: ('users', 'u', *steps)
    client = StrictFirestore()
    client.rows[path('conversations', 'phone')] = {**shared, 'claims': [held('gone', *claim), held('kept', 40, 50)]}
    client.rows.update({path('conversations', cid): row for cid, row in cards.items()})
    client.rows[path('deleted_conversations', 'gone')] = {'conversation_id': 'gone'}
    monkeypatch.setattr(store.firestore, 'transactional', lambda body: body)
    cut_card('u', cards['gone'], firestore_client=client)

    after = client.rows[path('conversations', 'phone')]
    assert [c['conversation_id'] for c in after['claims']] == ['kept']
    assert [(s['start'], s['end']) for s in after['deleted_spans'] or ()] == [(at(a), at(b)) for a, b in marked]
    view = media_disclosure.project_card(
        'u', 'kept', cards['kept'], firestore_client=Store({'phone': after}), owner=True
    )
    assert view is cards['kept']


def deletable(monkeypatch, claim, pieces=()):
    """``gone`` (0 to 60) and the living ``kept`` (28 to 99, from another device too) name one recording."""
    held = lambda cid, a, b: {'conversation_id': cid, 'start': None if a is None else at(a), 'end': at(b)}
    cards = {
        cid: card(cid, rids, {}, list(own), started_at=at(a), finished_at=at(b), v3_derived=True)
        | {
            'structured': {'title': 'A title', 'overview': 'An overview'},
            'transcript_segments': [{'id': 'line', 'text': 'a line', 'start': 0.0, 'end': float(b - a)}],
        }
        for cid, rids, a, b, own in (('gone', ['phone'], 0, 60, pieces), ('kept', ['phone', 'mac'], 28, 99, ()))
    }
    path = lambda *steps: ('users', 'u', *steps)
    client = StrictFirestore()
    row = lambda rid, *held_by: {**phone(), 'id': rid, 'recording': True, 'v3_pending': False, 'claims': [*held_by]}
    client.rows[path('conversations', 'phone')] = row('phone', held('gone', *claim), held('kept', 90, 94))
    mac = client.rows[path('conversations', 'mac')] = row('mac', held('kept', 28, 99))
    client.rows.update({path('conversations', cid): row for cid, row in cards.items()})
    client.rows[path('deleted_conversations', 'gone')] = {'conversation_id': 'gone'}
    monkeypatch.setattr(store.firestore, 'transactional', lambda body: body)

    def delete():
        cut_card('u', cards['gone'], firestore_client=client)
        after = client.rows[path('conversations', 'phone')]
        reader = Store({'phone': after, 'mac': mac})
        assert (
            media_disclosure.project_card('u', 'kept', cards['kept'], firestore_client=reader, owner=True)
            == cards['kept']
        )
        return [(s['start'], s['end']) for s in after['deleted_spans']]

    return delete


@pytest.mark.parametrize(
    'claim, first, again',
    [
        ((20, 24), [(20, 24)], [(20, 24)]),
        ((20, 20), [(19.999, 20.001)], [(19.999, 20.001)]),
        ((None, 20), [(0, 28)], [(0, 28)]),
        # Words both hold stay with the living one. The second run finds no claim, so it takes the free time.
        ((91, 91), [], [(0, 28)]),
    ],
)
async def test_a_deletion_that_runs_twice_leaves_the_living_neighbour_whole(monkeypatch, claim, first, again):
    """A failure later in the deletion runs all of it again, and by then the claim is gone."""
    delete = deletable(monkeypatch, claim)
    assert delete() == [(at(a), at(b)) for a, b in first]
    assert delete() == [(at(a), at(b)) for a, b in again]


async def test_pieces_of_a_replaced_file_mark_a_time_once(monkeypatch):
    # The claim is inside the words of the living one, so each piece may be all of the time that is free.
    replaced = [{'recording_id': 'phone', 'audio_file_id': 'old', 'start': 0.0, 'end': 9.0}] * 20
    assert deletable(monkeypatch, (91, 91), replaced)() == [(at(0), at(28))]


async def test_a_deleted_instant_does_not_come_back_in_a_neighbour(project):
    """The mark of a deleted one-instant line, then a pass that builds the living conversation beside it."""
    marks = [{'conversation_id': 'gone', 'start': at(29.999), 'end': at(30.001)}]
    words = ((20, 24, LIVE_WORDS), (30, 30, 'zebra'), (31, 60, COPY_WORDS))
    [built] = await project(live(words=words, deleted_spans=marks))
    text = ' '.join(line['text'] for line in built['transcript_segments'])
    assert LIVE_WORDS in text and COPY_WORDS in text and 'zebra' not in text


@pytest.mark.parametrize('mark', [(29.999, 30), (30, 30.001), (30, 30)], ids=['ends there', 'starts there', 'is it'])
async def test_a_deleted_instant_at_the_edge_of_its_mark_does_not_come_back(project, mark):
    """A claim of the living one that starts or ends at the instant cuts the mark there."""
    marks = [{'conversation_id': 'gone', 'start': at(mark[0]), 'end': at(mark[1])}]
    words = ((20, 24, LIVE_WORDS), (30, 30, 'zebra'), (31, 60, COPY_WORDS))
    [built] = await project(live(words=words, deleted_spans=marks))
    text = ' '.join(line['text'] for line in built['transcript_segments'])
    assert LIVE_WORDS in text and COPY_WORDS in text and 'zebra' not in text


def released(monkeypatch, held, *, plays=(), neighbours=None):
    """The marks on ``phone`` after ``gone`` (0 to 60) went. ``held`` is who claims what there.

    A delete that waits keeps exactly that from vendors.
    """
    path = lambda *steps: ('users', 'u', *steps)
    client = StrictFirestore()
    pieces = [{'recording_id': 'phone', 'audio_file_id': 'file', 'start': a, 'end': b} for a, b in plays]
    gone = card('gone', ['phone'], {'phone': []}, pieces, started_at=AT, finished_at=at(60), v3_derived=True)
    when = lambda second: None if second is None else at(second)
    claims = [{'conversation_id': cid, 'start': when(a), 'end': when(b)} for cid, a, b in held]
    client.rows[path('conversations', 'phone')] = phone([saved((0, 99))], recording=True, v3_pending=False) | {
        'claims': claims
    }
    client.rows[path('conversations', 'gone')] = gone
    client.rows.update({path('conversations', cid): row for cid, row in (neighbours or {}).items()})
    client.rows[path('deleted_conversations', 'gone')] = {'conversation_id': 'gone'}
    monkeypatch.setattr(store.firestore, 'transactional', lambda body: body)
    blocks = recording_cuts.plan_send_block(client, 'u', 'gone', gone)
    blocked = [span for _, patch, _ in blocks for span in patch[recording_cuts.SEND_BLOCKED].values]
    cut_card('u', gone, firestore_client=client)
    after = client.rows[path('conversations', 'phone')]['deleted_spans']
    assert blocked == after
    return [((s['start'] - AT).total_seconds(), (s['end'] - AT).total_seconds()) for s in after]


@pytest.mark.parametrize(
    'held, marked',
    [
        ([('kept', 20, 30), ('kept', 30, 40)], [(30, 30)]),
        ([('kept', 20, 30), ('third', 30, 40)], [(30, 30)]),
        ([('kept', 30, 40)], [(29.999, 30)]),
        ([('kept', 20, 30)], [(30, 30.001)]),
        ([('kept', 20, 40)], []),
    ],
    ids=['between its claims', 'between two others', 'where a claim starts', 'where a claim ends', 'inside a claim'],
)
async def test_an_instant_that_living_claims_touch_is_still_marked(monkeypatch, held, marked):
    """The builder splits a claim around a taken instant. Unmarked, a later line across it shows the deleted word."""
    assert released(monkeypatch, [('gone', 30, 30), *held]) == marked


@pytest.mark.parametrize('times', [{'started_at': at(45), 'finished_at': at(95)}, {'finished_at': at(95)}])
async def test_sound_it_is_known_to_play_goes_where_it_claims_nothing(monkeypatch, times):
    """Late words of that sound would otherwise land in a living conversation of the same time."""
    neighbours = {'kept': {'id': 'kept', **times}}
    marks = released(monkeypatch, [('kept', 50, 54)], plays=[(0, 60)], neighbours=neighbours)
    assert marks == [(0, 50), (54, 60)]


@pytest.mark.parametrize('claim', [(None, 20), (20, None), (None, None)])
async def test_a_claim_without_a_time_is_all_the_time_of_a_card_that_is_alone(monkeypatch, claim):
    """A mark that names no start or no end would hide every later conversation of the recording."""
    assert released(monkeypatch, [('gone', *claim)]) == [(0, 60)]


@pytest.mark.parametrize('claim', [(None, 40), (30, None), (None, None)])
async def test_nothing_is_marked_beside_a_living_claim_without_a_time(monkeypatch, claim):
    """Nobody can say which words are the living one's."""
    neighbours = {'kept': {'id': 'kept', 'started_at': at(30), 'finished_at': at(40)}}
    assert released(monkeypatch, [('gone', 20, 24), ('kept', *claim)], plays=[(0, 60)], neighbours=neighbours) == []


async def test_pieces_inside_each_other_are_one_time(monkeypatch):
    neighbours = {'kept': {'id': 'kept', 'started_at': at(28), 'finished_at': at(99)}}
    marks = released(monkeypatch, [('kept', 70, 74)], plays=[(0, 50), (10, 20)], neighbours=neighbours)
    assert marks == [(0, 50)]


@pytest.mark.parametrize(
    'deleted, marks', [(True, [(20, 24), (0, 20), (24, 60)]), (False, [(20, 24), (0, 20), (24, 28)])]
)
async def test_only_a_living_neighbour_keeps_its_whole_time(monkeypatch, deleted, marks):
    neighbours = {'kept': {'id': 'kept', 'started_at': at(28), 'finished_at': at(99), 'deleted': deleted}}
    held = [('gone', 20, 24), ('kept', 90, 94)]
    assert released(monkeypatch, held, plays=[(0, 60)], neighbours=neighbours) == marks


async def test_nothing_is_lent_while_a_named_recording_is_not_loaded():
    row = card(rids=['phone', 'live', 'unread'])
    [settled] = settle([row], phone(), live())
    assert settled is row


async def test_lent_sound_is_returned_while_the_other_recording_is_not_loaded():
    lent = [{'recording_id': 'live', 'audio_file_id': 'file', 'start': 0.0, 'end': 60.0}]
    gone = live(deleted_spans=[{'conversation_id': 'gone', 'start': at(30), 'end': at(40)}])
    [settled] = settle([card(pieces=lent)], gone)
    assert played(settled) == [('live', 0.0, 30.0), ('live', 40.0, 60.0)]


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
