"""An old upload whose last waiting pieces have no words is finished, and can be put back exactly as it was."""

from copy import deepcopy
from dataclasses import asdict, replace
from datetime import datetime, timedelta, timezone
import hashlib
import json

from google.cloud.firestore_v1 import DELETE_FIELD
import pytest

from database import batch_no_speech_close as closing
from database.batch_no_speech_close import NoSpeechClose, SOUND_KEPT, refusal
from database.batch_account_authority_schema import PRIVACY_COLLECTION
from database.batch_pipeline_privacy import BatchPrivacyBlocked, privacy_owner_key
from database.batch_pipeline_projection_protocol import ProjectionBlocked
from database.batch_pipeline_recovery_fence import NO_SPEECH_CLOSE, RecoveryFence
from database.batch_pipeline_store import FirestoreStore
from database.batch_pipeline_terminal_empty import EMPTY_FAILURE
from database.legal_holds import LEGAL_HOLD_SCHEMA_VERSION, LegalHoldActive
from scripts import batch_no_speech_close as script
from scripts.batch_no_speech_close import uploads_of
from tests.unit.fixtures.strict_firestore_transaction import StrictFirestore
from utils.batch_pipeline import intake
from utils.batch_pipeline.contracts import Priority, ProjectionBinding, WorkItem
from utils.batch_pipeline.scheduler import owner_key

UID, CONTENT, JOB, NOW = 'synthetic-owner', 'content', 'bp_upload', 1_800_000_000.0
DAY = 86400
PARTIAL = {
    'outcome': 'partial',
    'new_memories': [],
    'updated_memories': ['talk'],
    'failed_segments': 1,
    'held_segments': 1,
    'total_segments': 3,
    'errors': [],
}
NAMESPACE = 'batch_pipeline_prod'
KEYS = {table: f'{NAMESPACE}_{table}' for table in ('jobs', 'results', 'artifacts', 'intakes')}


class Rows(StrictFirestore):
    """The server's rows: a field that was dropped is gone."""

    def transaction(self, max_attempts=None, read_only=False):
        transaction = super().transaction(max_attempts)
        self.read_only = read_only
        if read_only:
            transaction.update = None  # Firestore refuses a write in one.
        return transaction

    def settled(self):
        for value in self.rows.values():
            for field in [field for field, kept in value.items() if kept is DELETE_FIELD]:
                del value[field]
        return self.rows


def _empty(provider, speech=0.4):
    return {'provider': provider, 'outcome': 'empty', 'word_count': 0, 'vad_speech_seconds': speech}


def _piece(sid, binding, capture_at):
    item = WorkItem(sid, UID, capture_at, f'gs://synthetic/{sid}', 5, Priority.FRESH, privacy_generation=0)
    job = {**asdict(item), 'projection_binding': asdict(binding), 'owner_key': owner_key(UID), 'protocol_version': 1}
    return {**job, 'token': '', 'lease_until': 0, 'enqueued_at': NOW - 40 * DAY, 'merge_pending': False}


def _receipt(job, speech):
    receipt = {'version': 1, 'state': 'measured', 'captured_samples': 5 * 16000, 'sample_rate_hz': 16000}
    source = hashlib.sha256(job['audio_uri'].encode()).hexdigest()
    return {**receipt, 'speech_samples': round(speech * 16000), 'input_uri_sha256': source}


def _parked(sid, binding, capture_at, speech=0.4):
    recovery = {'failure': EMPTY_FAILURE, 'settled_at': NOW - 39 * DAY, 'privacy_generation': 0}
    recovery['recognizers'] = {name: _empty(name, speech) for name in ('modulate', 'soniox')}
    state = {'state': 'quarantine_parked', 'recovery_state': 'parked', 'quarantine_reason': 'worker_failed'}
    piece = {**_piece(sid, binding, capture_at), **state, 'recovery': recovery}
    return {**piece, 'measured_held_vad_speech_seconds': speech, 'worker_vad_receipt': _receipt(piece, speech)}


def _shown(sid, binding, capture_at, state='ready', outcome='success'):
    result = {'segment_id': sid, 'result_uri': f'gs://synthetic/{sid}.json', 'outcome': outcome}
    entry = {'protocol_version': 1, 'segment_id': sid, 'owner_key': owner_key(UID), 'capture_at': capture_at}
    entry |= {'result': result, 'projection_state': state, 'projection': {'state': 'ready', 'speech_seconds': 3}}
    return {**_piece(sid, binding, capture_at), 'state': 'committed', 'result': result}, entry


