"""Actual Commit protobuf coverage, including erasure and source preconditions."""

import gc
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock
from uuid import uuid4

import pytest
from google.cloud.firestore_v1 import _helpers
from google.cloud.firestore_v1.types import (
    BatchGetDocumentsResponse,
    CommitRequest,
    CommitResponse,
    Document,
    DocumentMask,
    Precondition,
    Value,
    Write,
    WriteResult,
)

from config.home import HOME_PRODUCER_LEASE_SKIP_ENV, HOME_RECEIPT_KNOWN_DIRTY_SKIP_ENV

from database import home_feed_writer as writer
from database.batch_privacy_write_fence import augment_commit
from tests.unit.fixtures.offline_firestore_sdk import OfflineFirestoreClient

OWNER = 'projects/p/databases/(default)/documents/users/u'


def update(family='conversations', cid='c', **fields):
    return Write(
        update=Document(name=f'{OWNER}/{family}/{cid}', fields=fields),
        update_mask=DocumentMask(field_paths=list(fields)),
        current_document=Precondition(exists=True),
    )


def test_source_preconditions_positions_and_fields_are_preserved():
    source = update(user_title=Value(string_value='New title'))
    request, count = augment_commit({'database': 'projects/p/databases/(default)', 'writes': [source]})
    assert count == 1
    assert request.writes[0].update.fields['user_title'] == source.update.fields['user_title']
    assert source.update_mask.field_paths == ['user_title']
    assert set(request.writes[0].update_mask.field_paths) == {
        'user_title',
        'home_source_version',
        writer.LIST_TRANSCRIPT,
        writer.LIST_SOURCE_VERSION,
    }
    assert request.writes[0].current_document.exists
    receipt = next(write for write in request.writes[1:] if write.update.name == f'{OWNER}/episode_links/c')
    assert receipt.update.fields['home_dirty'].boolean_value
    control = next(write for write in request.writes if write.update.name == f'{OWNER}/episode_links/{writer.CONTROL}')
    assert control.update.fields['ready'].boolean_value is False


def test_player_only_commit_keeps_home_and_list_versions():
    files = Value(array_value={'values': []})
    sound = dict(audio_files=files, recording_pieces=files)
    writes = [update(cid='recording', audio_files=files), update(**sound)]
    request = {'database': 'projects/p/databases/(default)', 'writes': writes}
    prepared, count = augment_commit(request)
    assert count == 2 and prepared is request
    mixed = update(**sound, user_title=Value(string_value='New title'))
    assert 'home_source_version' in writer.augment_home_writes([mixed])[0].update.fields


def test_parking_a_recording_does_not_stamp_it_but_mixed_content_still_does():
    fields = dict(v3_pending=Value(boolean_value=False), v3_owner_deleted=Value(boolean_value=True))
    source = update(**fields)
    assert writer.augment_home_writes([source]) == [source]
    mixed = update(**fields, deleted=Value(boolean_value=True))
    assert 'home_source_version' in writer.augment_home_writes([mixed])[0].update.fields


def test_prepare_home_only_writes_do_not_dirty_themselves():
    source = update(home_display=Value(string_value='sealed'), home_prepared=Value(boolean_value=True))
    assert writer.augment_home_writes([source]) == [source]


def test_folded_receipts_skip_home_while_content_writes_still_invalidate():
    receipt = {'go_finalization_custody.go_sync_reference_operations.op_fixture': Value(string_value='settled')}
    source = update(**receipt)
    assert writer.augment_home_writes([source]) == [source]
    edited = update(**receipt, user_title=Value(string_value='edited'))
    assert len(writer.augment_home_writes([edited])) > 1


def test_live_title_claim_leaves_home_ready_but_publication_invalidates_it():
    state = Value(string_value='attempted')
    claim = update(v3_live_title_state=state)
    assert writer.augment_home_writes([claim]) == [claim]

    publication = update(v3_live_title_state=state, structured=Value(map_value={}))
    assert len(writer.augment_home_writes([publication])) > 1


def test_enrichment_progress_does_not_rebuild_home():
    progress = update(
        demand_memories=Value(map_value={}),
        demand_app=Value(map_value={}),
        derived_effects_transcript_sha256=Value(string_value='digest'),
        go_eager_applied_revision=Value(integer_value=1),
        demand_enrichment_applied_hash=Value(string_value='digest'),
    )
    assert writer.augment_home_writes([progress]) == [progress]


