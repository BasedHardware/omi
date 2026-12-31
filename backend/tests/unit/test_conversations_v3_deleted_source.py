"""The builder makes no conversation from a recording its owner deleted, even while the recording's row is stored."""

from copy import deepcopy
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from google.api_core.exceptions import Aborted, InvalidArgument
from google.cloud.firestore_v1 import _helpers

from database import conversation_tombstones, conversations_v3 as store, home_feed_writer, memories
from utils.firestore_document_size import FIRESTORE_MAX_DOCUMENT_BYTES, estimate_firestore_document_bytes
from utils.conversations.v3 import Conflict, metrics, outline, planner, policy, preview_wakes, service, visibility
from utils.observability import queue_flow_transaction
from tests.unit.fixtures.strict_firestore_transaction import StrictFirestoreDocument, StrictFirestoreTransaction
from tests.unit.test_conversations_v3_transactions import (  # noqa: F401 -- fixtures
    AT,
    R,
    lifecycle_owner_import,
    strict,
)

CARD, NEW, OTHER = (R[:-1] + (cid,) for cid in ('c', 'n', 'other'))
MARKER = ('users', 'synthetic', 'deleted_conversations', 'r')
RECORDING = {'recording': True, 'v3_pending': True, 'started_at': AT}


def test_deleted_and_unreadable_source_series_exist_before_the_first_increment():
    def values(counter, reason, label):
        return {
            sample.labels[label]
            for sample in counter.collect()[0].samples
            if sample.name.endswith('_total') and sample.labels['reason'] == reason
        }

    assert values(metrics.SET_ASIDE, 'source_deleted', 'outcome') == {'set_aside', 'left'}
    assert values(metrics.BLOCKED, 'backfill_source_unreadable', 'stopped') == {'under_a_day', 'over_a_day'}


def card(**fields):
    return {
        'id': 'c',
        'status': 'processing',
        'started_at': AT,
        'finished_at': AT,
        'v3_recording_ids': ['r'],
        'transcript_segments': [],
        'structured': {},
        **fields,
    }


def commit(strict, *rows, key='builder', token=None, **how):
    """A pass that loaded every stored recording and conversation."""
    token = token or store.leases.acquire('synthetic', key, firestore_client=strict)
    stored = {
        ref[-1]: {'id': ref[-1], **row, '_v3_revision': 1} for ref, row in strict.rows.items() if ref[:-1] == R[:-1]
    }
    recordings = {cid: row for cid, row in stored.items() if row.get('recording')}
    cards = {cid: row for cid, row in stored.items() if not row.get('recording')}
    return store.commit_projection(
        'synthetic', token, recordings, cards, list(rows), [], key=key, firestore_client=strict, **how
    )


@pytest.fixture
def deleted(strict):
    strict.rows[R] = dict(RECORDING)
    strict.rows[MARKER] = {'client_session_id': 's'}
    return strict


@pytest.mark.parametrize('key', ['builder', 'backfill-builder'])
@pytest.mark.parametrize('written_rows_only', [False, True])
@pytest.mark.parametrize('batch_reads', ['on', 'off'])
def test_a_deleted_recording_makes_no_conversation_and_leaves_the_queue(
    strict, monkeypatch, batch_reads, written_rows_only, key
):
    monkeypatch.setenv('CONVERSATIONS_V3_BATCH_COMMIT_READS', batch_reads)
    monkeypatch.setattr(store, 'experiment', lambda flag, uid: written_rows_only)
    strict.rows[R] = dict(RECORDING)
    strict.rows[MARKER] = {'client_session_id': 's'}
    counted = metrics.SET_ASIDE.labels('source_deleted', 'set_aside')._value
    before = counted.get()
    with pytest.raises(Conflict, match='^source_changed$') as raced:
        commit(strict, card(), key=key)
    assert counted.get() == before + 1
    assert str(raced.value) in service.RACES  # The next pass runs soon, for the owner's other recordings.
    assert CARD not in strict.rows
    row = strict.rows[R]
    assert row['v3_pending'] is False and row[policy.OWNER_DELETED] is True
    assert not row.get('deleted')  # What the deletion still has to erase is found as before.
    assert not policy.builder_eligible(row)
    assert store.terminal_recording(row)


