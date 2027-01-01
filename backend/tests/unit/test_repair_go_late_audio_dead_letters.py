"""Operator repair of recordings dead-lettered although Go held their words (SCA-10783)."""

import json
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import Mock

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


@pytest.fixture(autouse=True)
def settings(monkeypatch):
    stored = SimpleNamespace(jobs=1, enqueue=Mock(return_value=True), tasks=Mock())
    for key in ('PROJECT', 'LOCATION', 'INVOKER_SA', 'OIDC_AUDIENCE'):
        monkeypatch.setenv('SYNC_TASKS_' + key, 'configured')
    monkeypatch.setenv('CONVERSATIONS_V3_TASKS_URL', 'https://example.test')
    monkeypatch.setenv('CONVERSATIONS_V3_TASKS_QUEUE', 'test')
    stored.tasks.return_value.get_queue.return_value.state = repair.cloud_tasks.tasks_v2.Queue.State.RUNNING
    monkeypatch.setattr(repair.cloud_tasks, '_get_tasks_client', stored.tasks)
    monkeypatch.setattr(repair.triggers, 'enqueue_summary', stored.enqueue)
    monkeypatch.setattr(repair, 'dead_letters', lambda client, *_: iter([snapshot(client)] * stored.jobs))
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
        'v3_quiet_repair',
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


def test_dry_run_writes_nothing(settings):
    client = store()
    before = json.dumps({'/'.join(k): v for k, v in client.rows.items()}, default=str)
    report = go(client, apply=False)
    settings.tasks.assert_not_called()
    settings.enqueue.assert_not_called()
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


DELETED = {
    'conversation_id': 'gone',
    'start': NOW - timedelta(days=4, hours=2),
    'end': NOW - timedelta(days=4, hours=1),
}


@pytest.mark.parametrize('source', ['rec', 'rec2'])
@pytest.mark.parametrize('field', ['deleted_spans', 'send_blocked_spans'])
@pytest.mark.parametrize('span', [DELETED, {**DELETED, 'end': None}])
def test_card_with_a_deleted_part_inside_it_is_left(source, field, span):
    client = store(card_row=card(v3_recording_ids=['rec', 'rec2']))
    client.rows[OTHER] = recording(finalization_status='completed')
    client.rows[('users', 'u', 'conversations', source)][field] = [span]
    before = {path: dict(value) for path, value in client.rows.items()}
    report = go(client)
    assert report['recordings'] == {'skipped_no_cards': 1} and report['cards_left_deleted_part'] == 1
    assert client.rows == before


def test_sibling_of_a_card_with_a_deleted_part_is_released():
    claims = [{'conversation_id': cid, 'start': 0, 'end': 9} for cid in ('card', 'cut')]
    client = store(row=recording(claims=claims, deleted_spans=[DELETED]))
    cut = ('users', 'u', 'conversations', 'cut')
    client.rows[cut] = card(id='cut')
    before = dict(client.rows[cut])
    # Touching the deleted part is not overlapping it.
    client.rows[CARD]['started_at'] = DELETED['end']
    report = go(client)
    assert report['recordings'] == {'repaired': 1} and report['cards_left_deleted_part'] == 1
    assert client.rows[cut] == before
    assert client.rows[CARD]['v3_process_pending'] is True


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


def test_written_card_owes_no_pass(settings):
    client = store(card_row=card(v3_notes_written=True, summary_covers_through=NOW))
    go(client)
    settings.enqueue.assert_not_called()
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
        (
            {'v3_notes_written': True, 'summary_covers_through': NOW},
            {'cards_notes_already_written': 1, 'cards_full_notes_to_write': 0},
        ),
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


RECENT = {'started_at': NOW - timedelta(days=2, hours=2), 'finished_at': NOW - timedelta(days=2)}


def test_recent_tasks_leave_the_recording_and_are_counted_for_a_later_run(settings):
    left(store(card_row=card(**RECENT)), 'too_recent', recent=1)
    left(store(card_row=card(capture_time_trust='untrusted')), 'unknown_time')
    left(store(card_row=card(started_at=None, finished_at=None)), 'unknown_time')


def test_retry_wins_and_age_is_rechecked_at_write():
    client = store()
    assert go(client, apply=False)['cards_to_finish'] == 1
    client.rows[CARD].update(RECENT)
    left(client, 'too_recent', recent=1)
    client.rows[CARD].update(v3_process_failed=False)
    assert go(client)['recordings'] == {'skipped_no_cards': 1}
    assert 'v3_quiet_repair' not in client.rows[CARD]


@pytest.mark.parametrize(
    'name', ['ACTION_ITEM_CREATION_AGE_GUARD_ENABLED', 'ACTION_ITEM_AUTO_EXPORT_AGE_GUARD_ENABLED']
)
def test_nothing_is_repaired_while_an_age_rule_is_off(monkeypatch, name):
    monkeypatch.setenv(name, 'false')
    left(store(), 'age_guard_disabled')


def test_desktop_suggestions_and_a_first_open_leave_the_recording():
    left(store(card_row=card(source='desktop')), 'desktop_suggestion')
    left(store(card_row=card(v3_unopened=True)), 'first_open')


