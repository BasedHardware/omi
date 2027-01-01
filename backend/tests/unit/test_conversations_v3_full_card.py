"""A closed card that no longer fits in Firestore must not stop its owner's other recordings (#27655).

Owners were parked on ``document_too_large`` because the commit refused one closed card: its stored
transcript and audio lists already fill the document, and every rebuild adds to them. Holding the pass's seed did not
help: the recording feeding the card was often held already, or loaded by another seed or by the open window, and any
later pass that loaded the card met the same refusal.

These tests run the real loader, planner, size check, commit, hold list and lease on synthetic rows, pass after pass,
with every size limit divided by ``FACTOR``. ``v3-full-cards`` is on unless a test says otherwise.
"""

from copy import deepcopy
from datetime import datetime, timedelta, timezone
import json

import pytest

from config import rollout_cohorts
from database import conversations_v3 as store
from utils.conversations.v3 import full_card, service, size_check
from utils.firestore_document_size import estimate_firestore_document_bytes
from tests.unit.fixtures.strict_firestore_transaction import StrictFirestoreCollection
from tests.unit.test_conversations_v3_claim_growth import strict, owners_import, path, UID  # noqa: F401
from tests.unit.test_conversations_v3_live_passes import (
    T0,
    decoded,
    entropy_lines,
    production_loader,
    put_source,
    scaled_budgets,
    timing,
)
from tests.unit.test_conversations_v3_review import MemoryQuery

FACTOR = 20
LINES = 24
LEASE = ('users', UID, 'conversation_v3_leases', 'builder')
CARD_END = T0 + timedelta(seconds=10 * LINES)
HOUR = timedelta(hours=1)


class _AnyDatetime(type):
    def __instancecheck__(cls, value):
        return isinstance(value, datetime)


def cohort(monkeypatch, on=True):
    """``on=None``: the membership cannot be read."""
    asked = []

    def member(uid, name, **kw):
        if name == 'v3-full-cards':
            asked.append(uid)
            if on is None:
                raise rollout_cohorts.RolloutCohortUnavailable('synthetic outage')
            return on
        return False

    monkeypatch.setattr(rollout_cohorts, '_membership_resolver', member)
    return asked


class World:
    """One owner. Recording ``a`` is settled and fills the closed card ``card``; tests add the other recordings."""

    def __init__(self, strict, monkeypatch):
        self.strict, self.monkeypatch = strict, monkeypatch
        self.now = T0 + HOUR
        self.outlines, self.commits, self.wakes = [], [], []

    @property
    def rows(self):
        return self.strict.rows

    def row(self, cid):
        return self.rows[path(cid)]

    @property
    def lease(self):
        return self.rows.get(LEASE) or {}

    @property
    def held(self):
        """The recordings the next pass will skip."""
        return sorted(store._held_ids(self.lease, self.now))

    def install(self):
        """Real passes: only the clock, the model, notes and the task queue are replaced."""
        patch = self.monkeypatch.setattr
        self.load = production_loader(self.strict, self.monkeypatch)
        backing = self.rows.rows
        strict_where, commit = StrictFirestoreCollection.where, service._commit

        def where(coll, *args, filter=None):
            if coll.id == 'conversations':
                return MemoryQuery(backing, path='/' + '/'.join(coll._path)).where(filter=filter)
            return strict_where(coll, *args, filter=filter)

        async def blocking(pool, fn, *args, **kwargs):
            return self.load(*args, **kwargs) if fn is store.load else fn(*args, **kwargs)

        async def nothing(*args, **kwargs):
            return None

        async def utc_zone(uid):
            return timezone.utc

        def committing(uid, token, recordings, existing, rows, cache, **kwargs):
            self.commits.append(sorted(row['id'] for row in rows))
            self.before_commit()
            before = deepcopy(backing)
            try:
                return commit(uid, token, recordings, existing, rows, cache, **kwargs)
            except BaseException:  # a refused transaction writes nothing; the shared double keeps what it staged
                backing.clear(), backing.update(before)
                raise

        def outline(uid, messages):
            self.outlines.append(messages)
            return json.dumps(
                {'conversations': [{'first_line': 1, 'kind': 'conversation', 'title': 'Talk', 'line': ''}]}
            )

        patch(StrictFirestoreCollection, 'where', where)
        patch(service.recording_intervals, 'evidence', lambda *a, **kw: {})
        patch(service, 'run_blocking', blocking)
        patch(service, 'drain_processing', nothing)
        patch(service, 'enqueue', lambda uid, **kwargs: self.wakes.append(kwargs))
        patch(service, '_commit', committing)
        patch(service.models, 'outline', outline)
        patch(service.capture_timezone, 'outline_timezone', utc_zone)
        patch(service.visibility, 'hydrate_recognition', lambda uid, recordings, windows: None)
        patch(service.context, 'outline_sources', lambda *args: ({}, [], []))
        self.before_commit = lambda: None

    async def go(self, after=timedelta(minutes=70), **kwargs):
        """One delivered wake, past any backoff: up to three chained passes, as in production."""
        self.now += after
        now = self.now
        clock = _AnyDatetime('Clock', (datetime,), {'now': classmethod(lambda cls, tz=None: now)})
        for module in (service, store, store.leases):
            self.monkeypatch.setattr(module, 'datetime', clock)
        outcome = await service.reconcile(UID, **kwargs)
        for row in list(self.rows.rows.values()):  # two cards never claim the same audio
            taken = sorted((c['start'], c['end']) for c in row.get('claims') or () if row.get('recording'))
            assert all(a[1] <= b[0] for a, b in zip(taken, taken[1:]))
        return outcome

    async def drain(self, wakes=6):
        return [await self.go() for _ in range(wakes)]

    def rewind(self, to):
        """Back to the minutes after the card closed: the wearer is still talking. The last pass's lease is gone."""
        self.rows.pop(LEASE, None)
        self.now = to

    def cards(self):
        return {
            p[3]: row
            for p, row in self.rows.items()
            if len(p) == 4 and p[2] == 'conversations' and row.get('v3_derived') and not row.get('deleted')
        }

    def shown(self):
        """Line id -> the cards that show it."""
        found = {}
        for cid, row in self.cards().items():
            for segment in decoded(row):
                found.setdefault(segment['id'], []).append(cid)
        return found

    def once(self, lines):
        """Every line is on exactly one card; returns those cards."""
        shown = self.shown()
        assert [len(shown.get(line, [])) for line in lines] == [1] * len(lines)
        return {shown[line][0] for line in lines}

    def frozen(self, *ids):
        """The stored documents, to compare byte for byte later."""
        return {cid: deepcopy(self.row(cid)) for cid in ids}

    def add(self, rid, at, count=3, words=12, status='completed', **fields):
        """A new recording, owed. Returns its line ids."""
        lines = entropy_lines(rid, count, words, seed=sum(map(ord, rid)))
        put_source(self.strict, rid, at, lines, status=status, landed=self.now, level='standard')
        self.row(rid).update(v3_pending_since=self.now, **fields)
        self.now += timedelta(seconds=1)
        return [line['id'] for line in lines]

    def late(self, rid='a', at=15.0, name='late', words=120, **fields):
        """New speech lands in a recording at ``at`` seconds; the recording is owed again. Returns the line id."""
        (line,) = entropy_lines(name, 1, words, seed=sum(map(ord, name)))
        row = self.row(rid)
        row['transcript_segments'] = sorted(
            [*row['transcript_segments'], {**line, 'start': at, 'end': at + 3.0}], key=lambda s: s['start']
        )
        row.update(v3_pending=True, v3_pending_since=self.now, v3_speech_landed_at=self.now, **fields)
        self.now += timedelta(seconds=1)
        return line['id']

    def fill(self, cid, room=600):
        """Settle a stored card and pad it until ``room`` bytes are left, as its audio lists did."""
        row = self.row(cid)
        row.update(status='completed', tile_state='done', v3_process_pending=False, v3_created_pending=False, pad='')
        size = estimate_firestore_document_bytes(row, '/'.join(path(cid)))
        row['pad'] = 'p' * (size_check.HARD_DOCUMENT_LIMIT - size - room)
        assert row['pad']

    def swell(self, rid='a', start=T0, entries=20):
        """The recording gains audio entries, so every rebuild of its card is larger than the stored one."""
        at = [start + timedelta(seconds=10 * i) for i in range(entries)]
        self.row(rid)['audio_files'] = [
            {
                'id': f'file-{i}',
                'uid': UID,
                'conversation_id': rid,
                'chunk_timestamps': [begun.timestamp()],
                'started_at': begun,
                'duration': 9.0,
                'source_fingerprint': 'f' * 64,
            }
            for i, begun in enumerate(at)
        ]

    async def full(self, rid, at, **fields):
        """Record, publish and fill one closed card. Returns its id."""
        lines = self.add(rid, at, count=LINES, **fields)
        self.now = max(self.now, at + HOUR)
        assert await self.go() == 'committed'
        (cid,) = self.once(lines)
        self.fill(cid)
        return cid


