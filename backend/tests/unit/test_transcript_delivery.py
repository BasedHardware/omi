"""Exercise the metadata filter and the notification check after generation."""

from collections import Counter
from copy import deepcopy
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from utils import app_integrations as apps
from utils.conversations import transcript_delivery as source

OWNER = 'users/owner'
CARD = OWNER + '/conversations/card'
SESSION = 'macos-local-test'


class Rows(dict):
    def __init__(self, data):
        super().__init__(data)
        self.reads = []
        self.unavailable = False
        self.history_hidden = False


class Reference:
    def __init__(self, rows, path=''):
        self.rows, self.path = rows, path

    def transaction(self, *, max_attempts, read_only):
        assert read_only and max_attempts == 1
        return self.rows

    def collection(self, part):
        return Reference(self.rows, (self.path + '/' + part).strip('/'))

    document = collection

    def get(self, *, transaction, field_paths=None):
        assert transaction is self.rows
        self.rows.reads.append(self.path)
        if self.rows.unavailable:
            raise TimeoutError
        data = deepcopy(self.rows.get(self.path))
        if self.path == CARD:
            assert 'transcript_segments' not in field_paths
            assert 'external_data.from_segments_client_session_id' in field_paths
            assert not set(data or {}) - {field.split('.')[0] for field in field_paths}
        return SimpleNamespace(
            exists=data is not None, to_dict=lambda: data, update_time=getattr(self.rows, 'revision', None)
        )


@pytest.fixture
def rows(monkeypatch):
    rows = Rows(
        {
            OWNER: {},
            CARD: {'status': 'completed', 'external_data': {'from_segments_client_session_id': SESSION}},
        }
    )
    monkeypatch.setattr(source, 'get_data_plane_firestore_client', lambda: Reference(rows))
    monkeypatch.setattr(source.firestore, 'transactional', lambda fn: fn)
    monkeypatch.setattr(source.history_gate, 'hides', lambda uid, row: rows.history_hidden)
    return rows


@pytest.mark.parametrize(
    'state',
    [
        'visible',
        'row',
        'owner',
        'pending',
        'running',
        'session',
        'card',
        'hold',
        'unavailable',
        'mismatch',
        'deleted',
        'discarded',
        'is_locked',
        'home_hidden',
        'sync_merged_into',
        'recording',
        'pre_pairing_quarantined',
        'sync_processing_hold',
        'v3_audio_erased',
        'v3_audio_purge_pending',
        'pre_pairing_quarantine_hold',
        'deleted_spans',
        'history',
    ],
)
def test_current_source_metadata(rows, state):
    if state in ('row', 'owner'):
        del rows[CARD if state == 'row' else OWNER]
    elif state in ('pending', 'running'):
        rows['account_deletions/owner'] = {'wipe_status': state}
    elif state in ('card', 'session'):
        rows[OWNER + '/deleted_conversations/' + ('card' if state == 'card' else SESSION)] = {}
    elif state == 'hold':
        rows['legal_holds/owner'] = {'active': True, 'issuer': 'admin', 'schema_version': 'legal_hold.v1'}
    elif state == 'unavailable':
        rows.unavailable = True
    elif state == 'mismatch':
        rows[CARD]['external_data'] = {}
    elif state == 'history':
        rows.history_hidden = True
    elif state != 'visible':
        rows[CARD][state] = {'held': True} if state == 'sync_processing_hold' else True
    assert source.allowed('owner', 'card', SESSION) is (state in ('visible', 'hold'))
    assert source.allowed('owner', 'card', SESSION, realtime=True) is (state in ('visible', 'hold', 'recording'))


