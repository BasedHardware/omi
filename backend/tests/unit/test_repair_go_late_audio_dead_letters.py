"""Operator repair of recordings dead-lettered although Go held their words (SCA-10783)."""

import json
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from google.api_core.exceptions import Aborted
from google.cloud import firestore

from config import listen_reconnect
from database import processing_attention
from database.batch_pipeline_privacy import privacy_owner_key
from database.go_conversation_purge import GO_SESSION_BINDING
from scripts import repair_go_late_audio_dead_letters as repair
from tests.unit.fixtures.strict_firestore_transaction import StrictFirestore
from utils.conversations.v3 import policy

NOW = datetime.now(timezone.utc)
RECAP_END = NOW - timedelta(days=1)
JOB = ('conversation_finalization_jobs', 'job')
ROW = ('users', 'u', 'conversations', 'rec')
CARD = ('users', 'u', 'conversations', 'card')
USER = ('users', 'u')
OTHER = ('users', 'u', 'conversations', 'rec2')
PROOF = {('u', 'rec'): ('bss', 3)}


def words(count):
    return [{'id': 's', 'text': ' '.join(['word'] * count), 'start': 0.0, 'end': 9.0, 'speaker': 'SPEAKER_00'}]


def job(**change):
    return {
        'uid': 'u',
        'conversation_id': 'rec',
        'status': 'dead_letter',
        'last_failure_code': 'processing_failed',
        'finalization_revision': 1,
        **change,
    }


def recording(**change):
    return {
        'recording': True,
        GO_SESSION_BINDING: 'bss',
        'sync_batch_session_revision': 3,
        'record_lane_owner': 'batch_live_v1',
        'server_batch_only': True,
        'server_batch_audio_received': False,
        'record_audio_closed': True,
        listen_reconnect.FIELD: {'version': 1, 'phase': 'ended'},
        'has_content': True,
        'private_cloud_sync_enabled': True,
        'status': 'completed',
        'finalization_status': 'dead_letter',
        'finalization_job_id': 'job',
        'finalization_revision': 1,
        'summary_retryable': True,
        'transcript_segments': words(200),
        'claims': [{'conversation_id': 'card', 'start': 0, 'end': 9}],
        **change,
    }


def card(**change):
    return {
        'id': 'card',
        'v3_derived': True,
        'v3_recording_ids': ['rec'],
        'v3_process_failed': True,
        'v3_process_failure_reason': 'transcription',
        'v3_process_pending': False,
        'v3_process_attempts': 2,
        'tile_state': 'failed',
        'status': 'completed',
        'summary_retryable': True,
        'started_at': NOW - timedelta(days=5),
        'finished_at': NOW - timedelta(days=4),
        'transcript_segments': words(200),
        'structured': {'title': 'Lunch', 'overview': ''},
        'user_title': 'Mine',
        **change,
    }


class Store(StrictFirestore):
    def transaction(self, max_attempts=None, read_only=False):
        return super().transaction(max_attempts)


def store(job_row=None, row=None, card_row=None, **rows):
    row = row or recording()
    item = processing_attention.item_id('rec', row)
    return Store(
        {
            JOB: job_row or job(),
            ROW: row,
            CARD: card_row or card(),
            USER: {
                'data_protection_level': 'enhanced',
                'private_cloud_sync_enabled': True,
                'daily_summary_enabled': True,
                'signup_platform_at': NOW - timedelta(days=90),
            },
            ('users', 'u', 'processing_attention_items', item): {'active': True, 'conversation_id': 'rec'},
            **{tuple(path.split('/')): value for path, value in rows.items()},
        },
        require_begun=True,
    )


def snapshot(client):
    result = client.document('/'.join(JOB)).get()
    result.reference = client.document('/'.join(JOB))
    return result


