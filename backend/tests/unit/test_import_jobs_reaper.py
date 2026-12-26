"""Tests for import-job heartbeat staleness, transactional reaping, and operator cleanup CLI."""

from datetime import datetime, timedelta, timezone
from unittest.mock import patch

import pytest

import database.import_jobs as import_jobs_db
from scripts import reap_stale_import_jobs as reaper_cli
from tests.unit.fixtures.strict_firestore_transaction import StrictFirestore

NOW = datetime(2026, 12, 18, 12, 0, 0, tzinfo=timezone.utc)


def _iso(delta: timedelta) -> str:
    return (NOW + delta).isoformat()


class TestIsImportJobStale:
    def test_legacy_job_missing_heartbeat_and_worker_id_is_stale_when_old(self):
        legacy_processing = {
            'id': 'legacy-1',
            'status': 'processing',
            'created_at': _iso(-timedelta(minutes=45)),
            'started_at': _iso(-timedelta(minutes=40)),
        }
        assert import_jobs_db.is_import_job_stale(legacy_processing, now=NOW) is True

        legacy_pending = {
            'id': 'legacy-2',
            'status': 'pending',
            'created_at': _iso(-timedelta(minutes=31)),
        }
        assert import_jobs_db.is_import_job_stale(legacy_pending, now=NOW) is True

    def test_fresh_heartbeat_protects_long_running_job_even_with_old_start(self):
        job = {
            'id': 'active-1',
            'status': 'processing',
            'created_at': _iso(-timedelta(hours=3)),
            'started_at': _iso(-timedelta(hours=3)),
            'heartbeat_at': _iso(-timedelta(minutes=2)),
        }
        assert import_jobs_db.is_import_job_stale(job, now=NOW) is False

    def test_unexpired_lease_protects_job(self):
        job = {
            'id': 'leased-1',
            'status': 'processing',
            'created_at': _iso(-timedelta(hours=2)),
            'heartbeat_at': _iso(-timedelta(minutes=40)),
            'lease_expires_at': _iso(timedelta(minutes=2)),
        }
        assert import_jobs_db.is_import_job_stale(job, now=NOW) is False

    def test_expired_lease_and_stale_heartbeat_is_stale(self):
        job = {
            'id': 'expired-1',
            'status': 'processing',
            'created_at': _iso(-timedelta(hours=2)),
            'heartbeat_at': _iso(-timedelta(minutes=35)),
            'lease_expires_at': _iso(-timedelta(minutes=31)),
        }
        assert import_jobs_db.is_import_job_stale(job, now=NOW) is True

    @pytest.mark.parametrize('status', ['completed', 'failed', 'cancelled'])
    def test_terminal_jobs_are_never_stale(self, status):
        job = {
            'id': 'done-1',
            'status': status,
            'created_at': _iso(-timedelta(days=5)),
        }
        assert import_jobs_db.is_import_job_stale(job, now=NOW) is False


