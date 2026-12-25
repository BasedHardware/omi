"""A finished card shows each word once when the server's own transcript replaces the phone's words.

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
@pytest.mark.parametrize('size', [None, 7, 24], ids=['same-lines', 'shorter-lines', 'longer-lines'])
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
    world.record(server(said, 7, shift=late))
    assert await world.go() == 'committed'
    words = world.words()
    assert all(words.count(word) >= 1 for word in ' '.join(heard).split())
    assert len(words) == len(' '.join(heard).split()) * 2 - len(heard[6].split())


@pytest.mark.asyncio
async def test_the_kill_switch_restores_the_old_behaviour(world, monkeypatch):
    said = phone(*texts())
    await world.publish(said)
    monkeypatch.setenv(replaced_text.REPLACED_TEXT_ONCE_ENV, 'off')
    world.record(server(said, 7))
    assert await world.go() == 'committed'
    assert len(world.words()) == 2 * 72


@pytest.mark.asyncio
async def test_a_pass_logs_one_line_of_counts_for_a_card(world, caplog):
    said = phone(*texts())
    await world.publish(said)
    caplog.set_level('INFO')
    world.record(server(said, 7))
    assert await world.go() == 'committed'
    logged = [r.getMessage() for r in caplog.records if 'v3_replaced_text_once' in r.getMessage()]
    assert logged == [f'event=v3_replaced_text_once hidden={len(server(said, 7))} trimmed=0']


@pytest.mark.asyncio
@pytest.mark.parametrize('size', [None, 7])
async def test_new_speech_in_the_replaced_text_is_added(world, size):
    """The phone missed a whole stretch in the middle; the card gains exactly those words, in place."""
    heard = texts(8)
    said = phone(*heard)
    cid = await world.publish([*said[:3], *said[4:]])
    world.record(server(said, size))
    assert await world.go() == 'committed'
    assert (world.card(), world.words()) == (cid, ' '.join(heard).split())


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
    world.record(server([*a, *phone('some new words', at=31.0, name='late')], 7))
    assert await world.go() == 'committed'
    shown = world.words()
    assert [shown.count(word) for word in ' '.join([*heard, 'some new words']).split()] == [1] * 39


@pytest.mark.parametrize('how', ['undecoded', 'gone'])
def test_a_recording_that_cannot_be_read_answers_for_nothing(how):
    """Its last sentence is on the card. The next recording begins with the same one at once, and its phone missed that.
    Nobody can say that the stored line was replaced, so both stay."""
    said, more = ' '.join(speech(8)), ' '.join(speech(12, seed=2))
    card = card_of([segment('x0', 0, 2.4, said), segment('y0', 12, 16.8, more)])
    x = {**recording_of('x', [segment('x0', 0, 2.4, said)]), 'transcript_segments': 'not decoded'}
    y = recording_of('y', [segment('new0', 2.6, 5, said), segment('new1', 12, 16.8, more)])
    y['claims'][0]['start'] += timedelta(seconds=2.6)
    found = replaced_text.repeats([card], {'x': x, 'y': y} if how == 'undecoded' else {'y': y})
    assert found['card'].words == {('y', 'new1'): [False] * 12} and found['card'].answered == {'y0'}


@pytest.mark.asyncio
@pytest.mark.parametrize('heard', ['both', 'one'])
async def test_a_sentence_said_twice_stays_twice(world, heard):
    """A person really says the same sentence twice, ten seconds apart. Each stored sentence answers for one new
    one: both stay, also when the phone heard only one of them."""
    first, second, last = texts(3)
    said = phone(first, second, second, last)
    await world.publish(said if heard == 'both' else [*said[:2], said[3]])
    world.record(server(said, 7))
    assert await world.go() == 'committed'
    assert sorted(world.words()) == sorted(' '.join([first, second, second, last]).split())


@pytest.mark.asyncio
@pytest.mark.parametrize('again', [1, 6, 12])
@pytest.mark.parametrize('full', [False, True], ids=['room', 'full'])
async def test_a_sentence_the_phone_heard_once_inside_a_longer_line_stays_twice(world, monkeypatch, again, full):
    """The server writes one line, "A S S B". Only the second S is new. It has the words and the place of the stored S,
    which has already answered for the first one, so the card's own append check must not drop it."""
    before, after = texts(2)
    said = 'yes' if again == 1 else ' '.join(speech(again, seed=3))
    heard = phone(before, said, after, step=6.0)
    if full:
        monkeypatch.setattr(size_check, 'storable', lambda *args: True)
        monkeypatch.setattr(locked_append, 'overflows', lambda *args: 'evidence')
    await world.publish(heard)
    whole = segment('srv0', 0, heard[-1]['end'], ' '.join([before, said, said, after]), scope='final:batch:unit-1')
    world.record([whole])
    assert await world.go() == 'committed'
    assert sorted(world.words()) == sorted(' '.join([before, said, said, after]).split())


@pytest.mark.asyncio
@pytest.mark.parametrize('pause', [0.6, 1.4, 1.9])
@pytest.mark.parametrize('full', [False, True], ids=['room', 'full'])
async def test_a_sentence_said_again_at_the_start_of_a_longer_line_stays_twice(world, monkeypatch, pause, full):
    """The phone heard only the first of two sayings, the server only the second, in one line with the sentence after
    it. Cut to its new words that line has the text of the stored first saying and starts within 2 seconds of its end,
    so the card's own append check must not take the one for the other."""
    greeting = 'good morning daniel I have one small thing for you'
    said = 'please call the doctor before lunch tomorrow and ask about the test results'
    thanks = 'thank you so much for doing that for me today'
    end = 26.3 + pause
    heard = [segment('p0', 10, 13.8, greeting), segment('p1', 14, 18, said), segment('p2', end - 4, end, thanks)]
    if full:
        monkeypatch.setattr(size_check, 'storable', lambda *args: True)
        monkeypatch.setattr(locked_append, 'overflows', lambda *args: 'evidence')
    await world.publish(heard)
    lines = [('s0', 10, 13.8, greeting), ('s1', 18 + pause, end, f'{said} {thanks}')]
    world.record([segment(*line, scope='final:batch:unit-1') for line in lines])
    assert await world.go() == 'committed'
    assert sorted(world.words()) == sorted(' '.join([greeting, said, said, thanks]).split())


@pytest.mark.asyncio
async def test_a_sentence_said_again_after_a_silence_inside_a_line_stays_twice(world):
    """The phone heard the first saying, the server the second one 14 seconds later, in one line with the greeting."""
    greeting = 'good morning daniel I have one small thing for you'
    said = 'please call the doctor before lunch tomorrow and'
    thanks = 'thank you so much for doing that for me today'
    await world.publish(
        [segment('p0', 10, 13.8, greeting), segment('p1', 14, 16.6, said), segment('p2', 33.5, 37.5, thanks)]
    )
    lines = [('s0', 10, 33.2, f'{greeting} {said}'), ('s1', 33.5, 37.5, thanks)]
    world.record([segment(*line, scope='final:batch:unit-1') for line in lines])
    assert await world.go() == 'committed'
    text = ' '.join(world.words())
    assert text.count(said) == 2 and text.count(thanks) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize('size', [None, 46, 52])
async def test_a_long_passage_said_again_stays_twice(world, size):
    """The phone heard only the first of two copies of a passage; the server heard both, in other lines."""
    first, last = texts(2)
    said = ' '.join(speech(40, seed=4))
    one, two = (segment(f'say{i}', 6 + i * 18, 22 + i * 18, said) for i in range(2))
    end = two['end'] + 1
    around = [*phone(first), segment('last', end, end + 4.8, last)]
    await world.publish([around[0], one, around[1]])
    world.record(server([around[0], one, two, around[1]], size))
    assert await world.go() == 'committed'
    assert sorted(world.words()) == sorted(' '.join([first, said, said, last]).split())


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
    world.record(server(said, 7))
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
    world.record(server(a, 7))
    assert await world.go() == 'committed'
    assert world.lines(cid) == before