def test_additive_live_append_and_progress_do_not_require_repreparation():
    progress = update(last_speech_at=Value(timestamp_value={'seconds': 1}))
    append = update(home_append_only=Value(boolean_value=True), transcript_segments=Value(string_value='encrypted'))
    writes = writer.augment_home_writes([progress, append])
    assert len(writes) == 2
    assert writes[0] == progress
    assert set(writes[1].update_mask.field_paths) == {
        'home_append_only',
        'transcript_segments',
        writer.LIST_TRANSCRIPT,
        writer.LIST_SOURCE_VERSION,
    }
    request, count = augment_commit({'database': 'projects/p/databases/(default)', 'writes': [append]})
    assert count == 1 and request.writes[0] == writes[1]
    renamed = update(home_append_only=Value(boolean_value=True), user_title=Value(string_value='edited'))
    assert len(writer.augment_home_writes([renamed])) > 1


def test_upload_custody_progress_preserves_home_but_combined_content_edits_invalidate():
    sessions = Value(map_value={'fields': {'live': Value(boolean_value=True)}})
    for fields in (
        {'record_upload_sessions': sessions},
        {'record_upload_sessions.live': Value(boolean_value=False)},
        {'record_upload_sessions': sessions, 'audio_files': Value(array_value={'values': []})},
    ):
        source = update(**fields)
        assert writer.augment_home_writes([source]) == [source]
    edited = update(record_upload_sessions=sessions, user_title=Value(string_value='edited'))
    assert len(writer.augment_home_writes([edited])) > 1


def test_producer_lease_renewal_skips_home_unless_switched_off_or_combined(monkeypatch):
    lease = {writer.PRODUCER_LEASE_PATH: Value(timestamp_value={'seconds': 1})}
    renewal = update(**lease)
    assert writer.augment_home_writes([renewal]) == [renewal]
    # A whole-producer write (claim, disconnect) and a mixed edit still invalidate Home.
    claim = update(listen_batch_producer=Value(map_value={'fields': {'phase': Value(string_value='active')}}))
    assert len(writer.augment_home_writes([claim])) > 1
    edited = update(**lease, user_title=Value(string_value='edited'))
    assert len(writer.augment_home_writes([edited])) > 1

    monkeypatch.setenv(HOME_PRODUCER_LEASE_SKIP_ENV, 'off')
    assert len(writer.augment_home_writes([renewal])) == 3


def test_transcript_redaction_invalidates_old_source_display_until_fresh_notes():
    source = update(transcript_segments=Value(string_value='redacted'))
    writes = writer.augment_home_writes([source])
    patch = next(write for write in writes if write.update.name == source.update.name)
    assert patch.update.fields['home_content_invalidated'].boolean_value is True


def test_root_delete_never_resurrects_user_subtree():
    source = Write(delete=f'{OWNER}/conversations/c')
    root = Write(delete=OWNER)
    assert writer.augment_home_writes([source, root]) == [source, root]


def test_staged_account_wipe_suppresses_receipts_on_every_source_delete_and_restores_context():
    source = Write(delete=f'{OWNER}/conversations/c')
    episode = Write(delete=f'{OWNER}/episodes/e')

    @writer.suppress_during_account_erasure
    def erase(uid):
        assert writer.augment_home_writes([source, episode]) == [source, episode]

    erase('u')
    assert len(writer.augment_home_writes([source])) > 1


def test_root_privacy_and_subscription_mutations_invalidate_full_policy():
    root = Write(
        update=Document(name=OWNER, fields={'data_protection_level': Value(string_value='enhanced')}),
        update_mask=DocumentMask(field_paths=['data_protection_level']),
        current_document=Precondition(exists=True),
    )
    writes = writer.augment_home_writes([root])
    assert any(
        write.update.fields.get('policy_dirty') and write.update.fields['policy_dirty'].boolean_value
        for write in writes
    )
    subscription = update('subscriptions', 's', status=Value(string_value='expired'))
    assert len(writer.augment_home_writes([subscription])) > 1


