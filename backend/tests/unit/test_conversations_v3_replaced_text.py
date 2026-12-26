"""A finished card does not show a line again when the server's own transcript replaces the phone's words.

On 2026-12-25 a probe of the real builder showed every word of such a card twice: the replacement has new line ids
and other line breaks, and a finished card never loses a stored line. Most tests here run the real loader, planner,
commit and lease on synthetic rows; only the clock, the model, notes and the task queue are replaced.
"""

from copy import deepcopy
from datetime import datetime, timedelta, timezone
import json
import random
import zlib

import pytest

from config import rollout_cohorts
from database import conversations_v3 as store
from tests.unit.fixtures.strict_firestore_transaction import StrictFirestoreCollection
from tests.unit.test_conversations_v3_claim_growth import UID, owners_import, path, strict  # noqa: F401
from tests.unit.test_conversations_v3_live_passes import T0, decoded, production_loader, put_source, timing
from tests.unit.test_conversations_v3_review import MemoryQuery
from utils.agent_capabilities.transcripts import apply_entries
from utils.conversations.final_pass_split import split_segment_id
from utils.conversations.v3 import full_card, locked_append, planner, replaced_text, service, size_check, sync_repeats
from utils.firestore_document_size import estimate_firestore_document_bytes

LETTERS = 'bcdfghjklmnpqrstvwz'
HOUR = timedelta(hours=1)


def speech(count, seed=1):
    """``count`` different made-up words."""
    chance = random.Random(seed)
    found = {}
    while len(found) < count:
        found[''.join(chance.choice(LETTERS) + chance.choice('aeiou') for _ in range(3))] = None
    return list(found)


def phone(*texts, step=10.0, at=0.0, rate=0.4, name='phone'):
    """Lines as a phone sends them: one every ``step`` seconds, ``rate`` seconds a word."""
    return [
        segment(f'{name}{i}', at + step * i, at + step * i + rate * len(text.split()), text)
        for i, text in enumerate(texts)
    ]


def segment(sid, start, end, text, scope='live:socket-1'):
    return {
        'id': sid,
        'text': text,
        'speaker': 'SPEAKER_00',
        'speaker_id': 0,
        'speaker_id_scope': scope,
        'is_user': True,
        'start': start,
        'end': end,
    }