class TestTransactionalReapAndClaim:
    def test_reap_stale_import_job_transitions_stale_and_skips_active_or_terminal(self):
        client = StrictFirestore()
        stale_ref = client.collection('import_jobs').document('stale-job')
        stale_ref.create(
            {
                'id': 'stale-job',
                'status': 'processing',
                'cancellation_pending': True,
                'created_at': _iso(-timedelta(hours=2)),
                'started_at': _iso(-timedelta(hours=2)),
            }
        )
        fresh_ref = client.collection('import_jobs').document('fresh-job')
        fresh_ref.create(
            {
                'id': 'fresh-job',
                'status': 'processing',
                'created_at': _iso(-timedelta(hours=2)),
                'heartbeat_at': _iso(-timedelta(minutes=5)),
            }
        )
        done_ref = client.collection('import_jobs').document('done-job')
        done_ref.create(
            {
                'id': 'done-job',
                'status': 'completed',
                'created_at': _iso(-timedelta(hours=5)),
            }
        )

        reaped = import_jobs_db.reap_stale_import_job_if_stale('stale-job', now=NOW, firestore_client=client)
        assert reaped is not None
        assert reaped['status'] == 'failed'
        assert reaped['error'] == import_jobs_db.STALE_IMPORT_JOB_ERROR
        assert reaped['completed_at'] == NOW.isoformat()
        assert reaped['cancellation_pending'] is False
        assert stale_ref.get().to_dict()['status'] == 'failed'

        # Idempotent on second call, and skips fresh/terminal jobs
        assert import_jobs_db.reap_stale_import_job_if_stale('stale-job', now=NOW, firestore_client=client) is None
        assert import_jobs_db.reap_stale_import_job_if_stale('fresh-job', now=NOW, firestore_client=client) is None
        assert import_jobs_db.reap_stale_import_job_if_stale('done-job', now=NOW, firestore_client=client) is None
        assert fresh_ref.get().to_dict()['status'] == 'processing'
        assert done_ref.get().to_dict()['status'] == 'completed'

    def test_claim_import_job_for_processing_respects_leases_and_terminal_states(self):
        client = StrictFirestore()
        pending_ref = client.collection('import_jobs').document('p1')
        pending_ref.create({'id': 'p1', 'status': 'pending', 'created_at': _iso(-timedelta(minutes=1))})

        claimed = import_jobs_db.claim_import_job_for_processing(
            'p1', 'w1', now=NOW, lease_seconds=300, firestore_client=client
        )
        assert claimed is not None
        assert claimed['status'] == 'processing'
        assert claimed['worker_id'] == 'w1'
        assert claimed['started_at'] == NOW.isoformat()
        assert claimed['heartbeat_at'] == NOW.isoformat()
        assert claimed['lease_expires_at'] == _iso(timedelta(seconds=300))

        # Unexpired lease blocks takeover
        assert (
            import_jobs_db.claim_import_job_for_processing(
                'p1',
                'w2',
                now=NOW + timedelta(seconds=100),
                allow_lease_takeover=True,
                firestore_client=client,
            )
            is None
        )

        # Expired lease allows takeover while preserving started_at
        taken = import_jobs_db.claim_import_job_for_processing(
            'p1',
            'w2',
            now=NOW + timedelta(seconds=300),
            allow_lease_takeover=True,
            firestore_client=client,
        )
        assert taken is not None
        assert taken['worker_id'] == 'w2'
        assert taken['started_at'] == NOW.isoformat()

        # Cancelled job cannot be claimed
        cancelled_ref = client.collection('import_jobs').document('c1')
        cancelled_ref.create({'id': 'c1', 'status': 'cancelled'})
        assert (
            import_jobs_db.claim_import_job_for_processing(
                'c1', 'w3', now=NOW, allow_lease_takeover=True, firestore_client=client
            )
            is None
        )


class TestOperatorReapCli:
    def test_dry_run_vs_apply_never_prints_uids_and_cleans_archives(self, capsys):
        client = StrictFirestore()
        secret_uid = 'sensitive-uid-12345'
        client.collection('import_jobs').document('stale-1').create(
            {
                'id': 'stale-1',
                'uid': secret_uid,
                'status': 'processing',
                'source_type': 'limitless',
                'created_at': _iso(-timedelta(hours=1)),
                'upload_bucket': 'syncing-local',
                'upload_blob': f'imports/{secret_uid}/stale-1.zip',
            }
        )
        client.collection('import_jobs').document('active-1').create(
            {
                'id': 'active-1',
                'uid': secret_uid,
                'status': 'processing',
                'source_type': 'transcript_files',
                'created_at': _iso(-timedelta(minutes=5)),
                'heartbeat_at': _iso(-timedelta(minutes=1)),
            }
        )
        active_jobs = [
            client.collection('import_jobs').document('stale-1').get().to_dict(),
            client.collection('import_jobs').document('active-1').get().to_dict(),
        ]
        deleted_gcs = []

        with patch.object(import_jobs_db, 'list_active_import_jobs', return_value=active_jobs), patch.object(
            reaper_cli.storage, 'delete_import_archive', side_effect=lambda b, o: deleted_gcs.append((b, o))
        ):
            dry_counts = reaper_cli.reap_stale_jobs(client, apply=False, stale_minutes=30, now=NOW)
            dry_out = capsys.readouterr().out
            assert dry_counts == {'scanned': 2, 'stale': 1, 'reaped': 0, 'skipped_active': 1, 'archives_deleted': 0}
            assert secret_uid not in dry_out
            assert 'stale-1' in dry_out
            assert deleted_gcs == []
            assert client.collection('import_jobs').document('stale-1').get().to_dict()['status'] == 'processing'

            apply_counts = reaper_cli.reap_stale_jobs(client, apply=True, stale_minutes=30, now=NOW)
            apply_out = capsys.readouterr().out
            assert apply_counts == {'scanned': 2, 'stale': 1, 'reaped': 1, 'skipped_active': 1, 'archives_deleted': 1}
            assert secret_uid not in apply_out
            assert deleted_gcs == [('syncing-local', f'imports/{secret_uid}/stale-1.zip')]
            assert client.collection('import_jobs').document('stale-1').get().to_dict()['status'] == 'failed'
            assert client.collection('import_jobs').document('active-1').get().to_dict()['status'] == 'processing'