class Settings:
    """The owner's stored settings. The default is no webhook, no app and a last recap that ended yesterday."""

    def __init__(self):
        self.webhook, self.enabled, self.apps, self.jobs = '', [], [], 1
        self.recap = {'window_end': RECAP_END.isoformat()}

    def read(self, name):
        value = getattr(self, name)
        if isinstance(value, Exception):
            raise value
        return value

    def redis(self):
        return SimpleNamespace(
            user_webhook_status_db=lambda uid, kind: kind == 'memory_created' and bool(self.read('webhook')),
            get_user_webhook_db=lambda uid, kind: self.read('webhook'),
            get_enabled_apps=lambda uid: self.read('enabled'),
        )


@pytest.fixture(autouse=True)
def settings(monkeypatch):
    stored = Settings()
    monkeypatch.setattr(repair, 'dead_letters', lambda client, *_: iter([snapshot(client)] * stored.jobs))
    monkeypatch.setattr(repair, 'redis_db', stored.redis())
    monkeypatch.setattr(repair, 'get_available_apps', lambda uid: stored.read('apps'))
    monkeypatch.setattr(repair.recap_window, 'previous_recap', lambda uid, date: stored.read('recap'))
    decode = repair.decode_row

    def with_identity(uid, stored):  # The fixture's transactional snapshot has no reference or version.
        stored.id, stored.update_time = 'card', NOW
        return decode(uid, stored)

    monkeypatch.setattr(repair, 'decode_row', with_identity)
    return stored


def go(client, apply=True, **kwargs):
    options = {'since': None, 'until': None, 'limit': 10, 'max_usd': 1.0, 'proof': PROOF, **kwargs}
    return repair.run(client, apply=apply, **options)


def test_repair_writes_only_the_failure_fields():
    client = store()
    before = {path: dict(value) for path, value in client.rows.items()}
    report = go(client)
    assert report['recordings'] == {'repaired': 1} and report['people'] == 1
    changed = {
        path: {key for key in value if before[path].get(key, '-') != value[key]} for path, value in client.rows.items()
    }
    assert changed[JOB] == set()
    assert changed[ROW] == {'finalization_status', 'summary_retryable'}
    assert client.rows[ROW]['finalization_status'] == 'completed'
    assert not policy.transcription_failed(client.rows[ROW])
    assert changed[CARD] == {
        'v3_process_failed',
        'v3_process_failure_reason',
        'v3_process_pending',
        'v3_process_attempts',
        'v3_process_retry_after',
        'tile_state',
        'summary_retryable',
    }
    assert client.rows[CARD]['v3_process_pending'] is True and client.rows[CARD]['tile_state'] == 'writing'
    item = next(value for path, value in client.rows.items() if 'processing_attention_items' in path)
    assert item['active'] is False and item['resolved_at']
    after = {path: dict(value) for path, value in client.rows.items()}
    assert go(client)['recordings'] == {'skipped_already_repaired': 1}
    assert client.rows == after


def test_dry_run_writes_nothing():
    client = store()
    before = json.dumps({'/'.join(k): v for k, v in client.rows.items()}, default=str)
    report = go(client, apply=False)
    assert json.dumps({'/'.join(k): v for k, v in client.rows.items()}, default=str) == before
    assert report['recordings'] == {'would_repair': 1}
    assert not any(value in json.dumps(report) for value in ('"u"', 'rec"', 'Lunch', 'Mine', 'bss'))


@pytest.mark.parametrize(
    'change, reason',
    [
        ({'deleted': True}, 'deleted'),
        ({'discarded': True}, 'discarded'),
        ({'sync_merged_into': 'x'}, 'merged'),
        ({'is_locked': True}, 'locked'),
        ({'data_protection_level': 'private'}, 'private'),
        ({'finalization_job_id': 'newer'}, 'other_job'),
        ({'finalization_revision': 2}, 'other_job'),
        ({GO_SESSION_BINDING: None}, 'other_shape'),
        ({listen_reconnect.FIELD: None}, 'other_shape'),
        ({'server_batch_audio_received': True}, 'other_shape'),
        ({'record_upload_failed': True}, 'other_shape'),
        ({'record_audio_closed': False}, 'other_shape'),
        ({'has_content': False}, 'other_shape'),
        ({'status': 'processing'}, 'not_completed'),
        ({'v3_pending': True}, 'words_landing'),
        ({'sync_batch_session_revision': 4}, 'go_not_done'),
    ],
)
def test_other_recordings_are_left(change, reason):
    client = store(row=recording(**change))
    before = {path: dict(value) for path, value in client.rows.items()}
    assert go(client)['recordings'] == {'skipped_' + reason: 1}
    assert client.rows == before


