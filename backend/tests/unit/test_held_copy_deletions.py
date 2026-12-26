"""The date limit and the reasons for copies of held audio that outlive a deletion.

``scripts/deleted_held_copy_emulator_test.py`` proves the whole path against Firestore.
"""

import asyncio
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from config import conversation_purge_switches as switches
from database import conversation_tombstones, held_copy_deletions
from utils.observability import held_content
from utils.sync import cap_hold_recovery

LIMIT = datetime(2026, 12, 30, tzinfo=timezone.utc)
BOUND = {'projection_binding': {'segment_ids': ['p']}}


@pytest.mark.parametrize(
    ('value', 'since'),
    [
        (None, LIMIT),
        ('', switches.HELD_COPIES_STOPPED),
        (' ', switches.HELD_COPIES_STOPPED),
        ('off', switches.HELD_COPIES_STOPPED),
        ('2099-1-1', switches.HELD_COPIES_STOPPED),
        ('2026-12-03', LIMIT),
        ('2026-12-30T00:00:00+14:00', LIMIT),
        ('2026-12-31T08:00:00Z', LIMIT + timedelta(hours=32)),
        ('2026-12-31', LIMIT + timedelta(days=1)),
        (' ALL ', None),
    ],
)
def test_the_limit_ends_only_on_the_exact_word(monkeypatch, value, since):
    monkeypatch.delenv(switches.HELD_COPIES_SINCE, raising=False)
    if value is not None:
        monkeypatch.setenv(switches.HELD_COPIES_SINCE, value)
    assert switches.held_copies_deleted_since() == since


class Owner:
    """One person's ``conversations`` and ``deleted_conversations``, and the parts of one upload."""

    def __init__(self, conversations=None, parts=None, **tombstones):
        self.rows = {'conversations': conversations or {}, 'deleted_conversations': tombstones, **(parts or {})}

    def collection(self, name):
        return self if name == 'users' else SimpleNamespace(document=lambda key: self._document(name, key))

    def document(self, _uid):
        return self

    def _document(self, name, key):
        row = self.rows[name].get(key)
        snapshot = SimpleNamespace(id=key, exists=row is not None, to_dict=lambda: row)
        return SimpleNamespace(get=lambda field_paths=None, transaction=None: snapshot)

    def get_all(self, references, transaction=None):
        return [reference.get() for reference in references]


def deleted(date, **fields):
    return {'deleted_at': date, 'merged_into': None, **fields}


@pytest.mark.parametrize(
    ('receipt', 'lifted', 'why'),
    [
        ({}, True, 'go_outdated'),
        ({'released': False}, True, 'shared'),
        ({'released': True}, False, 'no_date'),
        ({'released': True}, True, 'no_date'),
        ({'released': True, 'projected': True}, False, 'no_date'),
        ({'released': True, 'projected': True}, True, 'no_date'),
        ({'released': True, 'released_by': ['new', 'text']}, False, 'no_date'),
        ({'released': True, 'released_by': ['new', 'old']}, False, 'before_cutoff'),
        ({'released': True, 'released_by': ['new']}, False, None),
        ({'released': True, 'released_by': ['old']}, True, None),
        ({'released': True, 'released_by': ['new', 'nowhere']}, True, 'shared'),
        ({'released': True, 'released_by': ['new', 'live']}, True, 'shared'),
        ({'released': True, 'released_by': ['older-tombstone']}, True, 'unknown'),
        ({'released': True, 'released_by': ['new', 'joined']}, True, 'merged'),
        ({'released': True, 'released_by': ['joined-by-go']}, True, 'merged'),
        ({'released': True, 'released_by': ['joined-and-gone']}, False, None),
        ({'released': True, 'released_by': ['joined-row']}, False, None),
        ({'released': True, 'released_by': ['recording']}, True, 'claimed'),
        ({'released': True, 'released_by': ['recording-of-a-joined-card']}, True, 'claimed'),
        ({'released': True, 'released_by': ['recording-of-gone-cards']}, True, None),
        ({'released': True, 'released_by': ['broken-claim']}, True, 'claimed'),
        ({'released': True, 'released_by': ['broken-merge']}, True, 'merged'),
    ],
)
def test_a_go_copy_goes_only_when_no_living_conversation_needs_it(monkeypatch, receipt, lifted, why):
    monkeypatch.setenv(switches.HELD_COPIES_SINCE, 'all' if lifted else LIMIT.isoformat())
    owner = Owner(
        {'live': {}, 'joined-row': {'deleted': True, 'sync_merged_into': 'new'}},
        new=deleted(LIMIT),
        old=deleted(LIMIT - timedelta(seconds=1)),
        text=deleted('yesterday'),
        joined=deleted(LIMIT, merged_into='live'),
        recording=deleted(LIMIT, claimed_by=['live', 'new']),
        **{
            'older-tombstone': {'deleted_at': LIMIT},
            'joined-by-go': {'deleted_at': LIMIT, 'sync_merged_into': 'live'},
            'joined-and-gone': deleted(LIMIT - timedelta(days=1), merged_into='new'),
            'recording-of-a-joined-card': deleted(LIMIT, claimed_by=['joined']),
            'recording-of-gone-cards': deleted(LIMIT, claimed_by=['new', 'old']),
            'broken-claim': deleted(LIMIT, claimed_by=['a/b']),
            'broken-merge': deleted(LIMIT, merged_into=7),
        },
    )
    assert held_copy_deletions.go_copy_kept(owner, 'u', receipt) == why