def test_compact_evidence_binds_to_the_same_write_and_is_cleared_on_replacement():
    source = update(
        transcript_segments=Value(string_value='encrypted'),
        **{writer.LIST_TRANSCRIPT: Value(string_value='encrypted-prefix')},
    )
    stamped = writer.augment_home_writes([source])[0]
    assert stamped.update.fields[writer.LIST_SOURCE_VERSION] == stamped.update.fields['home_source_version']
    assert stamped.update.fields[writer.LIST_TRANSCRIPT].string_value == 'encrypted-prefix'

    replaced = writer.augment_home_writes([update(transcript_segments=Value(string_value='changed'))])[0]
    for field in (writer.LIST_TRANSCRIPT, writer.LIST_SOURCE_VERSION):
        assert field in replaced.update_mask.field_paths
        assert field not in replaced.update.fields


# --- dirty receipts the committing transaction already proved dirty ---------------------------------------

DIRTY = uuid4().hex


class _Tx:
    """The two Transaction attributes the hint reads: the SDK's attempt id, and weakref support."""

    def __init__(self, tx_id=b'attempt-1'):
        self._id = tx_id


def _ref(cid='c'):
    return SimpleNamespace(path=f'users/u/conversations/{cid}')


def _receipts(writes):
    return [
        w for w in writes if w.update.name.startswith(f'{OWNER}/episode_links/') and 'home_dirty' in w.update.fields
    ]


def test_known_dirty_conversation_skips_only_its_receipt_upsert():
    source = update(user_title=Value(string_value='New title'))
    plain = writer.augment_home_writes([source])
    hinted = writer.augment_home_writes([source], frozenset({'users/u/conversations/c'}))
    assert [w.update.name for w in _receipts(plain)] == [f'{OWNER}/episode_links/c']
    assert _receipts(hinted) == []
    # The source still carries its new Home version and the control document still turns not-ready.
    assert 'home_source_version' in hinted[0].update.fields
    control = next(w for w in hinted if w.update.name == f'{OWNER}/episode_links/{writer.CONTROL}')
    assert control.update.fields['ready'].boolean_value is False
    assert len(hinted) == len(plain) - 1
    # Another conversation in the same commit keeps its receipt.
    other = update(cid='d', user_title=Value(string_value='Other'))
    both = writer.augment_home_writes([source, other], frozenset({'users/u/conversations/c'}))
    assert [w.update.name for w in _receipts(both)] == [f'{OWNER}/episode_links/d']


def test_a_tombstone_or_delete_keeps_its_receipt_even_when_hinted():
    hint = frozenset({'users/u/conversations/c'})
    deleted = Write(delete=f'{OWNER}/conversations/c')
    assert _receipts(writer.augment_home_writes([deleted], hint))
    tombstone = update('deleted_conversations', 'c', deleted=Value(boolean_value=True))
    assert _receipts(writer.augment_home_writes([tombstone], hint))


@pytest.mark.parametrize(
    'row, dirty',
    [
        ({'home_source_version': DIRTY}, True),
        ({'home_source_version': DIRTY, 'home_prepared': True, 'home_prepared_source_version': uuid4().hex}, True),
        # Preparation caught up: the receipt was cleared with this version, so the next write must set it.
        ({'home_source_version': DIRTY, 'home_prepared': True, 'home_prepared_source_version': DIRTY}, False),
        # Not a version the Commit hook generated: nothing proves a receipt was written with it.
        ({'home_source_version': 'source-1'}, False),
        ({'home_source_version': DIRTY.upper()}, False),
        ({}, False),
        (None, False),
    ],
)
def test_receipt_known_dirty_needs_a_generated_version_preparation_has_not_caught_up_with(row, dirty):
    assert writer.receipt_known_dirty(row) is dirty


def test_hints_bind_to_the_transaction_attempt_that_read_the_row():
    tx = _Tx(b'attempt-1')
    writer.note_stored_conversation(tx, _ref('c'), {'home_source_version': DIRTY})
    writer.note_stored_conversation(
        tx, _ref('p'), {'home_source_version': DIRTY, 'home_prepared_source_version': DIRTY}
    )
    assert writer.known_dirty_receipts({'transaction': b'attempt-1'}) == {'users/u/conversations/c'}
    assert writer.known_dirty_receipts({'transaction': b'other'}) == frozenset()
    assert writer.known_dirty_receipts({}) == frozenset()
    # A retry begins a new attempt id on the same object: the earlier attempt's reads prove nothing.
    tx._id = b'attempt-2'
    assert writer.known_dirty_receipts({'transaction': b'attempt-2'}) == frozenset()
    writer.note_stored_conversation(tx, _ref('d'), {'home_source_version': DIRTY})
    assert writer.known_dirty_receipts({'transaction': b'attempt-2'}) == {'users/u/conversations/d'}
    assert writer.known_dirty_receipts({'transaction': b'attempt-1'}) == frozenset()