@pytest.mark.asyncio
@pytest.mark.parametrize('shift', [0.0, 1.2, 4.0])
async def test_a_card_its_owner_deleted_does_not_come_back(world, shift):
    """Nor do its last words, when the server times them after the card's end."""
    said = phone(*texts())
    cid = await world.publish(said)
    world.strict.rows[path(cid)].update(deleted=True, deleted_at=world.now)
    world.record(server(said, 7, shift=shift))
    await world.go()
    assert world.cards() == []


@pytest.mark.asyncio
@pytest.mark.parametrize('edge', ['wider', 'later', 'a day late'])
async def test_a_line_across_the_edge_of_the_card_makes_no_second_card(world, edge):
    """The server times the last words after the card's end. They are on the card, so they stay with it."""
    said = phone(*texts())
    cid = await world.publish(said)
    before = deepcopy(world.lines(cid))
    new = server(said, 7, shift=0.0 if edge == 'wider' else 1.2)
    if edge == 'wider':
        new[-1]['end'] += 1.5
    if edge == 'a day late':
        world.now += timedelta(days=1)
    world.record(new)
    assert await world.go() == 'committed'
    assert world.card() == cid and world.lines(cid) == before


@pytest.mark.asyncio
async def test_new_words_a_full_card_cannot_take_go_to_the_next_one(world):
    """The card has no room left. A server line that starts inside it and goes on after its end brings ten new words:
    they get a card of their own, and nothing is lost or shown twice."""
    said = speech(60)
    cid = await world.publish(phone(*(' '.join(said[i : i + 12]) for i in range(0, 48, 12)), step=5.0))
    world.fill(cid, room=200)
    before = deepcopy(world.lines(cid))
    whole = phone(*(' '.join(said[i : i + 12]) for i in range(0, 48, 12)), ' '.join(said[48:]), step=5.0)
    world.record(server(whole, 20))
    assert await world.go() == 'committed'
    assert world.lines(cid) == before
    assert len(world.cards()) == 2 and sorted(world.words()) == sorted(said)


@pytest.mark.asyncio
async def test_a_card_with_little_room_keeps_the_new_words_inside_it(world):
    """The owner ended the conversation 280 s after its last word, so later speech belongs to it too, but that no
    longer fits. The words the phone missed inside the card stay on it; only the later speech moves on."""
    heard = texts(4)
    missed, later = speech(6, seed=2), texts(8, 24, seed=3)
    said = phone(*heard)
    cid = await world.publish(said)
    row = world.strict.rows[path(cid)]
    row.update({service.planner.CUT_FIELD: row['finished_at'] + timedelta(seconds=280), 'manual_end': True})
    world.fill(cid, room=1200)
    said[1] = segment('phone1', 10, 17.2, ' '.join([heard[1], *missed]))
    world.record(server([*said, *phone(*later, at=60.0, name='later')]))
    assert await world.go() == 'committed'
    shown = [w for s in world.lines(cid) for w in s['text'].replace('…', ' ').split()]
    assert shown == ' '.join([*heard[:2], *missed, *heard[2:]]).split()
    assert sorted(world.words()) == sorted(' '.join([*heard, *missed, *later]).split())


@pytest.mark.asyncio
async def test_speech_beside_a_card_that_cannot_grow_has_only_its_new_words(world, monkeypatch):
    """Words the phone missed inside the card would make it too large to store, so it stays as it is and its recording
    stays owed (``full_card``). The later speech gets its own card, without the words this one shows."""
    monkeypatch.setenv('CONVERSATIONS_V3_HEAD_SET_ASIDE', 'on')
    monkeypatch.setattr(rollout_cohorts, '_membership_resolver', lambda uid, name, **kw: name == 'v3-full-cards')
    heard, missed, later = texts(4), speech(40, seed=2), ' '.join(speech(12, seed=3))
    said = phone(*heard)
    cid = await world.publish(said)
    row = world.strict.rows[path(cid)]
    row.update({planner.CUT_FIELD: row['finished_at'] + timedelta(seconds=280), 'manual_end': True})
    world.fill(cid, room=0)
    before = deepcopy(world.lines(cid))
    said[1] = segment('phone1', 10, 19, ' '.join([heard[1], *missed]))
    said[3] = segment('phone3', 30, 39.6, f'{heard[3]} {later}')
    world.record([{**line, 'id': f'srv{i}'} for i, line in enumerate(said)])
    assert await world.go() == 'committed'
    assert world.lines(cid) == before and len(world.cards()) == 2
    assert sorted(world.words()) == sorted(' '.join([*heard, later]).split())


# The comparison itself, on one card and its recordings.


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


def told(card_lines, *recordings):
    """Per recording line: the text that is added to the card, or None."""
    rows = {f'r{i}': recording_of(f'r{i}', lines) for i, lines in enumerate(recordings)}
    words = replaced_text.repeats([card_of(card_lines)], rows).get('card', replaced_text.NOTHING).words
    lines = [line for rid, row in rows.items() for line in lines_of(rid, row['transcript_segments'])]
    return {
        line['segment']['id']: None if line.get(sync_repeats.HIDDEN) else line['text']
        for line in replaced_text.trim(lines, words)
    }


def test_only_the_new_words_of_a_line_are_added():
    said = speech(20)
    card = [segment('old', 0, 5.6, ' '.join(said[:14]))]
    (added,) = told(card, [segment('new', 0, 8, ' '.join(said))]).values()
    assert added.replace('…', '').split() == said[14:]


def test_two_recognisers_that_disagree_on_a_word_show_the_stored_one():
    said = speech(14)
    other = [*said[:6], said[6][:-1] + 'x', *said[7:]]
    assert told([segment('old', 0, 5.6, ' '.join(said))], [segment('new', 0, 5.6, ' '.join(other))]) == {'new': None}


SMALL_FACTS = {
    'amount': (
        'the total for the repair comes to about',
        'the total for the repair comes to about 450 dollars',
        '450 dollars',
    ),
    'time': ('call the doctor', 'call the doctor at three', 'at three'),
    'negation': ('sign the contract', "don't sign the contract", "don't"),
    'middle': ('we can meet on friday if you want to come', 'we can not meet on friday if you want to come', 'not'),
    'chinese': (
        '\u8fd9\u4e2a\u836f\u4e00\u5929\u53ef\u4ee5\u5403',
        '\u8fd9\u4e2a\u836f\u4e00\u5929\u53ef\u4ee5\u5403\u4e09\u6b21',
        '\u4e09\u6b21',
    ),
    'japanese': (
        '\u85ac\u3092\u98f2\u3093\u3067\u306f',
        '\u85ac\u3092\u98f2\u3093\u3067\u306f\u3060\u3081',
        '\u3060\u3081',
    ),
}


@pytest.mark.parametrize('card, heard, missed', SMALL_FACTS.values(), ids=SMALL_FACTS)
def test_one_or_two_words_the_card_does_not_show_are_added(card, heard, missed):
    """Two small words can turn a sentence around. Only its other words are repeats."""
    before, after = ' '.join(speech(10)), ' '.join(speech(10, seed=2))
    old = [segment('old0', 0, 4, before), segment('old1', 5, 9, card), segment('old2', 10, 14, after)]
    new = [segment('new0', 0, 4, before), segment('new1', 5, 9.5, heard), segment('new2', 10, 14, after)]
    assert told(old, new) == {'new0': None, 'new1': missed, 'new2': None}
    assert told(old[1:2], new[1:2]) == {'new1': missed}  # also with nothing around it