@pytest.fixture
async def world(strict, monkeypatch):
    timing(monkeypatch, 300, 300)
    monkeypatch.setenv('CONVERSATIONS_V3_HEAD_SET_ASIDE', 'on')  # as production runs
    scaled_budgets(monkeypatch, FACTOR, guard=True)
    w = World(strict, monkeypatch)
    w.asked = cohort(monkeypatch)
    w.install()
    w.card = await w.full('a', T0)
    assert not w.row('a')['v3_pending'] and not w.asked
    w.outlines.clear(), w.commits.clear(), w.wakes.clear()
    return w


NEAR = CARD_END + timedelta(minutes=12)  # near enough that its closure loads the card, far enough to be its own card
FAR = T0 - 9 * HOUR


def spans(world, rid, cid=None):
    return sorted(
        (c['start'], c['end']) for c in world.row(rid).get('claims') or [] if cid in (None, c['conversation_id'])
    )


# --- the block, and the way past it ---------------------------------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize('on', [True, False, None], ids=['cohort-on', 'cohort-off', 'membership-unknown'])
async def test_a_full_closed_card_does_not_stop_the_other_recordings(world, on):
    """The usual shape: late speech inside the audio of a full card, and other recordings waiting behind it. While the
    membership cannot be read no card is left: the owner may not be in the cohort."""
    cohort(world.monkeypatch, on)
    late = world.late()
    near, far = world.add('near', NEAR), world.add('far', FAR)
    before, claims = world.frozen(world.card), spans(world, 'a')
    outcomes = await world.drain()
    # Either way the card, its claims and the owed speech are untouched.
    assert world.frozen(world.card) == before and spans(world, 'a') == claims
    assert late not in world.shown() and world.row('a')['v3_pending'] is True
    assert any(s['id'] == late for s in world.row('a')['transcript_segments'])
    if on:
        assert outcomes == ['committed'] * 6  # nothing is ever refused
        assert len({*world.once(near), *world.once(far)}) == 2
        assert not world.row('near')['v3_pending'] and not world.row('far')['v3_pending']
        assert world.held == ['a'] and not world.lease.get('v3_blocked_reason')
        items = [row for key, row in world.rows.rows.items() if 'processing_attention_items' in key]
        assert [(i['conversation_id'], i['active']) for i in items] == [('a', True)]  # the owner is told, once
    else:
        assert outcomes == ['blocked'] * 6  # main: for ever, though the recording feeding the card is held
        assert world.held == ['a'] and world.lease['v3_blocked_reason'] == 'document_too_large'
        assert not set(near + far) & world.shown().keys()


@pytest.mark.asyncio
async def test_a_feeder_already_held_needs_no_new_hold(world):
    """Seen in production: every recording feeding the card was held, and the owner was still blocked."""
    world.late()
    near = world.add('near', NEAR)
    stamp = world.now
    world.rows[LEASE].update({store.SIZE_QUARANTINE_FIELD: ['a'], store.SIZE_QUARANTINE_AT_FIELD: {'a': stamp}})
    before, noted = world.frozen(world.card), []
    world.monkeypatch.setattr(service, 'record_fallback', lambda **fields: noted.append(fields))
    assert await world.go() == 'committed'  # the first pass, with nothing refused
    world.once(near)
    assert [(n['to_mode'], n['reason']) for n in noted] == [('stored_card', 'document_size_limit')]  # never silent
    assert world.frozen(world.card) == before and world.row('a')['v3_pending'] is True
    assert world.lease[store.SIZE_QUARANTINE_AT_FIELD] == {'a': stamp}


@pytest.mark.asyncio
async def test_a_card_loaded_by_the_open_window_does_not_stop_it(world):
    """Seen in production: the open conversation loads the full card on every pass, whichever recording is the seed."""
    world.rewind(NEAR + timedelta(minutes=1))
    lines = world.add('live', NEAR, count=4, status='in_progress')
    assert await world.go(timedelta(0)) == 'committed'
    open_id = world.lease['open_id']
    assert world.once(lines) == {open_id}
    late, before = world.late(), world.frozen(world.card)
    far = world.add('far', FAR)
    assert await world.go(timedelta(minutes=1)) == 'committed'
    assert world.held == ['a']  # not the live recording
    more = [world.late('live', at=60.0 + 10 * i, name=f'more{i}', words=12) for i in range(2)]
    assert await world.go(timedelta(minutes=1)) == 'committed'
    assert world.once(lines + more) == {open_id} and world.lease['open_id'] == open_id
    world.once(far)
    assert world.frozen(world.card) == before and late not in world.shown()


@pytest.mark.asyncio
@pytest.mark.parametrize('waiting', [4, 25])
async def test_many_owed_recordings_in_the_closure(world, waiting):
    """Seen in production: other owed recordings load with the card. The two that feed it are held, together, and no other."""
    start = T0 + 5 * HOUR
    lines = world.add('b', start, count=12) + world.add('c', start + timedelta(seconds=130), count=12)
    world.now = start + HOUR
    assert await world.go() == 'committed'
    (card,) = world.once(lines)
    world.fill(card)
    owed = [world.late('b'), world.late('c', name='late-c')]
    others = {f'n{i}': world.add(f'n{i}', start + timedelta(minutes=16 + 8 * i)) for i in range(waiting)}
    before = world.frozen(card)
    assert await world.go() == 'committed'
    assert world.held == ['b', 'c']
    assert await world.drain(4) == ['committed'] * 4
    assert len(world.once([line for lines in others.values() for line in lines])) == waiting
    assert {rid for rid in ('b', 'c', *others) if world.row(rid)['v3_pending']} == {'b', 'c'}
    assert world.frozen(card) == before and not set(owed) & world.shown().keys()


@pytest.mark.asyncio
@pytest.mark.parametrize('on', [True, False], ids=['cohort-on', 'cohort-off'])
async def test_a_card_with_no_owed_feeder_is_left_at_once(world, on):
    """Seen in production: nothing owed feeds the card. Its own recording gained audio entries, so every rebuild is larger."""
    cohort(world.monkeypatch, on)
    world.swell()
    near, before = world.add('near', NEAR), world.frozen(world.card, 'a')
    if not on:
        assert await world.drain(3) == ['blocked'] * 3 and not set(near) & world.shown().keys()
        return
    assert await world.go() == 'committed'
    world.once(near)
    assert world.frozen(world.card, 'a') == before and not world.held


@pytest.mark.asyncio
async def test_two_full_cards_for_one_owner(world):
    second = await world.full('b', T0 + 5 * HOUR)
    late = [world.late('a'), world.late('b', name='late-b')]
    near = world.add('near', NEAR) + world.add('near-b', T0 + 5 * HOUR + (NEAR - T0))
    before = world.frozen(world.card, second)
    assert await world.drain() == ['committed'] * 6
    assert world.held == ['a', 'b'] and len(world.once(near)) == 2
    assert world.frozen(world.card, second) == before and not set(late) & world.shown().keys()