@pytest.mark.parametrize(
    ('parts', 'reasons'),
    [
        ([], set()),
        ([{'conversation_id': 'gone'}], set()),
        ([{'conversation_id': 'joined'}], {'merged'}),
        ([{'conversation_id': 'recording'}], {'claimed'}),
        ([{'conversation_id': 'older'}, {'conversation_id': 'joined'}], {'unknown', 'merged'}),
        ([{'conversation_id': 'gone', 'conversation_ids': ['live']}], set()),
        ([{'conversation_ids': ['live']}], {'unknown'}),
        ([{}], {'unknown'}),
        ([{'conversation_ids': ['live'], 'source_conversation_id': 'joined'}], {'merged'}),
        ([{'conversation_ids': ['live'], 'capture_source_conversation_id': 'joined'}], {'merged'}),
        ([{'conversation_ids': ['live'], 'source_conversation_ids': ['gone', 'joined']}], {'merged'}),
    ],
)
def test_a_finished_upload_says_who_needs_its_dropped_words(parts, reasons):
    jobs = {f'p{index}': part for index, part in enumerate(parts)}
    dropped = {'projection': {'state': 'ready', 'privacy_reason': 'conversation_deleted'}}
    words = {'projection': {'state': 'ready'}}
    owner = Owner(
        {'live': {}},
        {
            'ns_jobs': {**jobs, 'words': {'conversation_id': 'joined'}},
            'ns_results': {**dict.fromkeys(jobs, dropped), 'words': words},
        },
        gone=deleted(LIMIT),
        joined=deleted(LIMIT, merged_into='live'),
        recording=deleted(LIMIT, claimed_by=['live']),
        older={'deleted_at': LIMIT},
    )
    assert held_copy_deletions.dropped_words(owner, 'ns', 'u', {'segment_ids': [*jobs, 'words']}) == reasons


@pytest.mark.parametrize(
    ('kept', 'words', 'lifted', 'gone'),
    [
        ('before_cutoff', None, False, False),
        ('before_cutoff', None, True, True),
        ('no_date', None, True, True),
        ('shared', {}, True, False),
        ('shared', {'projection': {'state': 'ready'}}, False, True),
        ('shared', {'projection': {'state': 'ready'}, 'result': {'outcome': 'no_recoverable_speech'}}, True, False),
        ('shared', None, True, False),
        ('shared_before_cutoff', {'projection': {'state': 'ready'}}, False, False),
        ('shared_before_cutoff', {'projection': {'state': 'ready'}}, True, True),
        ('shared_before_cutoff', {}, True, False),
        ('merged', {'projection': {'state': 'ready'}}, True, False),
        (None, {'projection': {'state': 'ready'}}, True, False),
    ],
)
def test_a_shared_copy_waits_for_the_words_of_the_other_part(monkeypatch, kept, words, lifted, gone):
    """``words`` is the result of the part that the upload still lists; None when the upload's record is gone too."""
    monkeypatch.setenv(switches.HELD_COPIES_SINCE, 'all' if lifted else LIMIT.isoformat())
    upload = {'ns_intakes': {'bp_x': {'segment_ids': ['p']}} if words is not None else {}}
    owner = Owner({}, {**upload, 'ns_results': {'p': words or {}}, 'ns_jobs': {'p': BOUND}})
    row = {'batch_job_id': 'bp_x', 'held_copy_kept': kept}
    assert held_copy_deletions.reason_gone(owner, 'ns', row) is gone


