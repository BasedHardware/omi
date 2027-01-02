"""Experiment ``end_open_conversation``: one End gives one conversation, whatever order its text lands in.

Two production shapes of 2026-12-02 (TestFlight, one account, three Ends, two Home rows each), replayed
here through the builder pass itself (``service.reconcile``) on the builder's own clock, with the store
read and the commit stood in:

1. End with live words and no stored text. The record is written from the live words; the stored text
   then lands in two pieces (10 s batch units) seconds apart, the first line starting 0.6 s before the
   first live word. Each piece must join the record, not become a second conversation.
2. A conversation built from stored text is open, the End closes it, and a later pass that did not load
   it (nothing pending near it) still reads that End's live words. It must not write a record.

Off, the same passes write what they always did (the last test).
"""

from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock

import pytest

from config import reliability_experiments
from database import conversations_v3 as store
from database import conversations_v3_leases as leases
from database import conversations_v3_manual_cuts as cuts_db
from utils.conversations.v3 import end_record, planner, policy, service

# The first stored line of production End 1 (18:52:26.852), in round numbers.
T0 = datetime(2026, 12, 2, 18, 52, 26, tzinfo=timezone.utc)
END = T0 + timedelta(seconds=18.6)
ON = 'end_open_conversation'
ATTRIBUTES = {'language': 'en', 'source': 'omi', 'data_protection_level': 'standard'}


def at(seconds):
    return T0 + timedelta(seconds=seconds)


def live_words(first, last, count=12):
    """The End's live words: ``count`` one-word entries spread over [first, last] seconds after T0."""
    step = (last - first) / count
    return [
        [[f'word{i}', at(first + i * step).timestamp(), at(first + (i + 1) * step).timestamp()] for i in range(count)]
    ]


def stored_end(cut=END, first=0.648, last=13.215):
    return {'at': cut, 'lines': live_words(first, last), 'recording': ATTRIBUTES}


def end_alone(cut=END):
    """An End without live words."""
    return {'at': cut, 'lines': [], 'recording': ATTRIBUTES}


def segment(sid, start, end, words=6):
    # Each line has words of its own: a retained row drops a landing that repeats a stored line's words.
    text = ' '.join(f'{sid}{index}' for index in range(words))
    return {'id': sid, 'text': text, 'start': float(start), 'end': float(end), 'is_user': True}


def phone_file(*segments, rid='file', started=T0, **extra):
    """A phone-file recording row as the builder loads it, holding the text that has landed so far."""
    return {
        'id': rid,
        'recording': True,
        'status': 'completed',
        'source': 'omi',
        'language': 'en',
        'started_at': started,
        'finished_at': started + timedelta(seconds=max(s['end'] for s in segments)),
        'v3_pending': True,
        'transcript_segments': list(segments),
        **extra,
    }