def test_notification_rechecks_source_after_generation(rows, monkeypatch):
    app = MagicMock(id='app')
    app.filter_proactive_notification_scopes.return_value = []
    notify = MagicMock()
    monkeypatch.setattr(apps, 'send_app_notification', notify)
    monkeypatch.setattr(apps, 'account_deletion_blocks_user_work', lambda *_: False)
    monkeypatch.setattr(apps, 'generated_compute_allowed', lambda *_: True)
    monkeypatch.setattr(apps, '_hit_proactive_notification_rate_limits', lambda *_: False)
    monkeypatch.setattr(apps, '_proactive_daily_cap_reached', lambda *_: False)
    monkeypatch.setattr(apps, 'get_prompt_memories', lambda *_: ('', ''))
    monkeypatch.setattr(apps, 'track_usage', MagicMock())

    def generate(prompt):
        del rows[CARD]
        return SimpleNamespace(content='synthetic response')

    monkeypatch.setattr(apps, 'get_llm', lambda *_: SimpleNamespace(invoke=generate))
    apps._process_proactive_notification(
        'owner', app, {'prompt': 'test'}, source_check=lambda: source.allowed('owner', 'card')
    )
    assert CARD not in rows
    notify.assert_not_called()


def realtime_checks():
    return Counter(
        {
            sample.labels['outcome']: sample.value
            for metric in source._checks.collect()
            for sample in metric.samples
            if sample.name.endswith('_total') and sample.labels['scope'] == 'realtime'
        }
    )


@pytest.mark.parametrize('first', ['no_row', 'no_status', 'read_failed'])
@pytest.mark.parametrize('second', ['ready', 'missing', 'blocked'])
def test_first_live_check_uses_one_fresh_snapshot(rows, monkeypatch, first, second):
    calls = []
    real = source._read_snapshot
    before = realtime_checks()
    original = rows.pop(CARD)
    if first == 'no_status':
        rows[CARD] = {'recording': True}

    def run(*args):
        calls.append(1)
        if len(calls) == 1:
            if first == 'read_failed':
                raise TimeoutError
        else:
            if second == 'ready':
                rows[CARD] = dict(original, status='in_progress', recording=True)
            elif second == 'blocked':
                rows[OWNER + '/deleted_conversations/card'] = {}
        return real(*args)

    monkeypatch.setattr(source, '_read_snapshot', run)
    pause = MagicMock()
    monkeypatch.setattr(source.time, 'sleep', pause)
    assert source.allowed('owner', 'card', SESSION, realtime=True) is (second == 'ready')
    pause.assert_called_once_with(0.05)
    assert len(calls) == 2
    expected = {'ready': 'allowed', 'missing': 'no_status' if first == 'no_status' else 'no_row', 'blocked': 'deleted'}
    assert realtime_checks() - before == Counter([first, expected[second]])


@pytest.mark.parametrize(
    'case,reason', [('marker', 'deleted'), ('hidden', 'hidden'), ('cut', 'hidden'), ('failure', 'read_failed')]
)
def test_live_source_reasons_and_bounded_retry(rows, case, reason):
    before = realtime_checks()
    if case == 'marker':
        del rows[CARD]
        rows[OWNER + '/deleted_conversations/' + SESSION] = {}
    elif case == 'hidden':
        rows[CARD]['home_hidden'] = True
    elif case == 'cut':
        rows[CARD].update(recording=True, status='in_progress', deleted_spans=[{'start': 1, 'end': 2}])
    else:
        rows.unavailable = True
    assert not source.allowed('owner', 'card', SESSION, realtime=True)
    assert realtime_checks() - before == {reason: 2 if case == 'failure' else 1}


@pytest.mark.parametrize('aliases,reads', [(False, 4), (True, 6)])
def test_snapshot_read_count(rows, aliases, reads):
    rows[CARD] = {'status': 'in_progress'}
    if aliases:
        rows[CARD].update(id='alias', external_data={'from_segments_client_session_id': SESSION})
    assert source.allowed('owner', 'card', realtime=True)
    assert len(rows.reads) == len(set(rows.reads)) == reads