@pytest.mark.parametrize(
    ('job', 'upload', 'gone'),
    [
        ({}, {}, True),
        ({'recovery_state': 'recovered'}, {}, True),
        ({'recovery_state': 'held'}, {}, False),
        ({'recovery_state': 'requested'}, {}, False),
        ({}, {'held_copy_kept': 'merged'}, False),
        ({}, {'held_copy_kept': 'claimed'}, False),
        ({}, {'held_copy_kept': 'unknown'}, False),
        # An older worker trimmed ``q``, or this one did and asked about it first.
        ({'projection_binding': {'segment_ids': ['p', 'q']}}, {}, False),
        ({'projection_binding': {'segment_ids': ['p', 'q']}}, {'held_copy_checked_parts': ['q']}, True),
        ({'projection_binding': {'segment_ids': ['p', 'q', 'r']}}, {'held_copy_checked_parts': ['q']}, False),
        ({'projection_binding': None}, {}, False),
        ({'projection_binding': {'segment_ids': 'p'}}, {}, False),
        ({'projection_binding': {'segment_ids': ['q']}}, {'held_copy_checked_parts': ['q']}, False),
    ],
)
def test_a_shared_copy_waits_for_a_recovery_and_for_what_the_upload_remembers(job, upload, gone):
    job = {**BOUND, **job}
    intakes = {'bp_x': {'segment_ids': ['p'], **upload}}
    words = {'projection': {'state': 'ready'}}
    owner = Owner({}, {'ns_intakes': intakes, 'ns_results': {'p': words}, 'ns_jobs': {'p': job}})
    row = {'batch_job_id': 'bp_x', 'held_copy_kept': 'shared'}
    assert held_copy_deletions.reason_gone(owner, 'ns', row) is gone


def test_a_tombstone_names_who_can_still_need_the_audio():
    claims = [{'conversation_id': name, 'start': 1, 'end': 2} for name in ('card-b', 'card-a', 'card-b')]
    row = {'sync_merged_into': 'joined', 'claims': [*claims, 'odd']}
    marker = conversation_tombstones.deletion_metadata('recording', row, LIMIT)
    assert (marker['merged_into'], marker['claimed_by']) == ('joined', ['', 'card-a', 'card-b'])
    moved = {'sync_merged_into': None, 'transcript_corrections_moved_to': 'manual'}
    assert conversation_tombstones.deletion_metadata('source', moved, LIMIT)['merged_into'] == 'manual'
    plain = conversation_tombstones._tombstone_payload('plain', {'id': 'plain'})
    assert plain['merged_into'] is None and not {'claimed_by', 'claims'} & set(plain)
    assert 'merged_into' not in conversation_tombstones._tombstone_payload('no-row', {})


def go_receipt(**fields):
    return {'cancelled': True, 'purge_terminal': True, 'seconds': 600, 'failed': False, **fields}


@pytest.mark.parametrize(
    ('receipt', 'projected', 'erased'),
    [
        (go_receipt(projected=True, released=True, released_by=['gone']), True, True),
        (go_receipt(projected=True, released=True), False, False),
        (go_receipt(projected=True, released=False), False, False),
        (go_receipt(projected=True), False, False),
    ],
)
def test_a_go_upload_settles_even_when_its_copy_stays(monkeypatch, receipt, projected, erased):
    """Speech without words counts as projected in Go. The usage is due, and the copy is not free."""
    settled, erases = [], []
    row = {'state': 'batch_admitted', 'batch_job_id': 'bp_go_x'}
    snapshot = SimpleNamespace(id='h', reference=SimpleNamespace(get=lambda: SimpleNamespace(to_dict=lambda: row)))
    monkeypatch.setattr(cap_hold_recovery.go_backfill, 'terminal_hold', lambda *_a: receipt)
    monkeypatch.setattr(cap_hold_recovery.cap_hold_admission, 'held_content_id', lambda *_a: 'content')
    monkeypatch.setattr(
        cap_hold_recovery.cap_hold_reservations, 'settle_go', lambda *a: settled.append(a[-1]['projected']) or True
    )
    monkeypatch.setattr(cap_hold_recovery, '_release_deleted', lambda _uid, _snapshot, current, *_a: current)
    monkeypatch.setattr(cap_hold_recovery, '_erase_after_processing', lambda *_a: erases.append(1) or True)
    assert asyncio.run(cap_hold_recovery.finish_handoff('u', snapshot, row, after_delete=True)) is erased
    assert (settled, bool(erases)) == ([projected], erased)