class Account:
    """What the store holds for one owner between passes: recordings, conversations, Ends."""

    def __init__(self, monkeypatch, *, ends=()):
        self.recordings, self.rows, self.ends = {}, {}, list(ends)
        self.loads = None  # ids of the conversations a pass loads; None loads every one
        self.neighbour_reads, self.end_reads = [], 0
        # The builder's clock. Production passes ran seconds after the End, while its conversation was
        # still inside the silence gap; a pass hours later would lock every landing on its own.
        self.now = END + timedelta(seconds=1.5)
        account = self

        class Clock(datetime):
            @classmethod
            def now(cls, tz=None):
                return account.now

        monkeypatch.setattr(service, 'datetime', Clock)
        monkeypatch.setattr(service.context, 'outline_sources', lambda *a: ({}, [], []))

        async def blocking(pool, fn, *args, **kwargs):
            return fn(*args, **kwargs)

        monkeypatch.setattr(service, 'run_blocking', blocking)
        monkeypatch.setattr(leases, 'acquire', lambda *a, promote_llm=False: 'token')
        monkeypatch.setattr(leases, 'renew', lambda *a: None)
        monkeypatch.setattr(leases, 'release', lambda *a: None)
        monkeypatch.setattr(store, 'outline_attempt', lambda *a, **kw: True)
        monkeypatch.setattr(store, 'save_outline', lambda *a, **kw: None)
        monkeypatch.setattr(store, 'adoptable', lambda uid, ids, **kw: {})
        monkeypatch.setattr(store, 'merge_donors_have_tasks', lambda *a, **kw: False)
        monkeypatch.setattr(store, 'backoff_state', lambda *a: (None, None))
        monkeypatch.setattr(store, 'clear_terminal_pending', lambda *a: None)
        monkeypatch.setattr(store, 'load', self._load)
        monkeypatch.setattr(store, 'id_free', lambda uid, cid: cid not in self.rows)
        monkeypatch.setattr(store, 'overlapping', self._near)
        monkeypatch.setattr(
            store, 'has_stored_end', lambda uid, at: any(r.get(planner.CUT_FIELD) == at for r in self.rows.values())
        )
        monkeypatch.setattr(service, '_commit', self._commit)
        monkeypatch.setattr(service, 'has_pending', lambda *a: False)
        monkeypatch.setattr(service, 'enqueue', lambda *a, **kw: None)
        monkeypatch.setattr(service, 'drain_processing', AsyncMock())
        monkeypatch.setattr(
            service.models,
            'outline',
            lambda *a: '{"conversations":[{"first_line":1,"title":"A talk","line":"You talked.","kind":"conversation"}]}',
        )
        self.cleared = []

        def clear(uid, at, *, covered=None):
            if covered is None or any(end['at'] == at and covered(end['lines']) for end in self.ends):
                self.cleared.append((uid, at))

        monkeypatch.setattr(cuts_db, 'clear_tail', clear)
        monkeypatch.setattr(cuts_db, 'load', self._cuts)
        monkeypatch.setattr(cuts_db, 'recent_with_words', self._ends)

    def _cuts(self, uid, since, **kw):
        self.end_reads += 1
        return sorted(end['at'] for end in self.ends if end['at'] >= since)

    def _ends(self, uid, since, **kw):
        self.end_reads += 1
        return [end for end in self.ends if end['at'] >= since and end['lines']]

    def _load(self, uid, **kw):
        pending = {rid: dict(row) for rid, row in self.recordings.items() if row.get('v3_pending')}
        loaded = {cid: dict(row) for cid, row in self.rows.items() if self.loads is None or cid in self.loads}
        if not pending and not loaded:
            return {}, {}, []
        sources = {rid for row in loaded.values() for rid in row.get('v3_recording_ids') or ()}
        recordings = {**pending, **{rid: dict(self.recordings[rid]) for rid in sources if rid in self.recordings}}
        return recordings, loaded, []

    def _near(self, uid, left, right, **kw):
        """``store.overlapping``: the stored conversations whose time meets the range, a few fields of each."""
        self.neighbour_reads.append((left, right))
        return [
            {'id': row['id'], **{field: row[field] for field in store.OVERLAP_FIELDS if field in row}}
            for row in self.rows.values()
            if row.get('v3_derived') and row['finished_at'] >= left and row['started_at'] <= right
        ]

    def _commit(self, uid, token, recordings, existing, rows, cache, **kw):
        written = {row['id'] for row in rows}
        for rid, recording in recordings.items():
            claims = [c for c in recording.get('claims') or [] if c['conversation_id'] not in written]
            for row in rows:
                if rid in row.get('v3_recording_ids', []):
                    spans = row['_v3_claims'].get(rid, [{'start': row['started_at'], 'end': row['finished_at']}])
                    claims.extend({'conversation_id': row['id'], **span} for span in spans)
            self.recordings[rid] = {**self.recordings[rid], 'claims': claims, 'v3_pending': False}
        for row in rows:
            self.rows[row['id']] = {key: value for key, value in row.items() if not key.startswith('_v3_')}
        return set()

    def lands(self, recording):
        self.recordings[recording['id']] = {**self.recordings.get(recording['id'], {}), **recording}

    async def builds(self, after):
        """One builder pass, ``after`` seconds past the End."""
        self.now = END + timedelta(seconds=after)
        return await service.reconcile('u')

    def summarised(self):
        """The summary stage settled every row that owed one (it changes no boundary and no claim)."""
        for row in self.rows.values():
            if not planner.is_unlocked(row):
                row.update(status='completed', tile_state='done', v3_process_pending=False)

    def home(self):
        """The conversations Home lists: derived, visible, not deleted."""
        return [
            row
            for row in sorted(self.rows.values(), key=lambda r: r['started_at'])
            if row.get('v3_derived') and not row.get('home_hidden') and not row.get('deleted')
        ]

    def claimants(self, rid='file'):
        """Who claims the recording's audio, and the stretch the claims cover."""
        claims = self.recordings[rid]['claims']
        return {c['conversation_id'] for c in claims}, (min(c['start'] for c in claims), max(c['end'] for c in claims))


