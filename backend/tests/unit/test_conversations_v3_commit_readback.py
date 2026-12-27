"""Multi-batch projection commits read their own writes back (2026-11-18 livelock).

Production's Commit hook (home_feed_writer.augment_home_writes) stamps a fresh home_source_version on every
conversation write. The between-batch readback compared every written field, so each stamp looked like an
external change: every pass committed batch 0 and then raced, and the final batch never landed.
"""

from database import conversations_v3_leases as leases

from datetime import datetime, timedelta, timezone
from copy import deepcopy
import logging
from typing import Any
from uuid import uuid4

import pytest
from google.cloud.firestore_v1.types import Document, DocumentMask, Value, Write

from database import conversations_v3 as store, home_feed_writer
from database.home_feed_fields import COMMIT_STAMPED_FIELDS
from tests.unit.fixtures import strict_firestore_transaction as fixture
from tests.unit.fixtures.strict_firestore_transaction import StrictFirestore, StrictFirestoreSnapshot

UID = 'synthetic'
AT = datetime(2026, 11, 18, 12, 0, tzinfo=timezone.utc)
R = ('users', UID, 'conversations', 'r')
LEASE = ('users', UID, 'conversation_v3_leases', 'builder')


@pytest.fixture
def strict(monkeypatch):
    client = StrictFirestore()
    revisions = {}

    def transactional(body):
        def run(tx, *args, **kwargs):
            with client.lock:
                return body(tx, *args, **kwargs)

        return run

    original_get = fixture.StrictFirestoreDocument.get

    def get(self, *args, **kwargs):
        snapshot = original_get(self, *args, **kwargs)
        snapshot.reference = self
        return snapshot

    def stamping(name):
        original = getattr(fixture.StrictFirestoreTransaction, name)

        def write(self, ref, *args, **kwargs):
            result = original(self, ref, *args, **kwargs)
            revisions[ref.path] = revisions.get(ref.path, 1) + 1
            if ref.path[2] == 'conversations' and ref.path in client.rows:
                # What augment_home_writes adds to the same Commit in production.
                client.rows[ref.path]['home_source_version'] = uuid4().hex
                payload = args[0] if args else {}
                if {'transcript_segments', 'user_corrections'} & set(payload):
                    client.rows[ref.path]['home_content_invalidated'] = 'structured' not in payload
            return result

        return write

    monkeypatch.setattr(fixture.StrictFirestoreDocument, 'get', get)
    for name in ('set', 'update'):
        monkeypatch.setattr(fixture.StrictFirestoreTransaction, name, stamping(name))
    monkeypatch.setattr(
        StrictFirestoreSnapshot,
        'update_time',
        property(lambda s: revisions.get(getattr(s.reference, 'path', None), 1)),
        raising=False,
    )
    monkeypatch.setattr(store.firestore, 'transactional', transactional)
    monkeypatch.setattr(store, 'encrypt', lambda value, uid: value)
    monkeypatch.setattr(store.conversations, '_prepare_conversation_for_write', lambda row, *a, **kw: deepcopy(row))
    return client


def planned(count, *, text_bytes=60000) -> list[dict[str, Any]]:
    # Rows rebuilt from a prior carry its stored home stamp, exactly as planner.build merges **existing.
    return [
        {
            'id': f'c{i}',
            'status': 'processing',
            'started_at': AT + timedelta(minutes=i),
            'finished_at': AT + timedelta(minutes=i, seconds=30),
            'v3_recording_ids': ['r'],
            'transcript_segments': [{'text': 'x' * text_bytes}],
            'home_source_version': 'stale-from-prior',
        }
        for i in range(count)
    ]


def commit(strict, rows):
    strict.rows[R] = {'id': 'r', 'recording': True, 'v3_pending': True, 'status': 'completed', 'started_at': AT}
    token = leases.acquire(UID, 'builder', firestore_client=strict)
    strict.rows[LEASE].update(v3_blocked_reason='document_too_large', v3_blocked_count=8, v3_backoff_until=AT)
    source = {**deepcopy(strict.rows[R]), '_v3_revision': 1}
    source['_v3_fence'] = store.source_fence(strict.rows[R])
    return store.commit_projection(UID, token, {'r': source}, {}, rows, [], firestore_client=strict)


def batch_counter(monkeypatch):
    original = store.firestore.transactional
    batches = []

    def transactional(body):
        wrapped = original(body)

        def run(tx, *args):
            if body.__name__ == 'commit':
                batches.append(len(args[0]))
            return wrapped(tx, *args)

        return run

    monkeypatch.setattr(store.firestore, 'transactional', transactional)
    return batches


def test_multi_batch_commit_reaches_the_final_batch_through_commit_stamps(strict, monkeypatch):
    batches = batch_counter(monkeypatch)
    rows = planned(64)
    moved = commit(strict, rows)
    # The readback only runs between batches: the commit must really split.
    assert len(batches) >= 2 and sum(batches) == 64
    assert moved == set()
    assert all(('users', UID, 'conversations', row['id']) in strict.rows for row in rows)
    # The final batch landed: the obligation is cleared and the owner's park is reset.
    assert strict.rows[R]['v3_pending'] is False
    assert len(strict.rows[R]['claims']) == 64
    assert strict.rows[LEASE]['v3_blocked_reason'] is None and strict.rows[LEASE]['v3_backoff_until'] is None