@pytest.mark.parametrize('tombstone', [False, True])
def test_target_retry_ends_in_the_transaction_that_read_its_owner(strict, monkeypatch, tombstone):
    evidence = MARKER[:-1] + ('c',) if tombstone else CARD
    strict.rows[evidence] = {'conversation_id': 'c'} if tombstone else card(deleted=True)
    source = dict(
        RECORDING,
        audio_files=['audio'],
        transcript_segments=[{'text': 'keep'}],
        claims=[{'conversation_id': 'c', 'start': AT, 'end': AT}],
        deleted_spans=[{'start': AT, 'end': AT}],
    )
    strict.rows[R] = deepcopy(source)
    reads = []
    get, update = StrictFirestoreDocument.get, StrictFirestoreTransaction.update

    def read(ref, *args, **kwargs):
        if ref.path == evidence:
            reads.append(kwargs.get('transaction'))
        return get(ref, *args, **kwargs)

    def write(tx, ref, patch):
        if ref.path == R and patch.get('v3_pending') is False:
            assert tx in reads
        return update(tx, ref, patch)

    monkeypatch.setattr(StrictFirestoreDocument, 'get', read)
    monkeypatch.setattr(StrictFirestoreTransaction, 'update', write)
    before = metrics.TARGET_DELETED._value.get()
    commit(strict, card())
    assert metrics.TARGET_DELETED._value.get() == before + 1
    assert strict.rows[R] == dict(source, v3_pending=False, v3_pending_since=None, v3_target_deleted=['c'])
    assert CARD not in strict.rows if tombstone else strict.rows[CARD] == card(deleted=True)


def test_deleted_target_leaves_shared_recording_available(strict):
    strict.rows[R] = dict(RECORDING)
    strict.rows[MARKER[:-1] + ('c',)] = {}
    commit(strict, card(), card(id='n'))
    assert CARD not in strict.rows and NEW in strict.rows
    assert strict.rows[R]['claims'] == [{'conversation_id': 'n', 'start': AT, 'end': AT}]
    assert strict.rows[R]['v3_target_deleted'] == ['c']


@pytest.mark.parametrize('case', ['discarded', 'missing', 'unreadable', 'moved'])
def test_unconfirmed_target_stays_pending(strict, monkeypatch, case):
    strict.rows[R] = dict(RECORDING)
    strict.rows[('users', 'other', 'deleted_conversations', 'c')] = {}
    if case == 'discarded':
        strict.rows[CARD] = card(discarded=True)
    if case == 'moved':
        strict.rows[MARKER[:-1] + ('c',)] = {'sync_merged_into': 'other'}
    if case == 'unreadable':
        get = StrictFirestoreDocument.get

        def read(ref, *args, **kwargs):
            if ref.path == MARKER[:-1] + ('c',):
                raise RuntimeError('transient')
            return get(ref, *args, **kwargs)

        monkeypatch.setattr(StrictFirestoreDocument, 'get', read)
    token = store.leases.acquire('synthetic', 'builder', firestore_client=strict)
    if case == 'missing':
        strict.rows[R]['claims'] = [{'conversation_id': 'c', 'start': AT, 'end': AT}]
    source = deepcopy(strict.rows[R])
    before = metrics.TARGET_DELETED._value.get()
    with pytest.raises(RuntimeError, match='transient' if case == 'unreadable' else 'source_changed|target_'):
        store.commit_projection(
            'synthetic',
            token,
            {'r': dict(source, id='r', _v3_revision=1)},
            {},
            [card()],
            [],
            firestore_client=strict,
        )
    assert strict.rows[R] == source
    assert metrics.TARGET_DELETED._value.get() == before


