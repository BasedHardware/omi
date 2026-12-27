"""Python projections for documents left by the Go finalization lane."""

from database import home_feed, outbox_firestore, processing_attention
from routers import pending_work
from tests.unit.test_home_feed import AT, Store, conversation, reveal_display
from utils.conversations import lifecycle
from utils.sync import processing_hold
from utils.sync.assignment_index import AssignmentIndex


def test_rollback_conversation_preserves_status_and_decoded_home_card(monkeypatch):
    row = {
        **conversation(id='c'),
        'finalization_job_id': 'job',
        'finalization_engine': 'python',
        'finalization_revision': 3,
    }
    monkeypatch.setattr(
        lifecycle.jobs_db,
        'get_finalization_job',
        lambda job: {'uid': 'u', 'conversation_id': 'c', 'status': 'completed', 'terminal_outcome': 'success'},
    )
    after_go = {
        **row,
        'content_word_units': 42,
        'summary_output_present': True,
        'home_projection_schema': 1,
        'home_display_version': 'go-version',
    }
    stored = {'value': row}
    monkeypatch.setattr(lifecycle.conversations_db, 'get_conversation', lambda *_args, **_kwargs: stored['value'])
    baseline_status = lifecycle.get_finalization_status('u', 'c')
    stored['value'] = after_go
    assert baseline_status and lifecycle.get_finalization_status('u', 'c') == baseline_status
    baseline = home_feed._conversation_projection('u', row)
    carried = home_feed._conversation_projection('u', after_go)
    assert reveal_display('u', carried['home_display']) == reveal_display('u', baseline['home_display'])
    assert (carried['home_status'], carried['home_visible']) == (baseline['home_status'], baseline['home_visible'])


def test_rollback_assignment_index_preserves_candidates_with_document_metadata():
    store = Store()
    user = store.collection('users').document('u')
    interval = {'started_at': AT, 'finished_at': AT}
    entry = {'id': 'c', **interval}
    path = 'users/u/sync_assignment/recent'
    store.put(path, {'entries': [entry]})
    baseline = list(AssignmentIndex(None, user).read(interval))
    store.put(path, {'entries': [entry], 'finalization_owner_epoch': 2})
    assert list(AssignmentIndex(None, user).read(interval)) == baseline == [entry]


def test_rollback_home_prepares_standalone_card_with_legacy_episode_pointer():
    row = conversation(id='c')
    before = home_feed._conversation_projection('u', row)
    legacy = home_feed._conversation_projection('u', {**row, 'episode_id': 'retired-episode'})
    assert legacy['home_standalone'] == before['home_standalone'] is True
    assert legacy['home_member_count'] == before['home_member_count'] == 1
    assert reveal_display('u', legacy['home_display']) == reveal_display('u', before['home_display'])


def test_rollback_outbox_claim_ignores_wake_and_park_bookkeeping():
    row = {'uid': 'u', 'owner': 'claim', 'task_token': 'wake', 'lease_until': 3600, 'conversation_id': 'c'}
    stamped = {**row, 'wake_check_after': 1200, 'finalization_owner_parked': False, 'summary_seen_by': None}
    assert outbox_firestore._claim(stamped, 'row') == outbox_firestore._claim(row, 'row')


def test_rollback_hold_policy_distinguishes_null_from_a_sync_relevance_verdict(monkeypatch):
    monkeypatch.setattr(processing_hold, 'enabled', lambda: True)
    monkeypatch.setattr(processing_hold, 'merge_before_processing_enabled', lambda: False)
    row = {'sync_processing_hold': {'merge_first': True}, 'sync_relevance': None}
    assert not processing_hold.enabled_for(row)
    assert processing_hold.enabled_for({**row, 'sync_relevance': 'keep'})


def test_rollback_reader_exposes_active_go_attention_item(monkeypatch):
    store = Store()
    store.put('users/u/conversations/c', {'structured': {'title': 'Retry this'}})
    item = {
        'id': 'conv-summary:c:fixture',
        'active': True,
        'conversation_id': 'c',
        'generation': '3:1:job',
        'kind': 'conversation_summary_failed',
        'retryable': True,
        'retry': {'state': 'none', 'operation_id': None},
    }
    path = 'users/u/processing_attention_items/' + item['id']
    store.put(path, item)
    snapshot = (
        store.collection('users').document('u').collection('processing_attention_items').document(item['id']).get()
    )
    monkeypatch.setattr(processing_attention, '_scan_pages', lambda *_args, **_kwargs: iter(()))
    assert processing_attention.list_items('u', firestore_client=store) == []
    monkeypatch.setattr(processing_attention, '_scan_pages', lambda *_args, **_kwargs: iter((snapshot,)))
    rows = processing_attention.list_items('u', firestore_client=store)
    assert [(row['id'], row['title'], row['retryable']) for row in rows] == [(item['id'], 'Retry this', True)]


def test_unreadable_sync_has_no_attention_in_either_lane_after_rollback(monkeypatch):
    store = Store()
    monkeypatch.setattr(processing_attention, 'get_firestore_client', lambda: store)
    monkeypatch.setattr(processing_attention, 'pending_conversations', lambda _uid: [])
    monkeypatch.setattr(pending_work, 'ownership_enabled', lambda _uid: False)
    monkeypatch.setattr(pending_work.sync_jobs, 'pending_sync_jobs', lambda _uid: [])
    for lane, state in [('python', {}), ('go', {'finalization_status': 'dead_letter'})]:
        store.put(
            f'users/{lane}/conversations/c',
            {'status': 'completed', 'transcript_segments': 'unreadable-fixture-ciphertext', **state},
        )
        assert pending_work.attention_items(lane) == {'enabled': True, 'items': [], 'unseen_count': 0}
        assert pending_work.pending_work(lane)['attention_unseen_count'] == 0
