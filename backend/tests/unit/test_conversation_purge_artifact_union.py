"""SCA-3897 / SCA-7987: one union artifact page per owner, and transient gate peers hand off as busy.

1. ``CONVERSATION_PURGE_ARTIFACT_UNION_SCAN_ENABLED`` reads artifacts with one
   ``owner_key OR owner_id`` page instead of an owner_key pass plus an owner_id
   parked pass. Erasure coverage is a superset of the two passes in every mixed
   state: legacy cursors, a switch flipped between runs, and older readers.
2. ``CONVERSATION_PURGE_GATE_PEER_BUSY_ENABLED`` maps losing the account gate to
   a foreground audio deletion or a retention sweep to the same busy hand-off a
   same-kind peer gets (HTTP 200, durable due_at), instead of an HTTP 500 retry.
"""

from __future__ import annotations

from contextlib import contextmanager
from types import SimpleNamespace

import pytest

from database import batch_pipeline_conversation_purge as purge
from database import conversation_batch_purge_jobs as purge_jobs
from database import legal_holds
from database.batch_pipeline_purge import NAMESPACES
from utils.conversations import deletion_batch_purge
from tests.unit.test_conversation_batch_purge_resumable import (  # noqa: F401 - fixtures
    GATE_PATH,
    NS,
    UID,
    _gate_doc,
    _obligation,
    _plane,
    _redrive,
    _run,
    armed,
    dispatch,
    fast_clock,
    gate_client,
    owner,
    tombstone_db,
)

UNION = 'CONVERSATION_PURGE_ARTIFACT_UNION_SCAN_ENABLED'
PEER_BUSY = 'CONVERSATION_PURGE_GATE_PEER_BUSY_ENABLED'


class _Progress:
    """In-memory progress for direct traversal calls: every checkpoint is recorded."""

    def __init__(self, position=None, journal=None):
        self.position = dict(position or {})
        self.marks: list[dict] = []
        # A resumed run already discovered its segments; a fresh one fills this itself.
        self.journal: dict[str, set[str]] = {ns: set(ids) for ns, ids in (journal or {}).items()}

    def checkpoint(self, position, *, add_segments=None):
        if add_segments:
            namespace, segment_ids = add_segments
            self.journal.setdefault(namespace, set()).update(segment_ids)
        self.position = dict(position)
        self.marks.append(dict(position))

    def segments(self, namespace):
        return set(self.journal.get(namespace, ()))

    def pending_segments(self, namespace, limit):
        return sorted(self.journal.get(namespace, ()))[:limit]

    def segments_done(self, namespace, segment_ids):
        self.journal.get(namespace, set()).difference_update(segment_ids)

    @contextmanager
    def unit(self):
        yield SimpleNamespace(fence=lambda transaction: None, remote=lambda call, target=None: call())

    def settle_stuck(self, resolve):
        return None

    def expired(self):
        return False


def _seed(plane):
    """Owned rows reached each way, plus rows the purge must leave alone."""
    plane.add('jobs', 's1', conversation_id='c1', priority=1)
    plane.add('artifacts', 'a1', conversation_ids=['c1'], uri='gs://bucket/owners/a1')
    # Corrupt denormalized owner key: only the owner_id fallback can reach it.
    plane.add('artifacts', 'a2', segment_id='s1', owner_key='corrupt', uri='gs://bucket/owners/a2')
    # Repaired by an earlier pending-upload erase: owner_key and erasure_requested both set.
    plane.add('artifacts', 'a3', conversation_ids=['c1'], erasure_requested=True)
    plane.add('artifacts', 'keep-other-conversation', conversation_ids=['c2'])
    plane.add('artifacts', 'keep-other-owner', owner_id='someone-else', owner_key='other', conversation_ids=['c1'])


def _purge(plane, progress):
    objects = []
    purge.purge_conversations(
        UID,
        {'c1': progress},
        progress,
        firestore_client=plane.client,
        delete_uri=lambda owner_id, uri: objects.append(uri),
        check_tombstones=False,
    )
    return objects


def _remaining(plane):
    return sorted(path.rsplit('/', 1)[-1] for path in plane.client.docs if path.startswith(f'{NS}_artifacts/'))