def seed(namespace):
    """One upload of three pieces: a quiet one that waits, one on its card, one already finished."""
    jobs, results, artifacts = (f'{namespace}_{table}' for table in ('jobs', 'results', 'artifacts'))
    binding = ProjectionBinding(UID, JOB, CONTENT, ('quiet', 'talk-1', 'talk-2'))
    first, first_entry = _shown('talk-1', binding, 10)
    second, second_entry = _shown('talk-2', binding, 20, 'completed')
    route = {'protocol_version': 1, 'namespace': namespace, 'segment_ids': list(binding.segment_ids)}
    sound = {'kind': 'audio', 'owner_id': UID, 'owner_key': owner_key(UID)}
    return {
        ('users', UID): {'data_protection_level': 'standard'},
        ('users', UID, 'conversations', 'talk'): {'id': 'talk', 'status': 'completed'},
        ('users', UID, 'sync_content_ledger', CONTENT): {
            'dispatch_protocol': 'batch_v1',
            'status': 'partial',
            'job_id': JOB,
            'batch_pipeline': route,
            'result': PARTIAL,
            'updated_at': datetime.fromtimestamp(NOW - 39 * DAY, timezone.utc),
        },
        (f'{namespace}_intakes', JOB): {
            'owner_id': UID,
            'content_id': CONTENT,
            'segment_ids': list(binding.segment_ids),
            'lane': 'fresh',
            'total_files': 1,
        },
        (jobs, 'quiet'): _parked('quiet', binding, 1),
        (jobs, 'talk-1'): first,
        (results, 'talk-1'): first_entry,
        (jobs, 'talk-2'): second,
        (results, 'talk-2'): second_entry,
        (artifacts, 'a-quiet'): {**sound, 'segment_id': 'quiet', 'uri': 'gs://synthetic/quiet'},
        (artifacts, 'a-talk'): {**sound, 'segment_id': 'talk-1', 'uri': 'gs://synthetic/talk-1'},
        (artifacts, 'a-voice'): {
            **sound,
            'segment_id': 'talk-1',
            'uri': 'gs://synthetic/voice',
            'kind': 'voice_evidence',
        },
        (artifacts, 'a-gone'): {**sound, 'segment_id': 'talk-2', 'erasure_requested': True},
    }


@pytest.fixture
def upload(monkeypatch):
    monkeypatch.setenv('OMI_ENV_STAGE', 'prod')
    client = Rows(seed(NAMESPACE))

    def artifacts(_client, namespace, segment_id, transaction):
        table = client.collection(f'{namespace}_artifacts')
        return [
            table.document(path[1]).get(transaction=transaction)
            for path, value in sorted(client.rows.items())
            if path[0] == f'{namespace}_artifacts' and value['segment_id'] == segment_id
        ]

    monkeypatch.setattr(closing, 'segment_artifacts', artifacts)
    monkeypatch.setattr(intake, 'experiment', lambda *_: False)
    store = FirestoreStore(NAMESPACE, firestore_client=client)
    return client, store, NoSpeechClose(store)


def _row(client, table, key):
    return client.settled()[(KEYS[table], key)]


def _ledger(client):
    return client.settled()[('users', UID, 'sync_content_ledger', CONTENT)]


def _close(upload, now=NOW, plan='plan'):
    client, _, close = upload
    outcome = close.close(UID, CONTENT, plan, now)
    client.settled()
    return outcome


def _reopen(upload, now=NOW + DAY, plan='plan'):
    client, _, close = upload
    outcome = close.reopen(UID, CONTENT, plan, now)
    client.settled()
    return outcome


def test_the_phone_is_done_with_the_upload_and_nothing_else_happens(upload):
    client, store, _ = upload
    before = deepcopy(client.rows)
    waiting = intake.durable_status(store, UID, JOB, poll=True)
    assert (waiting['status'], waiting['failed_segments']) == ('processing', 1)
    assert _close(upload) == 'closed'

    answer = intake.durable_status(store, UID, JOB, poll=True)
    assert (answer['status'], answer['failed_segments'], answer['errors'], answer['poll_after_ms']) == (
        'completed',
        0,
        [],
        0,
    )
    assert answer['processed_segments'] == answer['successful_segments'] == answer['total_segments'] == 3
    assert answer['result']['updated_memories'] == ['talk'] and answer['result']['no_recoverable_speech_segments'] == 1
    assert 'held_segments' not in answer['result'] and _ledger(client)['completed_at'].timestamp() == NOW
    assert answer['result']['archive_evidence_version'] == 1  # As every finished upload of several pieces.
    # No card, charge, queue entry or notification: no document appears, and of the person's own only the upload's
    # record changed.
    assert client.rows.keys() == before.keys()
    changed = {path for path in before if client.rows[path] != before[path]}
    assert {path for path in changed if path[0] == 'users'} == {('users', UID, 'sync_content_ledger', CONTENT)}
    piece = _row(client, 'jobs', 'quiet')
    assert (piece['state'], piece['recovery_state'], piece['merge_pending']) == ('quarantine_parked', 'parked', False)
    assert (KEYS['results'], 'quiet') not in client.rows


def test_another_failed_piece_still_counts_as_failed(upload):
    """Only the pieces this change closed are done without words."""
    client, store, _ = upload
    assert _close(upload) == 'closed'
    _row(client, 'jobs', 'talk-1').update(state='quarantined', recovery_state='failed_held')
    assert intake.durable_status(store, UID, JOB, poll=True)['failed_segments'] == 1


