"""End's optional title changes one response, never transcript or canonical completion."""

from concurrent.futures import Future
from datetime import datetime, timedelta, timezone
from unittest.mock import Mock
import pytest

from models.conversation import Conversation, CreateConversationResponse
from utils.conversations.v3 import end_title, live_tail
from utils import executors


def response(at, **changes):
    fields = dict(
        id='native-record',
        created_at=at,
        started_at=at - timedelta(minutes=3),
        finished_at=at,
        status='processing',
        structured={'title': '', 'overview': ''},
        transcript_segments=[],
        private_cloud_sync_enabled=True,
        recording=True,
        data_protection_level='enhanced',
    )
    fields.update(changes)
    return CreateConversationResponse(conversation=Conversation(**fields), messages=[])


def tail(at):
    return {'v': 1, 'lines': [[['Planning next product launch', at.timestamp() - 10, at.timestamp() - 2]]]}


@pytest.fixture
def enabled(monkeypatch):
    monkeypatch.setenv('OMI_ENV_STAGE', 'offline')
    monkeypatch.setattr(live_tail, 'enabled', lambda uid: True)


@pytest.mark.parametrize('supplied_clock', [True, False])
def test_only_transient_title_changes_and_the_existing_identity_survives(enabled, monkeypatch, supplied_clock):
    at = datetime.now(timezone.utc)
    before = response(at)
    snapshot = before.model_dump()
    generated = Mock(return_value='Product launch plans')

    def immediate(executor, fn, *args):
        future = Future()
        future.set_result(generated(*args))
        return future

    monkeypatch.setattr(executors, 'submit_with_context', immediate)
    result = end_title.answer('owner', 'cut', before, tail(at), at if supplied_clock else None)
    assert result.conversation.id == before.conversation.id
    assert result.conversation.structured.title == 'Product launch plans'
    assert result.conversation.structured.overview == ''
    assert result.conversation.status == before.conversation.status
    assert result.conversation.transcript_segments == []
    assert before.model_dump() == snapshot
    assert generated.call_args.args[3] == [{'text': 'Planning next product launch'}]


@pytest.mark.parametrize(
    'changes',
    [
        {'status': 'completed'},
        {'status': 'failed'},
        {'discarded': True},
        {'uses_custom_stt': True},
        {'structured': {'title': 'Canonical title', 'overview': ''}},
        {'structured': {'title': '', 'overview': 'Canonical notes'}},
    ],
)
def test_terminal_existing_notes_and_custom_key_paths_do_not_buy_preview(enabled, monkeypatch, changes):
    at = datetime.now(timezone.utc)
    before = response(at, **changes)
    monkeypatch.setattr(executors, 'submit_with_context', lambda *a: pytest.fail('unexpected model work'))
    assert end_title.answer('owner', 'cut', before, tail(at), at) is before


def test_missing_cut_tail_or_stale_clock_never_buys_preview(enabled, monkeypatch):
    at = datetime.now(timezone.utc)
    before = response(at)
    monkeypatch.setattr(executors, 'submit_with_context', lambda *a: pytest.fail('unexpected model work'))
    for cut, words, clock in [(None, tail(at), at), ('cut', None, at), ('cut', tail(at), at - timedelta(days=1))]:
        assert end_title.answer('owner', cut, before, words, clock) is before


def test_feature_off_or_foreign_words_never_buys_preview(enabled, monkeypatch):
    at = datetime.now(timezone.utc)
    before = response(at)
    monkeypatch.setattr(executors, 'submit_with_context', lambda *a: pytest.fail('unexpected model work'))
    assert end_title.answer('owner', 'cut', before, tail(at - timedelta(hours=1)), at) is before
    monkeypatch.setattr(live_tail, 'enabled', lambda uid: False)
    assert end_title.answer('owner', 'cut', before, tail(at), at) is before


def test_pending_model_cannot_delay_or_mutate_finish_after_timeout(enabled, monkeypatch):
    at = datetime.now(timezone.utc)
    before = response(at)
    future = Future()
    future.set_running_or_notify_cancel()
    monkeypatch.setattr(executors, 'submit_with_context', lambda *a: future)
    monkeypatch.setattr(end_title, 'WAIT_SECONDS', 0)
    assert end_title.answer('owner', 'cut', before, tail(at), at) is before
    future.set_result('Late title')
    assert before.conversation.structured.title == ''