def test_one_card_that_could_send_leaves_its_quiet_sibling_too():
    client = store(row=recording(claims=[{'conversation_id': cid, 'start': 0, 'end': 9} for cid in ('card', 'new')]))
    client.rows[('users', 'u', 'conversations', 'new')] = card(id='new', **RECENT)
    left(client, 'too_recent', recent=1)


def test_a_card_that_waits_for_another_recording_is_asked_about_too():
    client = store(card_row=card(v3_recording_ids=['rec', 'rec2'], **RECENT))
    client.rows[OTHER] = recording()
    left(client, 'too_recent', recent=1)
    report = go(client, apply=False)
    assert {key: n for key, n in report.items() if key.startswith('cards_left_') and n} == {
        'cards_left_other_recording_failed': 1
    }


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


def test_the_cost_covers_two_passes_a_full_automatic_retry_and_memories():
    def tenths(count):
        client = store(card_row=card(transcript_segments=words(count)))
        return round(go(client, apply=False)['estimated_usd'] * 1e4)

    notes = lambda count: repair.full_notes_usd(count) * 1e4
    short = repair.backfill.SHORT_TASKS_TOKENS
    short_call = repair.tokens_usd(short['in'] + 60 * repair.backfill.TOKENS_PER_WORD, short['out']) * 1e4
    memories = lambda count: repair.memories_usd(count) * 1e4
    assert tenths(200) == round(3 * notes(200) + memories(200))
    assert tenths(60) == round(2 * short_call + notes(60) + memories(60))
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


def test_a_message_that_became_possible_after_the_commit_stops_the_run(settings, monkeypatch):
    client = store()
    settings.jobs = 3

    def disabled(*args):
        monkeypatch.setenv('ACTION_ITEM_CREATION_AGE_GUARD_ENABLED', 'false')

    report = go(client, record=disabled)
    assert report['recordings'] == {'repaired': 1} and report['stopped_by'] == 'outside_message'
    assert report['outside_messages']['age_guard_disabled'] == 1
    settings.enqueue.assert_not_called()


@pytest.mark.parametrize('amount', [None, '0', '-1', 'inf', 'nan'])
def test_apply_needs_a_cost_limit(amount):
    args = ['--since', '2026-12-23T06:00:00Z', '--limit', '1', '--apply', '--log', 'l', '--stop-file', 's']
    with pytest.raises(SystemExit):
        repair.main([*args, '--go-done', 'g', *([] if amount is None else ['--max-usd', amount])])
    with pytest.raises(ValueError):
        go(store(), max_usd=None)


@pytest.mark.parametrize('written, covered', [(True, None), (True, NOW - timedelta(days=5)), (False, NOW)])
def test_outline_and_stale_notes_are_rewritten(written, covered):
    client = store(
        card_row=card(
            v3_notes_written=written,
            summary_output_present=True,
            v3_rewrites=2,
            summary_covers_through=covered,
            structured={'sections': [{'title': 'Outline', 'body': ''}]},
        )
    )
    assert go(client)['cards_full_notes_to_write'] == 1
    assert client.rows[CARD]['v3_process_pending'] and not client.rows[CARD]['v3_notes_written']
    assert client.rows[CARD]['summary_covers_through'] is None


def test_card_cap_skips_oversized_and_stops_before_crossing(settings):
    client = store(row=recording(claims=[{'conversation_id': cid} for cid in ('card', 'new')]))
    client.rows[(*CARD[:-1], 'new')] = card(id='new')
    assert go(client, max_cards=1)['recordings'] == {'skipped_over_card_limit': 1}
    assert client.rows[ROW]['finalization_status'] == 'dead_letter'
    settings.jobs = 2
    report = go(client, apply=False, max_cards=3)
    assert report['cards_to_finish'] == report['cards'] == 2 and report['stopped_by'] == 'max_cards'
    assert go(client, max_cards=2)['cards_to_finish'] == 2


def test_every_card_left_alone_is_counted_once_by_its_reason():
    ids = ('card', 'new', 'desktop', 'dateless', 'done', 'hidden')
    client = store(row=recording(claims=[{'conversation_id': cid, 'start': 0, 'end': 9} for cid in ids]))
    for cid, change in {
        'new': RECENT,
        'desktop': {'source': 'desktop'},
        'dateless': {'started_at': None, 'finished_at': None},
        'done': {'v3_process_failed': False, 'v3_process_failure_reason': None},
        'hidden': {'discarded': True},
    }.items():
        client.rows[('users', 'u', 'conversations', cid)] = card(id=cid, **change)
    report = go(client, apply=False)
    counted = {key: value for key, value in report.items() if key.startswith('cards_left_') and value}
    assert counted == {
        'cards_left_with_another_card': 1,
        'cards_left_too_recent': 1,
        'cards_left_desktop_suggestion': 1,
        'cards_left_unknown_time': 1,
        'cards_left_not_failed': 1,
        'cards_left_discarded': 1,
    }
    assert report['cards'] == 5  # The failed ones: every count but ``not_failed``.