def test_the_sound_is_kept_for_thirty_days(upload):
    client = upload[0]
    assert _close(upload) == 'closed'
    until = datetime.fromtimestamp(NOW, timezone.utc) + timedelta(days=30)
    assert SOUND_KEPT == timedelta(days=30)
    for key in ('a-quiet', 'a-talk'):
        row = _row(client, 'artifacts', key)
        assert row['uri'] and row['cleanup_after'] == until
    # What somebody asked to erase is not given more time. A voice sample is not sound of the upload.
    assert all('cleanup_after' not in _row(client, 'artifacts', key) for key in ('a-gone', 'a-voice'))
    # The ordinary step after a finished upload would keep the sound for a day only. It stops at this date.
    assert all(_row(client, 'results', key)['expires_at'] > until for key in ('talk-1', 'talk-2'))
    assert _row(client, 'jobs', 'quiet')['expires_at'] > until and _ledger(client)['expires_at'] > until
    assert _row(client, 'intakes', JOB)['expires_at'] > until


def test_reopening_puts_every_row_back(upload):
    client, store, _ = upload
    before = deepcopy(client.rows)
    assert _close(upload) == 'closed'
    assert _reopen(upload) == 'reopened'
    clocks = {'projection_finish_due_at', 'projection_finish_backoff_step', 'projection_followup_due_at'}
    for path, value in before.items():
        assert {key: kept for key, kept in client.rows[path].items() if key not in clocks} == value, path
    assert client.rows.keys() == before.keys()
    assert intake.durable_status(store, UID, JOB, poll=True)['reason_code'] == intake.HELD_REASON_CODE
    assert _reopen(upload) == 'not_ours'
    assert _close(upload, NOW + 2 * DAY, 'second') == 'closed'


def test_a_file_with_another_end_keeps_it(upload):
    client, day = upload[0], datetime.fromtimestamp(NOW + 9 * DAY, timezone.utc)
    _row(client, 'artifacts', 'a-voice')['cleanup_after'] = day
    assert _close(upload) == 'closed'
    _row(client, 'artifacts', 'a-talk')['cleanup_after'] = day
    assert _reopen(upload) == 'reopened'
    assert [_row(client, 'artifacts', key).get('cleanup_after') for key in ('a-voice', 'a-talk', 'a-quiet')] == [
        day,
        day,
        None,
    ]


@pytest.mark.parametrize('field, value', [(NO_SPEECH_CLOSE, None), ('job_id', 'another')])
def test_the_fence_lets_a_piece_of_a_finished_upload_through_only_when_this_program_finished_it(upload, field, value):
    client, store, close = upload
    assert _close(upload) == 'closed'
    read = lambda: store.run(lambda tx: close.fence.checked(tx, 'quiet', allow_no_speech_close=True))
    assert read()[0]['segment_id'] == 'quiet'
    _ledger(client)[field] = value
    with pytest.raises(ProjectionBlocked):
        read()


def test_what_was_erased_in_between_stays_erased(upload):
    client = upload[0]
    assert _close(upload) == 'closed'
    _row(client, 'results', 'talk-1').update(projection_state='erased')
    _row(client, 'artifacts', 'a-talk').update(erasure_requested=True)
    assert _reopen(upload) == 'reopened'
    assert _row(client, 'results', 'talk-1')['projection_state'] == 'erased'
    assert _row(client, 'artifacts', 'a-talk')['cleanup_after'] and _row(client, 'artifacts', 'a-talk')['uri']


@pytest.mark.parametrize('found', ['quarantine_held', 'pending', 'ready'])
def test_an_upload_whose_talk_changed_is_not_reopened(upload, found):
    client = upload[0]
    assert _close(upload) == 'closed'
    _row(client, 'results', 'talk-1').update(projection_state=found)
    before = deepcopy(client.rows)
    assert _reopen(upload) == 'upload_changed'
    assert client.rows == before


def _newer(client, table):
    row = _row(client, table, 'talk-1')
    row['result'] = {**row['result'], 'outcome': 'silence'}


@pytest.mark.parametrize(
    'change',
    [
        lambda client: _newer(client, 'results'),
        lambda client: _newer(client, 'jobs'),
        lambda client: _row(client, 'results', 'talk-1').update(projection_parts={'0': {'state': 'ready'}}),
        lambda client: _row(client, 'results', 'talk-1')['projection'].update(speech_seconds=9),
        lambda client: _row(client, 'jobs', 'talk-1').update(speech_redrive={'state': 'prepared'}),
        lambda client: _row(client, 'jobs', 'talk-1').update(state='result_ready'),
        lambda client: client.rows.pop((KEYS['intakes'], JOB)),
        lambda client: _row(client, 'jobs', 'quiet').update(state='quarantined'),
        lambda client: _row(client, 'jobs', 'quiet').update(token='worker', lease_until=NOW + 2 * DAY),
        lambda client: _row(client, 'jobs', 'quiet').update(result={'outcome': 'success'}),
        lambda client: _row(client, 'jobs', 'quiet').update(speech_redrive={'state': 'prepared'}),
        lambda client: client.rows.update({(KEYS['results'], 'quiet'): {'result': {'outcome': 'success'}}}),
        lambda client: _row(client, 'jobs', 'quiet')[NO_SPEECH_CLOSE].update(plan='other'),
    ],
)
def test_an_upload_with_something_newer_is_not_reopened(upload, change):
    """The old summary would come back beside a newer result, or a repair would find its upload open again."""
    client = upload[0]
    assert _close(upload) == 'closed'
    change(client)
    before = deepcopy(client.rows)
    assert _reopen(upload) == 'upload_changed'
    assert client.rows == before