def test_a_recording_that_a_merge_absorbed_is_not_a_deleted_one(strict):
    strict.rows[R] = dict(RECORDING)
    strict.rows[MARKER] = {'sync_merged_into': 'other'}
    commit(strict, card())
    assert CARD in strict.rows and policy.OWNER_DELETED not in strict.rows[R]


def test_a_deleted_recording_joins_no_conversation_that_is_there_already(strict):
    strict.rows[R] = dict(RECORDING)
    strict.rows[MARKER] = {'client_session_id': 's'}
    strict.rows[CARD] = card(v3_recording_ids=['older'])
    before = deepcopy(strict.rows[CARD])
    with pytest.raises(Conflict, match='^source_changed$'):
        commit(strict, card(v3_recording_ids=['older', 'r']))
    assert strict.rows[CARD] == before and strict.rows[R][policy.OWNER_DELETED] is True


def test_a_conversation_that_has_the_recording_already_goes_on(strict):
    strict.rows[R] = dict(RECORDING)
    strict.rows[MARKER] = {'client_session_id': 's'}
    strict.rows[CARD] = card()
    commit(strict, card())
    assert policy.OWNER_DELETED not in strict.rows[R]


@pytest.mark.parametrize(
    'older, planned', [({}, [{}]), (dict(deleted=True), []), (dict(deleted=True), [dict(deleted=True)])]
)
def test_a_deleted_recording_makes_no_second_conversation(deleted, older, planned):
    """Whether its first one is still there or went too."""
    deleted.rows[CARD] = card(**older)
    with pytest.raises(Conflict, match='^source_changed$'):
        commit(deleted, *(card(**row) for row in planned), card(id='n'))
    assert NEW not in deleted.rows and deleted.rows[R][policy.OWNER_DELETED] is True


def test_a_skipped_card_is_not_an_actual_removal(deleted):
    deleted.rows[CARD] = card()
    with pytest.raises(Conflict, match='^source_changed$'):
        commit(deleted, card(deleted=True), card(id='n'))
    assert not deleted.rows[CARD].get('deleted') and NEW not in deleted.rows


def test_a_linked_copy_that_stays_does_not_pass_its_recording_on(deleted, monkeypatch):
    monkeypatch.setattr(store, 'merge_donors_have_tasks', lambda *_args, **_kwargs: True)
    deleted.rows[CARD] = card(backfilled=True)
    with pytest.raises(Conflict, match='^source_changed$'):
        commit(deleted, card(id='n', backfilled=True), key='backfill-builder', remove=['c'])
    assert CARD in deleted.rows and NEW not in deleted.rows


@pytest.mark.parametrize('directed', [True, False])
def test_a_replacement_does_not_authorize_another_new_conversation(deleted, directed):
    deleted.rows[CARD] = card()
    replacement = [card(id='n', _v3_absorbed=['c'])] if directed else [card(deleted=True), card(id='n')]
    with pytest.raises(Conflict, match='^source_changed$'):
        commit(deleted, *replacement, card(id='extra'))
    assert NEW not in deleted.rows and CARD[:-1] + ('extra',) not in deleted.rows


def test_a_redirect_on_the_source_is_not_owner_deletion(strict):
    strict.rows[R] = dict(RECORDING, sync_merged_into='other', deleted=True)
    strict.rows[MARKER] = conversation_tombstones._tombstone_payload('r', strict.rows[R], None)
    assert 'sync_merged_into' not in strict.rows[MARKER]
    store._set_aside_deleted(strict, 'synthetic', ['r'])
    assert policy.OWNER_DELETED not in strict.rows[R] and not policy.builder_eligible(strict.rows[R])


@pytest.fixture
def unlinked(deleted, monkeypatch):
    monkeypatch.setattr(store, 'merge_donors_have_tasks', lambda *_args, **_kwargs: False)
    monkeypatch.setattr(memories, 'linked_conversation_ids', lambda *_args, **_kwargs: set())