PRIVACY = 'batch_pipeline_privacy/' + privacy_owner_key('u')


@pytest.mark.parametrize(
    'path, value, reason',
    [
        ('account_deletions/u', {'wipe_status': 'pending'}, 'account_deleted'),
        ('users/u', {'migration_status': {'target_level': 'standard'}}, 'data_protection_changed'),
        ('users/u', {'data_protection_level': 'private'}, 'data_protection_changed'),
        ('users/u', {'private_cloud_sync_enabled': False}, 'recording_privacy_changed'),
        (PRIVACY, {'blocked': True}, 'privacy_generation_changed'),
        (PRIVACY, {'purging': True}, 'privacy_generation_changed'),
        ('users/u/deleted_conversations/rec', {}, 'conversation_deleted'),
        ('legal_holds/u', {'active': True}, 'legal_hold'),
    ],
)
def test_account_and_deletion_fences(monkeypatch, path, value, reason):
    monkeypatch.setattr(repair.legal_holds, 'validate_legal_hold_snapshot', lambda hold: hold.to_dict())
    client = store()
    client.rows[tuple(path.split('/'))] = value
    before = {key: dict(row) for key, row in client.rows.items()}
    assert go(client)['recordings'] == {'skipped_' + reason: 1}
    assert client.rows == before


def test_missing_account_is_refused():
    client = store()
    del client.rows[USER]
    assert go(client)['recordings'] == {'skipped_account_missing': 1}


@pytest.mark.parametrize(
    'row, card_row, count',
    [
        ({'claims': []}, {}, 'no_cards_on_v3'),
        ({'claims': None}, {}, 'no_cards_on_v3'),
        ({'recording': None, 'claims': None}, {}, 'no_cards_not_on_v3'),
        ({}, {'v3_process_failed': False}, 'no_cards_on_v3'),
        ({}, {'v3_process_failure_reason': 'outline'}, 'no_cards_on_v3'),
        ({}, {'v3_derived': False}, 'no_cards_on_v3'),
        ({}, {'deleted': True}, 'no_cards_on_v3'),
    ],
)
def test_recording_without_a_card_to_release_keeps_its_failure(row, card_row, count):
    client = store(row=recording(**row), card_row=card(**card_row))
    before = {path: dict(value) for path, value in client.rows.items()}
    report = go(client)
    assert report['recordings'] == {'skipped_no_cards': 1} and report[count] == 1 and report['people'] == 0
    assert client.rows == before


def test_deleted_card_is_left_while_its_sibling_is_released():
    claims = [{'conversation_id': cid, 'start': 0, 'end': 9} for cid in ('card', 'gone')]
    client = store(row=recording(claims=claims))
    gone = ('users', 'u', 'conversations', 'gone')
    client.rows[gone] = card(id='gone')
    before = dict(client.rows[gone])
    client.rows[('users', 'u', 'deleted_conversations', 'gone')] = {}
    report = go(client)
    assert report['recordings'] == {'repaired': 1} and report['cards_left_deleted'] == 1
    assert client.rows[gone] == before
    assert client.rows[CARD]['v3_process_pending'] is True


@pytest.mark.parametrize('change', [{'last_failure_code': 'other'}, {'status': 'completed'}])
def test_other_jobs_are_left(change):
    assert go(store(job_row=job(**change)))['recordings'] == {'skipped_job_changed': 1}