@pytest.mark.parametrize(
    'path, fields',
    [
        (('users', UID), {'data_protection_level': 'e2ee'}),
        ((PRIVACY_COLLECTION, privacy_owner_key(UID)), {'generation': 1}),
    ],
)
def test_nothing_is_reopened_after_a_privacy_change(upload, path, fields):
    client = upload[0]
    assert _close(upload) == 'closed'
    client.rows.setdefault(path, {}).update(fields)
    before = deepcopy(client.rows)
    with pytest.raises(BatchPrivacyBlocked):
        _reopen(upload)
    assert client.rows == before


def test_an_end_within_a_day_is_not_put_back(upload):
    client = upload[0]
    for hours, back in ((23, False), (25, True)):
        end = datetime.fromtimestamp(NOW, timezone.utc) + timedelta(days=2, hours=hours)
        _ledger(client)['expires_at'] = _row(client, 'intakes', JOB)['expires_at'] = end
        assert _close(upload) == 'closed' and _reopen(upload, NOW + 2 * DAY) == 'reopened'
        assert [(_ledger(client)['expires_at'] == end), (_row(client, 'intakes', JOB)['expires_at'] == end)] == [
            back
        ] * 2


def test_the_copies_of_every_changed_row_are_refreshed(upload, monkeypatch):
    client, told = upload[0], []
    monkeypatch.setattr(closing, 'mirror_refresh', lambda _namespace, rows: told.append(set(rows)))
    before = deepcopy(client.rows)
    assert _close(upload) == 'closed'
    once = deepcopy(client.rows)
    assert _reopen(upload) == 'reopened'
    for rows, (old, new) in zip(told, ((before, once), (once, client.rows)), strict=True):
        changed = {path for path in old if old[path] != new[path] and path[0] != 'users'}
        assert {(KEYS[table], key) for table, key in rows} >= changed and changed


def test_an_end_that_has_passed_is_not_put_back(upload):
    """The partial record of an old upload ends by itself. Reopened after that day, it must not go at once."""
    client = upload[0]
    soon = datetime.fromtimestamp(NOW + 5 * DAY, timezone.utc)
    _ledger(client)['expires_at'] = _row(client, 'intakes', JOB)['expires_at'] = soon
    assert _close(upload) == 'closed'
    kept = _ledger(client)['expires_at']
    assert _reopen(upload, NOW + 20 * DAY) == 'reopened'
    assert _ledger(client)['expires_at'] == _row(client, 'intakes', JOB)['expires_at'] == kept
    assert kept > datetime.fromtimestamp(NOW + 40 * DAY, timezone.utc) and _ledger(client)['status'] == 'partial'
    assert _close(upload, NOW + 20 * DAY, 'second') == 'closed' and _reopen(upload, NOW + 21 * DAY, 'second')
    assert _ledger(client)['expires_at'] == kept


def test_a_date_still_ahead_is_put_back(upload):
    client = upload[0]
    ahead = datetime.fromtimestamp(NOW + 5 * DAY, timezone.utc)
    _ledger(client)['expires_at'] = _row(client, 'intakes', JOB)['expires_at'] = ahead
    assert _close(upload) == 'closed' and _reopen(upload, NOW + 2 * DAY) == 'reopened'
    assert _ledger(client)['expires_at'] == _row(client, 'intakes', JOB)['expires_at'] == ahead


@pytest.mark.parametrize('speech, reason', [(None, 'not_measured'), (2.0, 'speech'), (1.9, 'closed')])
def test_speech_without_words_beside_it_keeps_the_upload_open(upload, speech, reason):
    """The ordinary end of such an upload tells the phone to keep its copy. This one could not."""
    client = upload[0]
    talk = _row(client, 'jobs', 'talk-1')
    talk.update(measured_held_vad_speech_seconds=speech, worker_vad_receipt=_receipt(talk, 0.4))
    _row(client, 'results', 'talk-1')['result']['outcome'] = 'no_recoverable_speech'
    before = deepcopy(client.rows)
    assert _close(upload) == reason
    assert (client.rows == before) is (reason != 'closed')