def test_a_merge_takes_in_what_its_donor_had(deleted, unlinked):
    deleted.rows[CARD], deleted.rows[NEW] = card(), card(id='n', v3_recording_ids=['older'])
    commit(deleted, card(id='n', v3_recording_ids=['older', 'r'], _v3_absorbed=['c']))
    assert deleted.rows[CARD]['sync_merged_into'] == 'n' and policy.OWNER_DELETED not in deleted.rows[R]


@pytest.mark.parametrize('how', [dict(remove=['c']), dict(retire={'c': {'sync_merged_into': 'n', 'deleted': True}})])
def test_a_rebuild_takes_in_what_the_old_conversation_had(deleted, unlinked, how):
    deleted.rows[CARD] = card(backfilled=True)
    commit(deleted, card(id='n', backfilled=True), key='backfill-builder', **how)
    assert deleted.rows.get(CARD, {'deleted': True})['deleted'] and policy.OWNER_DELETED not in deleted.rows[R]


@pytest.mark.parametrize('written_only', [False, True])
@pytest.mark.parametrize('batch_reads', ['on', 'off'])
def test_deleted_copy_cannot_pass_deleted_source_to_rebuild(deleted, unlinked, monkeypatch, written_only, batch_reads):
    monkeypatch.setenv('CONVERSATIONS_V3_BATCH_COMMIT_READS', batch_reads)
    monkeypatch.setattr(store, 'experiment', lambda flag, uid: written_only)
    deleted.rows[CARD] = card(backfilled=True)
    deleted.rows[MARKER[:-1] + ('c',)] = {'client_session_id': 's'}
    with pytest.raises(Conflict, match='^target_deleted$'):
        commit(deleted, card(id='n', backfilled=True), key='backfill-builder', remove=['c'])
    assert NEW not in deleted.rows and deleted.rows[CARD] == card(backfilled=True)
    assert deleted.rows[R] == RECORDING


def test_a_conversation_never_has_the_id_of_its_recording():
    """So the marker of a conversation its owner deleted is never the marker of the recording it was cut from."""
    said = [{'text': 'hello world', 'start': at, 'end': at + 10, 'is_user': True} for at in (0, 600)]
    source = {'id': 'r', 'recording': True, 'source': 'omi', 'started_at': AT, 'transcript_segments': said}
    groups = outline.stretches([source], AT + timedelta(hours=1))
    noted = dict(first_line=1, title='A subject', line='You talked.', kind='conversation', people=[], sections=[])
    windows = planner.windows(groups, [[{**noted}] for _ in groups])
    made = [planner.build('synthetic', window, {'r': source}) for window in windows]
    assert [row['v3_recording_ids'] for row in made] == [['r'], ['r']]
    assert len({'r', *(row['id'] for row in made)}) == 3


@pytest.mark.parametrize('stored', [True, False])
def test_the_other_conversation_of_a_recording_is_still_made_when_one_was_deleted(strict, stored):
    strict.rows[R] = dict(RECORDING)
    strict.rows[MARKER[:-1] + ('c',)] = {'client_session_id': 's'}
    if stored:
        strict.rows[CARD] = card(deleted=True)
    commit(strict, card(id='n'))
    assert strict.rows[NEW]['v3_recording_ids'] == ['r']
    assert policy.OWNER_DELETED not in strict.rows[R] and strict.rows[R]['v3_pending'] is False


def test_a_conversation_that_goes_needs_no_marker(deleted):
    deleted.rows[CARD] = card(v3_recording_ids=['older'])
    commit(deleted, card(deleted=True))
    assert policy.OWNER_DELETED not in deleted.rows[R]


