"""A recording Firestore cannot grow must not block its owner, wherever the pass loads it from (#27655).

On 2026-12-10, after #27859, 10 owners still parked on ``document_too_large`` with Firestore refusing a pending
recording itself (``by=firestore doc=recording pending=True``). The recording's own stored transcript filled the
1 MiB document, so the claim any plan of its remaining speech adds cannot be written. The seed attribution set
nothing aside when the lease's open window loaded that recording, and a set-aside recording a closure still loaded
was planned in full again, so the next pass hit the same refusal.

Now a pending recording Firestore names is set aside on its own, and while held a closure that loads it plans only
the lines its claims already own: its other speech stays in the recording and stays owed. Nothing is deleted.
"""

from datetime import datetime, timedelta, timezone

import pytest
from google.api_core.exceptions import InvalidArgument

from database import conversations_v3 as store, conversations_v3_leases as leases
from utils.conversations.v3 import Conflict, UnlockedPage, policy, service
from tests.unit.test_conversations_v3_derived_budget import claim, derived
from tests.unit.test_conversations_v3_review import AT, MemoryQuery, source
from tests.unit.test_conversations_v3_size_quarantine import (  # noqa: F401 -- fixtures
    C,
    LEASE,
    _commit_of,
    hold,
    open_window,
    owner,
)
from tests.unit.test_conversations_v3_transactions import R, strict  # noqa: F401 -- fixtures

TAIL = 3600  # seconds into the recording: an hour after the claimed speech, past any silence gap


def segment(start, seconds=10, text='speech for a synthetic plan'):
    return {'text': text, 'start': start, 'end': start + seconds}


def held_source(cid='o', at=AT, **updates):
    """A pending recording whose first 10 s one window claims and whose last 10 s nothing claims yet."""
    fields = {
        'started_at': at,
        'finished_at': at + timedelta(seconds=TAIL + 10),
        'transcript_segments': [segment(0), segment(TAIL, text='speech nobody has placed yet')],
        'claims': [claim('d' + cid, at, 10)],
        'v3_pending_since': at,
    }
    return source(cid, **{**fields, **updates})


def test_freezing_keeps_exactly_the_lines_a_claim_owns():
    row = held_source()
    assert store.freeze_size_held(row) == 1
    assert row[store.SIZE_HELD] is True
    assert row['transcript_segments'] == [segment(0)]
    # A contiguous line starting at a claim's end lies outside the claim and stays owed (normal STT boundary).
    row = held_source(
        transcript_segments=[segment(0, 10), segment(10, 10, text='contiguous unclaimed line')],
        claims=[claim('do', AT, 10)],
    )
    assert store.freeze_size_held(row) == 1 and row['transcript_segments'] == [segment(0, 10)]
    # No claims: nothing is planned from it, and every line stays owed.
    row = held_source(claims=[])
    assert store.freeze_size_held(row) == 2 and row['transcript_segments'] == []
    # A line whose timing cannot be read is kept, as the outline would read it.
    row = held_source(transcript_segments=[segment(0), {'text': 'x', 'start': 'later'}, segment(TAIL)])
    assert store.freeze_size_held(row) == 1
    assert [s['start'] for s in row['transcript_segments']] == [0, 'later']


def test_a_held_recording_with_nothing_claimed_is_not_planned():
    row = held_source(claims=[])
    store.freeze_size_held(row)
    assert not policy.builder_eligible(row)
    # One with claimed lines is planned (its rows need them); an unheld empty one is planned as on main.
    row = held_source()
    store.freeze_size_held(row)
    assert policy.builder_eligible(row)
    assert policy.builder_eligible(source('e', transcript_segments=[]))


def _open_window_rows(**lease):
    """The lease's open window ``do`` and its pending source ``o`` (the 10 owners' shape), plus an older seed."""
    rows = {
        C
        + 'a': source(
            'a',
            started_at=AT - timedelta(hours=6),
            finished_at=AT - timedelta(hours=6) + timedelta(seconds=10),
            v3_pending_since=AT - timedelta(hours=6),
        ),
        C + 'o': held_source(),
        C + 'do': derived('do', AT, 10, ['o'], status='in_progress'),
        LEASE: {'open_id': 'do', **lease},
    }
    return rows