def server(lines, size=None, shift=0.0, name='srv'):
    """The server's text of the same audio: new ids and lines of ``size`` words (default: the phone's own lines)."""
    words = []
    for line in lines:
        tokens = line['text'].split()
        length = (line['end'] - line['start']) / len(tokens)
        words += [(t, line['start'] + shift + i * length, length, line['id']) for i, t in enumerate(tokens)]
    groups = {}
    for i, word in enumerate(words):
        groups.setdefault(word[3] if size is None else i // size, []).append(word)
    return [
        segment(f'{name}{i}', g[0][1], g[-1][1] + g[-1][2], ' '.join(w[0] for w in g), scope='final:batch:unit-1')
        for i, g in enumerate(groups.values())
    ]


class World:
    """One owner whose recordings are published by real passes of the builder."""

    def __init__(self, strict, monkeypatch):
        self.strict, self.monkeypatch = strict, monkeypatch
        self.now = T0 + HOUR
        patch = monkeypatch.setattr
        load = production_loader(strict, monkeypatch)
        backing, strict_where = strict.rows.rows, StrictFirestoreCollection.where

        def where(coll, *args, filter=None):
            if coll.id == 'conversations':
                return MemoryQuery(backing, path='/' + '/'.join(coll._path)).where(filter=filter)
            return strict_where(coll, *args, filter=filter)

        async def blocking(pool, fn, *args, **kwargs):
            return load(*args, **kwargs) if fn is store.load else fn(*args, **kwargs)

        async def nothing(*args, **kwargs):
            return None

        async def utc_zone(uid):
            return timezone.utc

        outlined = json.dumps(
            {'conversations': [{'first_line': 1, 'kind': 'conversation', 'title': 'Talk', 'line': ''}]}
        )
        patch(StrictFirestoreCollection, 'where', where)
        patch(rollout_cohorts, '_membership_resolver', lambda uid, name, **kw: False)
        patch(service, 'run_blocking', blocking)
        patch(service, 'drain_processing', nothing)
        patch(service, 'enqueue', lambda uid, **kwargs: None)
        patch(service.models, 'outline', lambda uid, messages: outlined)
        patch(service.capture_timezone, 'outline_timezone', utc_zone)
        patch(service.visibility, 'hydrate_recognition', lambda uid, recordings, windows: None)
        patch(service.context, 'outline_sources', lambda *args: ({}, [], []))

    def record(self, lines, rid='a', at=T0, status='completed', **fields):
        """New text of a recording, owed to the builder."""
        put_source(self.strict, rid, at, deepcopy(lines), status=status, landed=self.now, level='standard')
        self.strict.rows[path(rid)].update(v3_pending_since=self.now, **fields)

    async def go(self, after=HOUR):
        self.now += after
        now = self.now

        class AnyDatetime(type):
            def __instancecheck__(cls, value):
                return isinstance(value, datetime)

        clock = AnyDatetime('Clock', (datetime,), {'now': classmethod(lambda cls, tz=None: now)})
        for module in (service, store, store.leases):
            self.monkeypatch.setattr(module, 'datetime', clock)
        return await service.reconcile(UID)

    async def publish(self, lines, **kwargs):
        self.record(lines, **kwargs)
        assert await self.go() == 'committed'
        return self.card()

    def cards(self):
        return [
            row
            for p, row in self.strict.rows.items()
            if len(p) == 4 and p[2] == 'conversations' and row.get('v3_derived') and not row.get('deleted')
        ]

    def card(self):
        (row,) = self.cards()
        return row['id']

    def fill(self, cid, room):
        """Settle the card and pad it until ``room`` bytes are left in its document."""
        row = self.strict.rows[path(cid)]
        row.update(status='completed', tile_state='done', v3_process_pending=False, v3_created_pending=False, pad='')
        size = estimate_firestore_document_bytes(row, '/'.join(path(cid)))
        row['pad'] = 'p' * (size_check.HARD_DOCUMENT_LIMIT - size - room)

    def lines(self, cid):
        return decoded(self.strict.rows[path(cid)])

    def words(self):
        """Every word the owner sees, over all cards."""
        return [w for row in self.cards() for s in decoded(row) for w in s['text'].replace('…', ' ').split()]


@pytest.fixture
def world(strict, monkeypatch):
    timing(monkeypatch, 300, 300)
    monkeypatch.delenv(replaced_text.REPLACED_TEXT_ONCE_ENV, raising=False)
    return World(strict, monkeypatch)


def texts(count=6, size=12, seed=1):
    said = speech(count * size, seed)
    return [' '.join(said[i : i + size]) for i in range(0, len(said), size)]


@pytest.mark.asyncio
@pytest.mark.parametrize('landing', ['after the card', 'before the card'])
@pytest.mark.parametrize('size', [None, 9, 24], ids=['same-lines', 'shorter-lines', 'longer-lines'])
async def test_a_card_shows_every_word_once_when_the_text_is_replaced(world, size, landing):
    """Whatever the line breaks, and once more on the next passes. The stored lines stay as they are."""
    said = phone(*texts())
    if landing == 'after the card':
        cid = await world.publish(said)
        before = deepcopy(world.lines(cid))
        world.record(server(said, size))
        assert await world.go() == 'committed'
        assert world.lines(cid) == before
    else:
        cid = await world.publish(server(said, size))
    expected = [w for line in said for w in line['text'].split()]
    assert (world.card(), world.words()) == (cid, expected)
    world.record(server(said, size))
    await world.go()
    assert (world.card(), world.words()) == (cid, expected)


@pytest.mark.asyncio
@pytest.mark.parametrize('late', [-40.0, 40.0])
async def test_texts_timed_far_apart_show_the_words_twice_rather_than_lose_any(world, late):
    """As before the rule: from the words alone nobody can tell a clock that is off from a sentence said again."""
    heard = texts(12)
    said = phone(*heard, at=120)
    await world.publish([line for i, line in enumerate(said) if i != 6])
    world.record(server(said, 9, shift=late))
    assert await world.go() == 'committed'
    words = world.words()
    assert all(words.count(word) >= 1 for word in ' '.join(heard).split())
    assert len(words) == len(' '.join(heard).split()) * 2 - len(heard[6].split())


@pytest.mark.asyncio
async def test_the_kill_switch_restores_the_old_behaviour(world, monkeypatch):
    said = phone(*texts())
    await world.publish(said)
    monkeypatch.setenv(replaced_text.REPLACED_TEXT_ONCE_ENV, 'off')
    world.record(server(said, 9))
    assert await world.go() == 'committed'
    assert len(world.words()) == 2 * 72


@pytest.mark.asyncio
async def test_a_pass_logs_one_line_of_counts_for_a_card(world, caplog):
    said = phone(*texts())
    await world.publish(said)
    caplog.set_level('INFO')
    world.record(server(said, 9))
    assert await world.go() == 'committed'
    logged = [r.getMessage() for r in caplog.records if 'v3_replaced_text_once' in r.getMessage()]
    assert logged == [f'event=v3_replaced_text_once hidden={len(server(said, 9))}']
    caplog.clear()
    replaced_text.report(0)
    assert not caplog.records


@pytest.mark.asyncio
@pytest.mark.parametrize('size', [None, 8])
async def test_new_speech_in_the_replaced_text_is_added(world, size):
    """The phone missed a whole stretch in the middle; the card gains it. A server line that also holds words the card
    shows is never cut, so those show twice."""
    heard = texts(8)
    said = phone(*heard)
    cid = await world.publish([*said[:3], *said[4:]])
    world.record(server(said, size))
    assert await world.go() == 'committed'
    assert world.card() == cid
    shown, every = world.words(), ' '.join(heard).split()
    # Words 36 to 47 are new. The server's lines of eight words that hold them are words 32 to 47.
    assert sorted(shown) == sorted(every + (every[32:36] if size else []))


DIFFERENT = {
    # Two people talk at once, and each recogniser wrote another one of them.
    'at once': (
        'the dog is outside and wants to come in now',
        5.0,
        'I already signed the contract with the other landlord',
        5.0,
    ),
    'minutes apart': ('can you pass me the salt', 10.0, 'the doctor called about your results', 200.0),
    'misheard': (
        'yo no say don the esta la jave del coach',
        5.0,
        'tengo que llevar a mi madre al hospital temprano',
        5.0,
    ),
}


@pytest.mark.asyncio
@pytest.mark.parametrize('shown, at, heard, later', DIFFERENT.values(), ids=DIFFERENT)
async def test_a_different_sentence_between_two_repeated_ones_is_added(world, shown, at, heard, later):
    before, after = (
        'so what do you think about the new apartment downtown',
        'well we could go and see it again on saturday',
    )
    end = later + 40
    await world.publish(
        [segment('p0', 0, 4, before), segment('p1', at, at + 3.6, shown), segment('p2', end, end + 4, after)]
    )
    new = [
        segment('s0', 0, 3.6, before),
        segment('s1', later, later + 3.6, heard),
        segment('s2', end, end + 3.6, after),
    ]
    for _ in range(3):
        world.record(new)
        await world.go()
        assert sorted(world.words()) == sorted(' '.join([before, shown, heard, after]).split())


@pytest.mark.asyncio
@pytest.mark.parametrize('how', ['deleted', 'discarded', 'merged', 'private'])
@pytest.mark.parametrize('raw', ['bytes', 'text'])
async def test_a_recording_that_arrives_undecoded_stops_nothing(world, how, raw):
    """The loader returns such a recording as it is stored. The card's other recording still gets its new text."""
    heard, watch = texts(3), texts(3, seed=2)
    a, b = phone(*heard), phone(*watch, name='watch', at=4.9)
    world.record(a)
    world.record(b, rid='b')
    assert await world.go() == 'committed'
    blob = zlib.compress(json.dumps(b).encode())
    fields = {
        'deleted': {'deleted': True},
        'discarded': {'discarded': True},
        'merged': {'sync_merged_into': 'another'},
        'private': {'data_protection_level': 'private'},
    }[how]
    world.strict.rows[path('b')].update(
        transcript_segments=blob if raw == 'bytes' else blob.hex(), transcript_segments_compressed=True, **fields
    )
    world.record(server([*a, *phone('some new words', at=31.0, name='late')], 6))
    assert await world.go() == 'committed'
    shown = world.words()
    assert [shown.count(word) for word in ' '.join([*heard, 'some new words']).split()] == [1] * 39


@pytest.mark.asyncio
@pytest.mark.parametrize('heard', ['both', 'one'])
async def test_a_sentence_said_twice_stays_twice(world, heard):
    """A person really says the same sentence twice, ten seconds apart. Each stored sentence answers for one new
    one: both stay, also when the phone heard only one of them."""
    first, second, last = texts(3)
    said = phone(first, second, second, last)
    await world.publish(said if heard == 'both' else [*said[:2], said[3]])
    world.record(server(said, 6))
    assert await world.go() == 'committed'
    assert sorted(world.words()) == sorted(' '.join([first, second, second, last]).split())


@pytest.mark.asyncio
async def test_short_answers_said_again_and_again_all_stay(world):
    first, last = texts(2)
    said = phone(first, 'yes', 'yes', 'no', 'yes', last, step=4.0, rate=0.25)
    await world.publish([*said[:2], *said[3:]])
    world.record(server(said))
    assert await world.go() == 'committed'
    assert world.words() == [w for line in said for w in line['text'].split()]


def corrected(world, cid, sid, text):
    """What the edit endpoint keeps for a line its owner corrects: the stored words never change."""
    index, line = next((i, s) for i, s in enumerate(world.lines(cid)) if s['id'] == sid)
    return {
        'segment_id': sid,
        'segment_index': index,
        'start': line['start'],
        'before': line['text'],
        'after': text,
        'kind': 'transcript',
        'undone': False,
    }


@pytest.mark.asyncio
@pytest.mark.parametrize('missed', [None, 3], ids=['nothing', 'line-after'])
async def test_a_line_corrected_by_hand_keeps_its_correction(world, missed):
    """The owner corrects a line of the card; then the server's text replaces the recording's. The line is not
    repeated in its old wording, and the correction still finds it."""
    heard = texts(5)
    said = phone(*heard)
    cid = await world.publish([line for i, line in enumerate(said) if i != missed])
    entry = corrected(world, cid, 'phone2', 'My own words')
    world.record(server(said, 6))
    assert await world.go() == 'committed'
    shown = [s['text'] for s in apply_entries(world.lines(cid), [entry])]
    assert ' '.join(shown).split() == ' '.join([*heard[:2], 'My own words', *heard[3:]]).split()


@pytest.mark.asyncio
async def test_speech_of_another_device_is_not_this_rules_to_hide(world):
    """Two devices heard the same talk, and only one of them got the server's text. The other one's lines stay on the
    card and answer for nothing: their own recording still holds them."""
    first, second = texts(2), texts(2, seed=2)
    a, b = phone(*first), phone(*second, name='watch', at=4.8)
    world.record(a)
    world.record(b, rid='b')
    cid = await world.publish(a)
    before = deepcopy(world.lines(cid))
    assert {s['id'] for s in before} == {'phone0', 'phone1', 'watch0', 'watch1'}
    world.record(server(a, 9))
    assert await world.go() == 'committed'
    assert world.lines(cid) == before


@pytest.mark.asyncio
@pytest.mark.parametrize('shift', [0.0, 1.2, 4.0])
async def test_a_card_its_owner_deleted_does_not_come_back(world, shift):
    """Nor do its last words, when the server times them after the card's end."""
    said = phone(*texts())
    cid = await world.publish(said)
    world.strict.rows[path(cid)].update(deleted=True, deleted_at=world.now)
    world.record(server(said, 9, shift=shift))
    await world.go()
    assert world.cards() == []


@pytest.mark.asyncio
@pytest.mark.parametrize('after, shown', [(1.5, []), (9.0, ['no'])])
async def test_a_short_answer_after_a_deleted_card_is_new_speech(world, after, shown):
    """The deleted card ends with a "no". One word nine seconds later is not that one."""
    cid = await world.publish(heard('old', (0, 4, KITCHEN), (5, 5.4, 'no')))
    world.strict.rows[path(cid)].update(deleted=True, deleted_at=world.now)
    world.record(heard('new', (0, 4, KITCHEN), (5 + after, 5.4 + after, 'no')))
    await world.go()
    assert world.words() == shown


@pytest.mark.asyncio
async def test_a_line_the_open_card_shows_stays_there(world):
    """The deleted card ended with the same words seven seconds before. The open one keeps its own line."""
    thanks, others = 'okay thank you', phone(*texts(11), step=60.0, at=14.0)
    first = heard('old', (0, 4, KITCHEN), (5, 5.8, thanks))
    world.now = T0 + timedelta(seconds=20)
    world.record(first)
    await world.go(after=timedelta(seconds=640))
    world.strict.rows[path(world.card())].update(deleted=True, deleted_at=world.now)
    world.record([*first, segment('ok', 12, 12.8, thanks), *others], status='in_progress')
    assert await world.go(after=timedelta(seconds=20)) == 'committed'
    said = [thanks, *(line['text'] for line in others)]
    assert [s['text'] for s in world.lines(world.card())] == said
    new = [*heard('new', (0, 4, KITCHEN), (12, 12.8, thanks)), *server(others)]
    world.record(new, status='in_progress')
    assert await world.go(after=timedelta(seconds=20)) == 'committed'
    assert [s['text'] for s in world.lines(world.card())] == said


@pytest.mark.asyncio
@pytest.mark.parametrize('edge', ['wider', 'later', 'a day late'])
async def test_a_line_across_the_edge_of_the_card_makes_no_second_card(world, edge):
    """The server times the last words after the card's end. They are on the card, so they stay with it."""
    said = phone(*texts())
    cid = await world.publish(said)
    before = deepcopy(world.lines(cid))
    new = server(said, 9, shift=0.0 if edge == 'wider' else 1.2)
    if edge == 'wider':
        new[-1]['end'] += 1.5
    if edge == 'a day late':
        world.now += timedelta(days=1)
    world.record(new)
    assert await world.go() == 'committed'
    assert world.card() == cid and world.lines(cid) == before


def card_of(lines):
    return {'id': 'card', 'started_at': T0, 'transcript_segments': lines}


def recording_of(rid, lines):
    claims = [{'conversation_id': 'card', 'start': T0, 'end': T0 + timedelta(seconds=max(s['end'] for s in lines))}]
    return {'id': rid, 'started_at': T0, 'transcript_segments': lines, 'claims': claims}


def lines_of(rid, segments):
    return [
        {
            'conversation_id': rid,
            'segment': s,
            'text': s['text'],
            'start': T0 + timedelta(seconds=s['start']),
            'end': T0 + timedelta(seconds=s['end']),
        }
        for s in segments
    ]


def added(card, *recordings):
    """The new lines the card gains or gives away: neither it nor its own append check shows them."""
    row = card if isinstance(card, dict) else card_of(card)
    rows = {f'r{i}': r if isinstance(r, dict) else recording_of(f'r{i}', r) for i, r in enumerate(recordings)}
    window = {'lines': [line for rid, r in rows.items() for line in lines_of(rid, r['transcript_segments'])]}
    held, late = locked_append.split(window, row, rows)
    assert len(held) + len(late) == len(window['lines'])
    return [line['segment']['id'] for line in late]


def heard(name, *lines):
    return [segment(f'{name}{i}', *line) for i, line in enumerate(lines)]


KITCHEN, END = 'we talked about the kitchen for a while', 'and then we can all go and eat something nice'
OWARI, WAKARI = '\u7d42\u308f\u308a\u307e\u3057\u305f', '\u308f\u304b\u308a\u307e\u3057\u305f'
TALE = '\u6628\u65e5\u306f\u53cb\u9054\u3068\u4e00\u7dd2\u306b\u6620\u753b\u3092\u898b\u307e\u3057\u305f'
# What the phone wrote and what the server wrote for one moment. Each time the server's line says something the card
# does not, so it is shown, and whole: a rule that cut or hid parts of such lines lost words people said.
OTHER_WORDS = {
    'a missed word': ('he is now', 'he is not there now'),
    'a missed choice': ('monday evening', 'monday or sunday evening'),
    'a missed sentence': ('right it is 50 dollars', 'right can you text them tonight it is 50 dollars'),
    'another end': ('i do not know him', 'i do not know why'),
    'another start': ("don't worry about it", "don't open the door"),
    'a shared word': ('no i do not know that', 'no sugar for me'),
    'an amount': ('the total for the repair comes to', 'the total for the repair comes to 450 dollars'),
    'a misheard word': ('it was a wreck on the beach', 'it was a nice day on the beach'),
    'another word order': ('tomorrow we will all see you there', 'we will all see you there tomorrow'),
    'japanese': (OWARI, WAKARI),
}


@pytest.mark.parametrize('stored, new', OTHER_WORDS.values(), ids=OTHER_WORDS)
@pytest.mark.parametrize('late', [0.0, 1.4])
def test_a_line_with_any_other_word_is_shown_whole(stored, new, late):
    said = [(0, 4, KITCHEN), (10, 13, stored), (20, 24, END)]
    lines = heard('new', said[0], (10 + late, 13.4 + late, new), said[2])
    assert added(heard('old', *said), lines) == ['new1']


def test_nearly_the_same_long_line_is_the_cards_own_check_to_find():
    """It compares whole lines by their letters and leaves this one out, "not" included, as before this rule."""
    card = heard('old', (0, 4, 'i do want the red one for the garden'), (20, 24, END))
    new = heard('new', (0, 4.3, 'i do not want the red one for the garden'), (20, 24, END))
    assert added(card, new) == []
    found = replaced_text.repeats([card_of(card)], {'r': recording_of('r', new)})
    assert found == {'card': {('r', 'new1')}}


def test_the_same_small_addition_in_two_sentences_is_kept_in_both():
    """Also when the second sentence is replaced in a later pass."""
    said = [(0, 1.5, 'call the doctor'), (4, 5.5, 'call the lawyer'), (20, 24, END)]
    card = heard('old', *said)
    first, second = (0, 2.4, 'call the doctor at three'), (4, 6.4, 'call the lawyer at three')
    new = heard('new', first, second, said[2])
    assert added(card, [new[0], *card[1:]]) == ['new0']
    assert added([*card, new[0]], new) == ['new1']


@pytest.mark.parametrize(
    'before, line, after',
    [
        ('take the red pills', "don't", 'open the door'),
        ("don't worry about it", "don't", 'open the door before the dog is back'),
        ('yes i will be there', 'yes', 'it is fine'),
        ('we will all see you there', 'we will all see you', 'and the kids'),
        ('i can not say yes', 'yes', 'it is fine'),
    ],
)
def test_a_few_words_inside_a_longer_stored_line_answer_for_nothing(before, line, after):
    """A "don't" of another sentence is no reason to leave out the one before "open the door"."""
    assert added(heard('old', (0, 2, before), (20, 24, END)), heard('new', (0, 0.4, line), (1, 2.5, after))) == [
        'new0',
        'new1',
    ]


def test_a_short_line_is_left_out_where_the_card_has_the_same_line():
    card = heard('old', (0, 0.5, 'yes'), (0.6, 1.5, 'okay thank you'), (20, 24, END))
    assert added(card, heard('new', (0, 1.5, 'yes okay thank you'), (20, 24, END))) == []
    assert added(card, heard('new', (0, 0.5, 'yes'), (0.6, 1.5, 'okay thank you'), (3.9, 4.8, 'okay thank you'))) == [
        'new2'
    ]


@pytest.mark.parametrize(
    'start, end, shown',
    [
        (1.9, 1.9, []),
        (2.1, 2.1, ['new0']),
        (-1.9, -1.9, []),
        (-2.1, -2.1, ['new0']),
        (0, 2.4, ['new0']),  # only the last word is too far away
        (-2.4, 0, ['new0']),  # only the first one is
        (0, 0, []),
    ],
)
def test_the_words_must_stand_at_the_same_moment(start, end, shown):
    said = ' '.join(speech(14))
    card = heard('old', (10, 13, ' '.join(said.split()[:7])), (13, 16, ' '.join(said.split()[7:])), (30, 34, END))
    # A late line can have been stored after the ones it was said before.
    for stored in (card, card[::-1]):
        assert added(stored, heard('new', (10 + start, 16 + end, said), (30, 34, END))) == shown


def test_of_two_equal_new_lines_none_is_left_out():
    """One of them was not heard by the phone. Nobody can say which one, so both are shown."""
    said = speech(8)
    card = heard('old', (10, 11, ' '.join(said[:4])), (11, 12, ' '.join(said[4:])), (20, 24, END))
    new = heard('new', (8.5, 10.5, ' '.join(said)), (10.3, 12.3, ' '.join(said)), (20, 24, END))
    assert added(card, new) == added(card, new[::-1])[::-1] == ['new0', 'new1']
    assert added(card, new[1:]) == []


def test_words_the_card_and_the_new_text_both_hold_twice_are_shown_again():
    said = ' '.join(speech(6))
    card = heard('old', (0, 3, f'{said} {said}'), (20, 24, END))
    assert added(card, heard('new', (0.75, 2.25, said), (2.4, 3.9, said), (20, 24, END))) == ['new0', 'new1']


def test_a_line_the_cards_own_check_leaves_out_uses_up_its_words_first():
    """That check allows a line of the same words more distance than this rule. Another line does not count for them too."""
    said = speech(9)
    card = heard('old', (0, 9, ' '.join(said)), (20, 24, END))
    assert added(card, heard('new', (6, 9, ' '.join(said)), (0, 6, ' '.join(said[:6])), (20, 24, END))) == ['new1']


CALL = 'please call the doctor before lunch'


@pytest.mark.parametrize('twice', ['one recording', 'no claim yet', 'no id', 'split', 'corrected to'])
def test_every_line_the_cards_own_check_leaves_out_uses_up_its_words_first(twice):
    """The sentence was said twice and the phone heard it once. The card's own check leaves the second one out, also when
    it is of a recording the card does not claim yet, has no id, repeats a line the final pass split, or says what the
    owner corrected the line to. So the first one is shown."""
    stored = segment('said', 4.1, 6.5, CALL)
    joined, again = segment('joined', 0, 6.5, f'{KITCHEN} {CALL}'), segment('again', 7.5, 9.9, CALL)
    pieces, others = [stored], []
    if twice == 'split':
        rest = segment(split_segment_id('said', 1), 4.9, 6.5, 'the doctor before lunch')
        pieces = [segment('said', 4.1, 4.9, 'please call'), rest]
    if twice == 'corrected to':
        pieces = [{**stored, 'text': 'call Doctor Corby', 'original_text': CALL}]
        again['text'] = 'call Doctor Corby'
    if twice == 'no claim yet':
        others = [{**recording_of('r1', [again]), 'claims': []}]
    if twice == 'no id':
        again['id'] = None
    card = [segment('old', 0, 4, KITCHEN), *pieces, segment('end', 20, 24, END)]
    new = [joined, *([] if others else [again]), segment('last', 20, 24, END)]
    assert added(card, new, *others) == ['joined']
    # Said once, it is on the card already.
    assert added(card, [joined, segment('last', 20, 24, END)]) == []


@pytest.mark.asyncio
async def test_a_second_recording_with_the_same_words_changes_nothing_on_the_next_pass(world):
    await world.publish(heard('old', (0, 4, KITCHEN), (4.1, 6.5, CALL), (60, 64, END)))
    first = heard('a', (0, 6.5, f'{KITCHEN} {CALL}'), (60, 64, END))
    second = heard('b', (0, 2.4, CALL), (3, 5, 'i will do it right after this'))
    seen = []
    for _ in range(3):
        world.record(first)
        world.record(second, rid='b', at=T0 + timedelta(seconds=8))
        await world.go()
        seen.append(sorted(world.words()))
    assert seen[0] == seen[1] == seen[2]
    assert ' '.join(s['text'] for s in world.lines(world.card())).count(CALL) == 2


def test_a_line_whose_id_names_two_lines_is_shown():
    """Leaving out the one the card shows would leave out the other one as well."""
    card = heard('old', (0, 4, KITCHEN), (10, 14, f'{CALL} with all the new papers'), (20, 24, END))
    rent = segment('new', 6, 8, 'the rent is nine hundred dollars')
    new = [rent, segment('new', 10, 12, CALL), segment('last', 20, 24, END)]
    assert added(card, new) == ['new', 'new']
    assert added(card, new[1:]) == []


# What the phone wrote, what the server wrote around the same time, and the lines that repeat nothing for certain.
SAID_BY_TWO = {
    'inside a longer line': ('no', [(8, 9.5, 'No, it is too much.'), (9.7, 10.1, 'No.')]),
    'the longer line is later': ('yes', [(7.1, 7.5, 'Yes.'), (8, 9.9, 'Yes, but only in May.')]),
    'at the end of a line': ('bye', [(7.6, 8.5, 'Okay, bye.'), (9.2, 9.6, 'Bye.')]),
    'twice in a line': ('let it be', [(8, 11, 'Let it be, let it be, whisper words.'), (9.4, 10.6, 'Let it be.')]),
    'across two lines': (
        'okay thank you',
        [(8, 8.4, 'Okay thank'), (8.5, 9.6, 'Okay, thank you.'), (9.7, 10, 'you bye.')],
    ),
    'with a word misheard': (
        'one two three four five',
        [(8, 10, 'One two three or five.'), (8.6, 10.6, 'One two three four five.')],
    ),
    'Chinese': ('\u5bf9', [(8, 9.6, '\u5bf9\uff0c\u5f88\u597d\u770b\u3002'), (9.7, 10, '\u5bf9\u3002')]),
    'Japanese': (
        '\u306f\u3044',
        [(8, 9.4, '\u306f\u3044\u3001\u305d\u3046\u3067\u3059\u3002'), (9.6, 10, '\u306f\u3044\u3002')],
    ),
}


@pytest.mark.parametrize('stored, new', SAID_BY_TWO.values(), ids=SAID_BY_TWO)
@pytest.mark.parametrize('deleted', [False, True])
def test_words_two_people_can_have_said_are_shown(stored, new, deleted):
    """The server heard both, the phone one of them: the stored words answer for neither."""
    card = {**card_of(heard('old', (0, 4, KITCHEN), (8, 9.2, stored), (20, 24, END))), 'deleted': deleted}
    lines = heard('new', (0, 4, KITCHEN), *new, (20, 24, END))
    every = [s['id'] for s in lines[1:-1]]
    assert added(card, lines) == every
    # The one that says just the stored words is a repeat where nobody else says them.
    alone = next(s for s in lines[1:-1] if replaced_text._tokens(s['text']) == replaced_text._tokens(stored))
    assert added(card, [lines[0], {**alone, 'start': 8, 'end': 9.2}, lines[-1]]) == []


@pytest.mark.parametrize('nearer, farther', [((6.9, 7.3), (5.2, 5.6)), ((9, 9.4), (10.9, 11.3))])
def test_the_one_of_two_sayings_that_a_wrong_clock_brings_nearer_is_shown(nearer, farther):
    card = heard('old', (0, 4, KITCHEN), (8, 8.4, 'no'), (20, 24, END))
    near, far, last = (*nearer, 'No.'), (*farther, 'No.'), (20, 24, END)
    assert added(card, heard('new', near, far, last)) == ['new0', 'new1']
    assert added(card, heard('new', near, last)) == []


def test_a_repeat_of_one_stored_line_only_shows_the_line_that_joins_two():
    """Another line said the last of the two stored sentences, or the first: the joined one may say it again."""
    first, second = 'i will be there', 'see you on monday'
    card = heard('old', (0, 4, KITCHEN), (8, 9.2, first), (9.4, 10.8, second), (20, 24, END))
    joined, last = (8, 10.8, f'{first} {second}'), (20, 24, END)
    assert added(card, heard('new', joined, last)) == []
    for again in (first, second):
        assert added(card, heard('new', joined, (11, 12.4, f'okay {again}'), last)) == ['new0', 'new1']


@pytest.mark.parametrize(
    'stored, new',
    [
        ('it was 50', 'It was 50%.'),
        ('it was 50', 'It was $50.'),
        ('it is 5 outside', 'It is -5 outside.'),
        ('it is 5 outside', 'It is \u22125 outside.'),
        ('it is 1 5', 'It is 1.5.'),
        ('room 5 6', 'Room 5/6.'),
        ('\u0e23\u0e32\u0e04\u0e32 \u0e51\u0e50\u0e50', '\u0e23\u0e32\u0e04\u0e32 \u0e52\u0e50\u0e50'),
        ('\u1041\u1040\u1040 \u1000\u103b\u1015\u103a', '\u1045\u1040\u1040 \u1000\u103b\u1015\u103a'),
        ('\u4e00\u767e\u4e8c\u5341\u5757', '\u4e00\u767e\u3007\u4e8c\u5341\u5757'),
    ],
    ids=['percent', 'dollars', 'minus', 'minus-sign', 'point', 'slash', 'thai', 'burmese', 'chinese-zero'],
)
def test_a_sign_or_a_digit_is_a_word(stored, new):
    card = heard('old', (0, 4, KITCHEN), (8, 9, stored), (20, 24, END))
    assert added(card, heard('new', (0, 4, KITCHEN), (8, 9.4, new), (20, 24, END))) == ['new1']
    assert added(card, heard('new', (0, 4, KITCHEN), (8, 9.4, f'\u201c{stored}!\u201d'), (20, 24, END))) == []


OWNER = {'is_user': True, 'speaker': 'SPEAKER_00', 'speaker_id': 0}
OTHER = {'is_user': False, 'speaker': 'SPEAKER_01', 'speaker_id': 1, 'speaker_identity_status': 'not_user'}


@pytest.mark.asyncio
@pytest.mark.parametrize('case', ['an answer in another language', 'a chorus'])
async def test_leaving_a_repeat_out_costs_no_other_new_line(world, case):
    """The quality guards judge a line by the ones around it, a repeat too."""
    if case == 'a chorus':
        turn, sing = 'Turn it up now.', 'Everybody sing!'
        stored = [segment('sing', 5, 6.5, 'everybody sing')]
        new = [segment('t0', 5.1, 6, turn), segment('t1', 6, 6.9, turn), segment('s', 6.95, 8.4, sing)]
        new, other, who, count = [*new, segment('t2', 8.4, 9.3, turn)], turn, OTHER, 3
    else:
        stored = heard('ja', (10, 11.2, WAKARI[:3]), (11.2, 12.5, WAKARI[3:]))
        answer = {**segment('yes', 14, 17, '\u306f\u3044'), **OTHER}
        new, other, who, count = [segment('whole', 10, 12.5, WAKARI), answer], '\u306f\u3044', OWNER, 1
    edge = [{**segment('first', 0, 4, KITCHEN), **OWNER}, {**segment('last', 30, 34, END), **OWNER}]
    await world.publish([edge[0], *({**s, **who} for s in stored), edge[1]], language='en')
    world.record(
        [edge[0], *({**who, **s, **(OTHER if s['id'] == 'yes' else who)} for s in new), edge[1]], language='en'
    )
    assert await world.go() == 'committed'
    assert [s['text'] for s in world.lines(world.card())].count(other) == count


@pytest.mark.asyncio
async def test_a_line_stays_when_a_guard_takes_the_stored_one_away(world):
    """The card turns out to be almost all English, so the guards leave out the few stored Japanese words. The new line
    that repeats them is then shown, and with it nothing is lost."""
    other = {'is_user': False, 'speaker': 'SPEAKER_01', 'speaker_id': 1, 'speaker_identity_status': 'not_user'}
    first, second = WAKARI[:3], WAKARI[3:]
    japanese = [{**s, **other} for s in heard('ja', (10, 12.5, first), (12.5, 15, second))]
    await world.publish([segment('p', 0, 1, 'hello'), *japanese], language='en')
    english = heard(
        'new', (0, 1, 'hello'), (2, 6, KITCHEN), (6, 9.5, END), (16, 20, 'the rent is nine hundred dollars')
    )
    whole = {**segment('whole', 10.4, 14.3, WAKARI), **other}
    loop = [{**s, **other} for s in heard('tv', *((at, at + 0.8, 'turn it up now please') for at in (6.1, 7.1, 8.1)))]
    world.record([*english[:3], whole, english[3], *loop], language='en')
    assert await world.go() == 'committed'
    shown = [s['text'] for row in world.cards() for s in world.lines(row['id'])]
    assert WAKARI in shown and {KITCHEN, END, 'the rent is nine hundred dollars'} <= set(shown)
    assert shown.count('turn it up now please') == 1  # the guards still have their say


@pytest.mark.parametrize('pause', [0.2, 1.4, 1.9, 6.0])
@pytest.mark.parametrize('whole', [True, False], ids=['a-line', 'with-the-next'])
def test_a_sentence_said_again_at_once_is_new(pause, whole):
    """The phone heard it once. Whichever of the two new lines the stored one answers for, the other is shown, also
    where the card's own check knows one of them by its text."""
    said, last = 'please call the doctor before lunch', 'thank you so much for doing that'
    card = heard('old', (0, 2.4, said), (4.8 + pause, 7.2 + pause, last))
    again = [(2.4 + pause, 4.8 + pause, said), (4.8 + pause, 7.2 + pause, last)]
    if not whole:
        again = [(2.4 + pause, 7.2 + pause, f'{said} {last}')]
    lines = heard('new', (0, 2.4, said), *again)
    assert len(added(card, lines)) == (0 if whole and pause < 2 else 1)


@pytest.mark.parametrize('pause', [2.1, 3.5, 6.0])
def test_a_sentence_said_again_after_a_reconnect_is_new(pause):
    """The next recording starts with the sentence the last one ended with, and the phone missed it there."""
    before, said = ' '.join(speech(12)), ' '.join(speech(8, seed=2))
    card = heard('old', (0, 4.8, before), (5, 8.2, said))
    first, second = heard('a', (0, 4.8, before), (5, 8.2, said)), heard('b', (8.2 + pause, 11.4 + pause, said))
    assert added(card, first, second) == added(card, second, first) == ['b0']


def test_a_near_copy_the_card_leaves_out_uses_up_its_words():
    """The card's own check drops a line of the same moment that differs in one letter. The stored words then stand for
    that one, not also for the sentence said again."""
    said = 'my mother is coming to visit us next month with the kids'
    card = heard('old', (0, 4, said), (20, 24, END))
    copy, again = (2.9, 6.9, said.replace('kids', 'kid')), (0.4, 4.4, said)
    assert added(card, heard('new', copy, (20, 24, END))) == []
    assert added(card, heard('new', copy, (20, 24, END), (0, 8, f'{said} {said}'))) == ['new2']
    assert replaced_text.repeats([card_of(card)], {'r': recording_of('r', heard('new', copy, again))}) == {}


def test_a_corrected_line_is_compared_by_the_words_it_was_heard_with():
    """And a line that now says what its owner corrected it to is the card's own check's to find: nothing of it is cut."""
    was, now = 'Dr Corbi will call you tomorrow', 'I have to phone Doctor Corby myself'
    line = {**segment('old', 0, 4.8, now), 'original_text': was}
    around = heard('end', (20, 24, END))
    assert added([line, *around], heard('new', (0, 4.8, was), (20, 24, END))) == []
    assert added([line, *around], heard('new', (0, 4.8, now), (20, 24, END))) == []
    # Also in a line that goes on with the next stored one.
    card = [line, segment('next', 4.8, 7, 'around three or four')]
    assert added(card, heard('new', (0, 7, f'{was} around three or four'))) == []
    longer = heard('new', (0, 6.8, f'{now} at three'), (20, 24, END))
    assert added([line, *around], longer) == ['new0']


@pytest.mark.parametrize('how', ['undecoded', 'gone'])
def test_a_recording_that_cannot_be_read_answers_for_nothing(how):
    """Its last sentence is on the card. The next recording begins with the same words at once, and its phone missed
    that. Nobody can say that the stored line was replaced, so it is shown."""
    first, said, more = ' '.join(speech(4, seed=3)), ' '.join(speech(6)), ' '.join(speech(12, seed=2))
    card = heard('old', (0, 2, f'{first} {said}'), (12, 16.8, more))
    y = recording_of('y', heard('new', (2.1, 3.3, said), (12, 16.8, more)))
    y['claims'][0]['start'] += timedelta(seconds=2.1)
    x = {**recording_of('x', card[:1]), 'transcript_segments': 'not decoded'}
    found = replaced_text.repeats([card_of(card)], {'x': x, 'y': y} if how == 'undecoded' else {'y': y})
    assert found == {'card': {('y', 'new1')}}


def test_only_a_recording_of_the_card_replaces_its_text():
    said = ' '.join(speech(12))
    recording = recording_of('r', heard('new', (0, 4.8, said)))
    assert replaced_text.repeats([card_of(heard('old', (0, 4.8, said)))], {'r': recording}) == {'card': {('r', 'new0')}}
    recording['recorded_start'] = recording.pop('started_at')
    assert replaced_text.repeats([card_of(heard('old', (0, 4.8, said)))], {'r': recording}) == {'card': {('r', 'new0')}}
    recording['claims'][0]['conversation_id'] = 'another'
    assert replaced_text.repeats([card_of(heard('old', (0, 4.8, said)))], {'r': recording}) == {}
    mine = recording_of('m', heard('mine', (6, 10.8, ' '.join(speech(12, seed=2)))))
    mine['claims'][0]['start'] = T0
    assert replaced_text.repeats([card_of(heard('old', (0, 4.8, said)))], {'r': recording, 'm': mine}) == {}


def test_only_a_new_line_with_an_id_is_left_out():
    """Nothing can name one without."""
    said = ' '.join(speech(12))
    card, new = card_of(heard('old', (0, 4.8, said))), heard('new', (0.5, 5.3, said))
    assert replaced_text.repeats([card], {'r': recording_of('r', new)}) == {'card': {('r', 'new0')}}
    assert replaced_text.repeats([card], {'r': recording_of('r', [{**new[0], 'id': None}])}) == {}


def test_a_line_the_recording_still_holds_answers_for_nothing():
    """Nor do the later pieces of one the final pass split: they have ids of their own."""
    words = speech(12)
    line = segment('one', 0, 4.8, ' '.join(words))
    pieces = [
        segment('one', 0, 2.4, ' '.join(words[:6])),
        segment(split_segment_id('one', 1), 2.4, 4.8, ' '.join(words[6:])),
    ]
    again = segment('two', 2.6, 5.2, ' '.join(words[6:]))
    for card in ([line], pieces):
        assert replaced_text.repeats([card_of(card)], {'r': recording_of('r', [line, again])}) == {}


@pytest.mark.asyncio
async def test_a_full_card_that_can_still_append_gives_away_no_repeated_line(world):
    """The card has no room left (``locked_append``). Its replaced text and later speech arrive together: the later
    speech gets a card of its own, without a line this card already shows."""
    said = texts(4) + texts(2, seed=2)
    whole = phone(*said, step=5.0)
    cid = await world.publish(whole[:4])
    world.fill(cid, room=200)
    before = deepcopy(world.lines(cid))
    world.record(server(whole, 6))
    assert await world.go() == 'committed'
    assert world.lines(cid) == before
    assert len(world.cards()) == 2 and sorted(world.words()) == sorted(' '.join(said).split())


@pytest.mark.asyncio
@pytest.mark.parametrize('missed', [0, 40], ids=['nothing-missed', 'words-missed-inside'])
async def test_speech_beside_a_card_that_cannot_grow_repeats_no_line_of_it(world, monkeypatch, missed):
    """``full_card``: the card stays as it is. The later speech gets its own card, without a line the full one shows."""
    monkeypatch.setenv('CONVERSATIONS_V3_HEAD_SET_ASIDE', 'on')
    monkeypatch.setattr(rollout_cohorts, '_membership_resolver', lambda uid, name, **kw: name == 'v3-full-cards')
    said, later = texts(4), ' '.join(speech(12, seed=3))
    whole = phone(*said)
    cid = await world.publish(whole)
    row = world.strict.rows[path(cid)]
    row.update({planner.CUT_FIELD: row['finished_at'] + timedelta(seconds=280), 'manual_end': True})
    world.fill(cid, room=0)
    before = deepcopy(world.lines(cid))
    if missed:  # these can only stay owed: the audio inside the card is the card's
        whole.insert(2, segment('missed', 15, 19, ' '.join(speech(missed, seed=2))))
    # The server times the card's last words after its end.
    missing = [whole.pop(2)] if missed else []
    world.record([*server(whole, 6, shift=1.2), *missing, *server(phone(later, at=40.0, name='later'), name='late')])
    assert await world.go() == 'committed'
    assert world.lines(cid) == before and len(world.cards()) == 2
    assert sorted(world.words()) == sorted(' '.join([*said, later]).split())


def test_both_ways_to_split_a_full_card_give_away_the_same_lines():
    said = texts(2)
    card = card_of(heard('old', (0, 4.8, said[0]), (12, 16.8, said[1])))
    words = said[0].split()
    new = heard('new', (0, 2.4, ' '.join(words[:6])), (2.4, 4.8, ' '.join(words[6:])), (9, 11.8, said[0]))
    recordings = {'r': recording_of('r', new)}
    recordings['r']['claims'] = [  # in one-second pieces no line lies whole in the audio only this card can play
        {'conversation_id': 'card', 'start': T0 + timedelta(seconds=i), 'end': T0 + timedelta(seconds=i + 1)}
        for i in range(17)
    ]
    window = {'lines': lines_of('r', new), 'title': 'Talk', 'kind': 'conversation', 'finished': True}
    window.update(line='', emoji='💬', sections=[], people=[])
    rebuilt = planner.build('synthetic', window, recordings, row_of('card', card['transcript_segments']))
    late = locked_append.split(window, card, recordings)[1]
    assert late == full_card.split(window, card, rebuilt, recordings)[1]
    assert [line['segment']['id'] for line in late] == ['new2']


def row_of(cid, lines, **fields):
    end = T0 + timedelta(seconds=max(s['end'] for s in lines))
    return {**card_of(lines), 'id': cid, 'finished_at': end, 'status': 'completed', 'v3_derived': True, **fields}


def test_an_open_card_is_rebuilt_from_the_whole_new_text():
    """It drops its old lines, so nothing on it may stand for the new ones."""
    recording = recording_of('r', heard('new', (0, 4, KITCHEN)))
    card = row_of('card', heard('old', (0, 4, KITCHEN)), v3_unlocked=True)
    window = {'lines': lines_of('r', recording['transcript_segments']), 'title': 'Talk', 'finished': True}
    window.update(sections=[], people=[], kind='conversation')
    windows = planner.preserve_finished_windows(
        [window], {'card': card}, {'r': recording}, now=T0 + HOUR, protect_provisional=True, held=['card']
    )
    assert [[line['text'] for line in w['lines']] for w in windows] == [[KITCHEN]]


@pytest.mark.asyncio
async def test_an_open_card_shows_the_new_text_only(world):
    said = phone(*texts(11), step=60.0)
    world.now = T0 + timedelta(seconds=620)
    world.record(said, status='in_progress')
    assert await world.go(after=timedelta(seconds=20)) == 'committed'
    assert planner.is_unlocked(world.strict.rows[path(world.card())])
    new = server(said, 6)
    world.record(new, status='in_progress')
    assert await world.go(after=timedelta(seconds=20)) == 'committed'
    assert [s['id'] for s in world.lines(world.card())] == [s['id'] for s in new]