def test_a_piece_erased_before_keeps_its_own_end(upload):
    client = upload[0]
    del client.rows[(KEYS['jobs'], 'talk-1')]
    client.rows[(KEYS['results'], 'talk-1')] = gone = {
        'projection_state': 'erased',
        'owner_key': owner_key(UID),
        'expires_at': NOW + 45 * DAY,
    }
    before = deepcopy(gone)
    assert _close(upload) == 'closed'
    assert _ledger(client)['result']['erased_segments'] == 1
    assert _row(client, 'results', 'talk-1') == before and (KEYS['jobs'], 'talk-1') not in client.rows
    assert _reopen(upload) == 'reopened'
    assert _row(client, 'results', 'talk-1') == before


def test_a_talk_whose_parts_are_all_on_a_card_does_not_stop_it(upload):
    _row(upload[0], 'results', 'talk-1')['projection_parts'] = {'0': {'state': 'ready'}, '1': {'state': 'ready'}}
    assert _close(upload) == 'closed'


def test_asking_writes_nothing_and_a_legal_hold_is_an_answer(upload):
    client, _, close = upload
    before = deepcopy(client.rows)
    assert close.ask(UID, CONTENT, NOW) == 1  # the pieces it would close
    assert client.rows == before and client.read_only is True
    hold = {'schema_version': LEGAL_HOLD_SCHEMA_VERSION, 'issuer': 'admin', 'active': True}
    client.rows[('legal_holds', UID)] = hold
    with pytest.raises(LegalHoldActive):
        close.close(UID, CONTENT, 'plan', NOW)
    assert script.asked(close.ask, UID, CONTENT, NOW) == 'legal_hold'
    client.rows[('legal_holds', UID)] = {'active': 'broken'}
    assert script.asked(close.close, UID, CONTENT, 'plan', NOW) == 'legal_hold_unreadable'
    del client.rows[('legal_holds', UID)]
    assert client.rows == before


def test_an_account_under_a_legal_hold_is_not_reopened(upload):
    """An end date that is put back is earlier, and the database would delete the record then."""
    client, _, close = upload
    soon = datetime.fromtimestamp(NOW + 3 * DAY, timezone.utc)
    _ledger(client)['expires_at'] = _row(client, 'intakes', JOB)['expires_at'] = soon
    assert _close(upload) == 'closed'
    for hold, answer in (
        ({'schema_version': LEGAL_HOLD_SCHEMA_VERSION, 'issuer': 'admin', 'active': True}, 'legal_hold'),
        ({'active': 'broken'}, 'legal_hold_unreadable'),
    ):
        client.rows[('legal_holds', UID)] = hold
        before = deepcopy(client.rows)
        assert script.asked(close.reopen, UID, CONTENT, 'plan', NOW + DAY) == answer
        assert client.rows == before
    del client.rows[('legal_holds', UID)]
    assert script.asked(close.reopen, UID, CONTENT, 'plan', NOW + DAY) == 'reopened'


def test_a_second_run_changes_nothing(upload):
    client = upload[0]
    assert _close(upload) == 'closed'
    once = deepcopy(client.rows)
    assert _close(upload, NOW + DAY) == 'already'
    assert _close(upload, NOW + DAY, 'other') == 'changed'
    assert _reopen(upload, plan='other') == 'not_ours'
    assert _reopen(upload, NOW + 29 * DAY) == 'too_late'
    assert client.rows == once
    _ledger(client)['status'] = 'processing'  # The phone sent it again.
    assert _close(upload, NOW + DAY) == 'changed'


@pytest.mark.parametrize('fields', [{'status': 'processing'}, {'result': {**PARTIAL, 'updated_memories': ['another']}}])
def test_an_upload_the_phone_sent_again_is_not_reopened(upload, fields):
    client = upload[0]
    assert _close(upload) == 'closed'
    _ledger(client).update(fields)
    before = deepcopy(client.rows)
    assert _reopen(upload) == 'upload_changed'
    assert client.rows == before


def test_no_recovery_touches_a_closed_piece_until_it_is_reopened(upload):
    _, store, _ = upload
    checked = RecoveryFence(store).checked
    assert store.run(lambda tx: checked(tx, 'quiet'))
    assert _close(upload) == 'closed'
    with pytest.raises(ProjectionBlocked, match='content owner lost'):
        store.run(lambda tx: checked(tx, 'quiet'))
    assert _reopen(upload) == 'reopened'
    assert store.run(lambda tx: checked(tx, 'quiet'))


def _set(table, key, **fields):
    return lambda client: client.rows[(KEYS[table], key)].update(fields)


def _recovery(**fields):
    return lambda client: client.rows[(KEYS['jobs'], 'quiet')]['recovery'].update(fields)


def _of_ledger(**fields):
    return lambda client: client.rows[('users', UID, 'sync_content_ledger', CONTENT)].update(fields)


def _binding(**fields):
    return lambda client: client.rows[(KEYS['jobs'], 'quiet')]['projection_binding'].update(fields)