def test_the_next_pass_places_the_other_recording(deleted):
    deleted.rows[OTHER] = dict(RECORDING)
    token = store.leases.acquire('synthetic', 'builder', firestore_client=deleted)

    def attempt():
        going = [ref[-1] for ref in (R, OTHER) if policy.builder_eligible(deleted.rows[ref])]
        commit(deleted, card(v3_recording_ids=going), token=token)

    with pytest.raises(Conflict, match='^source_changed$'):
        attempt()
    attempt()
    assert deleted.rows[CARD]['v3_recording_ids'] == ['other'] and deleted.rows[OTHER]['v3_pending'] is False


def test_all_deleted_recordings_leave_at_once_and_the_queue_counts_them(deleted, monkeypatch):
    counted = Mock()
    monkeypatch.setattr(queue_flow_transaction, 'record_queue_rows', counted)
    deleted.rows[OTHER] = dict(RECORDING)
    deleted.rows[MARKER[:-1] + ('other',)] = {'client_session_id': 's'}
    with pytest.raises(Conflict) as raced:
        commit(deleted, card(v3_recording_ids=['r', 'other']))
    assert raced.value.deleted_sources == ('other', 'r')
    assert all(deleted.rows[ref][policy.OWNER_DELETED] for ref in (R, OTHER))
    assert [call.args for call in counted.call_args_list].count(('conversations_v3', 'done', 1)) == 2


def test_a_marker_that_comes_between_two_parts_of_a_commit_stops_the_second(strict, monkeypatch):
    strict.rows[R], strict.rows[OTHER] = dict(RECORDING), dict(RECORDING)
    monkeypatch.setattr(store, 'BATCH_MAX_WRITES', 4)  # two recordings, the lease and one conversation
    renewed = store.leases.renew

    def deleted_meanwhile(*args, **kwargs):
        strict.rows[MARKER[:-1] + ('other',)] = {'client_session_id': 's'}
        return renewed(*args, **kwargs)

    monkeypatch.setattr(store.leases, 'renew', deleted_meanwhile)
    with pytest.raises(Conflict, match='^source_changed$'):
        commit(strict, card(), card(id='n', v3_recording_ids=['other']))
    assert CARD in strict.rows and NEW not in strict.rows
    assert strict.rows[OTHER][policy.OWNER_DELETED] is True and policy.OWNER_DELETED not in strict.rows[R]


def test_a_deletion_of_the_recording_comes_before_one_of_the_planned_conversation(deleted):
    """The second parks the owner, the first only asks for another pass."""
    deleted.rows[MARKER[:-1] + ('c',)] = {'client_session_id': 's'}
    with pytest.raises(Conflict, match='^source_changed$'):
        commit(deleted, card())
    assert deleted.rows[R][policy.OWNER_DELETED] is True


def test_a_recording_that_is_not_loaded_is_not_asked_about(strict):
    """An older conversation still names recordings whose rows are gone."""
    strict.rows[R] = dict(RECORDING)
    strict.rows[MARKER[:-1] + ('gone',)] = {'client_session_id': 's'}
    commit(strict, card(v3_recording_ids=['gone', 'r']))
    assert CARD in strict.rows


@pytest.mark.parametrize('retry', [False, True])
def test_account_deletion_blocks_setting_aside_on_each_attempt(deleted, monkeypatch, retry):
    marker = ('account_deletions', 'synthetic')
    if not retry:
        deleted.rows[marker] = {'wipe_status': 'pending'}

    def start_deletion(*args):
        if marker not in deleted.rows:
            deleted.rows[marker] = {'wipe_status': 'pending'}
            raise Aborted('contention')

    stage = Mock(side_effect=start_deletion)
    monkeypatch.setattr(store, 'stage_conversation_flow', stage)
    monkeypatch.setattr('time.sleep', lambda _seconds: None)
    store._set_aside_deleted(deleted, 'synthetic', ['r'])
    assert stage.call_count == int(retry)
    assert deleted.rows[R] == RECORDING