@pytest.mark.parametrize('state', ['no_row', 'no_status', 'held', 'quarantine'])
def test_unknown_durable_source_is_retryable(rows, state):
    if state == 'no_row':
        del rows[CARD]
    elif state == 'no_status':
        rows[CARD]['status'] = ' '
    elif state == 'held':
        rows[CARD]['sync_processing_hold'] = {'held': True}
    else:
        rows[CARD]['pre_pairing_quarantine_hold'] = True
    with pytest.raises(source.ConversationMarkersUnavailable):
        source.allowed('owner', 'card', retry_on_error=True)


@pytest.mark.parametrize('state', ['blocked', 'marker', 'malformed', 'clean'])
def test_claimed_source(rows, state):
    rows[CARD]['claims'] = [{'conversation_id': 'first'}, {'conversation_id': 'second'}]
    if state == 'blocked':
        rows[CARD]['send_blocked_spans'] = [{'start': 1, 'end': 2}]
    if state == 'marker':
        rows[OWNER + '/deleted_conversations/second'] = {}
    if state == 'malformed':
        rows[CARD]['claims'].append({})
    assert source.allowed('owner', 'card', realtime=True) is (state == 'clean')


def test_missing_identifier_and_inactive_owner(rows):
    assert not source.allowed('owner', None, realtime=True)
    rows[OWNER]['deleted'] = True
    assert not source.allowed('owner', 'card', realtime=True)


@pytest.mark.parametrize('lineage', ['v3', 'merge', 'earlier', 'sync', 'nested'])
@pytest.mark.parametrize(
    'block',
    ['marker', 'cut', 'pending', 'private', 'e2ee', 'transfer', 'missing', 'untrusted', 'lock', 'cycle', 'none'],
)
def test_backing_sources_for_created_and_summary(rows, lineage, block):
    card = rows[CARD]
    path = OWNER + '/conversations/sound'
    rows[path] = {'status': 'completed', 'recording': lineage in ('v3', 'nested')}
    if lineage in ('v3', 'nested'):
        card.update(v3_derived=True, v3_recording_ids=['sound' if lineage == 'v3' else 'other'])
    elif lineage == 'sync':
        card['sync_merged_from'] = ['sound']
    else:
        card['external_data']['merge_metadata'] = {
            'source_conversation_ids': ['other' if lineage == 'earlier' else 'sound'],
            'earlier_source_ids': ['sound'] if lineage == 'earlier' else [],
        }
    rows[OWNER + '/conversations/other'] = {
        'status': 'completed',
        'sync_merged_from': ['sound'] if lineage == 'nested' else [],
    }
    if block == 'missing':
        del rows[path]
    elif block == 'marker':
        rows[OWNER + '/deleted_conversations/sound'] = {}
    elif block == 'untrusted':
        rows[path]['capture_time_trust'] = 'untrusted'
    else:
        rows[path].update(
            {
                'cut': {'deleted_spans': [{}]},
                'pending': {'send_blocked_spans': [{}]},
                'private': {'data_protection_level': 'private'},
                'e2ee': {'data_protection_level': 'e2ee'},
                'transfer': {'v3_claims_transferred_to': 'other'},
                'lock': {'is_locked': True},
                'cycle': {'sync_merged_from': ['card']},
                'none': {},
            }[block]
        )
    assert source.allowed('owner', 'card') is (block == 'none')
    summary = {'id': 'day', 'conversation_refs': [{'id': 'card'}]}
    rows[OWNER + '/daily_summaries/day'] = summary
    assert source.summary_allowed('owner', summary) is (block == 'none')


@pytest.mark.parametrize(
    'fields',
    [
        {'data_protection_level': 'e2ee'},
        {'data_protection_level': 'private'},
        {'v3_claims_transferred_to': 'another'},
        {'capture_time_trust': 'untrusted'},
        {'v3_derived': True},
        {'sync_merged_from': ['bad/id']},
        {'sync_bridge_pending': {'curated': True}},
    ],
)
def test_direct_source_policy_on_every_attempt(rows, fields):
    rows[CARD].update(fields)
    assert not source.allowed('owner', 'card', realtime=True)
    assert not source.allowed('owner', 'card')