@pytest.mark.parametrize(
    'stored, heard, added',
    [
        ('what ever', 'whatever', None),
        ('the big con venience store on the corner', 'the big convenience store on the corner', None),
        ('yes please', 'no thanks', 'no thanks'),  # two people answered at once
        ('fifty', '15', '15'),
    ],
)
def test_another_wording_of_the_same_speech_is_not_added(stored, heard, added):
    """Two recognisers often write the same sounds differently. Words that sound different are different words."""
    said = speech(12)
    card = [segment('old', 0, 5.2, ' '.join([*said[:6], stored, *said[6:]]))]
    assert told(card, [segment('new', 0, 5.2, ' '.join([*said[:6], heard, *said[6:]]))]) == {'new': added}


@pytest.mark.parametrize(
    'stored, heard, added',
    [
        ('whatefer', 'whatever not', 'not'),
        ('there car', 'their car now', 'now'),
        # A number that looks alike is another number.
        ('take 15 milligrams', 'take 150 miligrams', '150'),
        ('room 20', 'room 200', '200'),
        ('at gate b12', 'at gate b2', 'b2'),
    ],
)
def test_a_missed_word_beside_a_misheard_one_is_added(stored, heard, added):
    said = speech(12)
    card = [segment('old', 0, 5.2, ' '.join([*said[:6], stored, *said[6:]]))]
    assert told(card, [segment('new', 0, 6, ' '.join([*said[:6], heard, *said[6:]]))]) == {'new': added}


def test_other_words_of_another_moment_do_not_answer_for_a_new_one():
    """A long silence between the same two sentences: what the card shows at its start says nothing about its end."""
    before, after = ' '.join(speech(10)), ' '.join(speech(10, seed=2))
    old = [segment('old0', 0, 4, before), segment('old1', 5, 5.4, 'yep'), segment('old2', 100, 104, after)]
    new = [segment('new0', 0, 4, before), segment('new1', 95, 95.4, 'yes'), segment('new2', 100, 104, after)]
    assert told(old, new) == {'new0': None, 'new1': 'yes', 'new2': None}


def test_another_wording_answers_once():
    """The stored "yes" stands for the "yep" of its moment, so nothing is left for the "yes" after the sentence."""
    before, after = ' '.join(speech(6)), ' '.join(speech(6, seed=2))
    old = [segment('old0', 0, 2.4, before), segment('old1', 3, 3.3, 'yes'), segment('old2', 3.5, 5, after)]
    new = [segment('new0', 0, 2.4, before), segment('new1', 3, 3.3, 'yep'), segment('new2', 3.5, 5, after)]
    new.append(segment('new3', 5.1, 5.4, 'yes'))
    assert told(old, new) == {'new0': None, 'new1': None, 'new2': None, 'new3': 'yes'}


def test_another_wording_is_found_when_the_clock_runs_a_little_off():
    """The words around it tell where it was said."""
    before, after = (' '.join(speech(16, seed=seed)) for seed in (1, 2))
    old = [segment('old', 0, 14.4, f'{before} all sea the {after}')]
    assert told(old, [segment('new', 8, 22.4, f'{before} all see the {after}')]) == {'new': None}


def test_a_disagreement_in_the_middle_of_a_longer_line_does_not_end_the_repeat():
    said, other = speech(8), speech(20, seed=2)
    card = [segment('old', 4, 7.6, ' '.join([*said[:4], 'convenience', *said[4:]]))]
    line = [*other[:10], *said[:4], 'convenient', *said[4:], *other[10:]]
    (added,) = told(card, [segment('new', 0, 11.6, ' '.join(line))]).values()
    assert added.replace('…', ' ').split() == other


def test_lines_in_another_order_are_still_repeats():
    """Where people talk over each other the two texts can order the lines differently."""
    one, two = ' '.join(speech(8)), ' '.join(speech(8, seed=2))
    card = [segment('old0', 0, 3.2, one), segment('old1', 2, 5.2, two)]
    assert told(card, [segment('new0', 1, 4.2, two), segment('new1', 2, 5.2, one)]) == {'new0': None, 'new1': None}


def test_a_sentence_repeated_at_once_is_new_the_second_time():
    said = ' '.join(speech(8))
    new = [segment('new0', 0, 3.2, said), segment('new1', 4, 7.2, said)]
    assert told([segment('old', 0, 3.2, said)], new) == {'new0': None, 'new1': said}


def test_a_few_words_shared_by_different_sentences_stay():
    heard = 'my brother said we went there every single summer'
    assert told([segment('old', 0, 2.4, 'then we went there by bus')], [segment('new', 1, 4.6, heard)]) == {
        'new': heard
    }


def test_a_short_line_between_two_repeated_ones_is_kept():
    """Nothing on the card stands for the answer the phone missed, however short it is."""
    said = speech(12)
    before, after = ' '.join(said[:6]), ' '.join(said[6:])
    card = [segment('old0', 0, 2.4, before), segment('old1', 5, 7.4, after)]
    new = [segment('new0', 0, 2.4, before), segment('yes', 3, 3.3, 'yes'), segment('new1', 5, 7.4, after)]
    assert told(card, new) == {'new0': None, 'yes': 'yes', 'new1': None}
    card.insert(1, segment('old2', 3, 3.3, 'yep'))  # the phone heard the answer, as another word
    assert told(card, new) == {'new0': None, 'yes': None, 'new1': None}


def test_the_same_sentence_later_is_new_speech():
    """The words are the same, but the card has them once and more than ten seconds earlier."""
    sentence = ' '.join(speech(8))
    card = [segment('old', 0, 3.2, sentence)]
    new = [segment('new0', 0, 3.2, sentence), segment('new1', 14, 17.2, sentence)]
    assert told(card, new) == {'new0': None, 'new1': sentence}
    assert told(card, new[1:]) == {'new1': sentence}


def test_text_without_spaces_is_compared_too():
    said = '\u4eca\u65e5\u306f\u3068\u3066\u3082\u3044\u3044\u5929\u6c17\u3067\u3059\u306d\u6563\u6b69\u306b\u884c\u304d\u307e\u3057\u3087\u3046'
    half = len(said) // 2
    new = [segment('new0', 0, 2, said[:half]), segment('new1', 2, 4, said[half:])]
    assert told([segment('old', 0, 4, said)], new) == {'new0': None, 'new1': None}


def test_a_line_the_recording_still_holds_is_no_replaced_text():
    """Without replaced text on the card nothing is compared: the usual checks decide, as before."""
    said = ' '.join(speech(12))
    line = segment('same', 0, 4.8, said)
    assert told([line], [line, segment('again', 6, 10.8, said)]) == {'same': said, 'again': said}


def test_the_pieces_of_a_split_line_are_not_replaced_text():
    """The final pass can split a stored line; its later pieces have ids of their own, but their line is still in the
    recording."""
    words = speech(12)
    line = segment('one', 0, 4.8, ' '.join(words))
    pieces = [
        segment('one', 0, 2.4, ' '.join(words[:6])),
        segment(split_segment_id('one', 1), 2.4, 4.8, ' '.join(words[6:])),
    ]
    again = segment('two', 5, 7.4, ' '.join(words[6:]))  # the end of the sentence, said again at once
    assert told(pieces, [line, again]) == {'one': line['text'], 'two': again['text']}


def test_a_corrected_line_is_compared_by_the_words_it_was_heard_with():
    said = ' '.join(speech(12))
    line = {**segment('old', 0, 4.8, 'My own words'), 'original_text': said}
    assert told([line], [segment('new', 0, 4.8, said)]) == {'new': None}


def test_another_recording_answers_for_its_own_words():
    """Two devices heard the same moment: the server's text of both repeats the one stored line."""
    said = ' '.join(speech(12))
    card = [segment('old', 0, 4.8, said)]
    assert told(card, [segment('a', 0, 4.8, said)], [segment('b', 0.4, 5.2, said)]) == {'a': None, 'b': None}