@pytest.mark.parametrize('switch', ['true', 'false'])
def test_union_and_two_pass_erase_the_same_rows(monkeypatch, owner, switch):
    monkeypatch.setenv(UNION, switch)
    plane = owner.plane()
    _seed(plane)
    progress = _Progress()
    objects = _purge(plane, progress)
    assert _remaining(plane) == ['keep-other-conversation', 'keep-other-owner']
    assert sorted(objects) == ['gs://bucket/owners/a1', 'gs://bucket/owners/a2']
    if switch == 'true':
        # The parked pass reads nothing, and every later position in each namespace is tagged.
        assert plane.parked_reads == []
        tagged = [mark for mark in progress.marks if mark.get('phase') in {'parked', 'segments', 'shadow'}]
        assert tagged and all(mark.get('union') is True for mark in tagged)
    else:
        assert {namespace for namespace, _ in plane.parked_reads} == set(NAMESPACES)
        assert not any('union' in mark for mark in progress.marks)
    assert progress.position == {'ns': len(NAMESPACES), 'phase': 'discover'}


def _artifact_rows_read(monkeypatch, plane):
    """Count artifact documents returned (Firestore bills each returned document once per query)."""
    returned = []

    def counting(page, is_artifacts=lambda *a: True):
        def read(*args, **kwargs):
            rows = page(*args, **kwargs)
            if is_artifacts(*args):
                returned.extend(rows)
            return rows

        return read

    owner_documents = purge.queries.owner_documents
    monkeypatch.setattr(purge.queries, 'owner_artifacts', counting(plane.owner_artifacts))
    monkeypatch.setattr(purge.queries, 'artifacts_by_owner_id', counting(plane.parked))
    monkeypatch.setattr(
        purge.queries, 'owner_documents', counting(owner_documents, lambda _c, _ns, table, *a: table == 'artifacts')
    )
    return returned


@pytest.mark.parametrize(('switch', 'expected'), [('true', 5), ('false', 10)])
def test_union_page_reads_each_owned_artifact_once(monkeypatch, owner, switch, expected):
    """The saving: a row matching both owner fields is returned by both passes; the union returns it once."""
    monkeypatch.setenv(UNION, switch)
    plane = owner.plane()
    for index in range(5):
        plane.add('artifacts', f'a{index}', conversation_ids=['c2'])  # owned, not this conversation's: all kept
    returned = _artifact_rows_read(monkeypatch, plane)
    _purge(plane, _Progress())
    assert len(returned) == expected
    assert len(_remaining(plane)) == 5


def test_legacy_mid_artifacts_cursor_keeps_the_two_pass_scan_for_that_namespace(monkeypatch, owner):
    """A cursor saved by an older reader (no union tag) resumes owner_key-only, then runs parked in full."""
    plane = owner.plane()
    _seed(plane)
    progress = _Progress({'ns': 0, 'phase': 'dependents', 'table': 0, 'after': 'a0'}, journal={NS: {'s1'}})
    _purge(plane, progress)
    assert {namespace for namespace, _ in plane.parked_reads} == {NAMESPACES[0]}
    assert _remaining(plane) == ['keep-other-conversation', 'keep-other-owner']


def test_union_cursor_resumes_as_union_and_skips_parked(monkeypatch, owner):
    plane = owner.plane()
    _seed(plane)
    progress = _Progress(
        {'ns': 0, 'phase': 'dependents', 'table': 0, 'after': 'a0', 'union': True}, journal={NS: {'s1'}}
    )
    _purge(plane, progress)
    assert plane.parked_reads == []
    assert _remaining(plane) == ['keep-other-conversation', 'keep-other-owner']