def test_dry_run_counts_sdk_reads(monkeypatch):
    from utils.observability.firestore_request_reads import trace_request_reads

    def jobs(client, *_):
        trace_request_reads(5)
        yield snapshot(client)

    monkeypatch.setattr(repair, 'dead_letters', jobs)
    report = go(store(), apply=False)
    assert report['firestore_reads'] == 5
    assert report['cards'] == report['cards_to_finish'] == report['people'] == 1


def test_one_line_outline_still_owes_notes():
    client = store(card_row=card(summary_output_present=True, structured={'overview': 'One line'}))
    assert go(client)['cards_full_notes_to_write'] == 1
    assert client.rows[CARD]['v3_process_pending'] and client.rows[CARD]['v3_quiet_repair']


def test_exactly_three_days_is_not_old_enough():
    assert repair.outside({'card': card(finished_at=NOW - timedelta(days=3))}, NOW) == {'too_recent'}


@pytest.mark.parametrize('created, counter', [(True, 'summary_tasks_created'), (False, 'summary_tasks_deduped')])
def test_direct_summary_uses_committed_old_card(settings, created, counter):
    end = NOW - timedelta(days=10)
    client = store(card_row=card(started_at=end - timedelta(minutes=5), finished_at=end))
    settings.enqueue.return_value = created
    report = go(client)
    assert report[counter] == 1
    assert client.rows[CARD]['v3_quiet_repair'] is client.rows[CARD]['v3_process_pending'] is True
    settings.enqueue.assert_called_once_with(
        'u', {**client.rows[CARD], 'id': 'card'}, source='summary_handoff', user_ended=False
    )


def test_enqueue_failure_stops_after_commit_without_identifiers(settings):
    settings.jobs = 2
    settings.enqueue.side_effect = RuntimeError('private uid and card')
    report = go(store())
    assert report['recordings'] == {'repaired': 1}
    assert report['summary_tasks_failed'] == 1 and report['stopped_by'] == 'summary_enqueue'
    assert 'private' not in json.dumps(report)


@pytest.mark.parametrize(
    'missing',
    ['CONVERSATIONS_V3_TASKS_URL', 'SYNC_TASKS_PROJECT', 'CONVERSATIONS_V3_TASKS_QUEUE', 'paused', 'unavailable'],
)
def test_summary_preflight_stops_before_writes(settings, monkeypatch, missing):
    settings.jobs = 2
    monkeypatch.delenv('SYNC_TASKS_HANDLER_URL', raising=False)
    if missing == 'paused':
        settings.tasks.return_value.get_queue.return_value.state = repair.cloud_tasks.tasks_v2.Queue.State.PAUSED
    elif missing == 'unavailable':
        settings.tasks.return_value.get_queue.side_effect = RuntimeError('private')
    else:
        monkeypatch.setenv(missing, '')
    client = store()
    before = {key: dict(value) for key, value in client.rows.items()}
    report = go(client, record=lambda *_: pytest.fail('logged a write'))
    assert report['recordings'] == {'error_summary_preflight': 1}
    assert report['stopped_by'] == 'summary_preflight'
    assert client.rows == before
    settings.enqueue.assert_not_called()


def test_resume_retries_failed_handoff_from_private_log(settings, monkeypatch, tmp_path, capsys):
    client = store()
    log = tmp_path / 'writes'
    settings.enqueue.side_effect = RuntimeError('private')
    with repair.open_log(log) as output:
        assert go(client, record=repair.recorder(output))['summary_tasks_failed'] == 1
    after = {key: dict(value) for key, value in client.rows.items()}
    settings.enqueue.reset_mock(side_effect=True)
    settings.tasks.reset_mock()
    monkeypatch.setattr(repair, 'get_firestore_client', lambda: client)
    monkeypatch.setattr(repair.logging, 'disable', lambda *_: None)
    args = ['--resume', str(log), '--stop-file', str(tmp_path / 'stop')]
    assert repair.main(args) == 0
    settings.tasks.assert_not_called()
    settings.enqueue.assert_not_called()
    assert repair.main([*args, '--apply']) == 0
    settings.enqueue.assert_called_once_with('u', after[CARD], source='summary_handoff', user_ended=False)
    assert client.rows == after
    assert 'private' not in capsys.readouterr().out
    client.rows[CARD]['v3_process_pending'] = False
    assert repair.main([*args, '--apply']) == 0
    assert settings.enqueue.call_count == 1


@pytest.mark.parametrize('change', [{'v3_quiet_repair': False}, {'sync_content_revision': 2}, {'is_locked': True}])
def test_resume_refuses_changed_pending_cards(settings, tmp_path, change):
    client = store()
    log = tmp_path / 'writes'
    with repair.open_log(log) as output:
        go(client, record=repair.recorder(output))
    settings.enqueue.reset_mock()
    client.rows[CARD].update(change)
    report = repair.resume(client, log.read_text().splitlines(), apply=True, stop_file=None)
    assert report['error_summary_resume'] == 1
    settings.enqueue.assert_not_called()