def test_completed_minimum_and_unknown_recap_origin(rows):
    rows[CARD]['home_hidden_reason'] = 'below_word_minimum'
    assert not source.allowed('owner', 'card')
    assert source.allowed('owner', 'card', realtime=True)
    for summary in ({}, None, {'conversation_refs': [{}]}, {'conversation_refs': [{'id': 'card'}, {'id': []}]}):
        assert not source.summary_allowed('owner', summary)


def test_history_read_after_snapshot(rows, monkeypatch):
    from database._client import in_transaction_body

    calls = []
    monkeypatch.setattr(source.history_gate, 'hides', lambda *_: calls.append(in_transaction_body()) or False)
    assert source.allowed('owner', 'card')
    assert calls == [False]


def test_pairing_evaluated_with_owner_snapshot(rows, monkeypatch):
    from datetime import datetime, timedelta, timezone

    started = datetime(2026, 1, 2, tzinfo=timezone.utc)
    rows[CARD].update(capture_time_trust='untrusted', started_at=started, finished_at=started + timedelta(seconds=60))
    external_read = MagicMock(side_effect=AssertionError)
    monkeypatch.setattr(source.pre_pairing_quarantine, 'resolve_pairing_anchor', external_read)
    rows[OWNER]['first_device_paired_at'] = started - timedelta(days=1)
    assert source.allowed('owner', 'card', realtime=True)
    rows[OWNER]['first_device_paired_at'] = started + timedelta(days=1)
    assert not source.allowed('owner', 'card', realtime=True)
    external_read.assert_not_called()


def test_folded_source_only_valid_for_its_own_survivor(rows):
    rows[CARD]['sync_merged_from'] = ['donor']
    donor = OWNER + '/conversations/donor'
    rows[donor] = {'status': 'completed', 'deleted': True, 'discarded': True, 'sync_merged_into': 'card'}
    assert source.allowed('owner', 'card')
    assert not source.allowed('owner', 'donor')
    rows[donor]['sync_merged_into'] = 'different'
    assert not source.allowed('owner', 'card')
    rows[donor]['sync_merged_into'] = 'card'
    rows[OWNER + '/deleted_conversations/donor'] = {}
    assert not source.allowed('owner', 'card')


def test_source_version_is_scoped_to_one_attempt_series(rows):
    from datetime import datetime, timezone, timedelta

    rows.revision = datetime.now(timezone.utc)
    versions = {}
    assert source.allowed('owner', 'card', versions=versions)
    assert source.allowed('owner', 'card', versions=versions)
    rows.revision += timedelta(microseconds=1)
    assert not source.allowed('owner', 'card', versions=versions)
    assert source.allowed('owner', 'card', versions={})
    rows[CARD]['owner_uid'] = 'other'
    assert not source.allowed('owner', 'card')


@pytest.mark.parametrize(
    'change',
    [
        {},
        {'kind': 'other'},
        {'uid': 'other'},
        {'merge_target_id': 'other'},
        {'conversation_ids': ['other']},
        {'status': 'failed'},
    ],
)
def test_bound_merge_job(rows, change):
    rows[CARD].update(
        merge_target_job_id='job', external_data={'merge_metadata': {'source_conversation_ids': ['donor']}}
    )
    rows['conversation_finalization_jobs/job'] = {
        'kind': 'conversation_merge',
        'status': 'completed',
        'uid': 'owner',
        'merge_target_id': 'card',
        'conversation_ids': ['donor'],
        **change,
    }
    assert source.allowed('owner', 'card') is (not change)
    rows[OWNER + '/deleted_conversations/donor'] = {}
    assert not source.allowed('owner', 'card')