@pytest.fixture
def on(monkeypatch):
    monkeypatch.setenv(reliability_experiments.ENV, ON)


@pytest.fixture
def off(monkeypatch):
    monkeypatch.delenv(reliability_experiments.ENV, raising=False)


def offsets(row):
    return [(s['id'], round(s['start'], 3), round(s['end'], 3)) for s in row['transcript_segments']]


A, B, C = segment('a', 0, 1.84), segment('b', 1.84, 7.0), segment('c', 7.0, 13.48)
WHOLE = [('a', 0.0, 1.84), ('b', 1.84, 7.0), ('c', 7.0, 13.48)]


@pytest.mark.asyncio
async def test_deleted_prior_without_eligible_recordings_still_clears_its_draft(off, monkeypatch):
    account = Account(monkeypatch, ends=[stored_end()])
    account.rows['old'] = {
        'id': 'old',
        'deleted': True,
        'v3_derived': True,
        'started_at': T0,
        'finished_at': END,
        planner.CUT_FIELD: END,
    }
    await account.builds(2)
    assert account.cleared == [('u', END)]
    assert account.end_reads == 0
    assert not account.home()


@pytest.mark.asyncio
async def test_text_landing_in_two_pieces_joins_the_one_conversation_its_end_wrote(on, monkeypatch):
    account = Account(monkeypatch, ends=[stored_end()])
    record_id = end_record.identifier('u', END)

    # The End's own pass: no stored text anywhere, the record is written from the live words.
    await account.builds(1.5)
    (record,) = account.home()
    assert record['id'] == record_id and record[policy.END_RECORD] is True
    assert (record['started_at'], record['finished_at']) == (at(0.648), at(13.215))
    account.summarised()

    # First 10 s unit: one line that starts 0.6 s before the first live word.
    account.lands(phone_file(A))
    await account.builds(7)
    account.summarised()
    (row,) = account.home()
    assert row['id'] == record_id and offsets(row) == [('a', 0.0, 1.84)]
    assert row['started_at'] == T0, 'the conversation starts where its stored speech starts'
    assert row['finished_at'] == at(13.215), 'and still ends with its live words until stored speech passes them'
    assert account.claimants() == ({record_id}, (T0, at(1.84)))

    assert account.cleared == []

    # Second unit, 17 s later: the rest of the same file. Production wrote a second conversation here.
    account.lands(phone_file(A, B, C))
    await account.builds(24)
    assert account.cleared == [('u', END)]
    (row,) = account.home()
    assert row['id'] == record_id and offsets(row) == WHOLE
    assert (row['started_at'], row['finished_at']) == (T0, at(13.48))
    assert row[planner.CUT_FIELD] == END and row['manual_end'] is True
    # The whole file is this conversation's audio: no second claimant, no unclaimed rest.
    assert account.claimants() == ({record_id}, (T0, at(13.48)))