# --- what the owner sees when speech arrives for the full card (PR text, question 2) ----------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize('swollen', [False, True], ids=['no-room-to-grow', 'every-rebuild-too-large'])
@pytest.mark.parametrize('case', ['after-the-end', 'across-the-end', 'other-device', 'other-device-before'])
async def test_speech_outside_the_audio_of_a_full_card_gets_its_own_card_at_once(world, case, swollen):
    """Later speech, and another device's speech during the card. It can play from a card of its own, so nothing is
    held, no commit is refused, and the full card keeps its text and its claims."""
    if swollen:
        world.swell()
    ((start, end),) = claims = spans(world, 'a')
    if case.startswith('other-device'):
        rid, at = 'other', start - timedelta(seconds=20) if case.endswith('before') else start + timedelta(seconds=62)
        lines = world.add(rid, at, count=2, words=40)
    else:
        rid, at = 'a', (end - start).total_seconds() + (2.0 if case == 'after-the-end' else -1.0)
        lines = [world.late(rid, at=at, name='later')]  # the same recording goes on after the card closed
    before = world.frozen(world.card)
    assert await world.go() == 'committed'
    cards = world.once(lines)
    assert world.card not in cards and world.frozen(world.card) == before
    assert not world.row(rid)['v3_pending'] and not world.held
    assert spans(world, 'a', world.card) == claims
    assert await world.drain(2) == ['committed'] * 2
    assert world.once(lines) == cards


@pytest.mark.asyncio
async def test_a_card_split_off_beside_a_hidden_full_card_is_hidden_too(world):
    """As when an ordinary closed card overflows: its late speech never shows on Home by itself."""
    world.swell()
    world.row(world.card).update(home_hidden=True, home_hidden_reason='user')
    lines = world.add('other', T0 + timedelta(seconds=62), count=2, words=40)
    assert await world.go() == 'committed'
    (cid,) = world.once(lines)
    assert (world.row(cid)['home_hidden'], world.row(cid)['home_hidden_reason']) == (True, 'user')


@pytest.mark.asyncio
async def test_a_card_beside_the_full_one_never_claims_its_audio(world):
    """A second device is on the card for 20 seconds, then one more of its lines lands across the end of that piece."""
    start = T0 + 5 * HOUR
    lines = world.add('b', start, count=LINES) + world.add('c', start + timedelta(seconds=60), count=2)
    world.now = start + HOUR
    assert await world.go() == 'committed'
    (card,) = world.once(lines)
    world.fill(card)
    world.swell('b', start)
    ((_, end),) = claims = spans(world, 'c', card)
    line = world.late('c', at=(end - start).total_seconds() - 61.0)
    before = world.frozen(card)
    assert await world.go() == 'committed'
    (other,) = world.once([line])
    assert other != card and world.frozen(card) == before
    assert spans(world, 'c', card) == claims and [a for a, _ in spans(world, 'c', other)] == [end]


@pytest.mark.asyncio
async def test_only_the_speech_that_belongs_to_the_full_card_waits(world):
    """The recording goes on after the card: that speech appears at once, and what lands during the hold within a day."""
    inside, later = world.late('a'), world.late('a', at=10.0 * LINES + 20, name='later')
    near = world.add('near', NEAR)
    before, claims = world.frozen(world.card), spans(world, 'a', world.card)
    assert await world.go() == 'committed'
    (other,) = world.once([later])
    assert other != world.card and world.held == ['a'] and world.row('a')['v3_pending'] is True
    during = world.late('a', at=10.0 * LINES + 900, name='during')
    assert await world.drain(3) == ['committed'] * 3
    world.once(near)
    assert world.once([later]) == {other} and not {inside, during} & world.shown().keys()
    world.now += store.SIZE_QUARANTINE_HOLD
    await world.drain(2)
    assert world.once([later]) == {other} and world.card not in world.once([during])
    assert inside not in world.shown() and world.held == ['a'] and world.row('a')['v3_pending'] is True
    assert world.frozen(world.card) == before and spans(world, 'a', world.card) == claims
    world.row(world.card)['pad'] = ''  # the day the card can take the speech (#29856)
    world.now += store.SIZE_QUARANTINE_HOLD
    await world.drain(2)
    assert world.once([inside]) == {world.card} and world.once([later]) == {other}
    assert not world.row('a')['v3_pending']


TALK = (
    'we agreed to move the kitchen delivery to friday because the plumber still has to finish the pipes and marta calls'
)

DEVICE = {'client_device_id': 'dev', 'source': 'omi', 'clock': 'device', 'is_locked': False}


def heard_twice(world, at):
    """One later talk in the live recording ``a`` and, landing after it, in the phone's own copy. Returns its words."""
    words, ids = TALK.split(), []
    for i in range(6):
        end = T0 + timedelta(seconds=at + 12 * i + 10)
        ids.append(world.late('a', at=at + 12 * i, name=f'talk{i}', words=2, finished_at=end))
        said = next(s for s in world.row('a')['transcript_segments'] if s['id'] == ids[-1])
        said.update(text=' '.join(words[i:] + words[:i]) + f' item {i}', end=said['start'] + 10)
    said = [s for s in world.row('a')['transcript_segments'] if s['id'] in ids]
    moved = lambda s, i: {
        'id': f'copy-{i}',
        'start': s['start'] - at,
        'end': s['end'] - at,
        'speaker_id_scope': 'sync:c',
    }
    copies = [{**deepcopy(s), **moved(s, i)} for i, s in enumerate(said)]
    begun = T0 + timedelta(seconds=at)
    put_source(world.strict, 'copy', begun, copies, status='completed', landed=world.now, level='standard')
    world.row('copy').update(DEVICE, sync_live_target=False, record_lane_owner=None, v3_pending_since=world.now)
    return [s['text'] for s in said]


@pytest.mark.asyncio
@pytest.mark.parametrize('when', ['during-the-hold', 'with-the-late-speech'])
async def test_one_talk_heard_twice_gets_one_card(world, when):
    """The live recording waits for the full card when the phone's copy of its later talk lands. A copy planned alone
    would get a card, and the live recording a second one a day later."""
    world.row('a').update(DEVICE, sync_live_target=True, record_lane_owner='batch_live_v1')
    late, before = world.late(), world.frozen(world.card)
    if when == 'during-the-hold':
        assert await world.go() == 'committed' and world.held == ['a']
    talk = heard_twice(world, at=10.0 * LINES + 420)

    def cards():
        found = {cid: [s['text'] for s in decoded(row)] for cid, row in world.cards().items()}
        return [cid for cid, texts in found.items() for text in texts if text in talk]

    assert await world.go(HOUR) == 'committed'
    first = cards()
    assert len(first) == len(talk) and len(set(first)) == 1 and world.card not in first
    world.now += store.SIZE_QUARANTINE_HOLD
    await world.drain(2)
    assert cards() == first and late not in world.shown() and world.held == ['a']
    assert world.frozen(world.card) == before


def cards_with(world, texts):
    """The card of every shown line of ``texts``."""
    return [cid for cid, row in world.cards().items() for s in decoded(row) if s['text'] in texts]


@pytest.mark.asyncio
@pytest.mark.parametrize('read', [True, None], ids=['works', 'fails-at-the-park'])
@pytest.mark.parametrize('minutes', [2, 12])
async def test_a_parked_owner_just_added_to_the_cohort(world, minutes, read):
    """Such an owner starts parked, one recording a pass. The next one is not loaded then, so the last talk of ``a`` looks open
    and the size park holds ``a`` itself. It must hold it as the rule does: loaded whole with its time."""
    world.row('a').update(DEVICE, sync_live_target=True, record_lane_owner='batch_live_v1')
    world.late()
    at = 10.0 * LINES + 900
    tail = world.late('a', at=at, name='tail', words=40, finished_at=T0 + timedelta(seconds=at + 3))
    behind = world.add('next', T0 + timedelta(seconds=at, minutes=minutes)) + world.add('far', FAR)
    cohort(world.monkeypatch, False)
    assert [await world.go(), await world.go()] == ['blocked'] * 2
    for field in (store.SIZE_QUARANTINE_FIELD, store.SIZE_QUARANTINE_AT_FIELD):
        world.rows[LEASE].pop(field, None)  # nothing held yet
    cohort(world.monkeypatch, read)
    await world.go()
    cohort(world.monkeypatch, True)
    await world.drain(3)
    assert world.held == ['a'] and world.lease[store.SET_ASIDE_REASON_FIELD] == {'a': store.FULL_CARD}
    world.once(behind)
    talk = heard_twice(world, at=10.0 * LINES + 3000)
    assert await world.go(HOUR) == 'committed'
    first = cards_with(world, talk)
    assert len(first) == len(talk) and len(set(first)) == 1
    world.once([tail])
    world.now += store.SIZE_QUARANTINE_HOLD
    await world.drain(3)
    assert cards_with(world, talk) == first