def test_what_a_batch_writes_about_hidden_speech_is_no_external_change(strict, monkeypatch):
    hidden = {'v3_hides_speech': True, 'v3_hidden_spans': [{'start': AT, 'end': AT}], 'v3_hidden_until': AT}
    unread = []

    def stored(*_, whole):
        unread.append(not whole)
        return {**hidden, 'v3_hidden_unread': unread[-1]}

    monkeypatch.setattr(store.deleted_copies, 'stored', stored)
    batches = batch_counter(monkeypatch)
    assert commit(strict, planned(64)) == set() and len(batches) >= 2
    assert {key: strict.rows[R][key] for key in hidden} == hidden and strict.rows[R]['v3_pending'] is False
    assert unread[0] and strict.rows[R]['v3_hidden_unread'] is False, 'only the last batch ends the wait'


def test_an_external_change_between_batches_still_conflicts_and_names_the_field(strict, monkeypatch, caplog):
    original = store.firestore.transactional
    calls = []

    def transactional(body):
        wrapped = original(body)

        def run(tx, *args):
            result = wrapped(tx, *args)
            first = strict.rows.get(('users', UID, 'conversations', 'c0'))
            if first is not None and not calls:
                # Someone else edits a row our first batch just wrote, before our readback.
                calls.append(1)
                first['status'] = 'completed'
            return result

        return run

    monkeypatch.setattr(store.firestore, 'transactional', transactional)
    with caplog.at_level(logging.WARNING, logger=store.logger.name), pytest.raises(
        store.Conflict, match='source_changed'
    ):
        commit(strict, planned(64))
    [message] = [r.getMessage() for r in caplog.records if 'readback changed' in r.getMessage()]
    assert 'kind=derived_row' in message and "'status'" in message and 'c0' not in message


def test_commit_stamped_fields_match_what_the_home_hook_adds():
    from database.home_feed_fields import LIST_TRANSCRIPT, LIST_TRANSCRIPT_SOURCE_VERSION

    owner = 'projects/p/databases/(default)/documents/users/u'
    source = Write(
        update=Document(
            name=f'{owner}/conversations/c',
            fields={'transcript_segments': Value(string_value='encrypted'), 'status': Value(string_value='completed')},
        ),
        update_mask=DocumentMask(field_paths=['transcript_segments', 'status']),
    )
    augmented = home_feed_writer.augment_home_writes([source])
    # A transcript write without compact evidence has no binding to stamp.
    assert set(augmented[0].update.fields) - set(source.update.fields) == (
        COMMIT_STAMPED_FIELDS - {LIST_TRANSCRIPT_SOURCE_VERSION}
    )
    source.update.fields[LIST_TRANSCRIPT] = Value(string_value='encrypted-receipt')
    source.update_mask.field_paths.append(LIST_TRANSCRIPT)
    augmented = home_feed_writer.augment_home_writes([source])
    assert set(augmented[0].update.fields) - set(source.update.fields) == COMMIT_STAMPED_FIELDS
    metadata = Write(
        update=Document(name=f'{owner}/conversations/c', fields={'status': Value(string_value='completed')}),
        update_mask=DocumentMask(field_paths=['status']),
    )
    augmented = home_feed_writer.augment_home_writes([metadata])
    assert set(augmented[0].update.fields) - set(metadata.update.fields) == {'home_source_version'}


def mutate_after_first_batch(strict, monkeypatch, change):
    original = store.firestore.transactional
    done = []

    def transactional(body):
        wrapped = original(body)

        def run(tx, *args):
            result = wrapped(tx, *args)
            if body.__name__ == 'commit' and not done:
                done.append(1)
                change()
            return result

        return run

    monkeypatch.setattr(store.firestore, 'transactional', transactional)


@pytest.mark.parametrize('field,value', [('is_locked', True), ('data_protection_level', 'private')])
def test_a_protected_source_change_between_batches_still_conflicts(strict, monkeypatch, caplog, field, value):
    mutate_after_first_batch(strict, monkeypatch, lambda: strict.rows[R].__setitem__(field, value))
    with caplog.at_level(logging.WARNING, logger=store.logger.name), pytest.raises(
        store.Conflict, match='source_changed'
    ):
        commit(strict, planned(64))
    [message] = [r.getMessage() for r in caplog.records if 'readback changed' in r.getMessage()]
    assert 'kind=recording' in message and repr(field) in message
    assert strict.rows[R]['v3_pending'] is True