@pytest.mark.parametrize(
    'case,frozen',
    [('held', True), ('on-open', True), ('lapsed', False), ('switch-off', False), ('unheld', False)],
)
def test_a_closure_loads_a_held_recording_with_only_its_claimed_lines(monkeypatch, case, frozen):
    ago = store.SIZE_QUARANTINE_HOLD if case == 'lapsed' else timedelta(0)
    rows = _open_window_rows(**({} if case == 'unheld' else hold('o', ago=ago)))
    if case == 'switch-off':
        monkeypatch.setenv('CONVERSATIONS_V3_SIZE_QUARANTINE', 'off')
    if case == 'on-open':
        recordings, existing, _ = store.load('u', conversation_id='do', firestore_client=MemoryQuery(rows))
    else:
        recordings, existing, _ = store.load(
            'u', pending_limit=1, unlocked_page=UnlockedPage(), firestore_client=MemoryQuery(rows)
        )
        assert 'a' in recordings  # The seed; the open window brought ``o`` in on its own.
    assert 'do' in existing
    loaded = recordings['o']
    assert bool(loaded.get(store.SIZE_HELD)) is frozen
    assert len(loaded['transcript_segments']) == (1 if frozen else 2)
    # The stored recording is untouched: freezing is what this pass plans from, never what it writes.
    assert len(rows[C + 'o']['transcript_segments']) == 2


@pytest.mark.parametrize('oversized', ['a', 'b', 's'])
def test_a_pending_recording_firestore_names_is_set_aside_on_its_own_on_any_pass(monkeypatch, oversized):
    one = UnlockedPage(seeds=(1, 0), pending_ids=('a',))
    many = UnlockedPage(seeds=(2, 0), pending_ids=('a', 'b'))
    # The seed, a co-source of the seed's row, or a time sibling: whichever seed or open window loaded it.
    for limit, page in [(1, one), (8, many), (1, None)]:
        assert service._size_quarantine('document_too_large', limit, page, _commit_of(), oversized) == (oversized,)
    assert service._size_quarantine('v3_derived_budget', 1, one, _commit_of(), oversized) == ()
    monkeypatch.setenv('CONVERSATIONS_V3_SIZE_QUARANTINE', 'off')
    assert service._size_quarantine('document_too_large', 1, one, _commit_of(), oversized) == ()


def test_a_named_settled_recording_keeps_the_seed_rule():
    """Not owed speech, so not set aside itself: the seed attribution decides, as on main."""
    one = UnlockedPage(seeds=(1, 0), pending_ids=('a',))
    assert service._size_quarantine('document_too_large', 1, one, _commit_of(), 'settled') == ('a', 'b')
    many = UnlockedPage(seeds=(2, 0), pending_ids=('a', 'b'))
    assert service._size_quarantine('document_too_large', 8, many, _commit_of(), 'settled') == ()


def _commit(strict, stored, row, *, held=True):
    strict.rows[R] = dict(stored)
    token = leases.acquire('synthetic', 'builder', firestore_client=strict)
    source_row = {'id': 'r', **stored, '_v3_revision': 1, **({store.SIZE_HELD: True} if held else {})}
    return store.commit_projection('synthetic', token, {'r': source_row}, {}, [row], [], firestore_client=strict)


def _window(cid='c', seconds=60):
    return {
        'id': cid,
        'status': 'processing',
        'started_at': AT,
        'finished_at': AT + timedelta(seconds=seconds),
        'v3_recording_ids': ['r'],
        'transcript_segments': [],
        'structured': {},
    }


def _stored(**fields):
    return {
        'recording': True,
        'v3_pending': True,
        'v3_pending_since': AT,
        'transcript_segments': 'opaque stored transcript',
        **fields,
    }


@pytest.mark.parametrize('held', [True, False], ids=['held', 'unheld'])
def test_a_held_source_stays_owed_and_only_its_claims_follow_its_rows(strict, held):
    stored = _stored(claims=[{'conversation_id': 'c', 'start': AT, 'end': AT + timedelta(seconds=30)}])
    _commit(strict, stored, _window(), held=held)
    written = strict.rows[R]
    # Its row grew inside what it already claimed: the claim follows, as for any source.
    assert written['claims'] == [{'conversation_id': 'c', 'start': AT, 'end': AT + timedelta(seconds=60)}]
    assert written['transcript_segments'] == 'opaque stored transcript'
    if held:
        # The plan saw only the claimed lines, so it cannot say the recording is done: it stays owed, and no
        # pending, purge or settle field is added to the full document.
        assert written['v3_pending'] is True and written['v3_pending_since'] == AT
        assert set(written) == set(stored)
    else:
        assert written['v3_pending'] is False  # main: a fully placed source is no longer owed


