"""Distinct recording diagnostics use only synthetic, already-selected coordinator paths."""

from collections import Counter
import io
import json
import time
from types import SimpleNamespace

import pytest

from database import _client
from tests.unit.test_record_seal_cluster_repair import CursorClient, FakeProcess, OrderedJobsClient, pending_job
from utils.batch_pipeline import record_seal_cluster_repair as cluster, record_seal_sweeper
from utils.batch_pipeline.record_seal_pass import RecordingPass
from utils.batch_pipeline.record_seal_repair_cursor import RepairCursor


def path(index):
    return f'users/synthetic/conversations/capture-{index}'


MEMBERS = [path(i) for i in range(118)]
LIST = dict(
    disposition='proof_refused', proof_reason='other', read_operation='list_audio_chunks', read_error_class='KeyError'
)
KEY = dict(disposition='read_error', read_operation='key_for_owner', read_error_class='PermissionDenied')


@pytest.fixture
def sweep(monkeypatch):
    """Run the real discovery, cursor, scheduling, child pipe and finalization against local fakes."""
    jobs = OrderedJobsClient([])
    client = CursorClient()
    refs = {}
    client.collection = lambda name: (
        SimpleNamespace(document=lambda key: refs.setdefault(key, CursorClient()))
        if name == 'batch_pipeline_prod_maintenance'
        else jobs.collection(name)
    )
    monkeypatch.setattr(_client, 'get_firestore_client', lambda: client)
    monkeypatch.setattr(record_seal_sweeper, 'read_producer_pod_proof', lambda: None)
    monkeypatch.setattr(record_seal_sweeper, 'require_fresh_proof', lambda _: None)
    monkeypatch.setattr(cluster.config, 'require_runtime', lambda: None)
    monkeypatch.setattr(cluster.config, 'server_flags', dict)
    monkeypatch.setattr(cluster.config, 'cursor_secret', lambda: b'x' * 32)
    monkeypatch.setenv('RECORD_SEAL_REPAIR_MODE', 'plan')
    monkeypatch.setenv('RECORD_SEAL_REPAIR_WORKERS', '4')
    monkeypatch.setenv('RECORD_SEAL_REPAIR_ROW_SECONDS', '10')
    monkeypatch.setenv('RECORD_SEAL_REPAIR_RUN_SECONDS', '140')
    monkeypatch.setenv('RECORD_SEAL_REPAIR_ENABLED', 'true')
    monkeypatch.setenv('RECORD_SEAL_REPAIR_JOBS', 'on')
    monkeypatch.setenv('RECORD_SEAL_REPAIR_FRESH_ENABLED', 'true')
    monkeypatch.setattr(cluster.refactor_modes, 'record_seal_repair_age_order', lambda: False)
    coordinate = cluster.coordinate
    launches, replies, events = Counter(), {}, []

    def simulate(rows, **kwargs):
        clock = [0.0]

        def launch(recording, seconds, mode):
            assert mode == 'plan'
            launches[recording] += 1
            response = replies.get(recording, [{'disposition': 'eligible'}])
            if isinstance(response, Exception):
                raise response
            process = FakeProcess(clock, clock[0] if response else float('inf'))
            if response:
                result = response[min(len(response), launches[recording]) - 1]
                process.stdout = io.BytesIO(json.dumps(result).encode())
            return process

        return coordinate(
            rows,
            **kwargs,
            launch=launch,
            clock=lambda: clock[0],
            pause=lambda amount: clock.__setitem__(0, clock[0] + amount),
        )

    monkeypatch.setattr(cluster, 'coordinate', simulate)

    def run(counts, **kwargs):
        report = cluster.run(progress=events.append, recordings=counts, **kwargs)
        assert all(cursor.writes == 0 for cursor in refs.values())
        return report

    return SimpleNamespace(run=run, launches=launches, replies=replies, jobs=jobs, refs=refs, events=events)


def test_retries_duplicate_documents_and_lanes_count_once_per_cause(sweep):
    now = time.time()
    sweep.jobs.documents = [
        pending_job(0, now - 3600),
        pending_job(0, now - 3600),
        pending_job(1, now - 3800),
        pending_job(120, now - 7201),
        pending_job(121, now - 90),
    ]
    sweep.replies.update(
        {
            path(0): [LIST, LIST],
            path(1): [LIST, KEY],
            path(120): [LIST],
            path(121): [KEY],  # Fresh-only, outside the frozen backlog.
        }
    )
    counts = RecordingPass(MEMBERS)
    report = sweep.run(counts)
    assert sweep.launches[path(0)] >= 2 and sweep.launches[path(1)] >= 2
    assert sweep.launches[path(121)] > 0
    assert counts.summary() == {
        'scan_outcome': 'complete',
        'scanned': {'inside': 2, 'outside': 1},
        'affected': {'inside': 2, 'outside': 1},
        'failures': [
            {'operation': 'key_for_owner', 'category': 'PermissionDenied', 'inside': 1, 'outside': 0},
            {'operation': 'list_audio_chunks', 'category': 'KeyError', 'inside': 2, 'outside': 1},
        ],
    }
    baseline = sweep.launches.copy(), len(sweep.jobs.queries)
    sweep.jobs.queries.clear()
    sweep.launches.clear()
    assert sweep.run(None) == report
    assert (sweep.launches, len(sweep.jobs.queries)) == baseline