@pytest.mark.asyncio
async def test_a_later_piece_joins_it_when_the_first_one_did_by_the_rule_it_always_had(on, monkeypatch):
    # The live words start before the stored text here, so the first piece is the record's own under the
    # rule it shipped with (reach from its start). The second piece alone is the production duplicate:
    # the first landing cleared the mark, and the reach then began after the last live word.
    account = Account(monkeypatch, ends=[stored_end(first=-0.5)])
    record_id = end_record.identifier('u', END)
    await account.builds(1.5)
    account.summarised()
    account.lands(phone_file(A))
    await account.builds(7)
    account.summarised()
    (row,) = account.home()
    assert row['id'] == record_id and row['started_at'] == at(-0.5) and offsets(row) == [('a', 0.5, 2.34)]

    account.lands(phone_file(A, B, C))
    await account.builds(24)
    account.summarised()
    (row,) = account.home()
    assert row['id'] == record_id and [s[0] for s in offsets(row)] == ['a', 'b', 'c']
    assert account.claimants()[0] == {record_id}

    # A third piece, and a pass that re-reads everything: still that one conversation.
    account.lands(phone_file(A, B, C, segment('d', 13.5, 17.9)))
    await account.builds(41)
    (row,) = account.home()
    assert row['id'] == record_id and [s[0] for s in offsets(row)] == ['a', 'b', 'c', 'd']
    assert row['finished_at'] == at(17.9) and account.claimants()[0] == {record_id}


@pytest.mark.asyncio
async def test_pieces_landing_in_the_other_order_join_it_too(on, monkeypatch):
    account = Account(monkeypatch, ends=[stored_end()])
    await account.builds(1.5)
    account.summarised()
    # The later unit first: its lines lie inside the time of the live words.
    account.lands(phone_file(B, C))
    await account.builds(7)
    account.summarised()
    (row,) = account.home()
    assert row['started_at'] == at(0.648) and offsets(row) == [('b', 1.192, 6.352), ('c', 6.352, 12.832)]
    account.lands(phone_file(A, B, C))
    await account.builds(24)
    (row,) = account.home()
    assert row['id'] == end_record.identifier('u', END)
    assert row['started_at'] == T0 and offsets(row) == WHOLE, 'stored offsets move with the start'
    assert account.claimants() == ({row['id']}, (T0, at(13.48)))


@pytest.mark.asyncio
async def test_speech_after_the_end_still_starts_the_next_conversation(on, monkeypatch):
    account = Account(monkeypatch, ends=[stored_end()])
    await account.builds(1.5)
    account.summarised()
    account.lands(phone_file(A, segment('b', 1.84, 13.48), segment('next', 25.0, 31.0)))
    await account.builds(40)
    first, second = account.home()
    assert first['id'] == end_record.identifier('u', END) and [s[0] for s in offsets(first)] == ['a', 'b']
    assert [s[0] for s in offsets(second)] == ['next'] and second['started_at'] == at(25.0)
    assert planner.CUT_FIELD not in second and planner.is_unlocked(second), 'the next one is open, with no End'


@pytest.mark.asyncio
async def test_speech_from_before_the_previous_end_never_joins_the_next_ends_record(on, monkeypatch):
    # Two Ends 150 s apart, each with live words and no stored text: two records. Text of the first
    # End's speech then lands while only the second record is loaded.
    second_end = END + timedelta(seconds=150)
    account = Account(monkeypatch, ends=[stored_end(), stored_end(second_end, first=23.0, last=160.0)])
    await account.builds(151.5)
    account.summarised()
    first_id, second_id = end_record.identifier('u', END), end_record.identifier('u', second_end)
    assert {row['id'] for row in account.home()} == {first_id, second_id}
    account.loads = {second_id}
    account.lands(phone_file(A, segment('b', 1.84, 13.48)))
    await account.builds(160)
    assert account.rows[second_id]['transcript_segments'] == [], 'speech from before the previous End is not its own'
    assert account.rows[second_id]['started_at'] == at(23.0)


@pytest.mark.asyncio
@pytest.mark.parametrize('deleted', [False, True])
async def test_end_already_owned_outside_the_loaded_time_window(on, monkeypatch, deleted):
    account = Account(monkeypatch, ends=[stored_end()])
    previous = at(-600)
    account.rows['stored'] = {
        'id': 'stored',
        'v3_derived': True,
        'manual_end': True,
        planner.CUT_FIELD: END,
        'started_at': previous - timedelta(seconds=3),
        'finished_at': previous,
        'deleted': deleted,
    }
    account.loads = set()
    await account.builds(12)
    assert account.neighbour_reads
    assert set(account.rows) == {'stored'}