@pytest.mark.parametrize('pause', [-0.2, 0.2, 3.5, 6.0])
def test_a_sentence_said_again_after_a_reconnect_is_new(pause):
    """The next recording starts with the sentence the last one ended with, and the phone missed it there."""
    before, said = ' '.join(speech(12)), ' '.join(speech(8, seed=2))
    card = [segment('old0', 0, 4.8, before), segment('old1', 5, 8.2, said)]
    first = [segment('a0', 0, 4.8, before), segment('a1', 5, 8.2, said)]
    again = 8.2 + pause
    second = [segment('b', again, again + 3.2, said)]
    assert told(card, first, second) == {'a0': None, 'a1': None, 'b': said}
    assert told(card, second, first) == {'a0': None, 'a1': None, 'b': said}  # in whatever order they were loaded


def test_two_devices_share_a_stored_line_only_where_both_heard_it():
    """Each device missed the sentence once, at another moment. The card has it once, so one of them is new."""
    said, other = ' '.join(speech(8)), ' '.join(speech(12, seed=2))
    one = [segment('a0', 0, 3.2, said), segment('a1', 12, 16.8, other)]
    two = [segment('b0', 8, 11.2, said), segment('b1', 12.4, 17.2, other)]
    card = [segment('old0', 0, 3.2, said), segment('old1', 12, 16.8, other)]
    assert told(card, one, two) == {'a0': None, 'a1': None, 'b0': said, 'b1': None}


def test_a_second_device_beside_a_reconnected_one_shares_the_stored_line():
    """The first device reconnects between the two sentences; the second device hears only the last one."""
    said, other = ' '.join(speech(8)), ' '.join(speech(12, seed=2))
    card = [segment('old0', 0, 3.2, said), segment('old1', 10, 14.8, other)]
    second = [segment('b0', 10.4, 15.2, other)]
    added = told(card, [segment('a0', 0, 3.2, said)], [segment('a1', 10, 14.8, other)], second)
    assert added == {'a0': None, 'a1': None, 'b0': None}


@pytest.mark.parametrize('heard_by_the_phone', [0, 1])
def test_a_passage_repeated_two_minutes_later_is_new(heard_by_the_phone):
    """The phone missed one copy and the server misheard the other, so the wrong copy is the better match. Time
    decides, not how well they match."""
    said = speech(28)
    heard = [' '.join(said), ' '.join('zug' if i in (3, 9, 20) else word for i, word in enumerate(said))]
    if heard_by_the_phone == 0:
        heard.reverse()
    copies = [segment(f'new{i}', at, at + 11.2, heard[i]) for i, at in enumerate((20, 130))]
    at = copies[heard_by_the_phone]['start']
    added = told([segment('old', at, at + 11.2, ' '.join(said))], copies)
    assert added.pop(f'new{1 - heard_by_the_phone}') == ' '.join(said)
    assert set((added.popitem()[1] or '').replace('…', ' ').split()) <= {'zug'}


def test_another_wording_needs_a_stored_line_no_other_recording_answers_for():
    """The second device heard the sentence only the second time, and wrote it differently. The stored one is the
    first."""
    said, other, more = ('we can all see the old house', ' '.join(speech(12, seed=2)), ' '.join(speech(12, seed=3)))
    card = [segment('old0', 0, 4.8, more), segment('old1', 5, 7.8, said), segment('old2', 12, 16.8, other)]
    one = [segment('a0', 0, 4.8, more), segment('a1', 5, 7.8, said), segment('a2', 12, 16.8, other)]
    two = [segment('b0', 0.2, 5, more), segment('b1', 9, 11.8, 'we ken all sea the olt hause')]
    two.append(segment('b2', 12.2, 17, other))
    assert told(card, one, two)['b1'] == 'we ken all sea the olt hause'


@pytest.mark.parametrize('later, shown', [(0.3, None), (6.5, 'okay see you tomorrow then')])
def test_another_wording_of_one_moment_answers_for_no_later_one(later, shown):
    """The first device's new text misspells the stored line. The second device hears the same moment, or hears it said
    back a little later."""
    more, other = ' '.join(speech(12)), ' '.join(speech(12, seed=2))
    card = [segment('old0', 0, 4.8, more), segment('old1', 5, 7, 'okay see you tomorrow then')]
    one = [segment('a0', 0, 4.8, more), segment('a1', 5, 7, 'okey sea yu tomorow than')]
    two = [segment('b0', 0.3, 5.1, more), segment('b1', 5 + later, 7 + later, 'okay see you tomorrow then')]
    assert told([*card, segment('old2', 14, 18.8, other)], one, two)['b1'] == shown


def test_a_line_that_stands_for_another_wording_is_not_found_by_its_text():
    """The first device's new text misspells the stored line; the second hears it said back a second after its end."""
    said, wrong = 'okay then we will all see you at home tomorrow', 'okey than wi wil al sea yu ad hom tomorow'
    more, other = ' '.join(speech(12)), ' '.join(speech(12, seed=2))
    card = card_of([segment('old0', 0, 4.8, more), segment('old1', 5, 9, said), segment('old2', 18, 22.8, other)])
    one = [segment('a0', 0, 4.8, more), segment('a1', 5, 9, wrong)]
    again = segment('b1', 10.8, 14.8, said)
    recordings = {'one': recording_of('one', one), 'two': recording_of('two', [segment('b0', 0.3, 5.1, more), again])}
    compared = replaced_text.repeats([card], recordings)['card']
    assert 'old1' in compared.answered and ('two', 'b1') not in compared.words
    assert planner.present_in(card['transcript_segments'])(again)
    assert not planner.present_in(card['transcript_segments'], answered=compared.answered)(again)


def test_a_device_with_the_stored_wording_shares_a_line_another_device_misspells():
    """A number is never another wording, so the second device's line must be found by its own words."""
    more = ' '.join(speech(12))
    card = [segment('old0', 0, 4.8, more), segment('old1', 5, 8, 'we will meet on pier 15 tonight')]
    one = [segment('a0', 0, 4.8, more), segment('a1', 5, 8, 'wee wil meat onn peer tonite')]
    two = [segment('b0', 0.3, 5.1, more), segment('b1', 5.3, 8.3, 'we will meet on pier 15 tonight')]
    assert told(card, one, two) == {'a0': None, 'a1': None, 'b0': None, 'b1': None}


def test_another_wording_of_a_repeated_passage_needs_a_line_of_its_own():
    """One device heard only the end of the passage, the other the passage said again five seconds later. The one stored
    end stands for one of them, whichever comes first."""
    more, other = ' '.join(speech(12)), ' '.join(speech(12, seed=2))
    card = [segment('old0', 10, 14.8, more), segment('old1', 15, 17, 'okay see you tomorrow then')]
    card.append(segment('old2', 40, 44.8, other))
    one = [segment('a1', 13, 15, 'okey sea yu tomorow than'), segment('a2', 38, 42.8, other)]
    two = [segment('b0', 12.9, 17.7, more), segment('b1', 17.9, 19.9, 'okai cee u tomoro thenn')]
    two.append(segment('b2', 40, 44.8, other))
    added = told(card, one, two)
    assert (added.pop('a1') is None) != (added.pop('b1') is None)
    assert added == {'a2': None, 'b0': None, 'b2': None}


def test_the_next_pass_decides_the_same():
    """Two devices, and the second one goes on after the first. The first pass adds a line; the next one finds it on the
    card and must still compare the devices apart."""
    said, more, late = (' '.join(speech(8, seed=i)) for i in range(3))
    card = [segment('old0', 0, 3.2, said), segment('old1', 20, 23.2, late)]
    one = [segment('a0', 0, 3.2, said), segment('a1', 4, 7.2, more)]
    two = [segment('b0', 0.4, 3.6, said), segment('b1', 20, 23.2, late)]
    first = told(card, one, two)
    assert first == {'a0': None, 'a1': more, 'b0': None, 'b1': None}
    assert told([*card, segment('a1', 4, 7.2, more)], one, two) == {**first, 'a1': more}


