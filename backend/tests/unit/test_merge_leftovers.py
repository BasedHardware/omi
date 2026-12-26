"""Copies of a merge that stopped are removed once nothing can use them, and nothing else ever is."""

from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from google.api_core.exceptions import PreconditionFailed, ServiceUnavailable
from google.cloud import firestore

from database import conversation_merge_jobs as jobs, legal_holds, raw_live_routes
from database.conversation_finalization_schema import FINALIZATION_HISTORY_TTL
from database.conversation_merge_policy import TARGET_JOB, MergeTargetTaken
from scripts import merge_leftovers_owe
from tests.unit.test_audio_durable_outbox import Blob, remote  # noqa: F401 (fixture)
from tests.unit.test_merge_carries_raw_audio import checksums, heard  # noqa: F401 (checksums is a fixture)
from tests.unit.test_merge_keeps_skipped_audio import UID, world  # noqa: F401 (fixture)
from tests.unit.test_merge_stopped_copies import stopped  # noqa: F401 (fixture)
from utils.conversations import merge_conversations_job, merge_leftovers
from utils.conversations.merge_leftovers import OBJECTS, clean


def objects(outcome):
    return OBJECTS.labels(outcome=outcome)._value.get()


class Cleanup:
    """A merge that stopped after its copies, rolled back by the real recovery."""

    def __init__(self, stopped, monkeypatch):
        self.stopped, self.bucket = stopped, stopped.bucket
        self.rows = stopped.rows.rows
        monkeypatch.setattr(Blob, 'metageneration', 1, raising=False)
        monkeypatch.setattr(Blob, 'time_created', stopped.clock + timedelta(seconds=1), raising=False)
        self.routes = []
        monkeypatch.setattr(raw_live_routes, 'committed_and_pending_routes', lambda *a, **kw: self.routes)
        self.counted = {name: objects(name) for name in merge_leftovers.LeftoverOutcome}
        assert stopped.recover() == 'rolled_back'

    @property
    def job(self):
        return self.rows[(jobs.COLLECTION, self.stopped.job['job_id'])]

    @property
    def copies(self):
        return self.stopped.stored(self.stopped.target)

    def row(self, collection, cid=None):
        return ('users', UID, collection, cid or self.stopped.target)

    def run(self, after=timedelta(minutes=31)):
        self.stopped.clock += after
        result = clean(self.stopped.job['job_id'], firestore_client=self.stopped.rows)
        for key in [key for key, value in self.job.items() if value is firestore.DELETE_FIELD]:
            del self.job[key]
        assert self.stopped.stored().items() >= self.stopped.originals.items(), 'an original is gone'
        return result

    def new(self, outcome):
        return objects(outcome) - self.counted[outcome]

    def due_in(self):
        return self.job['reconcile_after_at'] - self.stopped.clock


@pytest.fixture
def cleanup(stopped, monkeypatch):  # noqa: F811
    return Cleanup(stopped, monkeypatch)


def test_the_copies_go_and_the_originals_stay(cleanup):
    count = len(cleanup.copies)
    assert count and cleanup.job[jobs.LEFTOVERS] is True
    assert cleanup.run() == 'done'
    assert cleanup.copies == {} and cleanup.new('removed') == count
    assert heard('a') == cleanup.stopped.sound
    assert jobs.LEFTOVERS not in cleanup.job and 'reconcile_after_at' not in cleanup.job
    assert cleanup.job['expires_at'] == cleanup.stopped.clock + FINALIZATION_HISTORY_TTL
    assert cleanup.run() == 'not_due'


def test_a_late_copy_goes_too_because_nothing_is_listed_for_30_minutes(cleanup):
    assert cleanup.run(timedelta(minutes=29)) == 'not_due'
    assert cleanup.copies == cleanup.stopped.copies
    for folder in ('chunks', 'playback', 'merged', 'audio'):  # Playback can have built its files from a saved row.
        late = cleanup.bucket.blob(f'{folder}/{UID}/{cleanup.stopped.target}/99.000000.bin')
        late.upload_from_string(b'late', if_generation_match=0)
    assert cleanup.run(timedelta(minutes=2)) == 'done' and cleanup.copies == {}