def test_a_finished_attempt_never_lends_its_hints_to_a_reused_id():
    finished = _Tx(b'reused')
    writer.note_stored_conversation(finished, _ref('c'), {'home_source_version': DIRTY})
    finished._id = None  # Transaction._clean_up after its commit or rollback.
    assert writer.known_dirty_receipts({'transaction': b'reused'}) == frozenset()


def test_hints_live_only_as_long_as_their_transaction():
    tx = _Tx(b'short-lived')
    writer.note_stored_conversation(tx, _ref(), {'home_source_version': DIRTY})
    assert writer.known_dirty_receipts({'transaction': b'short-lived'})
    del tx
    gc.collect()
    assert writer.known_dirty_receipts({'transaction': b'short-lived'}) == frozenset()


def test_no_hint_without_an_attempt_id_a_string_path_or_the_switch(monkeypatch):
    row = {'home_source_version': DIRTY}
    writer.note_stored_conversation(SimpleNamespace(), _ref(), row)
    writer.note_stored_conversation(_Tx(b''), _ref(), row)
    writer.note_stored_conversation(_Tx(b'tuple-path'), SimpleNamespace(path=('users', 'u')), row)
    assert writer.known_dirty_receipts({'transaction': b'tuple-path'}) == frozenset()
    monkeypatch.setenv(HOME_RECEIPT_KNOWN_DIRTY_SKIP_ENV, 'off')
    tx = _Tx(b'switched-off')
    writer.note_stored_conversation(tx, _ref(), row)
    assert writer.known_dirty_receipts({'transaction': b'switched-off'}) == frozenset()


def test_commit_boundary_drops_the_receipt_only_for_the_hinted_attempt():
    tx = _Tx(b'commit-attempt')
    writer.note_stored_conversation(tx, _ref('c'), {'home_source_version': DIRTY})
    source = update(user_title=Value(string_value='New title'))
    database = 'projects/p/databases/(default)'
    hinted, _ = augment_commit({'database': database, 'writes': [source], 'transaction': b'commit-attempt'})
    assert _receipts(hinted.writes) == []
    assert any(w.update.name == f'{OWNER}/episode_links/{writer.CONTROL}' for w in hinted.writes)
    # A changed state (no hint, or another attempt) still writes the receipt exactly as before.
    for request in (
        {'database': database, 'writes': [source]},
        {'database': database, 'writes': [source], 'transaction': b'another-attempt'},
    ):
        plain, _ = augment_commit(request)
        assert [w.update.name for w in _receipts(plain.writes)] == [f'{OWNER}/episode_links/c']
        assert plain.writes[len(plain.writes) - 2].update.fields['home_dirty'].boolean_value is True


def test_a_write_fenced_on_the_read_that_proved_the_receipt_dirty_skips_it():
    database = 'projects/p/databases/(default)'
    fenced = update(user_title=Value(string_value='New title'))
    fenced.current_document = Precondition(update_time=datetime(2026, 12, 17, tzinfo=timezone.utc))
    unfenced = update(user_title=Value(string_value='New title'))
    with writer.fenced_known_dirty('users/u/conversations/c'):
        hinted, _ = augment_commit({'database': database, 'writes': [fenced]})
        exists_only, _ = augment_commit({'database': database, 'writes': [unfenced]})
        other = update(cid='d', user_title=Value(string_value='Other'))
        other.current_document = Precondition(update_time=datetime(2026, 12, 17, tzinfo=timezone.utc))
        other_commit, _ = augment_commit({'database': database, 'writes': [other]})
    assert _receipts(hinted.writes) == []
    assert any(w.update.name == f'{OWNER}/episode_links/{writer.CONTROL}' for w in hinted.writes)
    assert [w.update.name for w in _receipts(exists_only.writes)] == [f'{OWNER}/episode_links/c']
    assert [w.update.name for w in _receipts(other_commit.writes)] == [f'{OWNER}/episode_links/d']
    # Outside the scope the same fenced write keeps its receipt.
    plain, _ = augment_commit({'database': database, 'writes': [fenced]})
    assert [w.update.name for w in _receipts(plain.writes)] == [f'{OWNER}/episode_links/c']
    with writer.fenced_known_dirty(None):
        assert writer.known_dirty_receipts({'writes': [fenced]}) == frozenset()