def test_setting_aside_is_tried_again_after_contention(deleted, monkeypatch):
    stage = Mock(side_effect=[Aborted('contention'), None])
    monkeypatch.setattr(store, 'stage_conversation_flow', stage)
    monkeypatch.setattr('time.sleep', lambda _seconds: None)
    store._set_aside_deleted(deleted, 'synthetic', ['r'])
    assert stage.call_count == 2 and deleted.rows[R][policy.OWNER_DELETED] is True


def test_a_recording_that_cannot_be_set_aside_still_only_races(deleted, monkeypatch):
    full = Mock(side_effect=InvalidArgument('exceeds the maximum allowed size'))
    monkeypatch.setattr(store, 'stage_conversation_flow', full)
    counted = metrics.SET_ASIDE.labels('source_deleted', 'left')._value
    before = counted.get()
    with pytest.raises(Conflict, match='^source_changed$'):
        commit(deleted, card())
    assert full.called and policy.OWNER_DELETED not in deleted.rows[R]
    assert counted.get() == before + 1


def test_the_mark_does_not_make_a_recording_larger(deleted, monkeypatch):
    """A row at Firestore's size limit has to take it, or every pass of its owner meets the recording again."""
    deleted.rows[R]['v3_pending_since'] = AT
    staged = Mock()
    monkeypatch.setattr(store, 'stage_conversation_flow', staged)
    store._set_aside_deleted(deleted, 'synthetic', ['r'])
    assert staged.call_args.args[2]['v3_pending_since'] is store.firestore.DELETE_FIELD
    assert deleted.rows[R][policy.OWNER_DELETED] is True and deleted.rows[R]['v3_pending'] is False


@pytest.mark.parametrize(
    'fields', [{'v3_pending_since': None}, {}, {'v3_pending': True}], ids=['null', 'absent', 'pending_only']
)
def test_full_recording_stays_within_one_mib_on_both_passes(deleted, fields, monkeypatch):
    update = StrictFirestoreTransaction.update

    def check_home(tx, ref, patch):
        if ref.path == R:
            writes = _helpers.pbs_for_update('projects/p/databases/(default)/documents/' + path, patch, None)
            assert home_feed_writer.augment_home_writes(writes) == writes
        return update(tx, ref, patch)

    monkeypatch.setattr(StrictFirestoreTransaction, 'update', check_home)
    path = '/'.join(R)
    row = deleted.rows[R] = {'recording': True, 'started_at': AT, 'padding': b'', **fields}
    row['padding'] = bytes(FIRESTORE_MAX_DOCUMENT_BYTES - estimate_firestore_document_bytes(row, path))
    assert estimate_firestore_document_bytes(row, path) == FIRESTORE_MAX_DOCUMENT_BYTES
    token = store.leases.acquire('synthetic', 'builder', firestore_client=deleted)
    with pytest.raises(Conflict, match='^source_changed$'):
        commit(deleted, card(), token=token)
    # The strict transaction fixture retains transforms literally. Apply Firestore's field removal.
    if 'v3_pending_since' in row:
        assert row.pop('v3_pending_since') is store.firestore.DELETE_FIELD
    assert not row.get('v3_pending')
    assert estimate_firestore_document_bytes(row, path) <= FIRESTORE_MAX_DOCUMENT_BYTES
    assert not store.mark_pending('synthetic', 'r', firestore_client=deleted)
    ref = store.user_conversations(deleted, 'synthetic').document('r')
    snapshot = ref.get()
    snapshot.reference = ref
    loaded = store.recording_input('synthetic', snapshot, skip_terminal=True)
    assert loaded[policy.OWNER_DELETED] and not policy.builder_eligible(loaded)
    store.commit_projection('synthetic', token, {'r': loaded}, {}, [], [], firestore_client=deleted)
    assert 'v3_pending_since' not in row and not row.get('v3_pending')
    assert estimate_firestore_document_bytes(row, path) <= FIRESTORE_MAX_DOCUMENT_BYTES
    assert CARD not in deleted.rows