def test_the_job_is_kept_past_its_usual_expiry_while_copies_are_owed(cleanup):
    assert 'expires_at' not in cleanup.job
    assert cleanup.run(FINALIZATION_HISTORY_TTL + timedelta(days=1)) == 'done'
    assert cleanup.copies == {} and 'expires_at' in cleanup.job


@pytest.mark.parametrize('collection', ['conversations', 'recording_sessions', 'deleted_conversations'])
def test_whatever_names_the_merged_id_keeps_every_copy(cleanup, collection):
    """A session without a row, a row without a session (its save can fail), or a deletion marker alone."""
    cleanup.rows[cleanup.row(collection)] = {'status': 'in_progress'}
    assert cleanup.run() == 'referenced'
    assert cleanup.copies == cleanup.stopped.copies and cleanup.new('kept_referenced') == len(cleanup.copies)
    # Export and deletion find sound under a row. Without one the job must not forget it.
    assert (jobs.LEFTOVERS in cleanup.job) is (collection != 'conversations')


def test_an_original_or_a_route_that_names_the_merged_id_keeps_every_copy(cleanup):
    cleanup.rows[cleanup.row('conversations', 'a')]['transcript_corrections_moved_to'] = cleanup.stopped.target
    assert cleanup.run() == 'referenced'
    del cleanup.rows[cleanup.row('conversations', 'a')]['transcript_corrections_moved_to']
    cleanup.routes = [{'path': 'raw-live/x'}]
    assert cleanup.run(timedelta(days=1)) == 'referenced'
    assert cleanup.copies == cleanup.stopped.copies
    cleanup.routes = []
    assert cleanup.run(timedelta(days=1)) == 'done' and cleanup.copies == {}


def test_a_session_that_opens_after_the_list_still_keeps_the_copies(cleanup, monkeypatch):
    listed = merge_leftovers.listed

    def then_opened(uid, target):
        copies = listed(uid, target)
        cleanup.rows[cleanup.row('recording_sessions')] = {'lifecycle_phase': 'in_progress'}
        return copies

    monkeypatch.setattr(merge_leftovers, 'listed', then_opened)
    assert cleanup.run() == 'referenced' and cleanup.copies == cleanup.stopped.copies


def test_a_failed_check_deletes_nothing_and_is_tried_again(cleanup, monkeypatch):
    with monkeypatch.context() as patch:
        patch.setattr(jobs, 'claimed_elsewhere', MagicMock(side_effect=ServiceUnavailable('down')))
        waits = []
        for _ in range(6):
            assert cleanup.run(timedelta(days=1)) == 'failed'
            waits.append(cleanup.due_in())
    assert waits == [merge_leftovers.SOON] * 4 + [merge_leftovers.DAILY] * 2
    assert cleanup.copies == cleanup.stopped.copies and cleanup.new('failed') == 6
    assert cleanup.run(timedelta(days=1)) == 'done' and cleanup.copies == {}


def test_a_hold_or_a_busy_account_is_a_wait_and_not_a_failure(cleanup):
    hold, gate = ('legal_holds', UID), (legal_holds.GO_SESSION_ERASE_GATES_COLLECTION, UID)
    legal_holds.place_legal_hold(UID, issuer='admin', firestore_client=cleanup.stopped.rows)
    assert cleanup.run() == 'held' and cleanup.due_in() == merge_leftovers.DAILY
    del cleanup.rows[hold]
    legal_holds._hold_background_erase_gate(UID, 'another', cleanup.stopped.rows, renew=False)
    assert cleanup.run(timedelta(days=1)) == 'busy' and cleanup.due_in() == merge_leftovers.SOON
    assert cleanup.copies == cleanup.stopped.copies
    assert 'leftovers_failures' not in cleanup.job and not cleanup.new('failed')
    del cleanup.rows[gate]
    assert cleanup.run(timedelta(days=1)) == 'done' and cleanup.copies == {}