@pytest.mark.parametrize(
    'change, reason',
    [
        (_set('jobs', 'quiet', measured_held_vad_speech_seconds=2.0), 'speech'),
        (_recovery(recognizers={'modulate': _empty('modulate'), 'soniox': _empty('soniox', 2.0)}), 'speech'),
        (_recovery(recognizers={'modulate': _empty('modulate', None), 'soniox': _empty('soniox')}), 'not_measured'),
        (_set('jobs', 'quiet', worker_vad_receipt={'version': 1, 'speech_samples': 1}), 'not_measured'),
        (
            _recovery(recognizers={'modulate': _empty('modulate', float('nan')), 'soniox': _empty('soniox')}),
            'not_measured',
        ),
        (_recovery(recognizers={'modulate': _empty('modulate')}), 'not_heard_twice'),
        (_recovery(failure='provider_error'), 'not_heard_twice'),
        (_recovery(settled_at=None), 'not_heard_twice'),
        (_set('jobs', 'quiet', state='quarantined', recovery_state='failed_held'), 'not_parked'),
        (_set('jobs', 'quiet', lease_until=NOW + 60), 'in_use'),
        (_set('jobs', 'quiet', token='worker'), 'in_use'),
        (_set('jobs', 'quiet', result={'outcome': 'success'}), 'in_use'),
        (_set('jobs', 'quiet', merge_pending=True), 'in_use'),
        (_set('jobs', 'quiet', source_alias='another'), 'in_use'),
        (_set('jobs', 'quiet', source_alias_of='another'), 'in_use'),
        (_set('jobs', 'quiet', shadow=True), 'in_use'),
        (_set('jobs', 'quiet', speech_redrive={'state': 'prepared'}), 'in_use'),
        (_set('jobs', 'quiet', quarantine_reason='unsupported_audio'), 'in_use'),
        (_binding(native_record=True), 'server_recording'),
        (_binding(record_origin='pendant'), 'server_recording'),
        (_set('results', 'talk-1', projection_state='pending'), 'sibling_waits'),
        (_set('results', 'talk-1', projection={'state': 'quarantined'}), 'sibling_waits'),
        (_set('results', 'talk-1', projection_parts={'0': {'state': 'quarantined'}}), 'sibling_waits'),
        (_set('results', 'talk-1', projection_parts={'0': {'state': 'ready'}, '1': None}), 'sibling_waits'),
        (
            _set('results', 'talk-1', projection={'state': 'ready', 'disposition': 'output_deleted'}),
            'sibling_deleted',
        ),
        (
            _set('results', 'talk-1', projection_parts={'0': {'state': 'ready', 'disposition': 'output_deleted'}}),
            'sibling_deleted',
        ),
        (
            _set('results', 'talk-1', projection={'state': 'ready', 'privacy_reason': 'conversation_deleted'}),
            'sibling_deleted',
        ),
        (_set('results', 'talk-1', owner_key='someone-else'), 'sibling_waits'),
        (_set('results', 'talk-1', expires_at=NOW), 'has_an_end'),
        (_set('jobs', 'talk-1', expires_at=NOW), 'has_an_end'),
        (_set('jobs', 'quiet', expires_at=NOW), 'has_an_end'),
        (_set('jobs', 'talk-1', owner_id='someone-else'), 'upload_changed'),
        (_set('jobs', 'quiet', lease_until=None), 'malformed_TypeError'),
        (_set('jobs', 'quiet', projection_binding='broken'), 'malformed_AttributeError'),
        (_set('results', 'talk-1', projection_state='erased', owner_key='someone-else'), 'sibling_waits'),
        (_binding(content_id=None), 'malformed'),
        (_set('jobs', 'quiet', capture_at='broken'), 'malformed_ValueError'),
        (lambda client: client.rows[(KEYS['jobs'], 'quiet')].pop('capture_at'), 'malformed_KeyError'),
        (
            lambda client: client.rows[(KEYS['jobs'], 'quiet')]['projection_binding'].pop('segment_ids'),
            'malformed_KeyError',
        ),
        (_binding(unknown='field'), 'malformed_TypeError'),
        (_set('results', 'talk-1', projection='broken'), 'malformed_AttributeError'),
        (_of_ledger(batch_pipeline=None), 'malformed_TypeError'),
        (_set('jobs', 'talk-1', state='result_ready'), 'sibling_waits'),
        (_set('intakes', JOB, owner_cancelled_at=NOW), 'upload_changed'),
        (_set('intakes', JOB, coalesce_group='group'), 'upload_changed'),
        (_set('intakes', JOB, owner_id='someone-else'), 'upload_changed'),
        (_set('intakes', JOB, content_id='another'), 'upload_changed'),
        (_of_ledger(status='processing'), 'upload_changed'),
        (_of_ledger(coalescing=True), 'upload_changed'),
        (_of_ledger(end_checkpoint={'at': NOW}), 'upload_changed'),
        (_of_ledger(result={**PARTIAL, 'held_segments': 2, 'failed_segments': 2}), 'upload_changed'),
        (_of_ledger(result={**PARTIAL, 'failed_segments': 2}), 'upload_changed'),
        (_of_ledger(result={**PARTIAL, 'reason_code': 'speech_detected_no_text'}), 'upload_changed'),
        (_set('artifacts', 'a-quiet', kind='transcript'), 'sound_missing'),
        (_set('artifacts', 'a-quiet', uri=None), 'sound_missing'),
        (_set('artifacts', 'a-quiet', erasure_requested=True), 'sound_missing'),
        (_set('artifacts', 'a-quiet', cleanup_after=datetime.fromtimestamp(NOW, timezone.utc)), 'sound_missing'),
    ],
)
def test_any_doubt_leaves_the_upload_as_it_is(upload, change, reason):
    client = upload[0]
    change(client)
    before = deepcopy(client.rows)
    assert _close(upload) == reason
    assert client.rows == before