def test_real_zero_requires_all_pages_and_all_shards(sweep):
    sweep.jobs.documents = [pending_job(i, 1000 + i) for i in range(260)]
    counts = RecordingPass(MEMBERS)
    sweep.run(counts, shard=0, shards=2)
    assert counts.summary() == {'scan_outcome': 'incomplete'}
    sweep.run(counts, shard=1, shards=2)
    assert counts.summary() == {
        'scan_outcome': 'complete',
        'scanned': {'inside': 118, 'outside': 142},
        'affected': {'inside': 0, 'outside': 0},
        'failures': [],
    }
    sweep.run(counts, shard=0, shards=2)
    assert counts.summary() == {'scan_outcome': 'shard_overlap'}


def test_overlapping_ownership_cannot_be_summed(sweep, monkeypatch):
    monkeypatch.setattr(cluster, 'owns_record', lambda *args, **kwargs: True)
    sweep.jobs.documents = [pending_job(1)]
    counts = RecordingPass(MEMBERS)
    for shard in range(2):
        sweep.run(counts, shard=shard, shards=2)
    assert counts.summary() == {'scan_outcome': 'shard_overlap'}


@pytest.mark.parametrize('members', [None, [], MEMBERS[:-1], MEMBERS[:-1] + [MEMBERS[0]], MEMBERS[:-1] + ['bad/path']])
def test_membership_unavailable_is_not_an_empty_outside_cohort(sweep, members):
    counts = RecordingPass(members)
    sweep.run(counts)
    assert counts.summary() == {'scan_outcome': 'membership_unavailable'}


@pytest.mark.parametrize('cause', ['timeout', 'launch', 'malformed', 'resumed', 'disabled', 'deferred', 'refill'])
def test_partial_scans_never_report_zero(sweep, monkeypatch, cause):
    counts = RecordingPass(MEMBERS)
    sweep.jobs.documents = [pending_job(0)]
    if cause == 'timeout':
        sweep.replies[path(0)] = []
    elif cause == 'launch':
        sweep.replies[path(0)] = RuntimeError('private-error')
    elif cause == 'malformed':
        sweep.jobs.documents = [pending_job(0, owner_id='invalid/owner')]
    elif cause == 'resumed':
        original = RepairCursor.read

        def resumed(self, budget):
            if 'backlog' in next(k for k, ref in sweep.refs.items() if ref is self.ref):
                return {'path': 'batch_pipeline_prod_jobs/private', 'enqueued_at': 1}
            return original(self, budget)

        monkeypatch.setattr(RepairCursor, 'read', resumed)
    elif cause == 'refill':
        original_discover = cluster.discover_jobs
        failed = []

        def fail_once(*args, **kwargs):
            if kwargs.get('newest') and not failed:
                failed.append(True)
                raise ValueError('private-error')
            return original_discover(*args, **kwargs)

        monkeypatch.setattr(cluster, 'discover_jobs', fail_once)
    elif cause == 'disabled':
        monkeypatch.setenv('RECORD_SEAL_REPAIR_JOBS', 'off')
    else:
        monkeypatch.setenv('RECORD_SEAL_REPAIR_WORKERS', '1')
        monkeypatch.setenv('RECORD_SEAL_REPAIR_RUN_SECONDS', '1')
        sweep.jobs.documents = [pending_job(i) for i in range(150)]
    sweep.run(counts)
    assert counts.summary() == {'scan_outcome': 'incomplete'}


def test_recording_identity_includes_owner_and_ignores_job_identity():
    counts = RecordingPass(MEMBERS)
    counts.begin(0, 1)
    for owner in ('synthetic', 'another'):
        recording = f'users/{owner}/conversations/capture-0'
        for job in ('primary', 'continuation'):
            counts.select(recording, 0)
            counts.observe(recording, 0, 'proof_refused', dict(LIST, job_id=job))
    counts.finish(0)
    assert counts.summary()['failures'] == [
        {'operation': 'list_audio_chunks', 'category': 'KeyError', 'inside': 1, 'outside': 1}
    ]


def test_exhausted_scan_still_needs_a_terminal_result_for_every_selected_path():
    counts = RecordingPass(MEMBERS)
    counts.begin(0, 1)
    counts.select(path(1), 0)
    counts.finish(0)
    assert counts.summary() == {'scan_outcome': 'incomplete'}


def test_untrusted_child_labels_never_leave_the_coordinator(sweep):
    private = 'private-key/1234'
    sweep.jobs.documents = [pending_job(123)]
    sweep.replies[path(123)] = [dict(LIST, read_operation=private, proof_reason=private, read_error_class=private)]
    counts = RecordingPass(MEMBERS)
    report = sweep.run(counts)
    assert counts.summary()['failures'] == [
        {'operation': 'proof_refused', 'category': 'other', 'inside': 0, 'outside': 1}
    ]
    exported = json.dumps([report, sweep.events, counts.summary()])
    for secret in (private, 'synthetic', 'capture-', sweep.jobs.documents[0].id):
        assert secret not in exported