def test_an_object_older_than_the_job_or_changed_since_the_list_stays(cleanup, monkeypatch):
    first, second, *rest = cleanup.bucket.list_blobs(f'chunks/{UID}/{cleanup.stopped.target}/')
    first.time_created = cleanup.job['created_at'] - timedelta(seconds=1)
    second.delete = MagicMock(side_effect=PreconditionFailed('changed'))
    assert cleanup.run() == 'partly'
    assert set(cleanup.copies) == {first.name, second.name}
    assert cleanup.new('kept_older') == cleanup.new('kept_changed') == 1
    del second.delete
    assert cleanup.run() == 'done' and set(cleanup.copies) == {first.name}


def test_a_delete_that_fails_halfway_is_finished_later(cleanup):
    *_, last = cleanup.bucket.list_blobs(f'chunks/{UID}/{cleanup.stopped.target}/')
    last.delete = MagicMock(side_effect=ServiceUnavailable('no answer'))
    assert cleanup.run() == 'failed' and last.name in cleanup.copies
    del last.delete
    del cleanup.rows[(legal_holds.GO_SESSION_ERASE_GATES_COLLECTION, UID)]  # Expires within a minute.
    assert cleanup.run() == 'done' and cleanup.copies == {}


def test_a_large_recording_takes_several_sweeps(cleanup, monkeypatch):
    monkeypatch.setattr(merge_leftovers, 'MAX_DELETES', len(cleanup.copies) - 1)
    assert cleanup.run() == 'partly' and len(cleanup.copies) == 1
    assert cleanup.run() == 'done' and cleanup.copies == {}


def test_the_switch_and_an_account_deletion_keep_the_job_owed(cleanup, monkeypatch):
    monkeypatch.setenv('MERGE_LEFTOVER_CLEANUP_ENABLED', 'false')
    assert cleanup.run() == 'disabled' and cleanup.copies == cleanup.stopped.copies
    monkeypatch.delenv('MERGE_LEFTOVER_CLEANUP_ENABLED')
    cleanup.rows[('account_deletions', UID)] = {'wipe_status': 'running'}
    assert cleanup.run(timedelta(days=1)) == 'account_pending_deletion'
    assert cleanup.copies == cleanup.stopped.copies and cleanup.job[jobs.LEFTOVERS] is True


def test_a_second_merge_of_the_same_recordings_is_untouched(cleanup):
    first = cleanup.stopped.job
    cleanup.stopped.job = cleanup.stopped.admit()
    assert cleanup.stopped.merge(cleanup.stopped.job) is True
    second = cleanup.stopped.stored(cleanup.stopped.target)
    cleanup.stopped.clock += timedelta(minutes=31)
    assert clean(first['job_id'], firestore_client=cleanup.stopped.rows) == 'done'
    assert cleanup.stopped.stored() == {**cleanup.stopped.originals, **second}


def test_the_sweep_sends_an_owed_job_to_its_cleanup(monkeypatch):
    from services import conversation_finalization as service

    done, undone, reminded = MagicMock(), MagicMock(), MagicMock()
    monkeypatch.setattr(merge_conversations_job, 'clean_leftovers', done)
    monkeypatch.setattr(merge_conversations_job, 'reconcile', undone)
    monkeypatch.setattr(merge_conversations_job, 'remind', reminded)
    for name in (
        'replay_enabled',
        'is_listen_finalization_tasks_configured',
        'is_listen_finalization_dispatch_enabled',
    ):
        monkeypatch.setattr(service, name, lambda: True)
    monkeypatch.setattr(service, 'due_marker_sweep', MagicMock(remark_missing_due_markers=lambda **kw: {'remarked': 0}))
    monkeypatch.setattr(service, '_publish_job_metrics', MagicMock())
    found = [{'job_id': 'owed', 'kind': jobs.KIND, jobs.LEFTOVERS: True}, {'job_id': 'stuck', 'kind': jobs.KIND}]
    found.append({'job_id': 'held', 'kind': jobs.KIND, 'phase': jobs.HELD})
    database = MagicMock(get_finalization_replay_candidates=lambda **kw: found)
    database.get_finalization_replay_oldest_overdue_age_seconds.return_value = 0.0
    database.recover_stranded_byok_jobs.return_value = {'blocked': 0, 'errors': 0}
    monkeypatch.setattr(service, 'jobs_db', database)
    service.reconcile_listen_finalization_jobs(firestore_client='client')
    done.assert_called_once_with('owed', firestore_client='client')
    undone.assert_called_once_with('stuck', firestore_client='client')
    reminded.assert_called_once_with('held', firestore_client='client')