@pytest.fixture
def sdk_commits():
    """Real SDK transactions over mocked RPCs; every Commit passes the production commit boundary."""
    rows = {}
    client = OfflineFirestoreClient(project='synthetic-home-receipts')
    api = MagicMock()
    client._firestore_api_internal = api
    commits = []

    def begin(**kwargs):
        return SimpleNamespace(transaction=f'txn-{api.begin_transaction.call_count}'.encode())

    def batch_get(*, request, **kwargs):
        out = []
        for name in request['documents']:
            row = rows.get(name.split('/documents/', 1)[1])
            found = Document(name=name, fields=_helpers.encode_dict(row)) if row is not None else None
            out.append(BatchGetDocumentsResponse(found=found) if found else BatchGetDocumentsResponse(missing=name))
        return iter(out)

    def commit(*, request, **kwargs):
        prepared, _ = augment_commit(request)
        prepared = CommitRequest(prepared)
        commits.append(prepared)
        for write in prepared.writes:
            path = write.update.name.split('/documents/', 1)[1]
            rows.setdefault(path, {}).update(_helpers.decode_dict(write.update.fields, client))
        return CommitResponse(
            commit_time=datetime.now(timezone.utc), write_results=[WriteResult() for _ in prepared.writes]
        )

    api.begin_transaction.side_effect = begin
    api.batch_get_documents.side_effect = batch_get
    api.commit.side_effect = commit
    return SimpleNamespace(client=client, rows=rows, commits=commits)


def _committed(sdk):
    return [write.update.name.split('/documents/', 1)[1] for request in sdk.commits for write in request.writes]


@pytest.mark.parametrize('bridge', [False, True])
def test_sync_writer_registration_and_settlement_are_single_writes(sdk_commits, bridge):
    from database.sync_bridges import audio_writer

    sdk = sdk_commits
    path = 'users/u/conversations/c'
    sdk.rows[path] = {}
    with audio_writer('u', 'c', bridge=bridge, firestore_client=sdk.client):
        assert _committed(sdk) == [path]
    assert len(sdk.commits) == 2 and _committed(sdk) == [path, path]
    start, end = [request.writes[0] for request in sdk.commits]
    assert list(start.update_mask.field_paths) == list(end.update_mask.field_paths)
    (token,) = start.update_mask.field_paths
    assert token.startswith('sync_audio_writers.')
    assert [t.field_path for t in start.update_transforms] == ([] if bridge else ['sync_audio_upload_revision'])
    assert not end.update_transforms


def test_mark_pending_in_a_real_transaction_skips_only_a_receipt_it_proved_dirty(sdk_commits):
    from database import conversations_v3

    sdk = sdk_commits
    path = 'users/u/conversations/r'
    sdk.rows[path] = {'recording': True, 'v3_pending': False, 'home_source_version': DIRTY}
    assert conversations_v3.mark_pending('u', 'r', firestore_client=sdk.client) is True
    assert _committed(sdk) == [path, f'users/u/episode_links/{writer.CONTROL}']
    assert sdk.rows[path]['v3_pending'] is True

    # Preparation caught up with the stored version: the same write must dirty the receipt again.
    sdk.commits.clear()
    version = sdk.rows[path]['home_source_version']
    sdk.rows[path].update(v3_pending=False, home_prepared=True, home_prepared_source_version=version)
    sdk.rows['users/u/episode_links/r'] = {'home_dirty': False}
    assert conversations_v3.mark_pending('u', 'r', firestore_client=sdk.client) is True
    assert _committed(sdk) == [path, 'users/u/episode_links/r', f'users/u/episode_links/{writer.CONTROL}']
    assert sdk.rows['users/u/episode_links/r'] == {'home_dirty': True}