@pytest.mark.asyncio
@pytest.mark.parametrize('read', [True, None], ids=['works', 'fails'])
async def test_a_failed_membership_read_does_not_end_the_rule_for_a_hold(world, read):
    """``a`` waits for the full card when a later talk lands in it and in the phone's copy. A failed read is not a "no":
    planned by its claimed lines only, ``a`` would leave the talk to the copy and show it again a day later."""
    world.row('a').update(DEVICE, sync_live_target=True, record_lane_owner='batch_live_v1')
    world.late()
    assert await world.go() == 'committed' and world.held == ['a']
    talk = heard_twice(world, at=10.0 * LINES + 3000)
    cohort(world.monkeypatch, read)
    await world.go(HOUR)
    cohort(world.monkeypatch, True)
    await world.drain(3)
    for _ in range(2):
        cards = cards_with(world, talk)
        assert len(cards) == len(talk) and len(set(cards)) == 1
        world.now += store.SIZE_QUARANTINE_HOLD
        await world.drain(3)


@pytest.mark.asyncio
@pytest.mark.parametrize('parked', [True, False], ids=['parked', 'already-freed'])
async def test_recordings_back_to_back_after_the_feeder_all_land(world, parked):
    """A recorder that never pauses: each recording starts two minutes after the last one ended. The owner loads one a
    pass, so the talk always looks open at the next one, which is not loaded. ``a`` already waits, so it goes on
    waiting instead of stopping them."""
    world.late()
    if not parked:
        await world.drain(3)
        world.rows[LEASE]['v3_bounded_pending_limit'] = 1
    at = 10.0 * LINES + 20
    lines = [world.late('a', at=at, name='tail', words=40, finished_at=T0 + timedelta(seconds=at + 3))]
    end = T0 + timedelta(seconds=at + 3)
    for i in range(3):
        lines += world.add(f's{i}', end + timedelta(minutes=2))
        end = world.row(f's{i}')['finished_at']
    lines += world.add('far', FAR)
    if parked:
        cohort(world.monkeypatch, False)
        assert [await world.go(), await world.go()] == ['blocked'] * 2
        for field in (store.SIZE_QUARANTINE_FIELD, store.SIZE_QUARANTINE_AT_FIELD):
            world.rows[LEASE].pop(field, None)  # nothing held yet
        cohort(world.monkeypatch, True)
    await world.drain(8)
    assert world.card not in world.once(lines) and world.held == ['a']


@pytest.mark.asyncio
@pytest.mark.parametrize('gap', [5, 120, 290])
@pytest.mark.parametrize('parked', [True, False], ids=['parked', 'already-freed'])
async def test_a_neighbour_that_waited_longer_than_the_feeder(world, gap, parked):
    """Late speech makes ``a`` owed again, so ``s0`` behind it is the older one in the queue and seeds the pass. Its
    talk looks open, because ``s1`` is not loaded, and ``a`` does not wait yet: the park puts ``a`` on the list."""
    end = T0 + timedelta(seconds=10.0 * LINES + 23)
    lines = world.add('s0', end + timedelta(seconds=gap))
    lines += world.add('s1', world.row('s0')['finished_at'] + timedelta(seconds=gap)) + world.add('far', FAR)
    world.late()
    lines.append(world.late('a', at=10.0 * LINES + 20, name='tail', words=40, finished_at=end))
    if parked:
        cohort(world.monkeypatch, False)
        assert [await world.go(), await world.go()] == ['blocked'] * 2
        for field in (store.SIZE_QUARANTINE_FIELD, store.SIZE_QUARANTINE_AT_FIELD):
            world.rows[LEASE].pop(field, None)  # nothing held yet
        cohort(world.monkeypatch, True)
    else:
        world.rows[LEASE]['v3_bounded_pending_limit'] = 1
    outcomes = await world.drain(8)
    assert outcomes.count('blocked') <= 1 and outcomes[-1] == 'committed'
    assert world.card not in world.once(lines) and world.held == ['a']
    assert world.lease[store.SET_ASIDE_REASON_FIELD] == {'a': store.FULL_CARD}


@pytest.mark.asyncio
@pytest.mark.parametrize('oldest', ['a', 's0'])
@pytest.mark.parametrize('talk', ['of-the-feeder', 'of-another-recording'])
async def test_a_stored_conversation_that_ended_does_not_stop_the_hold(world, talk, oldest):
    """A parked owner's last card stays stored as open, because only a commit closes it. Its talk ended hours ago, so
    the feeder it reaches may wait."""
    if talk == 'of-the-feeder':
        at, start = 260.0, 363.0
        world.rewind(T0 + timedelta(seconds=300))
        world.late('a', at=at, name='before', words=40, finished_at=T0 + timedelta(seconds=at + 3))
        lines = world.add('open', T0 + timedelta(seconds=start))
        end = T0 + timedelta(seconds=start + 30)
    else:
        world.rewind(NEAR + timedelta(minutes=1))
        lines, end = world.add('open', NEAR), T0 + 3 * HOUR
    assert await world.go(timedelta(0)) == 'committed' and world.lease['open_id']
    world.rows[LEASE]['v3_bounded_pending_limit'] = 1
    world.late()
    if talk == 'of-another-recording':
        at = (end - T0).total_seconds()
        end += timedelta(seconds=3)
        lines.append(world.late('a', at=at, name='tail', words=40, finished_at=end))
    for i in range(3):
        lines += world.add(f's{i}', end + timedelta(minutes=2))
        end = world.row(f's{i}')['finished_at']
    lines += world.add('far', FAR)
    if oldest == 's0':
        world.row('s0')['v3_pending_since'] = world.row('a')['v3_pending_since'] - timedelta(minutes=1)
    world.now = max(world.now, end)
    outcomes = await world.drain(10)
    assert outcomes.count('blocked') <= 2 and outcomes[-1] == 'committed'
    assert world.card not in world.once(lines) and world.held == ['a']


def test_a_stored_conversation_goes_on_for_as_long_as_a_transcript_may_take():
    now = T0 + HOUR
    card = {'id': 'card', 'status': 'in_progress', 'v3_unlocked': True, 'started_at': T0}
    ended = service.policy.TRANSCRIPT_WAIT
    for ago, talking in ((timedelta(0), True), (ended - timedelta(seconds=1), True), (ended, False)):
        existing = {'card': {**card, 'finished_at': now - ago}}
        assert bool(full_card.going_on({'card', 'a'}, existing, now)) is talking
    closed = {**card, 'status': 'completed', 'v3_unlocked': False, 'finished_at': now}
    assert not full_card.going_on({'card', 'a'}, {'card': closed}, now)
    for unknown in (card, {**card, 'finished_at': None}):
        assert not full_card.going_on({'card', 'a'}, {'card': unknown}, now)


@pytest.mark.asyncio
@pytest.mark.parametrize('off', ['cohort', 'never-a-member', 'size-cap', 'parts'])
async def test_switching_the_rule_off_frees_the_others_as_before_it(world, off):
    """``a`` waits for the card and still records, so every later recording loads it. Without the rule it counts as an
    ordinary size hold at once, by its claimed lines, and nothing writes the rule's reason again. The same goes for
    somebody who never was in the group and got the reason because the read failed."""
    if off == 'never-a-member':
        cohort(world.monkeypatch, None)
    world.late()
    world.row('a')['status'] = 'in_progress'
    world.rows[LEASE]['v3_bounded_pending_limit'] = 1
    assert await world.go() == 'blocked' and world.held == ['a']
    assert world.lease[store.SET_ASIDE_REASON_FIELD] == {'a': store.FULL_CARD}
    if off in ('cohort', 'never-a-member'):
        cohort(world.monkeypatch, False)
    elif off == 'size-cap':
        world.monkeypatch.setenv('CONVERSATIONS_V3_TRANSCRIPT_SIZE_CAP', 'off')
    else:
        for module in (service, store):
            world.monkeypatch.setattr(module, 'multipart_transcript_write_enabled', lambda uid: True)
        world.monkeypatch.setattr(service, 'multipart_backfill_bound', lambda row: True)
    lines = []
    for i in range(3):
        lines += world.add(f'other{i}', world.now + timedelta(minutes=3))
        assert await world.go() == 'committed'
        world.once(lines)
    world.now += store.SIZE_QUARANTINE_HOLD
    await world.drain(3)
    assert world.held == ['a'] and store.FULL_CARD not in (world.lease.get(store.SET_ASIDE_REASON_FIELD) or {}).values()