@pytest.mark.parametrize(
    'change, reason',
    [
        ({'discarded': True}, 'discarded'),
        ({'is_locked': True}, 'locked'),
        ({'sync_merged_into': 'x'}, 'merged'),
        ({'data_protection_level': 'private'}, 'private'),
        ({'backfilled': True}, 'historical'),
    ],
)
def test_protected_cards_are_left(change, reason):
    client = store(card_row=card(**change))
    before = dict(client.rows[CARD])
    report = go(client)
    assert report['recordings'] == {'skipped_no_cards': 1} and report['cards_left_' + reason] == 1
    assert client.rows[CARD] == before


def test_card_whose_other_recording_cannot_be_repaired_changes_nothing():
    client = store(card_row=card(v3_recording_ids=['rec', 'rec2']))
    client.rows[OTHER] = recording(record_upload_failed=True)
    before = {path: dict(value) for path, value in client.rows.items()}
    assert go(client)['recordings'] == {'skipped_no_cards': 1}
    assert client.rows == before


def test_card_waits_for_its_other_failed_recording():
    client = store(card_row=card(v3_recording_ids=['rec', 'rec2']))
    client.rows[OTHER] = recording()
    report = go(client)
    assert report['recordings'] == {'repaired': 1} and report['cards_left_other_recording_failed'] == 1
    assert client.rows[ROW]['finalization_status'] == 'completed'
    assert client.rows[CARD]['v3_process_failed'] is True
    client.rows[OTHER]['finalization_status'] = 'completed'
    client.rows[ROW]['finalization_status'] = 'dead_letter'
    go(client)
    assert client.rows[CARD]['v3_process_pending'] is True


def test_written_card_owes_no_pass():
    client = store(card_row=card(v3_notes_written=True, finished_at=NOW))
    go(client)
    assert client.rows[CARD]['tile_state'] == 'done' and client.rows[CARD]['v3_process_pending'] is False


@pytest.mark.parametrize(
    'change, expected',
    [
        ({}, {'cards_on_home': 1, 'cards_full_notes_to_write': 1, 'home_cards_failed_to_notes': 1}),
        (
            {'transcript_segments': words(60), 'home_hidden': True, 'home_hidden_reason': 'below_word_minimum'},
            {'cards_hidden': 1, 'cards_short_task_call': 1, 'cards_full_notes_to_write': 0},
        ),
        ({'transcript_segments': words(5)}, {'cards_finished_without_model': 1}),
        ({'v3_notes_written': True}, {'cards_notes_already_written': 1, 'cards_full_notes_to_write': 0}),
    ],
)
def test_dry_run_forecast(change, expected):
    report = go(store(card_row=card(**change)), apply=False)
    assert {key: report.get(key, 0) for key in expected} == expected
    assert report['cards_appearing_on_home'] == report['cards_leaving_home'] == 0
    # A pass without a model can still fail, and the automatic retry then writes full notes.
    assert bool(report['estimated_usd']) == ('v3_notes_written' not in change)
    assert report['outside_messages'] == dict.fromkeys(repair.OUTSIDE, 0)


def test_limit_and_stop_file(tmp_path, settings):
    client = store()
    settings.jobs = 3
    assert go(client, apply=False, limit=1)['stopped_by'] == 'limit'
    stop = tmp_path / 'stop'
    stop.touch()
    report = go(client, stop_file=str(stop))
    assert report['stopped_by'] == 'stop_file' and report['recordings'] == {}


def test_log_undoes_only_untouched_documents(tmp_path):
    client = store()
    original = {path: dict(value) for path, value in client.rows.items()}
    path = tmp_path / 'writes.jsonl'
    with repair.open_log(path) as log:
        go(client, record=repair.recorder(log))
    assert path.stat().st_mode & 0o777 == 0o600
    client.rows[CARD]['v3_process_attempts'] = 1  # The notes pass has begun.
    working = dict(client.rows[CARD])
    lines = path.read_text().splitlines()
    assert repair.undo(client, lines, apply=False)['documents_logged'] == 3
    report = repair.undo(client, lines, apply=True)
    assert (report['documents_restored'], report['documents_left']) == (2, 1)
    assert client.rows[ROW] == original[ROW] and client.rows[CARD] == working
    item = next(value for key, value in client.rows.items() if 'processing_attention_items' in key)
    assert item['active'] is True and item['resolved_at'] is firestore.DELETE_FIELD
    with pytest.raises(FileExistsError):
        repair.open_log(path)
    (tmp_path / '.git').mkdir()
    with pytest.raises(ValueError):
        repair.open_log(tmp_path / 'other.jsonl')