def test_end_retries_reuse_encrypted_title_and_recheck_current_privacy(enabled, monkeypatch):
    from database import redis_db
    from utils import encryption
    from utils.conversations.v3 import models

    class Cache:
        def __init__(self):
            self.values = {}

        def set(self, key, value, *, nx=False, ex=None):
            assert ex == end_title.CACHE_SECONDS
            if nx and key in self.values:
                return False
            self.values[key] = value
            return True

        def get(self, key):
            return self.values.get(key)

    cache = Cache()
    monkeypatch.setattr(redis_db, 'r', cache)
    monkeypatch.setattr(encryption, 'encrypt', lambda title, uid: 'encrypted-title')
    monkeypatch.setattr(encryption, 'decrypt', lambda value, uid: 'Product launch plans')
    permit = {'allowed': True}
    monkeypatch.setattr(end_title, '_source', lambda *a: ('native-record', None) if permit['allowed'] else None)
    model = Mock(return_value='Product launch plans')
    monkeypatch.setattr(models, 'live_title', model)
    at = datetime.now(timezone.utc)
    assert end_title._generate('owner', 'native-record', at, [{'text': 'words'}]) == 'Product launch plans'
    assert end_title._generate('owner', 'native-record', at, [{'text': 'words'}]) == 'Product launch plans'
    assert end_title._generate('owner', 'derived-window', at, [{'text': 'words'}]) == 'Product launch plans'
    assert model.call_count == 1
    assert list(cache.values.values()) == ['encrypted-title']
    permit['allowed'] = False
    assert end_title._generate('owner', 'native-record', at, [{'text': 'words'}]) == ''
    assert model.call_count == 1


def test_privacy_revoked_while_title_model_runs_never_returns_or_caches_title(enabled, monkeypatch):
    from database import redis_db
    from utils.conversations.v3 import models

    cache = Mock()
    cache.set.return_value = True
    monkeypatch.setattr(redis_db, 'r', cache)
    monkeypatch.setattr(end_title, '_source', Mock(side_effect=[('native-record', None), None]))
    monkeypatch.setattr(models, 'live_title', lambda *a: 'Private title')
    assert end_title._generate('owner', 'native-record', datetime.now(timezone.utc), [{'text': 'words'}]) == ''
    assert cache.set.call_count == 1  # only the empty-content deduplication claim


@pytest.mark.parametrize(
    'changes',
    [
        {},
        {'private_cloud_sync_enabled': False},
        {'data_protection_level': 'e2ee'},
        {'recording': False},
        {'v3_native_manual_stop': None},
        {'deleted': True},
        {'discarded': True},
        {'status': 'failed'},
        {'record_upload_failed': True},
    ],
)
def test_preview_privacy_uses_existing_authority_and_requires_current_native_stop(monkeypatch, changes):
    from database import _client, batch_pipeline_privacy, conversations

    client = object()
    source = {
        'recording': True,
        'v3_native_manual_stop': {'revision': 1},
        'private_cloud_sync_enabled': True,
        'data_protection_level': 'enhanced',
        'status': 'completed',
    }
    source.update(changes)
    guard = Mock()
    read = Mock(return_value=source)
    monkeypatch.setattr(_client, 'get_firestore_client', lambda: client)
    monkeypatch.setattr(batch_pipeline_privacy, 'assert_batch_write_allowed', guard)
    monkeypatch.setattr(conversations, 'get_conversation', read)
    assert end_title._privacy('owner', 'native-record') is (not changes)
    guard.assert_called_once_with(client, None, 'owner', conversation_ids=('native-record',), allow_token_mint=False)
    read.assert_called_once_with('owner', 'native-record', firestore_client=client)