def test_a_held_source_whose_rows_did_not_change_is_left_as_stored(strict):
    stored = _stored(claims=[{'conversation_id': 'c', 'start': AT, 'end': AT + timedelta(seconds=60)}])
    _commit(strict, stored, _window())
    assert strict.rows[R] == stored


@pytest.mark.parametrize('moved', [True, False], ids=['new speech landed since', 'as it was loaded'])
@pytest.mark.parametrize('was_cut', [True, False], ids=['a term cut it', 'nothing was cut'])
def test_a_held_source_that_loses_its_last_claim_is_looked_at_when_a_term_cut_it(strict, was_cut, moved):
    """Only its claims change. What the term cut is still stored, and nothing else would find it."""
    end, day = AT + timedelta(seconds=60), timedelta(days=1)
    cut = {'conversation_id': 'hidden_speech_term', 'start': AT, 'end': end, 'until': end, 'deleted_by': []}
    stored = _stored(
        claims=[{'conversation_id': 'c', 'start': end, 'end': end + timedelta(seconds=30)}],
        **({'deleted_spans': [cut]} if was_cut else {}),
    )
    begins = datetime.now(timezone.utc)
    strict.rows[R] = dict(stored)
    token = leases.acquire('synthetic', 'builder', firestore_client=strict)
    loaded = {'r': {'id': 'r', **stored, '_v3_revision': 1, store.SIZE_HELD: True}}
    if moved:
        loaded['r'].update(_v3_revision=0, _v3_fence=store.source_fence(stored))
        stored['transcript_segments'] = strict.rows[R]['transcript_segments'] = 'with a line more'
    # Its card is made of other speech now.
    card = {**_window(), 'v3_recording_ids': []}
    store.commit_projection('synthetic', token, loaded, {}, [card], [], firestore_client=strict)
    row = dict(strict.rows[R])
    look = row.pop('v3_hidden_until', None)
    assert row == {**stored, 'claims': []}
    assert begins + day <= look <= datetime.now(timezone.utc) + day if was_cut else look is None


def _growth_commit(owner, calls):
    """Firestore's refusal of a recording that has no room for one more claim: any planned row ``o`` does not
    already claim that takes speech from ``o``."""
    rows = owner.rows

    def commit(uid, token, recordings, existing, planned, cache, **kw):
        loaded = recordings.get('o') or {}
        owned = {c['conversation_id'] for c in rows[C + 'o'].get('claims') or ()}
        grows = sorted(
            r['id']
            for r in planned
            if 'o' in (r.get('v3_recording_ids') or ()) and r['id'] not in owned and not r.get('deleted')
        )
        calls.append(
            {
                'recordings': sorted(recordings),
                'held': bool(loaded.get(store.SIZE_HELD)),
                'lines': len(loaded.get('transcript_segments') or ()),
                'grows': grows,
            }
        )
        if grows:
            path = 'projects/p/databases/omi-uc1/documents/users/u/conversations/o'
            conflict = Conflict('document_too_large')
            conflict.size_commit = (recordings, existing, planned)
            raise conflict from InvalidArgument(
                f"Document '{path}' cannot be written because its size (1,048,611 bytes) exceeds the maximum allowed size"
            )
        for rid, recording in recordings.items():
            if not recording.get(store.SIZE_HELD):  # the real commit leaves a held source owed
                rows[C + rid]['v3_pending'] = False
        rows[LEASE].update(v3_blocked_count=0, v3_backoff_until=None, v3_blocked_reason=None)
        return set()

    return commit