@pytest.mark.parametrize('how', ['tombstone', 'deleted', 'discarded', 'erased'])
@pytest.mark.parametrize('gone', [ROW, CARD])
def test_undo_leaves_a_conversation_deleted_since_and_its_attention_item(monkeypatch, tmp_path, gone, how):
    client, epochs, path = store(), [], tmp_path / 'writes.jsonl'
    original = {key: dict(value) for key, value in client.rows.items()}
    with repair.open_log(path) as log:
        go(client, record=repair.recorder(log))
    if how == 'tombstone':
        client.rows[('users', 'u', 'deleted_conversations', gone[-1])] = {}
    elif how == 'erased':
        del client.rows[gone]
    else:
        client.rows[gone][how] = True
    before = {key: dict(value) for key, value in client.rows.items()}
    bump = repair.bump_conversation_epochs
    monkeypatch.setattr(
        repair, 'bump_conversation_epochs', lambda uid, ids, **k: epochs.append(list(ids)) or bump(uid, ids, **k)
    )
    report = repair.undo(client, path.read_text().splitlines(), apply=True)
    assert epochs == [['card', 'rec']]
    assert client.rows.get(gone) == before.get(gone)
    item = next(key for key in client.rows if 'processing_attention_items' in key)
    assert client.rows[item] == before[item] and client.rows[item]['active'] is False
    other = CARD if gone == ROW else ROW
    if how in {'tombstone', 'deleted'}:  # The batch lane's own fence refuses the whole entry.
        assert client.rows == before and report['documents_left'] == 3
    else:
        assert client.rows[other].items() >= original[other].items()
        assert (report['documents_restored'], report['documents_left']) == (1, 2)


@pytest.mark.parametrize('how', ['tombstone', 'deleted', 'erased'])
@pytest.mark.parametrize('gone', [ROW, CARD])
def test_undo_refuses_a_delete_that_lands_between_its_read_and_its_write(monkeypatch, tmp_path, gone, how):
    client, path = store(), tmp_path / 'writes.jsonl'
    with repair.open_log(path) as log:
        go(client, record=repair.recorder(log))
    begin, before, commits, loose = client.transaction, {}, [], []

    def delete():
        if how == 'tombstone':
            client.rows[('users', 'u', 'deleted_conversations', gone[-1])] = {}
        elif how == 'erased':
            del client.rows[gone]
        else:
            client.rows[gone]['deleted'] = True

    def raced(*args, **kwargs):
        stored = {key: dict(value) for key, value in client.rows.items()}
        transaction = begin(*args, **kwargs)
        commit = transaction._commit

        def conflict():
            commits.append(1)
            if len(commits) == 1:  # Firestore drops the writes: a document this transaction read has changed.
                client.rows.clear()
                client.rows.update(stored)
                delete()
                before.update({key: dict(value) for key, value in client.rows.items()})
                transaction.has_written = False
                raise Aborted('contention')
            commit()

        transaction._commit, transaction._max_attempts = conflict, 5  # As in the client.
        return transaction

    get = type(client.document('a/b')).get

    def seen(ref, transaction=None, **kwargs):
        if transaction is None:
            loose.append(ref.path)
        return get(ref, transaction, **kwargs)

    monkeypatch.setattr(client, 'transaction', raced)
    monkeypatch.setattr(type(client.document('a/b')), 'get', seen)
    repair.undo(client, path.read_text().splitlines(), apply=True)
    assert len(commits) == 2 and loose == []  # Firestore only notices a change to what the transaction read.
    assert client.rows.get(gone) == before.get(gone)
    item = next(key for key in client.rows if 'processing_attention_items' in key)
    assert client.rows[item] == before[item]