@pytest.mark.asyncio
async def test_switching_the_rule_off_leaves_the_other_holds_alone(world):
    """Only holds of the rule turn into size holds. A recording set aside as a head still comes back with a recording of
    its time, so its words are not left out of that card."""
    world.late()
    other = world.add('h', T0 + timedelta(minutes=30), **DEVICE)
    ids, stamp = ['a', 'h'], world.now
    world.rows[LEASE].update(
        {
            store.SIZE_QUARANTINE_FIELD: ids,
            store.SIZE_QUARANTINE_AT_FIELD: dict.fromkeys(ids, stamp),
            store.SET_ASIDE_REASON_FIELD: {'a': store.FULL_CARD, 'h': 'target_deleted'},
        }
    )
    cohort(world.monkeypatch, False)
    lines = world.add('b', T0 + timedelta(minutes=30))
    assert await world.go() == 'committed'
    world.once(other + lines)


@pytest.mark.asyncio
@pytest.mark.parametrize('begins', [2, 30])
async def test_recordings_of_another_device_land_while_the_feeder_still_records(world, begins):
    """A recording in progress has no end yet, so once ``a`` waits, every later recording loads it."""
    world.late()
    world.row('a')['status'] = 'in_progress'
    world.rows[LEASE]['v3_bounded_pending_limit'] = 1
    assert await world.go() == 'blocked' and world.held == ['a']
    lines = []
    for i in range(4):
        lines += world.add(f'other{i}', T0 + (begins + 2 * i) * HOUR)
        assert await world.go() == 'committed'
    assert world.card not in world.once(lines) and world.held == ['a']
    world.row('a')['status'] = 'completed'
    assert await world.drain(3) == ['committed'] * 3
    world.once(lines)


@pytest.mark.asyncio
async def test_a_feeder_pulled_back_twice_does_not_stop_its_neighbours(world):
    """``b`` runs for hours and feeds a full card. A copy of its first minutes fits a pass alone, not with all of
    ``b``. The commit that holds ``b`` again must not forget that, or every other pass loads both and parks."""
    start = T0 + 12 * HOUR
    lines = world.add('b', start, count=LINES)
    said = world.row('b')['transcript_segments']
    for segment in said:
        segment.update(start=segment['start'] + 10800, end=segment['end'] + 10800)
    first = [{**deepcopy(said[i]), 'id': f'first{i}', 'start': 3600.0 + 10 * i, 'end': 3608.0 + 10 * i} for i in (0, 1)]
    world.row('b').update(
        transcript_segments=[*first, *said], finished_at=start + timedelta(seconds=10800 + 10 * LINES)
    )
    world.add('c', start - HOUR)
    world.now = start + 5 * HOUR
    assert await world.go() == 'committed'
    (card,) = world.once(lines)
    world.fill(card)
    world.late('b', at=10815.0, name='late-b')
    assert await world.go() == 'committed' and world.held == ['b']
    copy = world.late('c', at=3630.0, name='copy', words=12, finished_at=start + timedelta(seconds=33))
    behind = world.add('behind', FAR)
    world.monkeypatch.setattr(store, 'DERIVED_LIMIT', 2)
    assert await world.drain(4) == ['blocked', 'committed', 'committed', 'committed']
    world.once([copy, *behind])


@pytest.mark.asyncio
async def test_a_feeder_that_does_not_fit_with_its_time_gives_way(world):
    """Held for the card, ``a`` loads whole with a copy of its later talk, and the two pass a closure budget. The park
    ends that hold, and the next one holds ``a`` by its claimed lines only: the copy and the backlog land."""
    world.late()
    assert await world.go() == 'committed' and world.held == ['a']
    at = 3 * 3600.0
    world.add('side', T0 + timedelta(seconds=at + 2000))
    assert await world.go(6 * HOUR) == 'committed'
    world.late('a', at=at, name='tail', words=40, finished_at=T0 + timedelta(seconds=at + 3))
    copy = world.add('copy', T0 + timedelta(seconds=at + 5), count=2)
    world.row('copy')['transcript_segments'][1].update(start=900.0, end=905.0)
    world.row('copy')['finished_at'] = T0 + timedelta(seconds=at + 910)
    behind = world.add('behind', FAR)
    world.monkeypatch.setattr(store, 'DERIVED_LIMIT', 1)
    outcomes = [await world.go(2 * HOUR) for _ in range(5)]
    assert outcomes == ['blocked'] * 2 + ['committed'] * 3
    world.once(copy), world.once(behind)
    assert world.held == ['a'] and not world.lease[store.SET_ASIDE_REASON_FIELD]


@pytest.mark.asyncio
async def test_a_line_the_guards_left_off_the_card_holds_nothing(world):
    """An echo of another speaker stays in the recording and off its card for ever. Later speech must not wait for it."""
    start = T0 + 5 * HOUR
    lines = world.add('b', start, count=LINES)
    said = world.row('b')['transcript_segments']
    words = [f'word{chr(97 + i)}' for i in range(24)]
    for segment in said:
        segment['is_user'] = False
    said[4].update(text=' '.join(words), speaker='SPEAKER_1', speaker_id=1)
    begun = said[4]['start']
    echo = {'id': 'echo', 'text': ' '.join(words[:6]), 'speaker': 'SPEAKER_2', 'speaker_id': 2}
    said.insert(5, {**deepcopy(said[4]), **echo, 'start': begun + 0.5, 'end': begun + 3})
    world.now = start + HOUR
    assert await world.go() == 'committed'
    (card,) = world.once(lines)
    assert 'echo' not in world.shown()
    world.fill(card)
    world.swell('b', start)
    for i in range(2):
        later = world.late('b', at=10.0 * LINES + 20 + 900 * i, name=f'later{i}', words=40)
        assert await world.go() == 'committed'
        assert card not in world.once([later]) and not world.held and not world.row('b')['v3_pending']


@pytest.mark.asyncio
async def test_a_full_card_whose_last_transcript_landed_still_owes_its_notes(world):
    """Nothing new to show, but a rebuild would ask for the notes: the recording stays owed until it can."""
    world.swell()
    world.row(world.card)['tile_state'] = 'transcribing'
    world.row('a').update(v3_pending=True, v3_pending_since=world.now)
    near, before = world.add('near', NEAR), world.frozen(world.card)
    assert await world.go() == 'committed'
    world.once(near)
    assert world.held == ['a'] and world.row('a')['v3_pending'] is True and world.frozen(world.card) == before
    world.row(world.card)['pad'] = ''
    world.now += store.SIZE_QUARANTINE_HOLD
    await world.drain(2)
    assert world.row(world.card)['v3_process_pending'] is True and not world.row('a')['v3_pending']


@pytest.mark.asyncio
@pytest.mark.parametrize('reason', ['v3_derived_budget', 'pulled_back'])
async def test_a_feeder_already_set_aside_as_a_head_is_held_for_the_card(world, reason):
    """A head pulled into a closure keeps all its lines, so its old entry would leave the card refused for a day."""
    world.late()
    near, stamp = world.add('near', NEAR), world.now
    world.rows[path('h')] = {'id': 'h', 'recording': True, 'v3_pending': True, 'v3_pending_since': FAR}
    world.rows[LEASE].update(
        {
            store.SIZE_QUARANTINE_FIELD: ['a', 'h'],
            store.SIZE_QUARANTINE_AT_FIELD: {'a': stamp, 'h': stamp},
            store.SET_ASIDE_REASON_FIELD: {'a': reason, 'h': 'v3_derived_budget'},
        }
    )
    assert await world.go() == 'committed'
    world.once(near)
    assert world.held == ['a', 'h']
    # Pulled back means it does not fit with everything of its time: it is held by its claimed lines only.
    own = {} if reason == store.PULLED_BACK else {'a': store.FULL_CARD}
    assert world.lease[store.SET_ASIDE_REASON_FIELD] == {**own, 'h': 'v3_derived_budget'}
    assert world.lease[store.SIZE_QUARANTINE_AT_FIELD]['h'] == stamp < world.lease[store.SIZE_QUARANTINE_AT_FIELD]['a']