@pytest.mark.parametrize('phase', ['dependents', 'parked'])
def test_switch_off_after_a_union_pass_rereads_parked(monkeypatch, owner, phase):
    """Rollback between runs: a union-tagged cursor no longer skips parked once the switch is off."""
    monkeypatch.setenv(UNION, 'off')
    plane = owner.plane()
    _seed(plane)
    start = {'ns': 0, 'phase': phase, 'table': 0, 'after': 'a0' if phase == 'dependents' else None, 'union': True}
    progress = _Progress(start, journal={NS: {'s1'}})
    _purge(plane, progress)
    assert {namespace for namespace, _ in plane.parked_reads} == set(NAMESPACES)
    # Starting at parked, a1 stands for a row the earlier dependents pass owned; the corrupt-key a2 is parked's.
    kept = ['a1'] if phase == 'parked' else []
    assert _remaining(plane) == kept + ['keep-other-conversation', 'keep-other-owner']
    if phase == 'dependents':
        # The interrupted pass finished owner_key-only, so the namespace is no longer union-tagged.
        assert not any('union' in mark for mark in progress.marks)


def test_union_tag_never_crosses_into_the_next_namespace(monkeypatch, owner):
    plane = owner.plane()
    progress = _Progress()
    monkeypatch.setattr(purge, 'artifact_union_scan_enabled', lambda: True)
    _purge(plane, progress)
    first_of_next = next(mark for mark in progress.marks if mark.get('ns') == 1)
    assert first_of_next == {'ns': 1, 'phase': 'discover'}


# --- 2. losing the gate to a transient deletion of another kind hands off busy ---


@pytest.mark.parametrize('kind', ['audio_conversation_deletion', 'retention_cleanup'])
def test_unit_losing_the_gate_to_a_transient_peer_hands_off_busy_and_resumes(
    owner, tombstone_db, gate_client, armed, dispatch, fast_clock, kind
):
    """Prod 2026-12-10 00:30-03:00Z: 234 batch_purge + 20 erasure 500s, all
    'another destructive operation owns the account gate', none after a same-kind wait."""
    plane = owner.plane()
    plane.add('artifacts', 'a000', conversation_ids=['c1'], uri='gs://bucket/owners/a000')
    gate_client.docs[GATE_PATH] = _gate_doc(kind=kind)
    deletion_batch_purge.reconcile_conversation_batch_purges()
    assert _run(armed, 1) == 'busy'
    assert fast_clock.sleeps == []  # another kind is not waited for; the hand-off is immediate
    assert plane.erased == [] and plane.objects == []
    assert gate_client.docs[GATE_PATH]['kind'] == kind
    row = _obligation(tombstone_db, 'c1')
    assert row['last_outcome'] == 'busy' and row['lease_until'] is None and row['attempts'] == 0

    gate_client.docs.pop(GATE_PATH)
    _redrive(tombstone_db, armed, purge_jobs.BUSY_RETRY_SECONDS + 1)
    assert dispatch[-1] == (armed, 2)
    assert _run(armed, 2) == 'purged'
    assert plane.doc('artifacts', 'a000') is None
    assert _obligation(tombstone_db, 'c1') is None


@pytest.mark.parametrize(
    ('blocking', 'switch', 'busy'),
    [
        (None, 'true', True),
        ('explicit_memory_deletion', 'false', True),
        ('audio_conversation_deletion', 'true', True),
        ('retention_cleanup', 'true', True),
        ('audio_conversation_deletion', 'false', False),
        ('account_deletion', 'true', False),
        ('stale_vector_index_cleanup', 'true', False),
        ('', 'true', False),  # unreadable
    ],
)
def test_lost_gate_to_peer_classification(monkeypatch, blocking, switch, busy):
    monkeypatch.setenv(PEER_BUSY, switch)
    monkeypatch.setattr(legal_holds, 'account_deletion_firestore_client', lambda firestore_client=None: object())
    monkeypatch.setattr(legal_holds, '_blocking_gate_kind', lambda client, uid: blocking)
    error = legal_holds.DestructiveOperationInProgress('another destructive operation owns the account gate')
    assert purge_jobs.lost_gate_to_peer(error, UID) is busy
    assert purge_jobs.lost_gate_to_peer(RuntimeError('unrelated'), UID) is False


def test_an_account_wipe_can_never_be_named_a_transient_peer():
    error = legal_holds.DestructiveOperationInProgress('x')
    for peers in ({'account_deletion'}, {''}):
        with pytest.raises(ValueError):
            legal_holds.gate_busy_with_peer(error, UID, kind='explicit_memory_deletion', peer_kinds=frozenset(peers))
    assert 'account_deletion' not in purge_jobs.TRANSIENT_PEER_GATE_KINDS