@pytest.mark.parametrize(
    'path, fields',
    [
        (('users', UID), {'data_protection_level': 'e2ee'}),
        ((PRIVACY_COLLECTION, privacy_owner_key(UID)), {'generation': 1}),
        (('users', UID, 'deleted_conversations', 'talk'), {'deleted': True}),
    ],
)
def test_a_privacy_change_or_a_deletion_stops_it(upload, path, fields):
    client = upload[0]
    _row(client, 'jobs', 'quiet')['conversation_id'] = 'talk'
    client.rows.setdefault(path, {}).update(fields)
    before = deepcopy(client.rows)
    with pytest.raises(BatchPrivacyBlocked):
        _close(upload)
    assert client.rows == before


@pytest.mark.parametrize('told', ['new_memories', 'updated_memories'])
def test_a_deleted_talk_of_a_piece_beside_it_stops_it(upload, told):
    client = upload[0]
    _ledger(client)['result'] = {**PARTIAL, 'updated_memories': [], told: ['beside']}
    assert upload[2].ask(UID, CONTENT, NOW) == 1
    client.rows[('users', UID, 'deleted_conversations', 'beside')] = {'deleted': True}
    before = deepcopy(client.rows)
    with pytest.raises(BatchPrivacyBlocked):
        _close(upload)
    assert client.rows == before


def test_the_highest_of_all_measurements_counts(upload):
    job = _row(upload[0], 'jobs', 'quiet')
    assert refusal({**job, 'worker_vad_receipt': _receipt(job, 1.99)}, NOW) is None
    assert refusal({**job, 'worker_vad_receipt': _receipt(job, 2.0)}, NOW) == 'speech'
    assert refusal({**job, 'worker_vad_receipt': _receipt({'audio_uri': 'another'}, 0)}, NOW) == 'not_measured'
    assert refusal({**job, 'measured_held_vad_speech_seconds': 1.9}, NOW) is None
    assert refusal({**job, 'measured_held_vad_speech_seconds': None}, NOW) == 'not_measured'


@pytest.mark.parametrize(
    'broken, reason',
    [
        ({'recovery': 'broken'}, 'malformed_AttributeError'),
        ({'projection_binding': 'broken'}, 'malformed_AttributeError'),
        ({'projection_binding': {}}, 'malformed'),
        ({'owner_id': None}, 'malformed'),
        ({'owner_id': 7}, 'malformed'),
        ({'projection_binding': {'content_id': 7}}, 'malformed'),
        ({'projection_binding': {'content_id': {'a': 1}}}, 'malformed'),
    ],
)
def test_the_plan_counts_a_malformed_piece_and_goes_on(upload, broken, reason):
    client, store, _ = upload
    client.rows[(KEYS['jobs'], 'another')] = {**deepcopy(_row(client, 'jobs', 'quiet')), **broken}
    found, counted = uploads_of(store, ['another', 'quiet'], NOW)
    assert (found, counted) == ([(UID, CONTENT)], {'can_close': 1, reason: 1})


@pytest.fixture
def run(upload, monkeypatch, tmp_path):
    """The program itself on the rows of the test. ``run(step, ...)`` gives what it prints."""
    client, store, _ = upload
    monkeypatch.setenv('GOOGLE_CLOUD_PROJECT', 'synthetic')
    monkeypatch.setattr(script.firestore, 'Client', lambda **_: client)
    monkeypatch.setattr(script, 'FirestoreStore', lambda *_, **__: store)
    monkeypatch.setattr(script.logging, 'disable', lambda *_: None)
    others = tmp_path / 'others.csv'
    others.write_text('uid\nsomebody-else\n')

    def go(step, *extra, plan='plan.json', named=('quiet',)):
        pieces = tmp_path / 'pieces.json'
        pieces.write_text(json.dumps(list(named)))
        pieces.chmod(0o600)
        extra += ('--pieces', str(pieces)) if step == 'plan' else ()
        return script.main([step, '--stage', 'prod', '--plan', str(tmp_path / plan), '--exclude', str(others), *extra])

    return go


def _another_waits(client):
    """A second piece of the same upload waits as well, and the phone was told so."""
    client.rows[(KEYS['jobs'], 'talk-1')] = {**deepcopy(_row(client, 'jobs', 'quiet')), 'segment_id': 'talk-1'}
    del client.rows[(KEYS['results'], 'talk-1')]
    _ledger(client)['result'] = {**PARTIAL, 'held_segments': 2, 'failed_segments': 2}