def test_log_line_precedes_the_write():
    client = store()

    def fail(uid, changes):
        raise OSError

    assert go(client, record=fail)['recordings'] == {'error_OSError': 1}
    assert client.rows[ROW]['finalization_status'] == 'dead_letter'


def test_query_is_the_indexed_one_oldest_first(monkeypatch):
    monkeypatch.undo()
    calls = []

    class Query:
        def where(self, filter):
            calls.append((filter.field_path, filter.op_string, filter.value))
            return self

        def order_by(self, field):
            calls.append(field)
            return self

        def limit(self, count):
            return self

        def stream(self):
            return iter(())

    client = SimpleNamespace(collection=lambda name: Query())
    assert list(repair.dead_letters(client, 1, 2)) == []
    assert calls == [
        ('status', '==', 'dead_letter'),
        ('last_failure_code', '==', 'processing_failed'),
        ('terminal_at', '>=', 1),
        ('terminal_at', '<=', 2),
        'terminal_at',
    ]


def test_apply_needs_proof_log_and_stop_file(tmp_path):
    with pytest.raises(SystemExit):
        repair.main(['--since', '2026-12-23T06:00:00Z', '--limit', '1', '--apply'])
    proof = tmp_path / 'done.csv'
    proof.write_text('u,rec,bss,3\n')
    assert repair.read_proof(proof) == PROOF


def test_go_list_is_named_when_missing_and_needed_to_write():
    client = store()
    assert go(client, apply=False)['go_done'] == 'checked'
    assert go(client, apply=False, proof=None)['go_done'].startswith('NOT CHECKED')
    with pytest.raises(ValueError):
        go(client, proof=None)
    assert client.rows[ROW]['finalization_status'] == 'dead_letter'
    with pytest.raises(SystemExit):
        repair.main(['--since', '2026-12-23T06:00:00Z', '--limit', '1', '--apply', '--log', 'l', '--stop-file', 's'])


def left(client, *reasons, recent=0):
    """The dry run and the repair both leave the recording whole, for exactly these reasons."""
    before = {path: dict(value) for path, value in client.rows.items()}
    for apply in (False, True):
        report = go(client, apply=apply, record=lambda uid, changes: pytest.fail('a write was planned'))
        assert report['recordings'] == {'skipped_outside_message': 1} and report['people'] == 0
        counted = {key for key, value in report.items() if key.startswith('left_') and value}
        assert counted == {'left_' + reason for reason in reasons} | ({'left_only_too_recent'} if recent else set())
        assert report['estimated_usd'] == 0 and not any(report['outside_messages'].values())
    assert client.rows == before


def app(**change):
    fields = {'enabled': True, 'url': 'https://example.com', 'created': True, **change}
    return SimpleNamespace(
        enabled=fields['enabled'],
        triggers_on_conversation_creation=lambda: fields['created'],
        external_integration=SimpleNamespace(webhook_url=fields['url']),
    )


def test_developer_webhook_leaves_the_recording(settings):
    settings.webhook = 'https://example.com'
    left(store(), 'developer_webhook')


def test_app_integration_leaves_the_recording(settings):
    settings.enabled, settings.apps = ['app'], [app()]
    left(store(), 'app_integration')
    left(store(card_row=card(v3_notes_written=True)), 'app_integration')  # Clearing its failure makes it eligible.
    settings.apps = [app(enabled=False), app(url=''), app(created=False)]
    assert go(store())['recordings'] == {'repaired': 1}


RECENT = {'started_at': NOW - timedelta(days=2, hours=2), 'finished_at': NOW - timedelta(days=2)}


def test_recent_tasks_leave_the_recording_and_are_counted_for_a_later_run(settings):
    left(store(card_row=card(**RECENT)), 'task_reminder', recent=1)
    left(store(card_row=card(capture_time_trust='untrusted')), 'task_reminder', recent=1)
    client = store(card_row=card(**RECENT))
    client.rows[USER]['default_task_integration'] = 'todoist'
    left(client, 'task_reminder', 'task_export', recent=1)
    settings.webhook = 'https://example.com'
    left(store(card_row=card(**RECENT)), 'task_reminder', 'developer_webhook')  # A later run would not take it either.