@pytest.mark.asyncio
async def test_an_open_card_that_reaches_the_limit_is_cut_and_goes_on(world):
    """Not this rule: an unfinished card is cut, as on main. Its first part keeps the id, and nothing is lost or held."""
    start = T0 + 5 * HOUR
    world.now = start + timedelta(minutes=5)
    lines = world.add('live', start, count=20, words=60, status='in_progress')
    assert await world.go(timedelta(0)) == 'committed'
    open_id = world.lease['open_id']
    lines += [world.late('live', at=200.0 + 10 * i, name=f'more{i}', words=60) for i in range(20)]
    world.now = start + timedelta(minutes=8)
    assert await world.go(timedelta(0)) == 'committed'
    cards = world.once(lines)
    assert len(cards) > 1 and open_id in cards and not world.held
    size = max(estimate_firestore_document_bytes(world.row(c), '/'.join(path(c))) for c in cards)
    assert size <= size_check.HARD_DOCUMENT_LIMIT


# --- what still blocks ------------------------------------------------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize('case', ['still-recording', 'feeds-the-open-card'])
async def test_a_pass_never_holds_a_feeder_the_open_conversation_needs(world, case):
    """Holding it would hide the wearer's current speech for a day, so the pass itself never does. It parks."""
    more = [world.late('a', at=1200.0 + 10 * i, name=f'now{i}', words=12) for i in range(3)]
    if case == 'still-recording':
        world.row('a')['status'] = 'in_progress'
    world.rewind(T0 + timedelta(seconds=1240))
    assert await world.go(timedelta(0)) == 'committed'
    (open_id,) = world.once(more)
    assert world.lease['open_id'] == open_id != world.card
    world.late('a')
    near = world.add('near', NEAR - 30 * HOUR)
    assert await world.go(timedelta(minutes=1)) == 'blocked'
    assert 'a' not in world.held and not set(near) & world.shown().keys()
    if case == 'feeds-the-open-card':  # nor does the park, also at one recording a pass
        world.rows[LEASE].update(v3_bounded_pending_limit=1, v3_backoff_until=None)
        assert await world.go(timedelta(minutes=2)) == 'blocked' and 'a' not in world.held


@pytest.mark.asyncio
async def test_a_feeder_of_a_talk_going_on_now_is_not_held_by_a_pass_of_many(world):
    """Everything was loaded, so the talk is open and does not only look so."""
    world.late(), world.late('a', at=1200.0, name='now', words=12)
    world.rewind(T0 + timedelta(seconds=1240))
    assert await world.go(timedelta(0)) == 'blocked' and not world.held


@pytest.mark.asyncio
async def test_a_feeder_waits_once_the_conversation_it_also_feeds_is_over(world):
    """The stored card is still open when the pass that ends it also meets the full card: nothing parks."""
    more = [world.late('a', at=1200.0 + 10 * i, name=f'now{i}', words=12) for i in range(3)]
    world.rewind(T0 + timedelta(seconds=1240))
    assert await world.go(timedelta(0)) == 'committed'
    (open_id,) = world.once(more)
    assert world.lease['open_id'] == open_id != world.card
    late, near = world.late('a'), world.add('near', NEAR + 6 * HOUR)
    assert await world.go(8 * HOUR) == 'committed'
    assert world.once(more) == {open_id} and world.row(open_id)['status'] != 'in_progress'
    assert open_id not in world.once(near) and late not in world.shown() and world.held == ['a']


@pytest.mark.asyncio
async def test_the_hold_is_written_once_with_the_last_of_many_batches(world):
    """A commit too large for one transaction: whoever stops it halfway leaves no hold and nothing settled. The hold's
    notice counts toward the size of a transaction."""
    late, before = world.late(), world.frozen(world.card)
    others = {f'n{i}': world.add(f'n{i}', NEAR + i * timedelta(minutes=9)) for i in range(6)}
    world.monkeypatch.setattr(store, 'BATCH_MAX_WRITES', 13)
    run, partition = store.run_preloaded_transaction_with_contention_retry, store.partition_rows
    batches, budgets = [], []

    def running(client, fn, *args):
        result = run(client, fn, *args)
        if len(args) == 3 and args[0]:
            owed = [rid for rid in ('a', *others) if world.row(rid)['v3_pending']]
            batches.append((args[2], world.lease.get(store.SIZE_QUARANTINE_FIELD), len(owed)))
        return result

    def dividing(*args, fixed_writes, **kwargs):
        budgets.append(fixed_writes)
        return partition(*args, fixed_writes=fixed_writes, **kwargs)

    world.monkeypatch.setattr(store, 'run_preloaded_transaction_with_contention_retry', running)
    world.monkeypatch.setattr(store, 'partition_rows', dividing)
    assert await world.go() == 'committed'
    assert batches == [(False, None, 7), (True, ['a'], 1)]
    assert budgets[0] == 1 + len(others) + 2  # each recording, the lease, and the notice
    assert len(world.once([line for lines in others.values() for line in lines])) == len(others)
    assert world.held == ['a'] and world.frozen(world.card) == before and late not in world.shown()


@pytest.mark.asyncio
async def test_the_last_free_place_on_the_hold_list_is_used(world):
    """A head whose hold lapsed keeps its place and its evidence; so does every hold still running."""
    world.late()
    near = world.add('near', NEAR)
    others = [f'h{i:02d}' for i in range(store.SIZE_QUARANTINE_MAX - 1)]
    for rid in others:
        world.rows[path(rid)] = {'id': rid, 'recording': True, 'v3_pending': True, 'v3_pending_since': FAR}
    stamps = {**dict.fromkeys(others, world.now), 'h00': world.now - 2 * store.SIZE_QUARANTINE_HOLD}
    world.rows[LEASE].update(
        {
            store.SIZE_QUARANTINE_FIELD: others,
            store.SIZE_QUARANTINE_AT_FIELD: stamps,
            store.SET_ASIDE_REASON_FIELD: {'h00': 'v3_derived_budget'},
        }
    )
    assert await world.go() == 'committed'
    world.once(near)
    assert world.lease[store.SIZE_QUARANTINE_FIELD] == [*others, 'a'] and world.held == ['a', *others[1:]]
    assert world.lease[store.SET_ASIDE_REASON_FIELD] == {'h00': 'v3_derived_budget', 'a': store.FULL_CARD}


@pytest.mark.asyncio
async def test_a_full_hold_list_parks_with_the_usual_backoff(world):
    world.late()
    near = world.add('near', NEAR)
    others = [f'h{i:02d}' for i in range(store.SIZE_QUARANTINE_MAX)]
    for rid in others:
        world.rows[path(rid)] = {'id': rid, 'recording': True, 'v3_pending': True, 'v3_pending_since': FAR}
    world.rows[LEASE].update(
        {store.SIZE_QUARANTINE_FIELD: others, store.SIZE_QUARANTINE_AT_FIELD: dict.fromkeys(others, world.now)}
    )
    before = world.frozen(world.card, 'a')
    assert await world.go() == 'blocked'
    assert world.held == others and world.lease['v3_backoff_until'] > world.now
    assert world.frozen(world.card, 'a') == before and not set(near) & world.shown().keys()


@pytest.mark.asyncio
async def test_lapsed_size_holds_leave_room_on_a_full_list(world):
    """Entries whose day is over do not count, those for a full card too, so a list full of them still takes one."""
    world.late()
    near = world.add('near', NEAR)
    old = [f'h{i:02d}' for i in range(store.SIZE_QUARANTINE_MAX)]
    stamps = dict.fromkeys(old, world.now - store.SIZE_QUARANTINE_HOLD - timedelta(hours=1))
    world.rows[LEASE].update({store.SIZE_QUARANTINE_FIELD: old, store.SIZE_QUARANTINE_AT_FIELD: stamps})
    world.rows[LEASE][store.SET_ASIDE_REASON_FIELD] = dict.fromkeys(old[:9], store.FULL_CARD)
    assert await world.go() == 'committed'
    world.once(near)
    assert world.held == world.lease[store.SIZE_QUARANTINE_FIELD] == ['a']