def test_the_plan_counts_every_piece_an_upload_is_closed_with(upload, run, monkeypatch, tmp_path):
    client = upload[0]
    _another_waits(client)
    before = deepcopy(client.rows)
    said = run('plan')
    assert (said['pieces_named'], said['uploads'], said['people']) == ({'can_close': 1}, {'can_close': 1}, 1)
    assert said['closes_pieces'] == 2 and client.rows == before
    monkeypatch.setattr(script, 'MAX_PIECES', 1)
    with pytest.raises(SystemExit, match='more waiting pieces'):
        run('plan', plan='too-many.json')
    assert not (tmp_path / 'too-many.json').exists()


def test_the_program_closes_the_plan_it_was_approved_for_and_undoes_it(upload, run):
    client = upload[0]
    name = ('--checksum', run('plan')['checksum'])
    monday = deepcopy(client.rows)
    with pytest.raises(SystemExit, match='not the plan'):
        run('apply', '--checksum', 'another')
    assert client.rows == monday
    # The store of this test keeps the marker of a dropped field, and the clock is today's: only the answers are read.
    assert run('apply', *name) == {'uploads': {'closed': 1}} and client.settled()
    assert run('apply', *name) == {'uploads': {'already': 1}}
    assert run('undo', *name) == {'uploads': {'reopened': 1}}
    assert client.settled() and _ledger(client)['status'] == 'partial'


def test_the_program_refuses_what_was_not_prepared_for_it(upload, run, monkeypatch, tmp_path):
    client, store, _ = upload
    name = ('--checksum', run('plan')['checksum'])
    before = deepcopy(client.rows)
    (tmp_path / 'plan.json').chmod(0o644)
    with pytest.raises(SystemExit, match='only its owner'):
        run('apply', *name)
    (tmp_path / 'plan.json').chmod(0o600)
    with monkeypatch.context() as patch:
        patch.setattr(store, 'namespace', 'batch_pipeline_dev')
        with pytest.raises(SystemExit, match='not the plan'):
            run('apply', *name)
    for text, why in (('uid\n', 'empty'), ('uid\nsomebody\n""\n', 'without an account'), ('name\nx\n', 'no uid')):
        (tmp_path / 'others.csv').write_text(text)
        with pytest.raises(SystemExit, match=why):
            run('apply', *name)
    assert client.rows == before


def test_an_excluded_account_is_neither_planned_nor_closed_nor_undone(upload, run, tmp_path):
    client = upload[0]
    name = ('--checksum', run('plan')['checksum'])
    before = deepcopy(client.rows)
    with pytest.raises(SystemExit, match='names no piece'):
        run('plan', plan='empty.json', named=())
    (tmp_path / 'others.csv').write_text(f'uid\n{UID}\n')  # Added after the plan was approved.
    assert run('apply', *name) == {'uploads': {'excluded': 1}}
    said = run('plan', plan='second.json')
    assert (said['uploads'], said['people'], said['closes_pieces']) == ({'excluded': 1}, 0, 0)
    assert client.rows == before
    (tmp_path / 'others.csv').write_text('uid\nsomebody-else\n')
    assert run('apply', *name) == {'uploads': {'closed': 1}}
    closed = deepcopy(client.rows)
    (tmp_path / 'others.csv').write_text(f'uid\n{UID}\n')
    assert run('undo', *name) == {'uploads': {'excluded': 1}}
    with pytest.raises(SystemExit):  # Without a list nothing says who has to stay.
        script.main(['undo', '--stage', 'prod', '--plan', str(tmp_path / 'plan.json'), *name])
    assert client.rows == closed


@pytest.mark.parametrize('kind', ['a link', 'a folder', 'nothing'])
def test_a_private_file_has_to_be_a_plain_file(tmp_path, kind):
    path = tmp_path / 'plan.json'
    if kind == 'a link':
        (tmp_path / 'real').write_text('{}')
        (tmp_path / 'real').chmod(0o600)
        path.symlink_to(tmp_path / 'real')
    elif kind == 'a folder':
        path.mkdir(0o700)
    with pytest.raises(SystemExit, match='plain file'):
        script.read_private(str(path))


def test_an_upload_with_only_silence_beside_it_says_so(upload):
    client = upload[0]
    for key in ('talk-1', 'talk-2'):
        _row(client, 'results', key)['result']['outcome'] = 'silence'
    _ledger(client)['result'] = {**PARTIAL, 'updated_memories': [], 'no_recoverable_speech_segments': 0}
    assert _close(upload) == 'closed'
    assert _ledger(client)['result']['silent_segments'] == 2


def test_silence_beside_a_talk_is_not_reported(upload):
    client = upload[0]
    _row(client, 'results', 'talk-1')['result']['outcome'] = 'silence'
    assert _close(upload) == 'closed'
    assert 'silent_segments' not in _ledger(client)['result']