def test_a_recording_of_another_card_is_not_compared():
    said = ' '.join(speech(12))
    recording = recording_of('r', [segment('new', 0, 4.8, said)])
    recording['claims'][0]['conversation_id'] = 'another'
    assert replaced_text.repeats([card_of([segment('old', 0, 4.8, said)])], {'r': recording}) == {}


def test_a_line_the_card_holds_takes_no_stored_words():
    """A sentence said twice: one line is unchanged, the other was replaced and is timed later. The replaced one
    answers for the new line, not for the unchanged one nearer to it."""
    sentence = ' '.join(speech(5))
    same, new = segment('same', 0, 2, sentence), segment('new', 4.8, 6.8, sentence)
    assert told([same, segment('old', 2.2, 4.2, sentence)], [same, new]) == {'same': sentence, 'new': None}


def test_the_word_a_line_was_added_for_does_not_pull_it_to_another_stored_line():
    """The phone misheard one word of a sentence and heard it right when it was said again. The word was added; its line
    keeps the stored words it had, or the second saying would lose them and gain the word too."""
    said = speech(7)
    sentence, misheard = ' '.join(said), ' '.join([*said[:3], 'xx', *said[4:]])
    card = [segment('old0', 0, 2.45, misheard), segment('old1', 2.8, 5.25, sentence)]
    heard = [segment('new0', 0, 2.45, sentence), segment('new1', 2.8, 5.25, sentence)]
    assert told(card, heard) == {'new0': said[3], 'new1': None}
    assert told([*card, segment('new0', 0, 2.45, said[3])], heard) == {'new0': None, 'new1': None}


def test_sentences_with_some_words_in_common_are_different_speech():
    said, other = speech(14), speech(14, seed=2)
    mixed = [word if i % 2 else other[i] for i, word in enumerate(said)]
    assert told([segment('old', 0, 5.6, ' '.join(said))], [segment('new', 0, 5.6, ' '.join(mixed))]) == {
        'new': ' '.join(mixed)
    }


def test_a_two_word_line_is_a_repeat_only_where_it_was_said():
    card = [segment('old', 10, 10.8, 'yes okay')]
    assert told(card, [segment('new', 11.2, 12, 'yes okay')]) == {'new': None}
    assert told(card, [segment('new', 15, 15.8, 'yes okay')]) == {'new': 'yes okay'}


def given_away(window, card, recordings):
    """The lines both ways to split a card at its size limits give away."""
    late = locked_append.split(window, card, recordings)[2]
    rebuilt = {'transcript_segments': [*card['transcript_segments'], *(line['segment'] for line in window['lines'])]}
    for row in recordings.values():  # in one-second pieces no line lies whole in the audio only this card can play
        row['claims'] = [
            {**claim, 'start': claim['start'] + timedelta(seconds=i), 'end': claim['start'] + timedelta(seconds=i + 1)}
            for claim in row['claims']
            for i in range(int((claim['end'] - claim['start']).total_seconds()))
        ]
    return late, full_card.split(window, card, rebuilt, recordings)[1]


def test_a_full_card_gives_away_a_sentence_said_again():
    first, said, last = (' '.join(speech(8, seed=i)) for i in range(3))
    card = [segment('old0', 0, 3.2, first), segment('old1', 4, 7.2, said), segment('old2', 12, 15.2, last)]
    new = [segment('new0', 0, 3.2, first), segment('new1', 4, 7.2, said), segment('new2', 7.6, 10.8, said)]
    new.append(segment('new3', 12, 15.2, last))
    window = {'lines': lines_of('r', new)}
    _, held, late = locked_append.split(window, card_of(card), {'r': recording_of('r', new)})
    assert [line['segment']['id'] for line in held] == ['new0', 'new1', 'new3'] and [l['text'] for l in late] == [said]
    late, rest = given_away(window, card_of(card), {'r': recording_of('r', new)})
    assert rest == late and len(rest) == 1


def test_a_full_card_gives_away_only_the_new_words():
    """Past the size limits new speech goes to a card of its own (``locked_append``): never words this card shows."""
    said = speech(26)
    card = [segment('old', 0, 8, ' '.join(said[:20]))]
    new = [segment('new0', 0, 5.6, ' '.join(said[:14])), segment('new1', 5.6, 10.4, ' '.join(said[14:]))]
    window = {'lines': lines_of('r', new)}
    lines, held, late = locked_append.split(window, card_of(card), {'r': recording_of('r', new)})
    assert [line['segment']['id'] for line in held] == ['new0']
    assert [line['text'].replace('…', '').split() for line in late] == [said[20:]]
    assert [id(line) for line in lines] == [id(line) for line in held + late]  # the pass finds its lines by identity
    late, rest = given_away(window, card_of(card), {'r': recording_of('r', new)})
    assert rest == late and len(rest) == 1


PILLS = 'please remember to take the blue pills'
FLAT, VISIT = 'so what do you think about the new apartment', 'well we could go and see it again on saturday'


@pytest.mark.asyncio
@pytest.mark.parametrize('full', [False, True], ids=['room', 'full-card'])
async def test_a_sentence_said_twice_shows_twice_when_each_text_has_another_one(world, monkeypatch, full):
    """The phone heard only the first, the server only the second. The sentences around them are timed alike in both, so
    the eight seconds between the two are no clock."""
    cid = await world.publish([segment('p0', 0, 4, FLAT), segment('p1', 5, 8, PILLS), segment('p2', 20, 24, VISIT)])
    if full:
        monkeypatch.setattr(service.locked_append, 'overflows', lambda *args: 'document')
    world.record([segment('n0', 0, 4, FLAT), segment('n1', 13, 16, PILLS), segment('n2', 20, 24, VISIT)])
    assert await world.go() == 'committed'
    assert [s['id'] for s in world.lines(cid)][:2] == ['p0', 'p1']
    assert world.words().count('pills') == 2


@pytest.mark.parametrize('apart', [2.5, 8.0])
def test_a_line_added_in_part_keeps_the_stored_words_that_stand_for_the_rest(apart):
    """The text after a reconnect lands first and shares a line; then the same sentence lands for the time before it.
    Were that one given the stored line, the added part could never get its other words back."""
    card = [segment('p0', 0, 4, FLAT), segment('p1', 13, 16, PILLS)]
    after = [segment('n1', 13, 17.4, f'{PILLS} right after breakfast')]
    before = [segment('n0', 0, 4, FLAT)]
    assert told(card, before, after) == {'n0': None, 'n1': 'right after breakfast'}
    card.append(segment('n1', 13, 17.4, 'right after breakfast'))
    before.append(segment('n9', 13 - apart, 16 - apart, PILLS))
    assert told(card, before, after) == {'n0': None, 'n9': PILLS, 'n1': None}


def test_a_line_added_in_part_is_not_added_again_when_the_card_starts_earlier():
    """The start of the card moves its lines by a rounding, and with it the time a stored line is known by."""
    card = [segment('p1', 5, 8, PILLS), segment('n1', 5, 9.400001, 'right after breakfast')]
    assert told(card, [segment('n1', 5, 9.4, f'{PILLS} right after breakfast')]) == {'n1': None}


@pytest.mark.parametrize('at', [3.2, 6.0])
def test_a_reply_with_the_words_of_a_reworded_sentence_is_new(at):
    """The card's "don't know" stands for the server's "dunno", so it is not left over for the reply."""
    card = [segment('p0', 0, 3, "i don't know what to cook tonight"), segment('p1', 12, 16, VISIT)]
    heard = [segment('n0', 0, 3, 'i dunno what to cook tonight'), segment('n1', at, at + 1, "I don't know")]
    assert told(card, [*heard, segment('n2', 12, 16, VISIT)]) == {'n0': None, 'n1': "I don't know", 'n2': None}