def test_a_recording_set_aside_during_planning_is_not_a_speech_append():
    loaded = {**RECORDING, '_v3_fence': store.source_fence(RECORDING)}
    assert not store.speech_moved(loaded, {**RECORDING, policy.OWNER_DELETED: True})


def test_a_deleted_recording_waits_for_nothing():
    """The wake of an open conversation goes to a recording that stays, and a deleted one keeps none of its own."""
    due = AT + timedelta(minutes=5)
    row = {'v3_recording_ids': ['r', 'stays'], '_v3_preview_due_at': due}
    marked = {policy.OWNER_DELETED: True, '_v3_hold_until': due, '_v3_settle_until': due}
    assert preview_wakes([row], {'r': marked, 'stays': {}}) == {'stays': due}
    assert preview_wakes([row], {'r': marked}) == {}


def test_a_deleted_recording_holds_no_earlier_one_open():
    raw = dict(
        recording=True,
        started_at=AT,
        created_at=AT,
        client_device_id='d',
        status='in_progress',
        record_lane_owner=store.LIVE_BATCH_OWNER,
    )

    def held(**fields):
        source = {'id': 'before', 'client_device_id': 'd'}
        doc = SimpleNamespace(id='r', to_dict=lambda: {**raw, **fields})
        store._hold_on_first(source, [doc], 'd', AT + timedelta(seconds=5), lambda *_: False)
        return store.SUCCESSOR_HOLD in source

    assert held() and not held(**{policy.OWNER_DELETED: True})
    assert policy.OWNER_DELETED in store.SUCCESSOR_FIELDS


@pytest.mark.parametrize('clear_pending', [True, False])
def test_late_words_of_a_deleted_recording_leave_the_queue_again(strict, clear_pending):
    strict.rows[R] = {**RECORDING, policy.OWNER_DELETED: True}
    commit(strict, clear_pending=clear_pending)
    assert strict.rows[R]['v3_pending'] is False
    assert store._is_discarded_or_deleted(strict.rows[R])


def test_a_marker_taken_back_before_the_recording_is_set_aside_changes_nothing(strict):
    strict.rows[R] = dict(RECORDING)
    strict.rows[MARKER[:-1] + ('gone',)] = {'client_session_id': 's'}  # Its row went in between.
    store._set_aside_deleted(strict, 'synthetic', ['r', 'gone'])
    assert strict.rows[R] == RECORDING and R[:-1] + ('gone',) not in strict.rows


def test_a_recording_is_set_aside_and_counted_once(deleted):
    counted = metrics.SET_ASIDE.labels('source_deleted', 'set_aside')._value
    before = counted.get()
    for _ in range(2):
        store._set_aside_deleted(deleted, 'synthetic', ['r'])
    assert counted.get() == before + 1


def test_setting_aside_keeps_all_a_recording_holds_so_it_can_be_brought_back(deleted):
    held = {'transcript_segments': [{'text': 'kept'}], 'claims': [{'conversation_id': 'older'}]}
    deleted.rows[R].update(held)
    token = store.leases.acquire('synthetic', 'builder', firestore_client=deleted)
    with pytest.raises(Conflict, match='^source_changed$'):
        commit(deleted, card(), token=token)
    assert {key: deleted.rows[R][key] for key in held} == held

    del deleted.rows[MARKER]
    deleted.rows[R].update(v3_pending=True, v3_pending_since=AT)
    assert not policy.builder_eligible(deleted.rows[R])  # The mark has to go with the marker.
    del deleted.rows[R][policy.OWNER_DELETED]
    assert policy.builder_eligible(deleted.rows[R])
    commit(deleted, card(), token=token)
    assert CARD in deleted.rows and policy.OWNER_DELETED not in deleted.rows[R]