def test_an_unreadable_state_fails_the_pass_that_a_deletion_owes(monkeypatch):
    """The slow rotation comes again by itself. The owed pass must know, or its row would end."""

    def unreadable(*_args):
        raise RuntimeError('store unavailable')

    row = {'state': 'batch_admitted', 'batch_job_id': 'bp_x'}
    monkeypatch.setattr(cap_hold_recovery, '_release_deleted', unreadable)
    assert asyncio.run(cap_hold_recovery.finish_handoff('u', SimpleNamespace(id='h'), row)) is False
    with pytest.raises(RuntimeError):
        asyncio.run(cap_hold_recovery.finish_handoff('u', SimpleNamespace(id='h'), row, after_delete=True))


def test_waiting_copies_are_marked_minus_cleared():
    def waiting(reason):
        marked, cleared = (
            held_content.COPY_KEPT.labels(reason=reason, change=change)._value.get() for change in ('marked', 'cleared')
        )
        return marked - cleared

    before = waiting('go_outdated'), waiting('no_date')
    held_content.record_copy_kept(None, 'go_outdated')
    held_content.record_copy_kept('go_outdated', 'no_date')
    assert (waiting('go_outdated'), waiting('no_date')) == (before[0], before[1] + 1)
    held_content.record_copy_kept('no_date', None)
    assert (waiting('go_outdated'), waiting('no_date')) == before


@pytest.mark.parametrize(
    ('reasons', 'kept'),
    [
        (set(), False),
        ({held_copy_deletions.Kept.MERGED}, True),
        ({held_copy_deletions.Kept.CLAIMED}, True),
        ({held_copy_deletions.Kept.UNKNOWN}, False),
        ({held_copy_deletions.Kept.UNKNOWN, held_copy_deletions.Kept.CLAIMED}, True),
    ],
)
def test_the_slow_rotation_keeps_a_finished_copy_only_for_a_living_conversation(monkeypatch, reasons, kept):
    monkeypatch.setattr(held_copy_deletions, 'dropped_words', lambda *_a: reasons)
    for upload, owed in (({}, kept), ({'held_copy_kept': 'merged'}, True)):
        owner = Owner({}, {'ns_intakes': {'bp_x': upload}})
        assert held_copy_deletions.owed_after_projection(owner, 'ns', 'u', 'bp_x') is owed


class Copies:
    """The owner's hold rows behind the two queries of one page."""

    def __init__(self, rows, released=True):
        self.rows, self.released = rows, released

    def where(self, *, filter):
        return Copies(self.rows, released=filter.field_path == 'cleanup_pending')

    def order_by(self, _field):
        return self

    def limit(self, count):
        chosen = [name for name, row in self.rows.items() if row.get('cleanup_pending') or not self.released]
        return SimpleNamespace(stream=lambda: [self._row(name) for name in chosen[:count]])

    def _row(self, name):
        return SimpleNamespace(id=name, to_dict=lambda: self.rows[name])


def test_a_released_copy_that_go_still_names_comes_once_in_a_page(monkeypatch):
    rows = {'both': {'cleanup_pending': True, 'batch_job_id': 'bp_go_a'}, 'handed': {'batch_job_id': 'bp_go_b'}}
    monkeypatch.setattr(held_copy_deletions, '_holds', lambda *_a: Copies(rows))
    page, more = held_copy_deletions.copies(None, 'u', after=None, limit=5)
    assert ([row.id for _, row in page], more) == (['both', 'handed'], False)