@pytest.mark.parametrize('late', [-8.0, 8.0])
def test_a_long_talk_on_a_clock_that_is_off_is_the_same_speech(late):
    """Said again, it could not start before it had ended. One sentence that far away is a sentence said again."""
    old = phone(*texts(8), step=5.0, at=20)
    heard = [*server(old, 7, shift=late), segment('later', 90, 94, VISIT)]
    assert {sid for sid, new in told(old, heard).items() if new} == {'later'}
    assert told(old[:1], server(old[:1], shift=late)) == {'srv0': old[0]['text']}


def test_a_talk_on_a_clock_more_than_ten_seconds_off_is_added_again():
    """So far apart nothing says that it is the same speech, however long it is. The words show twice, as before."""
    lines = phone(*texts(6), step=5.0)
    added = told(lines, server(lines, 9, shift=14.0))
    assert all(added.values()) and ' '.join(added.values()).split() == ' '.join(texts(6)).split()


def test_words_beside_a_silence_inside_a_line_can_be_timed_seconds_off():
    """The words are spread over the line, silence and all: here the two halves of a sentence, and a sentence that
    follows a sigh ten seconds before it."""
    first, second = texts(2, size=5)
    old = [segment('old0', 0, 2, first), segment('old1', 10, 12, second)]
    assert told(old, [segment('new', 0, 12, f'{first} {second}')]) == {'new': None}
    sentence = ' '.join(speech(6))
    line = [segment('new', 0, 12.4, f'hm {sentence}')]
    assert told([segment('old', 10, 12.4, sentence)], line) == {'new': 'hm'}


def test_a_passage_said_again_at_once_is_new_also_when_it_is_timed_half_a_second_early():
    passage = ' '.join(speech(20))
    assert told([segment('old', 0, 8, passage)], [segment('new', 7.5, 15.5, passage)]) == {'new': passage}


def test_other_words_after_a_silence_are_no_wording_of_what_was_said_before_it():
    """Both sides of the silence lie between the same two shown sentences."""
    before, after = ' '.join(speech(10)), ' '.join(speech(10, seed=2))
    old = [segment('o0', 0, 4, before), segment('o1', 5, 7, PILLS), segment('o2', 60, 64, after)]
    new = [segment('n0', 0, 4, before), segment('n1', 5, 5.8, 'um well'), segment('n2', 40, 42, PILLS)]
    new.append(segment('n3', 60, 64, after))
    assert told(old, new) == {'n0': None, 'n1': 'um well', 'n2': PILLS, 'n3': None}


def test_two_words_around_one_stored_wording_are_not_both_that_wording():
    before, after = ' '.join(speech(10)), ' '.join(speech(10, seed=2))
    old = [segment('o0', 0, 4, before), segment('o1', 10, 10.4, 'yep'), segment('o2', 20, 24, after)]
    new = [segment('n0', 0, 4, before), segment('n1', 8, 8.4, 'yes'), segment('n2', 12.2, 12.6, 'yes')]
    new.append(segment('n3', 20, 24, after))
    assert told(old, new) == {'n0': None, 'n1': None, 'n2': 'yes', 'n3': None}


def test_a_passage_said_again_with_one_more_shared_word_does_not_take_the_place_of_the_first():
    """The longest match pairs the stored passage with the second one, eight seconds on. The first one is still it."""
    start, passage = ' '.join(speech(8)), ' '.join(speech(24, seed=2))
    old = [segment('o0', 0, 2.7, f'{start} just'), segment('o1', 2.7, 9.9, passage)]
    new = [segment('n0', 0, 9.6, f'{start} {passage}'), segment('n1', 10.5, 18, f'just {passage}')]
    assert told(old, new) == {'n0': None, 'n1': f'just {passage}'}


REFILL = 'please call the pharmacy and ask about the refill before noon'
FLAT_VIEW = 'so what do you think about the new apartment downtown'


@pytest.mark.parametrize('later', [60, 300])
def test_a_line_after_a_silence_does_not_make_a_repeated_sentence_long(later):
    """Said twice ten seconds apart, each text has one. The line much later has a pause, so its words have no sure time,
    and the two texts could be out of step there by as much. That says nothing of a sentence before a silence."""
    end = later + 13.6
    old = [segment('o0', 20, 24, REFILL), segment('o1', later, later + 0.4, 'right')]
    old.append(segment('o2', later + 10, end, FLAT_VIEW))
    new = [segment('n0', 10, 14, REFILL), segment('n1', later, end, f'right {FLAT_VIEW}')]
    assert told(old, new) == {'n0': REFILL, 'n1': None}


def test_a_few_words_over_a_long_time_are_one_speech():
    """No word of such a line has a sure time, so the time between two of them is no silence."""
    old = [segment('o0', 0, 40, PILLS)]
    assert told(old, [segment('n0', 1, 41, f'{PILLS} now')]) == {'n0': 'now'}


@pytest.mark.parametrize('silence, added', [(2.0, None), (30.0, 'plis remembr tow tak thee bleu pils')])
def test_a_wording_takes_its_time_from_a_shown_word_beside_it(silence, added):
    """The long passage is one speech, timed eight seconds apart. After a silence that says nothing of what follows."""
    passage, at = ' '.join(speech(60)), 24 + silence
    old = [segment('o0', 0, 24, passage), segment('o1', at, at + 3, PILLS)]
    new = [segment('n0', 8, 32, passage), segment('n1', at + 8, at + 11, 'plis remembr tow tak thee bleu pils')]
    assert told(old, new) == {'n0': None, 'n1': added}


def test_a_wording_takes_its_time_from_the_word_after_it_when_the_one_before_is_far():
    passage = ' '.join(speech(60))
    old = [segment('o0', 0, 24, passage), segment('o1', 54, 57, PILLS), segment('o2', 57.2, 61, VISIT)]
    new = [segment('n0', 8, 32, passage), segment('n1', 54.5, 57.5, 'plis remembr tow tak thee bleu pils')]
    new.append(segment('n2', 57.7, 61.5, VISIT))
    assert told(old, new) == {'n0': None, 'n1': None, 'n2': None}


@pytest.mark.parametrize('pause', [0.3, 0.8, 1.5])
def test_a_sentence_said_again_at_once_is_not_another_wording_of_the_first(pause):
    """The card has the second one, in one line with what came after it. The new text has the first, in two lines."""
    said, start = REFILL.split(), ' '.join(speech(8))
    second = 17 + pause
    old = [segment('o0', 10, 13.8, start), segment('o1', second, second + 7, f'{REFILL} {FLAT_VIEW}')]
    new = [segment('n0', 10, 13.8, start), segment('n1', 14, 15.4, ' '.join(said[:6]))]
    new += [segment('n2', 15.4, 17, ' '.join(said[6:])), segment('n3', second + 3.2, second + 7, FLAT_VIEW)]
    assert told(old, new) == {'n0': None, 'n1': ' '.join(said[:6]), 'n2': ' '.join(said[6:]), 'n3': None}


@pytest.mark.parametrize('step', [3.6, 5.0, 8.0])
def test_a_sentence_said_three_times_stays_when_each_text_missed_one(step):
    """The two that each text has last longer than the time between them."""
    old = [segment(f'o{i}', step * i, step * i + 3.5, REFILL) for i in (0, 1)]
    new = [segment(f'n{i}', step * i, step * i + 3.5, REFILL) for i in (1, 2)]
    assert told(old, new) == {'n1': None, 'n2': REFILL}


def test_a_stored_line_belongs_to_the_recording_that_claims_its_middle():
    """The phone and the server can time the start of a recording a second apart."""
    old = [segment('o0', -1, 2, PILLS), segment('o1', 5, 9, FLAT)]
    assert told(old, [segment('n0', 0, 3, PILLS)]) == {'n0': None}
    assert told(old, [segment('n0', 0, 3, PILLS), segment('n1', 4, 5.2, 'so what do')]) == {
        'n0': None,
        'n1': 'so what do',
    }