def test_the_merge_never_writes_over_a_row_it_did_not_make(monkeypatch):
    from database import conversations

    store = MagicMock()
    row = {'id': 'merged', 'status': 'in_progress', 'data_protection_level': 'standard'}
    store.collection().document().collection().document().get.return_value = SimpleNamespace(
        exists=True, to_dict=lambda: row
    )
    monkeypatch.setattr(conversations, 'db', store)
    monkeypatch.setattr(conversations.conversation_headroom, 'guard_owner', lambda *a: None)
    with pytest.raises(MergeTargetTaken):
        conversations.upsert_conversation_with_lifecycle(UID, {'id': 'merged', 'status': 'processing', TARGET_JOB: 'j'})
    store.transaction().set.assert_not_called()
    store.transaction().update.assert_not_called()


def before_the_release(cleanup):
    """The job row as finish_recovery left it before rollbacks owed their own cleanup."""
    del cleanup.job[jobs.LEFTOVERS], cleanup.job['reconcile_after_at']
    cleanup.job['expires_at'] = cleanup.job['updated_at'] + FINALIZATION_HISTORY_TTL
    rows, found = cleanup.stopped.rows, MagicMock()
    found.document = rows.collection(jobs.COLLECTION).document
    found.where.return_value.where.return_value.limit.return_value.stream.side_effect = lambda: [
        SimpleNamespace(id=cleanup.stopped.job['job_id'], to_dict=lambda: dict(cleanup.job))
    ]
    return SimpleNamespace(collection=lambda name: found, transaction=rows.transaction)


def test_a_merge_stopped_in_the_window_is_owed_once(cleanup):
    client, closed = before_the_release(cleanup), cleanup.job['updated_at']
    window = closed, closed + timedelta(seconds=1)
    dry = merge_leftovers_owe.run(*window, False, firestore_client=client)
    assert dry['owed'] == 0 and jobs.LEFTOVERS not in cleanup.job
    assert dry['inside']['objects'] == len(cleanup.copies) and dry['inside']['jobs_with_copies'] == 1
    assert merge_leftovers_owe.run(*window, True, firestore_client=client)['owed'] == 1
    assert cleanup.run() == 'done' and cleanup.copies == {}
    # A finished cleanup stays finished, also for a window that covers its last change.
    before = dict(cleanup.job)
    late = closed, cleanup.stopped.clock + timedelta(days=1)
    assert merge_leftovers_owe.run(*late, True, firestore_client=client)['owed'] == 0
    assert not jobs.owe_leftovers(cleanup.stopped.job['job_id'], *late, firestore_client=client)
    assert cleanup.job == before


@pytest.mark.parametrize('case', ['before', 'after', 'unproven'])
def test_a_merge_outside_the_window_or_with_a_kept_row_is_never_owed(cleanup, case):
    client, closed = before_the_release(cleanup), cleanup.job['updated_at']
    second = timedelta(seconds=1)
    window = {'before': (closed + second, closed + 2 * second), 'after': (closed - second, closed)}.get(
        case, (closed, closed + second)
    )
    if case == 'unproven':
        cleanup.job['failure_code'] = 'merge_target_unproven'
    totals = merge_leftovers_owe.run(*window, True, firestore_client=client)
    assert totals['owed'] == 0
    assert case == 'unproven' or totals[case]['objects'] == len(cleanup.copies)
    assert not jobs.owe_leftovers(cleanup.stopped.job['job_id'], *window, firestore_client=client)
    assert cleanup.run() == 'not_due' and cleanup.copies == cleanup.stopped.copies