@pytest.mark.asyncio
async def test_a_pass_that_did_not_load_the_ended_conversation_writes_no_second_one(on, monkeypatch):
    # Production End 2: the conversation was open, built from stored text; the End closed it.
    account = Account(monkeypatch)
    account.lands(phone_file(segment('a', 0, 6.0, words=30), segment('b', 6.0, 12.0, words=30)))
    await account.builds(-4)
    (opened,) = account.home()
    assert planner.is_unlocked(opened)
    account.ends.append(stored_end(first=0.5, last=12.5))
    await account.builds(1)
    account.summarised()
    (closed,) = account.home()
    assert closed['id'] == opened['id'] and closed[planner.CUT_FIELD] == END and closed['manual_end'] is True
    assert account.neighbour_reads == [], 'the pass that loaded the conversation needs no store read'

    # 22 s later a pass runs for other work: nothing pending near that conversation, so it is not loaded.
    account.loads = set()
    await account.builds(23)
    assert [row['id'] for row in account.home()] == [opened['id']], 'the End already has its conversation'
    assert account.neighbour_reads == [(at(0.5) - timedelta(minutes=5), END)]

    # The same when the pass is busy with old audio from days before.
    old = T0 - timedelta(days=5)
    account.lands(phone_file(segment('old', 0, 8.0, words=30), rid='old-file', started=old))
    await account.builds(40)
    assert [row['id'] for row in account.rows.values() if row['started_at'] >= T0] == [opened['id']]
    assert len(account.rows) == 2, 'the old audio is built as its own conversation'


@pytest.mark.asyncio
async def test_an_open_conversation_the_pass_did_not_load_keeps_the_end_for_itself(on, monkeypatch):
    # The conversation is still open in the store (its last speech 20 s before the first live word) and the
    # pass that reads the End did not load it: the End is the one that will close it, so no record.
    account = Account(monkeypatch, ends=[stored_end()])
    account.rows['open'] = {
        'id': 'open',
        'v3_derived': True,
        'status': 'in_progress',
        'started_at': at(-80),
        'finished_at': at(-20),
    }
    account.loads = set()
    await account.builds(1.5)
    assert list(account.rows) == ['open']


@pytest.mark.asyncio
async def test_an_end_with_no_conversation_in_the_store_still_gets_its_record(on, monkeypatch):
    # The store read must not cost the feature: an earlier conversation, ended by its own End, stands apart.
    account = Account(monkeypatch, ends=[stored_end()])
    earlier = T0 - timedelta(minutes=3)
    account.rows['earlier'] = {
        'id': 'earlier',
        'v3_derived': True,
        'status': 'completed',
        'manual_end': True,
        'started_at': earlier,
        'finished_at': earlier + timedelta(seconds=30),
        planner.CUT_FIELD: earlier + timedelta(seconds=40),
    }
    account.loads = set()
    await account.builds(1.5)
    assert [row['id'] for row in account.home()] == ['earlier', end_record.identifier('u', END)]
    assert len(account.neighbour_reads) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize('answer', ['raises', 'incomplete', 'id held'])
async def test_a_store_that_cannot_say_the_end_is_free_gets_no_record(on, monkeypatch, answer):
    account = Account(monkeypatch, ends=[stored_end()])

    def down(*a, **kw):
        raise RuntimeError('store down')

    if answer == 'raises':
        monkeypatch.setattr(store, 'overlapping', down)
    elif answer == 'incomplete':
        monkeypatch.setattr(store, 'overlapping', lambda *a, **kw: None)
    else:
        monkeypatch.setattr(store, 'id_free', lambda uid, cid: False)
    assert await account.builds(1.5) == 'committed', 'the pass itself is not failed by it'
    assert account.home() == [], 'unknown is not free: the End waits for its stored text, as without the record'