def test_a_line_of_the_same_id_at_another_time_is_not_a_part_of_it():
    """An older version of the line: were it taken for a part added earlier, its later words would never show. Nor is a
    line of the same time with words of its own."""
    line, whole = segment('n1', 0, 4, f'{PILLS} right after breakfast'), f'{PILLS} right after breakfast'
    other = segment('p1', 20, 23, VISIT)
    assert told([segment('n1', 0, 2.8, PILLS), other], [line, segment('n2', 20, 23, VISIT)]) == {
        'n1': whole,
        'n2': None,
    }
    assert told([segment('n1', 0, 4, FLAT), other], [line, segment('n2', 20, 23, VISIT)]) == {'n1': whole, 'n2': None}


@pytest.mark.parametrize('heard', [PILLS, 'plis remembr tow tak thee bleu pils'], ids=['same-words', 'another-wording'])
def test_devices_a_little_apart_each_do_not_share_a_line_across_five_seconds(heard):
    """The first and the last are too far apart to have heard one saying, whatever a device between them heard."""
    before, after, other = (' '.join(speech(24, seed=seed)) for seed in (1, 2, 3))
    card = [segment('o0', 1, 10.6, before), segment('o1', 14.2, 17, PILLS), segment('o2', 20.6, 30.2, after)]

    def device(name, late, first, *more):
        rest = [segment(name + '2', 20.6 + late, 30.2 + late, text) for text in more]
        return [
            segment(name + '0', 1 + late, 10.6 + late, first),
            segment(name + '1', 14.2 + late, 17 + late, heard),
            *rest,
        ]

    added = told(card, device('a', -2.6, before), device('b', 0.0, before, after), device('c', 2.6, other, after))
    assert added == {'a0': None, 'a1': None, 'b0': None, 'b1': None, 'b2': None, 'c0': other, 'c1': heard, 'c2': None}


def row_of(cid, lines, **fields):
    end = T0 + timedelta(seconds=max(s['end'] for s in lines))
    return {**card_of(lines), 'id': cid, 'finished_at': end, 'status': 'completed', 'v3_derived': True, **fields}


def planned(existing, recording, **options):
    """What the planner makes of the recording's lines: (the card, or None) and the text it gets, per window."""
    lines = lines_of('r', recording['transcript_segments'])
    window = {'lines': lines, 'title': 'Talk', 'finished': True, 'sections': [], 'people': [], 'kind': 'conversation'}
    rows = {row['id']: row for row in existing}
    windows = planner.preserve_finished_windows([window], rows, {'r': recording}, now=T0 + HOUR, **options)
    return [(w.get('existing_id'), [line['text'] for line in w['lines']]) for w in windows]


def test_an_open_card_is_rebuilt_from_the_whole_new_text():
    """It drops its old lines, so nothing on it may stand for the new ones."""
    recording = recording_of('r', [segment('n0', 0, 4.4, f'{PILLS} tonight')])
    card = row_of('card', [segment('p0', 0, 3.9, PILLS)], v3_unlocked=True)
    assert [text for _, text in planned([card], recording, held=['card'])] == [[f'{PILLS} tonight']]


def test_a_line_another_card_holds_stays_with_that_card():
    """Though the card before it ends with the same word a moment earlier."""
    lines = [segment('n0', 0, 4, FLAT), segment('n1', 5, 5.4, 'yes'), segment('n2', 6, 9, VISIT)]
    recording = recording_of('r', lines)
    first = row_of('card', [segment('p0', 0, 4, FLAT), segment('p1', 4.1, 4.5, 'yes')])
    second = row_of('next', [segment('n1', 0, 0.4, 'yes'), segment('n2', 1, 4, VISIT)])
    second.update(started_at=T0 + timedelta(seconds=5), finished_at=T0 + timedelta(seconds=9))
    recording['claims'] = [
        {'conversation_id': 'card', 'start': T0, 'end': T0 + timedelta(seconds=4.5)},
        {'conversation_id': 'next', 'start': T0 + timedelta(seconds=5), 'end': T0 + timedelta(seconds=9)},
    ]
    assert planned([first, second], recording) == [('card', [FLAT]), ('next', ['yes', VISIT])]


def test_the_pieces_of_an_answered_line_are_not_found_by_their_joined_text():
    """The final pass split the stored line in two. Both have answered for the first saying, so the second is new."""
    said = PILLS.split()
    pieces = [segment('p', 0, 1.2, ' '.join(said[:3])), segment(split_segment_id('p', 1), 1.2, 2.8, ' '.join(said[3:]))]
    again = segment('n', 3, 5.8, PILLS)
    assert planner.present_in(pieces)(again)
    assert not planner.present_in(pieces, answered={piece['id'] for piece in pieces})(again)


def test_a_short_sentence_of_the_first_and_last_words_of_a_long_one_is_another_one():
    stored = 'we should go to the big market near the river with my sister tomorrow morning okay'
    heard = 'we should go tomorrow morning okay'
    assert told([segment('old', 0, 4.8, stored)], [segment('new', 0, 3, heard)]) == {'new': heard}


def test_another_sentence_with_the_same_first_and_last_words_is_shown_whole():
    """Three words at each end are no repeat. They would be six together, but what stands between them is other speech."""
    stored = 'we should go past seven lakes tomorrow morning okay'
    heard = 'we should go with my sister tomorrow morning okay'
    assert told([segment('old', 0, 4, stored)], [segment('new', 0, 4, heard)]) == {'new': heard}


def test_the_silence_between_two_short_sentences_is_no_speech():
    """Both were said again eight seconds later, and each text heard other sayings. With the silence between them they
    would last longer than the two are apart."""
    keys, forgot = 'the keys are downstairs', 'you forgot them again'
    thanks = 'thank you so much for doing that for me today'
    card = [segment('p0', 18, 19.4, keys), segment('p1', 36, 37.2, forgot), segment('p2', 50, 54, thanks)]
    lines = [segment('s0', 10, 11.4, keys), segment('s1', 28, 29.2, forgot), segment('s2', 50, 54, thanks)]
    assert told(card, lines) == {'s0': keys, 's1': forgot, 's2': None}


def test_words_after_a_silence_do_not_make_a_short_phrase_a_repeat():
    """The phone heard the call twice, before and long after the server's one. Where in its line is not known. The words
    after the silence are the same speech, and do not add their length to it."""
    call, later = 'call the doctor now', 'tomorrow morning'
    card = [segment('p0', 45.03, 59.11, f'{call} before you rest {call} {later}')]
    lines = [segment('s0', 49.31, 52.35, f'before you maybe rest {call}'), segment('s1', 58.45, 59.18, later)]
    assert told(card, lines) == {'s0': f'before you maybe rest {call}', 's1': None}


def test_words_refused_as_one_speech_are_no_other_wording():
    """The sentence was said again, by the time of its line. That it also sounds like the stored one proves nothing."""
    said = 'Robert was my best friend over there this summer honestly'
    before = 'then about the kitchen on monday can somebody for once clean that bus was'
    card = [segment('p0', 39.39, 44.74, before), segment('p1', 44.83, 54.12, f'no {said}')]
    heard = before.replace(' bus', ' really bus')
    added = told(card, [segment('s0', 39.77, 45.51, f'{heard} no'), segment('s1', 47.28, 50.58, f'{said} it')])
    assert added == {'s0': 'really', 's1': f'{said} it'}


@pytest.mark.parametrize('late', [2, 4], ids=['in-the-middle', 'the-last'])
def test_a_line_that_ends_late_repeats_alone(late):
    """Its end counts six seconds of silence. Its own words can stand anywhere in it, the lines around it cannot."""
    texts = [' '.join(speech(8, seed)) for seed in range(5)]
    starts = [3 * i + 6 * (i > late) for i in range(5)]
    card = [segment(f'p{i}', start, start + 2.8, texts[i]) for i, start in enumerate(starts)]
    lines = [segment(f's{i}', start, start + 2.8 + 6 * (i == late), texts[i]) for i, start in enumerate(starts)]
    added = told(card, lines)
    assert [added[f's{i}'] for i in range(5) if i != late] == [None] * 4