@pytest.mark.asyncio
async def test_a_card_deleted_during_the_pass_is_not_brought_back(world):
    """The owner deletes the full card between the plan and the commit that would leave it."""
    world.late()
    near = world.add('near', NEAR)

    def delete():
        world.row(world.card).update(deleted=True, _test_revision=2)
        world.before_commit = lambda: None

    world.before_commit = delete
    commits = len(world.commits)
    assert await world.go() == 'raced'  # the commit rereads the card although it does not write it
    assert len(world.commits) == commits + 1 and not set(near) & world.shown().keys()
    world.row(world.card).pop('_test_revision')
    gone = world.frozen(world.card)
    await world.drain(3)
    world.once(near)
    assert world.frozen(world.card) == gone and world.card not in world.cards()


def test_only_stored_undeleted_closed_cards_are_left():
    existing = {
        'closed': {'id': 'closed', 'status': 'completed'},
        'open': {'id': 'open', 'status': 'in_progress'},
        'unlocked': {'id': 'unlocked', 'status': 'processing', 'v3_unlocked': True},
        'deleted': {'id': 'deleted', 'status': 'completed', 'deleted': True},
        'in-parts': {'id': 'in-parts', 'status': 'completed', 'transcript_parts_present': True},
    }
    assert full_card.closed({*existing, 'new'}, existing) == {'closed'}


@pytest.mark.asyncio
@pytest.mark.parametrize(
    'case',
    ['on-open', 'derive', 'quarantine-off', 'set-aside-off', 'parts', 'parts-later', 'revoked-end', 'other-owner'],
)
async def test_where_the_rule_does_not_apply(world, case):
    """On-open and derive passes, the hold list's kill switches, owners whose cards are stored in parts, a card whose
    End was taken back, and everyone else."""
    world.late()
    near = world.add('near', NEAR)
    kwargs = {}
    if case == 'on-open':
        kwargs = {'on_open': True, 'conversation_id': world.card}
        world.row(world.card)['tile_state'] = 'writing'
    elif case == 'derive':
        kwargs = {'since': T0 - 12 * HOUR, 'until': T0 + 12 * HOUR, 'run_id': 'r', 'report': {}}
        kwargs.update(derive=True, live=True)
        world.monkeypatch.setattr(store, 'account_deletion_blocks_user_work', lambda uid, **kw: False)
        world.monkeypatch.setattr(service.backfill_runs, 'save_priors', lambda *args, **kw: None)
        # Such a pass leaves a closed card alone, so only its size check could bring one here.
        world.monkeypatch.setattr(size_check, 'check', lambda *args, **kw: (set(), {world.card}))
    elif case.endswith('-off'):
        switch = 'SIZE_QUARANTINE' if case == 'quarantine-off' else 'HEAD_SET_ASIDE'
        world.monkeypatch.setenv(f'CONVERSATIONS_V3_{switch}', 'off')
    elif case == 'revoked-end':
        policy = service.policy
        world.row(world.card).update({policy.NATIVE_MANUAL_BINDING: {'recording_id': 'a'}, 'v3_process_pending': True})
        world.row(world.card)['v3_notes_written'] = False
    elif case.startswith('parts'):
        for module in (service, store):
            world.monkeypatch.setattr(module, 'multipart_transcript_write_enabled', lambda uid: True)
        # The writer is on for the owner, but a backfilled row keeps this pass on whole documents.
        world.monkeypatch.setattr(service, 'multipart_backfill_bound', lambda row: case == 'parts-later')
        world.monkeypatch.setattr(service.locked_append, 'overflows', lambda *args: None)
        # Not even for a card its parts writer would not split: that writer owns the refusal.
        world.monkeypatch.setattr(size_check.transcript_multipart, 'should_partition', lambda *args: False)
    else:
        cohort(world.monkeypatch, False)
    split = []
    real = full_card.split
    world.monkeypatch.setattr(full_card, 'split', lambda *args: split.append(args) or real(*args))
    before = world.frozen(world.card)
    await world.go(**kwargs)
    if case.endswith('-off'):
        assert not world.held  # a feeder that cannot be held keeps the card, and the pass, blocked
        assert await world.go() == 'blocked' and not set(near) & world.shown().keys()
    else:
        assert not split and not world.asked
    assert world.frozen(world.card)[world.card]['pad'] == before[world.card]['pad']


@pytest.mark.asyncio
async def test_the_cohort_is_asked_only_when_a_closed_card_does_not_fit(world):
    """Empty by default, and no lookup at all on a healthy pass."""
    assert rollout_cohorts.COHORT_ENVS['v3-full-cards']() == ''
    world.row(world.card)['pad'] = ''
    asked = cohort(world.monkeypatch, False)
    late = world.late()
    world.add('near', NEAR)
    assert await world.go() == 'committed' and not asked
    assert world.once([late]) == {world.card}


# --- text, claims and cost --------------------------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_the_owed_speech_lands_once_when_the_card_has_room_again(world):
    """The hold is only a wait: the day the card can take the speech (#29856), it goes in exactly once."""
    late = world.late()
    world.add('near', NEAR)
    await world.drain(3)
    assert late not in world.shown()
    world.row(world.card)['pad'] = ''
    world.now += store.SIZE_QUARANTINE_HOLD
    assert await world.go() == 'committed'
    assert world.once([late]) == {world.card} and not world.row('a')['v3_pending']


@pytest.mark.asyncio
@pytest.mark.parametrize('full', [False, True], ids=['healthy-card', 'full-card'])
async def test_what_a_full_card_costs(world, full):
    """Two days of a new recording near the card every four hours. A full card costs no refused commit, one commit more
    a day (its hold lapsed) and not one model call more than a card with room: its stretch is not paid again."""
    if not full:
        world.row(world.card)['pad'] = ''
    late = world.late()
    published = world.add('near', NEAR)
    await world.drain(2)
    world.outlines.clear(), world.commits.clear()
    outcomes = []
    for turn in range(12):
        published += world.add(f'day{turn}', NEAR + (turn + 1) * timedelta(minutes=10), count=2)
        outcomes.append(await world.go(4 * HOUR))
    assert outcomes == ['committed'] * 12
    assert len(world.outlines) <= 2 * 12  # the new conversation and the one before it, with or without a full card
    assert len(world.commits) == 12 + (2 if full else 0)
    await world.drain(2)
    assert len(world.once(published)) == 13
    assert world.held == (['a'] if full else []) and world.row('a')['v3_pending'] is full
    assert (late in world.shown()) is not full


@pytest.mark.asyncio
async def test_a_left_card_does_not_keep_the_pass_chain_running(world):
    world.late()
    world.add('near', NEAR)
    await world.drain(2)
    world.commits.clear(), world.wakes.clear()
    assert await world.go() == 'committed'
    assert len(world.commits) == 1 and not [w for w in world.wakes if w.get('source') == 'self_tail']


# --- the rules on their own -------------------------------------------------------------------------------------------


def _window(**fields):
    lines = [
        {
            'conversation_id': rid,
            'start': T0 + timedelta(seconds=at),
            'end': T0 + timedelta(seconds=at + 4),
            'segment': {'id': f'{rid}{at}', 'text': f'some words {rid} {at}', 'start': at, 'end': at + 4},
        }
        for rid, at in (('a', 0), ('a', 20), ('b', 100), ('c', 130))
    ]
    return {'lines': lines, **fields}


def _recordings(**fields):
    inside = [{'conversation_id': 'card', 'start': T0, 'end': T0 + timedelta(seconds=60)}]
    rows = {rid: {'id': rid, 'status': 'completed', 'v3_pending': True, 'claims': []} for rid in 'abc'}
    rows['a']['claims'] = inside
    for rid, extra in fields.items():
        rows[rid].update(extra)
    return rows