@pytest.fixture
def derived_pending(enabled, monkeypatch):
    from database import _client, batch_pipeline_privacy, conversations, redis_db
    from utils import encryption
    from utils.conversations.v3 import models

    at = datetime.now(timezone.utc)
    before = response(
        at, id='window', recording=False, v3_derived=True, v3_recording_ids=['older-record', 'native-record']
    )
    rows = {
        'window': before.conversation.model_dump(),
        'native-record': {
            'recording': True,
            'record_lane_owner': 'batch_live_v1',
            'private_cloud_sync_enabled': True,
            'data_protection_level': 'enhanced',
            'status': 'completed',
            'started_at': at - timedelta(minutes=3),
            'finished_at': at,
            'v3_manual_end_requested': True,
            'v3_finish_no_pointer_window_id': 'window',
        },
    }
    guard = Mock()
    monkeypatch.setattr(_client, 'get_firestore_client', lambda: 'customer-data-client')
    monkeypatch.setattr(batch_pipeline_privacy, 'assert_batch_write_allowed', guard)
    monkeypatch.setattr(conversations, 'get_conversation', lambda uid, cid, **kw: rows.get(cid))
    cache = Mock()
    cache.set.return_value = True
    monkeypatch.setattr(redis_db, 'r', cache)
    monkeypatch.setattr(encryption, 'encrypt', lambda value, uid: 'encrypted-title')
    model = Mock(return_value='Product launch plans')
    monkeypatch.setattr(models, 'live_title', model)

    def immediate(executor, fn, *args):
        future = Future()
        future.set_result(fn(*args))
        return future

    monkeypatch.setattr(executors, 'submit_with_context', immediate)
    return at, before, rows, guard, model, cache


def test_derived_end_response_uses_exact_pending_tail_but_keeps_window_identity(derived_pending):
    at, before, rows, guard, model, cache = derived_pending
    result = end_title.answer('owner', 'cut', before, tail(at), at)
    assert result.conversation.id == 'window'
    assert result.conversation.structured.title == 'Product launch plans'
    assert result.conversation.structured.overview == ''
    assert before.conversation.structured.title == ''
    assert rows['native-record'].get('v3_native_manual_ready_revision') is None
    assert rows['native-record'].get('v3_native_manual_stop') is None
    assert model.call_count == 1
    assert guard.call_args.kwargs['conversation_ids'] == ('native-record', 'window')


@pytest.mark.parametrize('change', ['wrong_link', 'missing_link', 'missing_tail', 'duplicate_tail', 'private'])
def test_derived_preview_never_selects_an_earlier_or_unrelated_capture(derived_pending, change):
    at, before, rows, guard, model, cache = derived_pending
    if change == 'wrong_link':
        rows['native-record']['v3_finish_no_pointer_window_id'] = 'another-window'
    elif change == 'missing_link':
        del rows['native-record']['v3_finish_no_pointer_window_id']
    elif change == 'missing_tail':
        rows['window']['v3_recording_ids'] = ['native-record', 'missing-record']
    elif change == 'duplicate_tail':
        rows['window']['v3_recording_ids'] = ['native-record', 'native-record']
    else:
        rows['native-record']['private_cloud_sync_enabled'] = False
    assert end_title.answer('owner', 'cut', before, tail(at), at) is before
    model.assert_not_called()
    cache.set.assert_not_called()


def test_derived_source_privacy_change_during_model_cannot_publish_preview(derived_pending):
    at, before, rows, guard, model, cache = derived_pending

    def revoke(*args):
        rows['native-record']['private_cloud_sync_enabled'] = False
        return 'Private title'

    model.side_effect = revoke
    assert end_title.answer('owner', 'cut', before, tail(at), at) is before
    assert model.call_count == 1
    assert cache.set.call_count == 1
    assert before.conversation.structured.title == ''


def test_failed_model_releases_its_claim_so_the_same_end_can_retry(enabled, monkeypatch):
    from database import redis_db
    from utils import encryption
    from utils.conversations.v3 import models

    values = {}
    cache = Mock()

    def set_value(key, value, *, nx=False, ex=None):
        if nx and key in values:
            return False
        values[key] = value
        return True

    def release(script, count, key, owner):
        if values.get(key) == owner:
            values.pop(key)

    cache.set.side_effect = set_value
    cache.get.side_effect = values.get
    cache.eval.side_effect = release
    monkeypatch.setattr(redis_db, 'r', cache)
    monkeypatch.setattr(end_title, '_source', lambda *a: ('native-record', None))
    model = Mock(side_effect=[RuntimeError('synthetic failure'), 'Recovered title'])
    monkeypatch.setattr(models, 'live_title', model)
    monkeypatch.setattr(encryption, 'encrypt', lambda *a: 'encrypted-title')
    at = datetime.now(timezone.utc)
    assert end_title._generate('owner', 'native-record', at, [{'text': 'words'}]) == ''
    assert values == {}
    assert end_title._generate('owner', 'native-record', at, [{'text': 'words'}]) == 'Recovered title'
    assert model.call_count == 2