@pytest.mark.asyncio
async def test_off_the_same_passes_read_no_end_and_write_no_record(off, monkeypatch):
    account = Account(monkeypatch, ends=[stored_end()])
    await account.builds(1.5)
    assert account.rows == {}
    account.lands(phone_file(A))
    await account.builds(7)
    account.lands(phone_file(A, B, C))
    await account.builds(24)
    # The baseline: one conversation, still open (no End cuts it), built from the stored text alone.
    (row,) = account.rows.values()
    assert planner.is_unlocked(row) and offsets(row) == WHOLE
    assert policy.END_RECORD not in row and planner.CUT_FIELD not in row
    assert account.neighbour_reads == [] and account.end_reads == 0


# --- The same rule for a conversation built from stored text and closed by an End -------------------------
#
# The End is the key: the conversation an End closed owns the unclaimed speech of the stretch that End
# closed, whenever it lands and in whatever order, whether the row was written from live words or built
# from stored text.


async def ended_from_stored_text(account, *segments):
    """A conversation built from stored text while open, then closed by the End. Returns its id."""
    account.lands(phone_file(*segments))
    await account.builds(-4)
    (opened,) = account.home()
    assert planner.is_unlocked(opened)
    account.ends.append(stored_end(first=0.5, last=12.5))
    await account.builds(1)
    account.summarised()
    (closed,) = account.home()
    assert closed['id'] == opened['id'] and closed[planner.CUT_FIELD] == END and policy.END_RECORD not in closed
    return closed['id']


@pytest.mark.asyncio
async def test_earlier_pieces_landing_after_the_end_join_the_conversation_built_from_stored_text(on, monkeypatch):
    # The last unit was stored when End was pressed; the two before it land afterwards, newest first.
    account = Account(monkeypatch)
    late_c, late_d = segment('c', 7.0, 13.48, words=30), segment('d', 13.5, 17.9, words=30)
    cid = await ended_from_stored_text(account, late_c, late_d)

    middle = segment('b', 1.84, 7.0, words=30)
    account.lands(phone_file(middle, late_c, late_d))
    await account.builds(10)
    account.summarised()
    (row,) = account.home()
    assert row['id'] == cid and [s[0] for s in offsets(row)] == ['b', 'c', 'd']
    assert row['v3_rewrites'] == 1, 'this landing spent the one late rewrite'

    # The first unit lands last. The one-rewrite absorb rule no longer applies; the End's reach does.
    account.lands(phone_file(segment('a', 0, 1.84, words=30), middle, late_c, late_d))
    await account.builds(20)
    (row,) = account.home()
    assert row['id'] == cid and [s[0] for s in offsets(row)] == ['a', 'b', 'c', 'd']
    assert (row['started_at'], row['finished_at']) == (T0, at(17.9))
    assert offsets(row)[0] == ('a', 0.0, 1.84), 'stored offsets move with the start'
    assert account.claimants() == ({cid}, (T0, at(17.9)))


@pytest.mark.asyncio
async def test_a_piece_from_another_recording_inside_its_time_joins_it_too(on, monkeypatch):
    account = Account(monkeypatch)
    first, last = segment('a', 0, 3.0, words=30), segment('d', 13.5, 17.9, words=30)
    cid = await ended_from_stored_text(account, first, last)
    # Spend the late rewrite on a first late landing, then land a second one from another recording row.
    account.lands(phone_file(segment('b', 0.2, 3.0, words=30), rid='second', started=at(3.2)))
    await account.builds(10)
    account.summarised()
    account.lands(phone_file(segment('c', 0.0, 3.0, words=30), rid='third', started=at(8.0)))
    await account.builds(20)
    (row,) = account.home()
    assert row['id'] == cid and [s[0] for s in offsets(row)] == ['a', 'b', 'c', 'd']
    assert account.claimants('third')[0] == {cid}


@pytest.mark.asyncio
async def test_speech_before_its_stretch_stays_out_of_a_conversation_built_from_stored_text(on, monkeypatch):
    account = Account(monkeypatch)
    cid = await ended_from_stored_text(account, segment('c', 7.0, 13.48, words=30))
    # Six minutes before its start: more than the silence gap, so another conversation's speech.
    account.lands(phone_file(segment('old', 0, 8.0, words=30), rid='old-file', started=T0 - timedelta(minutes=6)))
    await account.builds(20)
    assert account.rows[cid]['started_at'] == at(7.0) and [s[0] for s in offsets(account.rows[cid])] == ['c']
    assert len(account.rows) == 2