def test_two_long_texts_are_not_compared_by_letters():
    """The time that takes grows with the square of their length."""
    span = [(T0, T0 + timedelta(seconds=16), ' '.join(speech(41)))]
    words = replaced_text._words(span)
    assert replaced_text._alike(words[:40], words[:40]) == [True] * 40
    assert replaced_text._alike(words, words) == [False] * 41


@pytest.mark.parametrize('more', ['', ' quickly'], ids=['same-words', 'a-word-more'])
def test_a_third_saying_the_first_ones_words_were_never_compared_with_is_no_other_wording(more):
    """The phone's one saying was compared with the server's first and is another moment. The server's next one stands
    right beside a word the card shows, and has the same phrases seconds away from the stored ones."""
    ladder = f'bring the big ladder{more} over here before it rains my'
    card = [
        segment('p0', 102.24, 106.84, 'mother told us about it so what did she say then'),
        segment('p1', 115.37, 119.87, 'bring the big ladder over here before it rains my old friend'),
    ]
    lines = [('s0', 105.9, 107.6, 'what did she say then'), ('s1', 110.53, 115.46, ladder)]
    lines.append(('s2', 120.1, 125.31, f'old friend {ladder}'))
    added = told(card, [segment(*line) for line in lines])
    assert added == {'s0': None, 's1': ladder, 's2': f'old friend {ladder}'}


@pytest.mark.parametrize('pause', [2, 5, 8, 14, 20, 27])
@pytest.mark.parametrize('size', [4, 8, 13])
def test_the_last_word_of_a_line_tells_the_time_of_a_sentence_after_a_silence_in_it(size, pause):
    """Only the ends of a line with a silence have a sure time. The last word can be too far from the stored one to be
    compared with it: that word, not the ones before it, shows that the sentence was said again."""
    greeting = 'good morning daniel I have one small thing for you'
    said = ' '.join('please call the doctor before lunch tomorrow and ask about the test results'.split()[:size])
    thanks = 'thank you so much for doing that for me today'
    lasts = 0.325 * size
    end = 14 + lasts + pause + lasts
    card = [
        segment('p0', 10, 13.8, greeting),
        segment('p1', 14, 14 + lasts, said),
        segment('p2', end + 0.3, end + 4.3, thanks),
    ]
    added = told(card, [segment('s0', 10, end, f'{greeting} {said}'), segment('s1', end + 0.3, end + 4.3, thanks)])
    assert added['s0'].endswith(said) and added['s1'] is None


def test_a_line_with_a_long_silence_does_not_show_that_a_clock_is_off():
    """The phone heard the second saying, four seconds after the one the server heard. The server's line goes on for 40
    seconds with other sentences the card shows. Most of that is silence, so it is no long speech that lasts longer than
    the two are apart."""
    said = 'just look at the little harbour over there before this evening is over'
    later = 'they will have been waiting for us near the old bridge since noon'
    last = 'of course you can bring your brother and his dog along too'
    card = [segment('p0', 6.3, 10.4, said), segment('p1', 12.3, 18.4, later), segment('p2', 19.7, 25.2, last)]
    added = told(card, [segment('s0', 2.0, 49.1, f'{said} {later} {last}')])
    assert added['s0'].startswith(said)


def test_the_speech_before_a_silence_does_not_tell_the_clock_after_it():
    """The two texts time the first words 5.8 seconds apart, and the last ones, after a silence, 2.3 seconds."""
    said = speech(11)
    card = [segment('old', 0, 11.2, ' '.join(said))]
    new = [segment('new0', 5.8, 8.6, ' '.join(said[:7])), segment('new1', 11.9, 13.5, ' '.join(said[7:]))]
    assert told(card, new) == {'new0': ' '.join(said[:7]), 'new1': None}


def test_words_after_a_silence_in_a_line_have_the_time_of_its_last_word():
    """The words before the silence and after it both stand where the server heard them, or 2.7 seconds off."""
    said = speech(11)
    card = [segment('old', 0, 9.8, ' '.join(said))]
    new = [segment('new0', 0, 2, ' '.join(said[:5])), segment('new1', 10.1, 12.5, ' '.join(said[5:]))]
    assert told(card, new) == {'new0': None, 'new1': None}


def test_a_sentence_is_as_far_apart_as_at_its_further_end():
    """The first words are timed 5 seconds apart, the last ones 2: in doubt it was said again."""
    said = speech(8)
    card = [segment('old', 0, 6.7, ' '.join(said))]
    new = [segment('new0', 5.2, 6.8, ' '.join(said[:4])), segment('new1', 6.9, 8.5, ' '.join(said[4:]))]
    assert told(card, new) == {'new0': ' '.join(said[:4]), 'new1': ' '.join(said[4:])}


def test_a_sentence_without_a_sure_time_is_new_where_no_silence_explains_the_distance():
    """It stands inside two lines with a silence of 2 to 4 seconds, 8 seconds apart."""
    said, other = speech(6), speech(5, seed=2)
    card = [segment('old', 0, 8, ' '.join([other[0], *said, *other[1:3]]))]
    line = ' '.join([other[3], *said, other[4]])
    assert told(card, [segment('new', 8, 14, line)]) == {'new': line}


def test_a_word_in_a_line_with_a_silence_has_the_time_its_place_allows():
    """The first and the last word of a line have a sure time, a word between them has all the time of the silence."""
    spans = [(T0, T0 + timedelta(seconds=12), 'one two three four'), (T0, T0 + timedelta(seconds=4), 'yes')]
    words = replaced_text._words(spans)
    times = [(word.earliest - T0.timestamp(), word.latest - T0.timestamp()) for word in words]
    expected = [(0.25, 0.25), (0.75, 10.75), (1.25, 11.25), (11.75, 11.75), (0.25, 0.25)]
    assert times == [pytest.approx(time, abs=1e-3) for time in expected]


def test_misheard_words_do_not_make_a_sentence_said_three_times_one_speech():
    """The phone heard the first two sayings, the server the last two, each five seconds later. Both texts have the
    second one at its time, also where a recogniser misheard a word of it here and there."""
    said = 'could there be enough people from the so at house merout you not they'
    misheard = said.replace('people', 'mm').replace('house', 'mm')
    card = [segment('p0', 31.4, 40.9, f'{said} {misheard}')]
    lines = [segment('s0', 36.2, 40.7, said.replace('the', 'mm', 1)), segment('s1', 41.1, 45.7, said)]
    added = told(card, lines)
    assert max(len((text or '').split()) for text in added.values()) >= 13


def test_a_misheard_sentence_said_again_seconds_later_is_no_other_wording():
    """The server heard the first saying, the phone the second one seven seconds later. Each misheard other words, so
    hardly three words in a row are the same: the time of the words tells the two apart."""
    colours = 'yellow umbrella garden'
    noon = 'we will all meet near the old station at noon'
    card = [
        segment('p0', 18.1, 19.3, colours),
        segment(
            'p1', 25.4, 30.0, 'hopping on fast careful cunning discuss guesser contract basic mental captain doctor'
        ),
        segment('p2', 36.5, 40.0, noon),
    ]
    first = f'{colours} careful cunning bizarre guesser'
    second = 'my basic mentol captain ductor hoppinn on fast'
    lines = [('s0', 18.6, 21.7, first), ('s1', 21.7, 27.0, second), ('s2', 37.0, 40.4, noon)]
    added = told(card, [segment(*line) for line in lines])
    assert 'careful cunning bizarre guesser' in added['s0'] and 'basic mentol captain ductor' in added['s1']