CARD = {
    'id': 'card',
    'status': 'completed',
    'started_at': T0,
    'finished_at': T0 + timedelta(seconds=60),
    'transcript_segments': [{'id': 'a0', 'text': 'some words a 0', 'start': 0, 'end': 4}],
}


def _rebuilt(window, card, without=()):
    """The refused rebuild: the stored lines and every line of the window, but for those its quality guards left out."""
    added = [line['segment'] for line in window['lines'] if line['segment']['id'] not in without]
    return {**card, 'transcript_segments': [*card['transcript_segments'], *added]}


def test_what_feeds_a_card_and_what_gets_its_own():
    held, ended, shown = {store.SIZE_HELD: True}, {**CARD, 'manual_end': True}, deepcopy(CARD)
    settled, stopped = {'v3_pending': False}, {'v3_manual_end': True}
    shown['transcript_segments'].append({'id': 'a20', 'text': 'some words a 20', 'start': 20, 'end': 24})
    waiting = {'record_audio_partial': {'generation': 1}}
    hidden = _window()
    hidden['lines'][2]['_sync_repeat_hidden'] = True
    cases = [
        (_window(), CARD, {}, ('a',), ['b100', 'c130']),
        (_window(), CARD, {'a': held}, (), ['b100', 'c130']),
        (_window(), CARD, {'a': {'v3_pending': False}}, (), ['b100', 'c130']),
        (_window(), shown, {}, (), ['b100', 'c130']),  # ``a`` has nothing new for the card
        (_window(manual_end=True), CARD, {'a': held}, ('c',), ['b100']),  # an End the card lacks belongs to it
        (_window(manual_end=True), ended, {'a': held}, (), ['b100', 'c130']),  # it has its End already
        (hidden, CARD, {}, ('a',), ['c130']),  # words another line shows: no card, and nothing to wait for
        (_window(), {**shown, 'tile_state': 'transcribing'}, {}, ('a', 'b', 'c'), ['b100', 'c130']),  # notes owed
        (_window(), {**shown, 'tile_state': 'transcribing'}, {'c': waiting}, (), ['b100', 'c130']),  # still not due
        # ``a`` was ended, and a settled recording spoke last: ``a`` waits, or its End is gone.
        (_window(manual_end=True), shown, {'a': stopped, 'c': settled}, ('a',), ['b100']),
    ]
    for window, card, fields, feeders, rest in cases:
        found, lines = full_card.split(window, card, _rebuilt(window, card), _recordings(**fields))
        assert (found, [line['segment']['id'] for line in lines]) == (feeders, rest)


def test_a_line_the_quality_guards_left_out_is_not_new_speech():
    """No rebuild shows it, so nothing waits for it and it gets no card. A line without an id cannot be told: it is new."""
    window = _window()
    rebuilt = _rebuilt(window, CARD, without=('a20', 'b100'))
    found, rest = full_card.split(window, CARD, rebuilt, _recordings())
    assert not found and [line['segment']['id'] for line in rest] == ['c130']
    for line in window['lines']:
        line['segment'].pop('id')
    found, rest = full_card.split(window, CARD, rebuilt, _recordings())
    assert found == ('a',) and len(rest) == 2


@pytest.mark.parametrize(
    'case, words', [('unrelated', None), ('copy', 'said more'), ('matched-copy', 'more')], ids=lambda value: str(value)
)
def test_a_near_match_in_a_device_copy_is_new_speech(case, words):
    """A device copy may hold words the live recording missed, so a rebuild appends a line that only resembles a stored
    one (``planner.append_dedupe``). Taking it for a repeat here would drop it for good."""
    said = 'one two three four five six seven eight nine ten eleven twelve'
    card = {**CARD, 'transcript_segments': [{'id': 'a0', 'text': said, 'start': 0, 'end': 4}]}
    window = _window()
    window['lines'] = [window['lines'][0], {**window['lines'][2], 'start': T0, 'end': T0 + timedelta(seconds=4)}]
    for line, text in zip(window['lines'], (said, said + ' more')):
        line['text'] = line['segment']['text'] = text
    device = {'clock': 'device', 'client_device_id': 'd', 'source': 'omi', 'started_at': T0, 'sync_live_target': False}
    device['finished_at'] = T0 + timedelta(seconds=4) if case == 'matched-copy' else None
    live = {**device, 'sync_live_target': True, 'record_lane_owner': 'batch_live_v1'}
    fields = {} if case == 'unrelated' else {'a': live, 'b': device}
    found, rest = full_card.split(window, card, _rebuilt(window, card), _recordings(**fields))
    assert not found
    assert [line['segment']['text'] for line in rest] == ([words.replace('said', said)] if words else [])
    assert all((line['start'], line['end']) == (T0, T0 + timedelta(seconds=4)) for line in rest)


def test_speech_whose_copy_the_card_stored_whole_is_new():
    """The phone's copy landed first and is on the card. A rebuild shows the live line in its place, so the live
    recording still owes that line."""
    said = 'one two three four five six seven eight nine ten eleven twelve'
    window = _window()
    window['lines'] = [window['lines'][0], {**window['lines'][2], 'start': T0, 'end': T0 + timedelta(seconds=4)}]
    for line, text in zip(window['lines'], (said, said + ' more')):
        line['text'] = line['segment']['text'] = text
    copy = window['lines'][1]['segment']
    copy.update(start=0, end=4, speaker_id_scope='sync:b')
    window['lines'][1]['_sync_repeat_hidden'] = True
    card = {**CARD, 'transcript_segments': [deepcopy(copy)]}
    recordings = _recordings(b={'v3_pending': False, 'started_at': T0, 'transcript_segments': [deepcopy(copy)]})
    assert full_card.split(window, card, _rebuilt(window, card), recordings) == (('a',), [])


def test_what_may_wait_on_the_hold_list(monkeypatch):
    monkeypatch.setenv('CONVERSATIONS_V3_HEAD_SET_ASIDE', 'on')
    done, open_window = {'finished': True, **_window()}, {'finished': False, **_window()}
    after = T0 + HOUR
    shown = {'id': 'o', 'v3_recording_ids': ['a'], 'started_at': after, 'finished_at': after + HOUR}

    def may(feeding=('a',), existing=(), windows=(done,), **fields):
        return full_card.may_hold(feeding, _recordings(**fields), {'card': CARD, **dict(existing)}, windows)

    assert may() and may(feeding=(), windows=(open_window,))
    assert not may(a={'status': 'in_progress'}) and not may(windows=(done, open_window))
    assert not may(windows=({**done, '_defer_lock': True},))
    waits = {store.HELD_WHOLE: True}
    assert may(a={'status': 'in_progress', **waits}) and may(a=waits, windows=(done, open_window))
    for card in ({'status': 'in_progress'}, {'status': 'processing', 'v3_unlocked': True}):
        assert not may(existing={'o': {**shown, **card}})
        assert may(existing={'o': {**shown, **card, 'deleted': True}})
        ending = {'o': {**shown, **card, 'started_at': T0}}
        assert may(existing=ending)  # this pass finishes that card, by its time or by its id
        for time in ('started_at', 'finished_at'):  # a card without a time is not known to end here
            assert not may(existing={'o': {**ending['o'], time: None}})
            assert not may(existing={'o': {k: v for k, v in ending['o'].items() if k != time}})
        assert may(existing={'o': {**shown, **card}}, windows=(done, {**done, 'existing_id': 'o'}))
        assert not may(existing=ending, windows=({**done, 'existing_id': 'card'},))
        assert not may(existing=ending, windows=({**done, '_v3_late_continuation': True},))
    for switch in ('CONVERSATIONS_V3_HEAD_SET_ASIDE', 'CONVERSATIONS_V3_SIZE_QUARANTINE'):
        monkeypatch.setenv(switch, 'off')
        assert not may() and may(feeding=())
        monkeypatch.setenv(switch, 'on')


def test_a_refused_hold_names_only_finished_recordings_that_do_not_wait_yet():
    recordings = _recordings(b={'status': 'in_progress'}, c={store.HELD_WHOLE: True})
    assert full_card.refused(recordings) == ()
    full_card.refuse(('a', 'b', 'c'), recordings)
    assert full_card.refused(recordings) == ('a',)