@pytest.mark.parametrize(
    'name', ['ACTION_ITEM_CREATION_AGE_GUARD_ENABLED', 'ACTION_ITEM_AUTO_EXPORT_AGE_GUARD_ENABLED']
)
def test_old_tasks_are_quiet_only_while_the_age_rules_are_on(monkeypatch, name):
    monkeypatch.setenv(name, 'false')
    left(store(), 'task_reminder', recent=1)


@pytest.mark.parametrize('recap', [None, {'window_end': (NOW - timedelta(days=6)).isoformat()}, 'carried'])
def test_a_card_the_next_recap_reads_leaves_the_recording(settings, recap):
    change = {}
    if recap is None:
        change = {'started_at': NOW - timedelta(days=1, hours=20), 'recorded_end': NOW - timedelta(days=4)}
    if recap == 'carried':
        recap = {'window_end': RECAP_END.isoformat(), 'carry_conversation_ids': ['card']}
    settings.recap = recap
    left(store(card_row=card(**change)), 'daily_recap', recent=1)
    client = store(card_row=card(**change))
    client.rows[USER]['daily_summary_enabled'] = False
    assert go(client)['recordings'] == {'repaired': 1}


def test_a_new_owners_summary_push_leaves_the_recording():
    client = store()
    client.rows[USER]['signup_platform_at'] = NOW - timedelta(days=27)
    left(client, 'summary_ready_push')


def test_desktop_suggestions_and_a_first_open_leave_the_recording():
    left(store(card_row=card(source='desktop')), 'desktop_suggestion')
    left(store(card_row=card(v3_unopened=True)), 'first_open')


@pytest.mark.parametrize('name', ['webhook', 'enabled', 'apps', 'recap', 'an empty catalog'])
def test_an_unreadable_setting_leaves_the_recording(settings, name):
    settings.enabled = ['app'] if 'ap' in name or 'catalog' in name else []  # A failed catalog read can look empty.
    if name != 'an empty catalog':
        settings.apps = [app(created=False)]
        setattr(settings, name, ConnectionError())
    left(store(), 'settings_unreadable')


def test_one_card_that_could_send_leaves_its_quiet_sibling_too():
    client = store(row=recording(claims=[{'conversation_id': cid, 'start': 0, 'end': 9} for cid in ('card', 'new')]))
    client.rows[('users', 'u', 'conversations', 'new')] = card(id='new', **RECENT)
    left(client, 'task_reminder', recent=1)


def test_a_card_that_waits_for_another_recording_is_asked_about_too():
    client = store(card_row=card(v3_recording_ids=['rec', 'rec2'], **RECENT))
    client.rows[OTHER] = recording()
    left(client, 'task_reminder', recent=1)


def test_the_cost_limit_stops_before_the_recording_that_would_pass_it(settings):
    client = store()
    one = go(client, apply=False)['estimated_usd']
    assert one > 0
    settings.jobs = 3
    report = go(client, apply=False, max_usd=2.5 * one)
    assert report['recordings'] == {'would_repair': 2} and report['stopped_by'] == 'max_usd'
    before = {path: dict(value) for path, value in client.rows.items()}
    report = go(client, max_usd=0.9 * one)
    assert report['recordings'] == {} and report['stopped_by'] == 'max_usd' and client.rows == before
    client.rows[CARD].update(RECENT)  # A recording that is left costs nothing, so it does not end the run.
    report = go(client, max_usd=0.9 * one)
    assert report['recordings'] == {'skipped_outside_message': 3} and report['stopped_by'] is None


