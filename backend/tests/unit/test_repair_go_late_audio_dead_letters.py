"""Operator repair of recordings dead-lettered although Go held their words (SCA-10783)."""

import json
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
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
        'started_at': NOW - timedelta(hours=2),
        'finished_at': NOW - timedelta(hours=1),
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
            USER: {'data_protection_level': 'enhanced', 'private_cloud_sync_enabled': True},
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
def quiet(monkeypatch):
    monkeypatch.setattr(repair, 'dead_letters', lambda client, since, until: iter([snapshot(client)]))
    monkeypatch.setattr(repair, 'deliveries', lambda uid: (True, True))
    decode = repair.decode_row

    def with_identity(uid, stored):  # The fixture's transactional snapshot has no reference or version.
        stored.id, stored.update_time = 'card', NOW
        return decode(uid, stored)

    monkeypatch.setattr(repair, 'decode_row', with_identity)


def go(client, apply=True, **kwargs):
    options = {'since': None, 'until': None, 'limit': 10, 'proof': PROOF, **kwargs}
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


@pytest.mark.parametrize('field', ['v3_notes_written', 'v3_unopened'])
def test_written_or_unopened_card_owes_no_pass(field):
    client = store(card_row=card(**{field: True}))
    go(client)
    assert client.rows[CARD]['tile_state'] == 'done' and client.rows[CARD]['v3_process_pending'] is False


@pytest.mark.parametrize(
    'change, expected',
    [
        ({}, {'cards_on_home': 1, 'cards_full_notes_to_write': 1, 'home_cards_failed_to_notes': 1}),
        (
            {'transcript_segments': words(60), 'home_hidden': True, 'home_hidden_reason': 'below_word_minimum'},
            {'cards_hidden': 1, 'cards_short_task_call': 1, 'cards_app_integrations': 0, 'cards_developer_webhook': 1},
        ),
        ({'transcript_segments': words(5)}, {'cards_finished_without_model': 1, 'cards_developer_webhook': 0}),
        ({'v3_notes_written': True}, {'cards_notes_already_written': 1, 'cards_full_notes_to_write': 0}),
        (
            {'started_at': NOW - timedelta(days=5), 'finished_at': NOW - timedelta(days=4)},
            {'cards_may_create_tasks': 0, 'cards_may_write_memories': 1},
        ),
    ],
)
def test_dry_run_forecast(change, expected):
    report = go(store(card_row=card(**change)), apply=False)
    assert {key: report.get(key, 0) for key in expected} == expected
    assert report['cards_appearing_on_home'] == report['cards_leaving_home'] == 0
    paid = report.get('cards_full_notes_to_write') or report.get('cards_short_task_call')
    assert bool(report['estimated_usd']) == bool(paid)


def test_limit_and_stop_file(tmp_path, monkeypatch):
    client = store()
    monkeypatch.setattr(repair, 'dead_letters', lambda *_: iter([snapshot(client)] * 3))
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