@pytest.mark.asyncio
async def test_an_open_windows_full_source_is_set_aside_and_the_backlog_behind_it_drains(owner, monkeypatch):
    """The reference shape: the lease's open window claims the first part of a long pending recording whose
    document is full. Every pass loads it through the open window and plans a new window for its unclaimed rest."""
    rows = owner.rows
    open_window(rows)
    o_at = AT + timedelta(hours=9)
    rows[C + 'o'] = held_source('o', at=o_at, v3_pending_since=AT + timedelta(hours=5))
    stored = dict(rows[C + 'o'])
    calls = []
    monkeypatch.setattr(service, '_commit', _growth_commit(owner, calls))

    # Pass 1: Firestore refuses the open window's source. It is named and pending, so it alone is set aside,
    # although the seed did not reach it.
    assert await service.reconcile('u') == 'blocked'
    assert calls[-1]['grows'] and not calls[-1]['held'] and calls[-1]['lines'] == 2
    assert rows[LEASE][store.SIZE_QUARANTINE_FIELD] == ['o']

    # Pass 2: the open window still loads it, frozen to its claimed line, so no new window takes its speech.
    assert await service.reconcile('u') == 'committed'
    assert calls[-1]['held'] and calls[-1]['lines'] == 1 and calls[-1]['grows'] == []
    first = len(calls)
    # Every pending recording behind it drains in the passes that follow, none of them growing it.
    for _ in range(4):
        if not any(rows[C + rid]['v3_pending'] for rid in ('a', 'b', 'c')):
            break
        assert await service.reconcile('u') != 'blocked'
    assert not any(rows[C + rid]['v3_pending'] for rid in ('a', 'b', 'c')), calls
    assert not any(call['grows'] for call in calls[first - 1 :]), calls

    # Nothing was deleted or rewritten on the held recording, and its rest is still owed.
    assert rows[C + 'o'] == stored and rows[C + 'o']['v3_pending'] is True
    assert rows[LEASE][store.SIZE_QUARANTINE_FIELD] == ['o']
    assert rows[LEASE]['v3_blocked_reason'] is None


@pytest.mark.asyncio
async def test_successive_full_recordings_are_each_set_aside(owner, monkeypatch):
    """Support's question on #27655: set-aside keeps advancing past one full recording after another."""
    rows = owner.rows
    for rid in ('a', 'b', 'c'):
        rows[C + rid]['claims'] = []
    calls = []

    def commit(uid, token, recordings, existing, planned, cache, **kw):
        full = sorted(rid for rid, r in recordings.items() if r.get('v3_pending') and not r.get(store.SIZE_HELD))
        calls.append(full)
        if full:
            path = f'projects/p/databases/omi-uc1/documents/users/u/conversations/{full[0]}'
            conflict = Conflict('document_too_large')
            conflict.size_commit = (recordings, existing, planned)
            raise conflict from InvalidArgument(
                f"Document '{path}' cannot be written because its size exceeds the maximum allowed size"
            )
        rows[LEASE].update(v3_blocked_count=0, v3_backoff_until=None, v3_blocked_reason=None)
        return set()

    monkeypatch.setattr(service, '_commit', commit)
    held = []
    for _ in range(3):
        assert await service.reconcile('u') == 'blocked'
        held = rows[LEASE][store.SIZE_QUARANTINE_FIELD]
    assert held == ['a', 'b', 'c']
    assert all(rows[C + rid]['v3_pending'] is True for rid in held)
    stamps = rows[LEASE][store.SIZE_QUARANTINE_AT_FIELD]
    assert all(datetime.now(timezone.utc) - stamps[rid] < store.SIZE_QUARANTINE_HOLD for rid in held)


@pytest.mark.asyncio
async def test_contiguous_segment_at_claim_end_leaves_held_recording_unwritten(owner, monkeypatch):
    """Contiguous STT output starts the next unclaimed line at claim.end; holding must not grow the open window."""
    rows = owner.rows
    open_window(rows)
    o_at = AT + timedelta(hours=9)
    rows[C + 'o'] = held_source(
        'o',
        at=o_at,
        finished_at=o_at + timedelta(seconds=20),
        transcript_segments=[segment(0, 10), segment(10, 10, text='contiguous speech right at claim end')],
        claims=[claim('do', o_at, 10)],
        v3_pending_since=AT + timedelta(hours=5),
    )
    rows[LEASE].update(hold('o'))
    stored = dict(rows[C + 'o'])
    calls = []
    monkeypatch.setattr(service, '_commit', _growth_commit(owner, calls))

    assert await service.reconcile('u') == 'committed'
    assert calls[-1]['held'] and calls[-1]['lines'] == 1 and calls[-1]['grows'] == []
    assert rows[C + 'o'] == stored and rows[C + 'o']['v3_pending'] is True