def test_live_speech_between_batches_is_moved_not_a_conflict(strict, monkeypatch):
    def speak():
        strict.rows[R]['transcript_segments'] = [{'text': 'more live speech'}]

    mutate_after_first_batch(strict, monkeypatch, speak)
    assert commit(strict, planned(64)) == {'r'}
    # The new speech stays owed to the next pass.
    assert strict.rows[R]['v3_pending'] is True


@pytest.mark.parametrize('outcome', ['hide', 'manual', 'too_short', 'off', 'filter_off', 'edit'])
def test_late_full_patches_unplanned_short_without_replacing_claims(strict, monkeypatch, outcome):
    from database import home_visibility_index
    from utils.conversations.v3 import Conflict

    monkeypatch.setenv('CONVERSATIONS_V3_HOME_LIST_SHORT', 'off' if outcome == 'off' else 'on')
    if outcome == 'filter_off':
        monkeypatch.setenv('CONVERSATIONS_V3_HOME_FRAGMENT_FILTER', 'off')
    full = planned(1, text_bytes=1)[0]
    full.update(
        status='completed',
        v3_derived=True,
        home_hidden=False,
        home_hidden_reason='conversation',
        transcript_segments=[{'text': 'word ' * (149 if outcome == 'too_short' else 150)}],
    )
    short_path = (*R[:-1], 'short')
    short = dict(
        id='short',
        status='completed',
        started_at=AT - timedelta(minutes=2),
        finished_at=AT - timedelta(minutes=1),
        home_hidden=False,
        home_hidden_reason='below_word_minimum',
        v3_derived=True,
        user_title='My edit',
        v3_recording_ids=['r'],
        manual_end=outcome == 'manual',
    )
    strict.rows[short_path] = deepcopy(short)
    claim = {'conversation_id': 'short', 'start': short['started_at'], 'end': short['finished_at']}
    source = {'id': 'r', 'recording': True, 'status': 'completed', 'started_at': short['started_at'], 'claims': [claim]}
    strict.rows[R] = deepcopy(source)
    token = leases.acquire(UID, 'builder', firestore_client=strict)

    def write():
        store.commit_projection(
            UID,
            token,
            {'r': dict(source, _v3_revision=1)},
            {'short': dict(short, _v3_revision=0 if outcome == 'edit' else 1)},
            [full],
            [],
            firestore_client=strict,
        )

    if outcome == 'edit':
        with pytest.raises(Conflict, match='source_changed'):
            write()
    else:
        write()
    assert strict.rows[short_path]['home_hidden'] is (outcome == 'hide')
    if outcome == 'hide':
        assert strict.rows[short_path][home_visibility_index.FIELD] is False
    assert strict.rows[short_path]['user_title'] == 'My edit'
    assert claim in strict.rows[R]['claims']


def test_many_unplanned_shorts_fit_the_final_write_budget_and_drain(strict, monkeypatch):
    from database import home_visibility_index

    monkeypatch.setenv('CONVERSATIONS_V3_HOME_LIST_SHORT', 'on')
    monkeypatch.setattr(store, 'BATCH_MAX_WRITES', 4)
    full = planned(1)[0]
    full.update(
        status='completed',
        v3_derived=True,
        home_hidden=False,
        home_hidden_reason='conversation',
        transcript_segments=[{'text': 'real ' * 160}],
    )
    strict.rows[R] = dict(id='r', status='completed', started_at=AT, recording=True, v3_pending=True)
    coll = store.user_conversations(strict, UID)
    shorts = ['short-a', 'short-b', 'short-c']
    for cid in shorts:
        strict.rows[(*R[:-1], cid)] = dict(
            id=cid,
            status='completed',
            started_at=AT - timedelta(minutes=2),
            finished_at=AT - timedelta(minutes=1),
            home_hidden=False,
            home_hidden_reason='below_word_minimum',
            v3_derived=True,
        )
    token = leases.acquire(UID, 'builder', firestore_client=strict)

    def loaded(cid):
        snap = coll.document(cid).get()
        return {**(snap.to_dict() or {}), '_v3_revision': getattr(snap, 'update_time')}

    for remaining in (2, 1, 0):
        existing = {cid: loaded(cid) for cid in [*shorts, full['id']] if (*R[:-1], cid) in strict.rows}
        store.commit_projection(UID, token, {'r': loaded('r')}, existing, [full], [], firestore_client=strict)
        assert (
            sum(strict.rows[(*R[:-1], cid)].get(home_visibility_index.FIELD) is not False for cid in shorts)
            == remaining
        )
        assert strict.rows[R]['v3_pending'] is bool(remaining)


def test_every_conversation_the_commit_reads_is_offered_to_the_home_receipt_hint(strict, monkeypatch):
    """The commit names each source it read in its own transaction, with exactly the stored row it read."""
    noted = []
    monkeypatch.setattr(store, 'note_stored_conversation', lambda tx, ref, row: noted.append((tx, ref.path, row)))
    commit(strict, planned(1))
    [(tx, path, row)] = [entry for entry in noted if entry[1] == R]
    assert row['recording'] is True and 'claims' not in row  # the pre-commit snapshot, not the result
    assert tx is not None