@pytest.mark.asyncio
async def test_the_piece_that_reaches_the_last_live_word_owes_the_notes_one_more_pass(on, monkeypatch):
    # Four pieces. Before: notes from the first landing and one late rewrite, so the third and fourth
    # pieces were in the transcript and in no note, memory or task.
    account = Account(monkeypatch, ends=[stored_end()])
    record_id = end_record.identifier('u', END)
    await account.builds(1.5)
    assert account.rows[record_id][policy.END_WORDS_UNTIL] == at(13.215)
    account.summarised()

    def owed():
        row = account.rows[record_id]
        state = (row['v3_process_pending'], row['v3_rewrites'], row.get(policy.END_WORDS_UNTIL))
        account.summarised()
        return state

    account.lands(phone_file(A))
    await account.builds(7)
    assert owed() == (True, 0, at(13.215)), 'the first stored words: a pass, not the late rewrite'
    account.lands(phone_file(A, B))
    await account.builds(14)
    assert owed() == (True, 1, at(13.215)), 'the ordinary late rewrite'
    account.lands(phone_file(A, B, C))
    await account.builds(24)
    assert owed() == (True, 1, None), 'the stored text has reached the last live word: one more pass, owed once'
    account.lands(phone_file(A, B, C, segment('d', 13.5, 17.9)))
    await account.builds(41)
    assert owed() == (False, 1, None), 'a straggler after that follows the ordinary rule, which is spent'
    (row,) = account.home()
    assert [s[0] for s in offsets(row)] == ['a', 'b', 'c', 'd']


@pytest.mark.asyncio
async def test_checkpoint_and_live_tail_complete_the_same_row_once(on, monkeypatch):
    monkeypatch.setenv('END_CHECKPOINT_ENABLED', 'true')
    account = Account(monkeypatch, ends=[stored_end()])
    await account.builds(1)
    account.summarised()
    account.lands(phone_file(A, end_checkpoint_at=END))
    await account.builds(7)
    account.summarised()
    account.lands(phone_file(A, B, C, end_checkpoint_at=END))
    await account.builds(24)
    (completed,) = account.home()
    assert completed['end_checkpoint_at'] == END
    assert completed['v3_process_pending'] and completed[policy.END_WORDS_UNTIL] is None
    assert offsets(completed) == WHOLE
    account.summarised()
    await account.builds(25)
    (settled,) = account.home()
    assert settled['id'] == completed['id'] and not settled['v3_process_pending']


@pytest.mark.asyncio
async def test_text_that_lands_whole_owes_one_pass_not_two(on, monkeypatch):
    account = Account(monkeypatch, ends=[stored_end()])
    record_id = end_record.identifier('u', END)
    await account.builds(1.5)
    account.summarised()
    account.lands(phone_file(A, B, C))
    await account.builds(7)
    row = account.rows[record_id]
    assert (row['v3_process_pending'], row['v3_rewrites'], row[policy.END_WORDS_UNTIL]) == (True, 0, None)
    account.summarised()
    await account.builds(20)
    assert account.rows[record_id]['v3_process_pending'] is False, 'a pass with nothing new owes nothing'


@pytest.mark.asyncio
async def test_missing_middle_chunk_keeps_the_final_summary_owed(on, monkeypatch):
    account = Account(monkeypatch, ends=[stored_end(first=0, last=17.5)])
    await account.builds(1)
    account.summarised()
    early = segment('early', 0, 4, words=30)
    middle = segment('middle', 4, 11, words=30)
    late = segment('late', 11, 17.5, words=30)

    for elapsed, segments in [(7, (late,)), (15, (early, late))]:
        account.lands(phone_file(*segments))
        await account.builds(elapsed)
        (row,) = account.home()
        assert row[policy.END_WORDS_UNTIL] == at(17.5)
        account.summarised()

    account.lands(phone_file(early, middle, late))
    await account.builds(24)
    (row,) = account.home()
    assert row[policy.END_WORDS_UNTIL] is None and row[policy.END_WORD_TIMES] is None and row['v3_process_pending']
    assert [s[0] for s in offsets(row)] == ['early', 'middle', 'late']
    account.summarised()
    await account.builds(25)
    assert not account.home()[0]['v3_process_pending']