def test_the_cost_covers_two_passes_and_a_full_automatic_retry():
    def tenths(count):
        client = store(card_row=card(transcript_segments=words(count)))
        return round(go(client, apply=False)['estimated_usd'] * 1e4)

    notes = lambda count: repair.full_notes_usd(count) * 1e4
    short = repair.backfill.SHORT_TASKS_TOKENS
    short_call = repair.tokens_usd(short['in'] + 60 * repair.backfill.TOKENS_PER_WORD, short['out']) * 1e4
    assert tenths(200) == round(3 * notes(200))
    assert tenths(60) == round(2 * short_call + notes(60))
    assert tenths(5) == round(notes(5))


@pytest.mark.parametrize(
    'answer, outcome',
    [
        (ConnectionError(), 'error_ConnectionError'),
        # The client re-sent a commit that had landed, was told Aborted, and ran the transaction again.
        (Aborted('the transaction is no longer valid'), 'skipped_already_repaired'),
    ],
)
def test_a_commit_without_an_answer_ends_the_run_and_a_rerun_is_safe(settings, monkeypatch, answer, outcome):
    client = store()
    one = go(client, apply=False)['estimated_usd']
    settings.jobs = 3
    begin, answers = client.transaction, [answer]

    def lost(*args, **kwargs):
        transaction = begin(*args, **kwargs)
        commit = transaction._commit

        def committed_unheard():
            commit()
            transaction.has_written = False
            if answers:
                raise answers.pop()

        transaction._commit, transaction._max_attempts = committed_unheard, 5  # As in the client.
        return transaction

    monkeypatch.setattr(client, 'transaction', lost)
    lines = []
    report = go(client, limit=2, record=lambda *line: lines.append(line))
    assert client.rows[ROW]['finalization_status'] == 'completed' and len(lines) == 1
    assert report['recordings'] == {outcome: 1}
    assert report['stopped_by'] == 'unknown_outcome' and report['estimated_usd'] == one
    after = {path: dict(value) for path, value in client.rows.items()}
    report = go(client, record=lambda *line: lines.append(line))
    assert report['recordings'] == {'skipped_already_repaired': 3} and report['stopped_by'] is None
    assert client.rows == after and len(lines) == 1 and report['estimated_usd'] == 0


def test_a_failed_check_after_the_commit_ends_the_run(settings, monkeypatch):
    client = store()
    settings.jobs = 3
    check, asked = repair.outside, []

    def fails_after_the_commit(*args):
        asked.append(args)
        if len(asked) == 2:
            raise ConnectionError
        return check(*args)

    monkeypatch.setattr(repair, 'outside', fails_after_the_commit)
    report = go(client, limit=2)
    assert client.rows[ROW]['finalization_status'] == 'completed' and len(asked) == 2
    assert report['recordings'] == {'error_ConnectionError': 1} and report['stopped_by'] == 'unknown_outcome'


def test_an_error_before_the_log_line_does_not_end_the_run(settings, monkeypatch):
    settings.jobs = 2
    monkeypatch.setattr(repair, 'outside', lambda *args: (_ for _ in ()).throw(ConnectionError()))
    report = go(store())
    assert report['recordings'] == {'error_ConnectionError': 2} and report['stopped_by'] is None


def test_a_message_that_became_possible_after_the_commit_stops_the_run(settings):
    client = store()
    settings.jobs = 3
    turned_on = lambda uid, changes: setattr(settings, 'webhook', 'https://example.com')
    report = go(client, record=turned_on)  # Just before the commit.
    assert report['recordings'] == {'repaired': 1} and report['stopped_by'] == 'outside_message'
    assert report['outside_messages']['developer_webhook'] == 1


@pytest.mark.parametrize('amount', [None, '0', '-1', 'inf', 'nan'])
def test_apply_needs_a_cost_limit(amount):
    args = ['--since', '2026-12-23T06:00:00Z', '--limit', '1', '--apply', '--log', 'l', '--stop-file', 's']
    with pytest.raises(SystemExit):
        repair.main([*args, '--go-done', 'g', *([] if amount is None else ['--max-usd', amount])])
    with pytest.raises(ValueError):
        go(store(), max_usd=None)