def test_omitting_deleted_full_card_reprojects_surviving_short_card_visibility(strict, monkeypatch):
    monkeypatch.setattr(visibility, 'home_lists_short', lambda: True)
    monkeypatch.setattr(visibility, 'fragment_filter_enabled', lambda: False)
    strict.rows[R] = dict(RECORDING)
    strict.rows[MARKER[:-1] + ('full',)] = {'conversation_id': 'full'}
    full_row = card(
        id='full',
        v3_derived=True,
        status='completed',
        started_at=AT,
        finished_at=AT + timedelta(minutes=2),
        home_hidden=False,
        home_hidden_reason='conversation',
        transcript_segments=[{'text': ' '.join(f'word{i}' for i in range(40))}],
    )
    short_row = card(
        id='short',
        v3_derived=True,
        status='completed',
        started_at=AT + timedelta(minutes=3),
        finished_at=AT + timedelta(minutes=3, seconds=20),
        home_hidden=False,
        home_hidden_reason='below_word_minimum',
        transcript_segments=[{'text': 'quick note'}],
    )
    planned = visibility.with_short_beside_hidden([full_row, short_row], {})
    assert short_row['home_hidden'] is True
    commit(strict, *planned)
    assert R[:-1] + ('full',) not in strict.rows
    stored_short = strict.rows[R[:-1] + ('short',)]
    assert stored_short['home_hidden'] is False
    assert stored_short[store.home_visibility_index.FIELD] is True


def test_omitting_deleted_full_card_drops_unplanned_neighbour_hide_patch(strict, monkeypatch):
    monkeypatch.setattr(visibility, 'home_lists_short', lambda: True)
    monkeypatch.setattr(visibility, 'fragment_filter_enabled', lambda: True)
    strict.rows[R] = dict(RECORDING)
    strict.rows[MARKER[:-1] + ('full',)] = {'conversation_id': 'full'}
    existing_short = {
        'id': 'neighbour',
        'v3_derived': True,
        'status': 'completed',
        'started_at': AT + timedelta(minutes=3),
        'finished_at': AT + timedelta(minutes=3, seconds=20),
        'home_hidden': False,
        'home_hidden_reason': 'below_word_minimum',
        store.home_visibility_index.FIELD: True,
        'transcript_segments': [{'text': 'quick note'}],
    }
    strict.rows[R[:-1] + ('neighbour',)] = dict(existing_short)
    full_row = card(
        id='full',
        v3_derived=True,
        status='completed',
        started_at=AT,
        finished_at=AT + timedelta(minutes=2),
        home_hidden=False,
        home_hidden_reason='conversation',
        transcript_segments=[{'text': ' '.join(f'word{i}' for i in range(40))}],
    )
    token = store.leases.acquire('synthetic', 'builder', firestore_client=strict)
    source = {'id': 'r', **RECORDING, '_v3_revision': 1}
    existing = {'neighbour': {**existing_short, '_v3_revision': 1}}
    store.commit_projection('synthetic', token, {'r': source}, existing, [full_row], [], firestore_client=strict)
    assert R[:-1] + ('full',) not in strict.rows
    stored_neighbour = strict.rows[R[:-1] + ('neighbour',)]
    assert stored_neighbour['home_hidden'] is False
    assert stored_neighbour[store.home_visibility_index.FIELD] is True


def test_in_place_rebuild_of_loaded_discarded_card_still_commits(strict):
    strict.rows[R] = dict(RECORDING)
    discarded_card = card(id='disc', discarded=True, home_hidden=True)
    strict.rows[R[:-1] + ('disc',)] = dict(discarded_card)
    token = store.leases.acquire('synthetic', 'builder', firestore_client=strict)
    source = {'id': 'r', **RECORDING, '_v3_revision': 1}
    existing = {'disc': {**discarded_card, '_v3_revision': 1}}
    store.commit_projection(
        'synthetic', token, {'r': source}, existing, [dict(discarded_card)], [], firestore_client=strict
    )
    assert strict.rows[R[:-1] + ('disc',)]['discarded'] is True
    assert strict.rows[R]['v3_pending'] is False