# --- a phrase that is still going on when End is pressed --------------------------------------------------

LONG = segment('long', 15.0, 25.0)  # END is at 18.6 s


def told(account):
    """The phrases of every conversation, by conversation in time order; one listed twice is doubled speech."""
    rows = sorted(account.rows.values(), key=lambda row: row['started_at'])
    return [[s['id'] for s in row['transcript_segments']] for row in rows if not row.get('deleted')]


@pytest.mark.asyncio
async def test_a_phrase_that_runs_past_the_end_leaves_its_conversation_the_end_instant(on, monkeypatch):
    account = Account(monkeypatch, ends=[end_alone()])
    account.lands(phone_file(A, LONG))
    await account.builds(10)
    (row,) = account.home()
    assert row['manual_end'] is True and row['finished_at'] == at(25)
    assert row[planner.CUT_FIELD] == END


@pytest.mark.asyncio
@pytest.mark.parametrize('second', [21.0, 40.0], ids=['pressed twice in one phrase', 'a later End'])
async def test_of_two_ends_the_conversation_carries_the_one_that_closed_it(on, monkeypatch, second):
    account = Account(monkeypatch, ends=[end_alone(), end_alone(at(second))])
    account.lands(phone_file(A, LONG))
    await account.builds(30)
    (row,) = account.home()
    assert row[planner.CUT_FIELD] == END


@pytest.mark.asyncio
async def test_a_phrase_begun_after_the_end_carries_only_its_own_end(on, monkeypatch):
    account = Account(monkeypatch, ends=[end_alone()])
    account.lands(phone_file(A, LONG, segment('next', 27.0, 45.0)))
    await account.builds(30)
    first, second = account.home()
    assert first[planner.CUT_FIELD] == END
    assert planner.CUT_FIELD not in second and planner.is_unlocked(second)

    account.ends.append(end_alone(at(40)))
    account.lands(phone_file(A, LONG, segment('next', 27.0, 45.0)))
    await account.builds(35)
    first, second = account.home()
    assert (first[planner.CUT_FIELD], second[planner.CUT_FIELD]) == (END, at(40))
    assert told(account) == [['a', 'long'], ['next']]


@pytest.mark.asyncio
async def test_without_an_end_the_conversation_stays_open_and_carries_none(on, monkeypatch):
    account = Account(monkeypatch)
    account.lands(phone_file(A, LONG))
    await account.builds(10)
    (row,) = account.home()
    assert planner.is_unlocked(row) and not row.get('manual_end') and planner.CUT_FIELD not in row


@pytest.mark.asyncio
@pytest.mark.parametrize('together', [False, True], ids=['one after the other', 'in one pass'])
async def test_late_speech_joins_the_side_of_the_end_it_began_on_and_is_never_doubled(on, monkeypatch, together):
    """A phrase ran past the End; more speech from both sides of that End lands later, in another file."""
    account = Account(monkeypatch, ends=[end_alone()])
    account.lands(phone_file(A, LONG))
    await account.builds(10)
    account.summarised()
    (ended,) = account.home()

    before, after = segment('before', 5.0, 9.0), segment('after', 26.0, 32.0)
    if not together:
        account.lands(phone_file(before, rid='late'))
        await account.builds(20)
        account.summarised()
    account.lands(phone_file(before, after, rid='late'))
    await account.builds(30)
    assert told(account) == [['a', 'before', 'long'], ['after']]
    first, second = account.home()
    assert first['id'] == ended['id'] and first[planner.CUT_FIELD] == END and planner.CUT_FIELD not in second

    # The same files read once more, and the crossing phrase heard again by the other file: nothing is added.
    account.summarised()
    account.lands(phone_file(A, LONG))
    account.lands(phone_file(before, {**LONG, 'id': 'again'}, after, rid='late'))
    await account.builds(40)
    assert told(account) == [['a', 'before', 'long'], ['after']]
