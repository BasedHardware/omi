"""SCA-9435: late uploads whose phone still names the recording's first conversation, through the upload route."""

from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
import hashlib
import socket
import struct
from time import time
from types import SimpleNamespace

import numpy as np
import pytest

from config import batch_pipeline_record_wal_handoff as handoff_config
from config.capture_retention import RETAINED_AT
from config.record_wal_duplicate import MERGE_PLAN_FIELD, MERGE_TARGET_FIELD, RETAINED_DONORS_FIELD, SETTLED_FIELD
from config.policy import BatchUnitPolicy
from database import record_wal_capacity as capacity, sync_record_wait_cache
from tests.unit.test_record_wal_handoff import NS, ROW_PATH, UID, world  # noqa: F401
from tests.unit.test_record_wal_rollover import (
    CID,
    DEVICE,
    INTAKE,
    JOB,
    LATEST,
    ORIGIN,
    SEGMENT,
    UNIT,
    client,  # noqa: F401
    rollover,  # noqa: F401
    router,
    session,
)
from tests.unit.test_record_wal_settle import Artifacts, RATE, voice, wav
from utils.batch_pipeline import artifact_policy, capture_decode, live_upload as live, record_lease_append
from utils.batch_pipeline import record_wal_metrics as metrics, record_wal_settle_shadow as shadow
from utils.sync.capture_manifest import issue_capture_manifest

# Every lifecycle state that keeps an upload on the phone, at the target check and again before custody.
BLOCKED = [
    dict(deleted=True),
    dict(discarded=True),
    dict(is_locked=True),
    dict(deferred=True),
    dict(uses_custom_stt=True),
    dict(sync_merged_into='elsewhere'),
    dict(sync_merged_from=['donor']),
    dict(smart_merge=dict(source_ids=['donor'])),
    dict(merge_job_id='merging'),
    dict(v3_claims_transferred_to='elsewhere'),
    dict(record_audio_removal_pending=True),
    {SETTLED_FIELD: True},
    {RETAINED_DONORS_FIELD: ['donor']},
    {MERGE_TARGET_FIELD: 'elsewhere'},
    {MERGE_PLAN_FIELD: dict(target='elsewhere')},
    {RETAINED_AT: 'malformed'},
]

RECORD = voice(4.0, seed=1)
HEARD = RECORD * 0.7  # the same sound through another decoder: not byte-identical
OTHER = voice(4.0, seed=2)


def packed(samples):
    pcm = np.asarray(samples, dtype='<i2').tobytes()
    return b''.join(struct.pack('<I', 320) + pcm[i : i + 320] for i in range(0, len(pcm), 320))


def counts():
    return {
        sample.labels['outcome']: sample.value
        for metric in metrics.late_uploads.collect()
        for sample in metric.samples
        if sample.name.endswith('_total')
    }


@pytest.fixture
def late(rollover, world, client, monkeypatch):  # noqa: F811
    monkeypatch.setenv('RECORD_WAL_PACKET_DIFF_MODE', 'off')
    monkeypatch.setenv('RECORD_WAL_HANDOFF_ENABLED', 'false')
    monkeypatch.setenv('RECORD_WAL_HANDOFF_SETTLE_ENABLED', 'true')
    monkeypatch.setenv('SYNC_RECORD_COVERAGE_RECOVERY_PERCENT', '100')
    monkeypatch.setattr(handoff_config, 'CLOSED_SETTLE_PERCENT', 100)
    monkeypatch.setattr(live, 'decode_units', capture_decode.decode_units)
    # Unsigned uploads find their record only while live admission is on, as in production.
    policy = BatchUnitPolicy(batch_enabled=True, live_admission_enabled=True, live_record_enabled=True)
    monkeypatch.setattr(router, 'resolve_batch_policy', lambda _: policy)
    memo = {}
    redis = SimpleNamespace(
        get=memo.get,
        set=lambda key, value, **_: memo.setdefault(key, value),
        pttl=lambda key: 1000 if key in memo else -2,
    )
    monkeypatch.setattr(sync_record_wait_cache, '_marker_client', lambda: redis)
    monkeypatch.setattr(router, 'remember_recovery_waits', lambda *a, **kw: None)
    artifacts = Artifacts({SEGMENT: wav(RECORD)})
    rollover.artifacts = artifacts
    monkeypatch.setattr(artifact_policy, 'artifacts_for', lambda _: artifacts)

    def offline(*args, **kwargs):
        raise ConnectionRefusedError('Redis is optional here and fails open')

    monkeypatch.setattr(socket.socket, 'connect', offline)

    def forbidden(*args, **kwargs):
        pytest.fail('an origin match may only prove audio')

    for name in ('retain_upload', 'rearm_partial'):
        monkeypatch.setattr(record_lease_append, name, forbidden)
    monkeypatch.setattr(live.record_gap_fill, 'run_gap_fill', forbidden)
    start = int(time()) - 7200
    rollover.rows[UNIT].update(capture_at=float(start), duration_seconds=4.0)

    def post(samples=HEARD, *, at=start, extra=None, signed=True, sid=ORIGIN, cid=CID, device='12345678', headers=None):
        files = [
            ('files', (f'audio_omi_pcm16_16000_1_fs160_{when}.bin', packed(audio), 'application/octet-stream'))
            for when, audio in [(at, samples), *(extra or [])]
        ]
        claims = [dict(name=n, sha256=hashlib.sha256(body).hexdigest()) for _, (n, body, _) in files]
        head = {'X-App-Platform': 'android', 'X-Device-Id-Hash': device, **(headers or {})}
        if signed:
            head['X-Omi-Sync-Capture-Manifest'] = issue_capture_manifest(UID, 'android_' + device, cid, claims)
        return client.post(
            '/v2/sync-local-files',
            params=dict(conversation_id=cid, recording_session_id=sid),
            headers=head,
            files=files,
        )

    rollover.send, rollover.start, rollover.audio, rollover.world, rollover.memo = post, start, artifacts, world, memo
    return rollover


@pytest.fixture
def append(late, monkeypatch):
    """The ordinary append path, which only a matching binding or recent audio may reach."""
    archived = []

    async def retained(*args, **kwargs):
        return None

    monkeypatch.setattr(router, 'archive_mobile_batch_raw_files', lambda *a, **kw: archived.append(1) or ['raw'])
    monkeypatch.setattr(record_lease_append, 'retain_upload', retained)
    return archived


def refused(late, response, before=None):
    """The phone keeps its copy: today's answer, and nothing stored or reserved."""
    assert response.status_code == 409, response.text
    codes = ('record_capture_conflict', 'record_capture_privacy_blocked', 'record_capture_byok_conflict')
    assert response.json()['code'] in codes
    assert not late.world.bucket.rows and not late.world.rows('wal_handoffs')
    if before is not None:
        assert late.rows == before


@pytest.mark.parametrize('signed', [True, False])
def test_second_generation_byte_identical_upload_returns_the_completed_job(late, signed):
    before = counts()
    jobs = deepcopy(late.world.rows('jobs'))
    for _ in range(2):  # the second is a lost acknowledgment, answered from the alias
        response = late.send(RECORD, signed=signed)
        assert response.status_code == 202, response.text
        assert response.json()['job_id'] == JOB and response.json()['status'] == 'completed'
    assert late.world.rows('jobs') == jobs and not late.world.rows('wal_handoffs')
    assert counts()['identity_accepted'] == before['identity_accepted'] + 2


@pytest.mark.parametrize('signed', [True, False])
def test_covered_upload_is_stored_and_settled_before_success(late, signed):
    before = counts()
    jobs = deepcopy(late.world.rows('jobs'))
    response = late.send(signed=signed)
    assert response.status_code == 200, response.text
    assert response.json()['outcome'] == 'success'
    (stored,) = late.world.rows('wal_files').values()
    assert stored['obligation']['state'] == 'settled' and stored['conversation_id'] == CID
    assert stored['receipt']['sha256'] == hashlib.sha256(packed(HEARD)).hexdigest()
    assert len(late.world.bucket.rows) == 1
    assert capacity.sample(late.world.client) == {'bytes': 0, 'files': 0}
    assert late.world.rows('jobs') == jobs and not late.world.rows('queues')
    assert counts()['covered'] == before['covered'] + 1
    # A lost acknowledgment settles again from the same receipt, with no second object.
    assert late.send(signed=signed).status_code == 200
    assert late.world.bucket.attempts == 1 and len(late.world.rows('wal_handoffs')) == 1


def test_third_generation_and_sibling_files_settle_independently(late):
    late.rows[session('second')]['conversation_id'] = 'middle'
    late.rows[session('third')] = dict(late.rows[session(LATEST)], recording_session_id='third', conversation_id=CID)
    late.rows[ROW_PATH]['external_data'] = dict(recording_origin_id=ORIGIN, recording_session_id='third')
    assert late.send(HEARD[: 2 * RATE]).status_code == 200
    assert late.send(HEARD[2 * RATE :], at=late.start + 2).status_code == 200
    assert len(late.world.rows('wal_handoffs')) == 2
    # The middle generation's own id is not the recording's origin.
    refused_again = late.send(sid='second')
    assert refused_again.status_code == 409


@pytest.mark.parametrize('identity', ['true', 'false'])
def test_resumed_session_keeps_the_binding_rule(late, append, monkeypatch, identity):
    monkeypatch.setenv('RECORD_WAL_ROLLOVER_IDENTITY_ENABLED', identity)
    # The first session of a resumed conversation still matches through its binding, with no origin.
    late.rows[session(ORIGIN)]['conversation_id'] = CID
    late.rows[ROW_PATH]['external_data'] = dict(recording_session_id=LATEST)
    before = counts()['identity_accepted']
    assert late.send(RECORD).status_code == 202
    assert append and counts()['identity_accepted'] == before


@pytest.mark.parametrize(
    'change',
    [
        dict(external_data=dict(recording_session_id=LATEST)),
        dict(external_data=dict(recording_origin_id='someone-elses', recording_session_id=LATEST)),
        dict(external_data=None),
        dict(client_device_id='android_other'),
        dict(source='phone'),
        dict(private_cloud_sync_enabled=False),
        *BLOCKED,
    ],
)
@pytest.mark.parametrize('signed', [True, False])
def test_unacceptable_target_stays_refused(late, change, signed):
    late.rows[ROW_PATH].update(change)
    before = deepcopy(late.rows)
    accepted = counts()['identity_accepted']
    for audio in (RECORD, HEARD):
        refused(late, late.send(audio, signed=signed), before)
    assert counts()['identity_accepted'] == accepted and not late.audio.fetches


@pytest.mark.parametrize('case', ['missing_binding', 'other_user', 'other_device', 'deleted_marker', 'account_opt_out'])
def test_authority_stays_refused(late, case):
    options = {}
    if case == 'missing_binding':
        late.rows.pop(session(ORIGIN))
    elif case == 'other_user':
        # The id is bound only under another account.
        late.rows['users', 'other', 'recording_sessions', ORIGIN] = late.rows.pop(session(ORIGIN))
    elif case == 'other_device':
        options['device'] = '87654321'
    elif case == 'deleted_marker':
        late.rows['users', UID, 'deleted_conversations', CID] = {'deleted': True}
    else:
        late.rows['users', UID]['private_cloud_sync_enabled'] = False
    before = deepcopy(late.rows)
    refused(late, late.send(RECORD, **options), before)
    refused(late, late.send(HEARD, **options), before)


@pytest.mark.parametrize('state', ['queued', 'dead', 'missing'])
def test_unfinished_transcription_is_never_joined(late, state):
    if state == 'missing':
        late.rows[INTAKE]['segment_ids'] = []
    else:
        late.rows[UNIT].update(state=state, merge_pending=True)
    before = deepcopy(late.rows)
    refused(late, late.send(RECORD), before)


def test_prior_alias_never_redrives_a_dead_job(late):
    assert late.send(RECORD).status_code == 202
    late.rows[UNIT].update(state='dead', merge_pending=True)
    before = deepcopy(late.rows)
    refused(late, late.send(RECORD), before)


@pytest.mark.parametrize(
    'case, outcome', [('uncovered', 'uncovered'), ('partial', 'uncovered'), ('differs', 'differs')]
)
def test_unproven_audio_stays_on_the_phone_and_is_proved_once(late, case, outcome):
    options = {
        'uncovered': dict(samples=HEARD, at=late.start + 10),
        'partial': dict(samples=HEARD, extra=[(late.start + 100, OTHER)]),
        'differs': dict(samples=OTHER),
    }[case]
    before, seen = deepcopy(late.rows), counts()
    refused(late, late.send(**options), before)
    fetched = len(late.audio.fetches)
    refused(late, late.send(**options), before)
    assert len(late.audio.fetches) == fetched  # both negative results are remembered
    assert counts()[outcome] == seen[outcome] + 1
    assert counts()['memo_uncovered'] == seen['memo_uncovered'] + 1


@pytest.mark.parametrize(
    'path, change',
    [
        (ROW_PATH, dict(record_audio_closed=False)),
        (ROW_PATH, dict(record_audio_partial=True)),
        (ROW_PATH, dict(v3_native_manual_ready_revision=7)),
        ('ledger', dict(status='processing')),
    ],
)
def test_covered_audio_waits_for_a_finished_record(late, path, change):
    late.rows[late.ledger if path == 'ledger' else path].update(change)
    before, seen = deepcopy(late.rows), counts()['not_ready']
    refused(late, late.send(), before)
    assert counts()['not_ready'] == seen + 1
    fetched = len(late.audio.fetches)
    refused(late, late.send(), before)
    assert len(late.audio.fetches) == fetched  # a retry does not pay for the proof again


@pytest.mark.parametrize('change', BLOCKED)
def test_target_changed_during_the_proof_takes_no_custody(late, monkeypatch, change):
    fetch = late.audio.fetch_audio

    def racing(item, read_budget=None):
        if read_budget is not None:
            late.rows[ROW_PATH].update(change)
        return fetch(item, read_budget)

    monkeypatch.setattr(late.audio, 'fetch_audio', racing)
    refused(late, late.send())


def test_storage_failure_is_retryable_and_never_success(late):
    late.world.bucket.fail_at = 1
    response = late.send()
    assert response.status_code == 503 and response.headers['retry-after']
    assert not late.world.rows('wal_files')
    assert late.send().status_code == 200
    assert capacity.sample(late.world.client) == {'bytes': 0, 'files': 0}


def test_custody_quota_refusal_keeps_todays_answer(late, monkeypatch):
    monkeypatch.setenv('RECORD_WAL_PENDING_GLOBAL_FILES', '0')
    refused(late, late.send())


def test_concurrent_retries_store_one_original_and_run_one_proof(late):
    with ThreadPoolExecutor(4) as pool:
        codes = [response.status_code for response in pool.map(lambda _: late.send(), range(4))]
    # A busy process answers as today and the retry settles.
    assert set(codes) <= {200, 409} and 200 in codes
    assert late.send().status_code == 200
    assert len(late.world.bucket.rows) == len(late.world.rows('wal_handoffs')) == 1
    assert capacity.sample(late.world.client) == {'bytes': 0, 'files': 0}


def test_busy_process_does_no_proof_work(late):
    assert live._closed_settle_slot.acquire(blocking=False)
    try:
        refused(late, late.send())
    finally:
        live._closed_settle_slot.release()
    assert late.send().status_code == 200


@pytest.mark.parametrize('off', ['identity', 'settle', 'phase2', 'cohort'])
def test_each_switch_restores_the_phone_copy(late, monkeypatch, off):
    name = {
        'identity': 'RECORD_WAL_ROLLOVER_IDENTITY_ENABLED',
        'settle': 'RECORD_WAL_CLOSED_SETTLE_ENABLED',
        'phase2': 'RECORD_WAL_HANDOFF_SETTLE_ENABLED',
        'cohort': 'SYNC_RECORD_COVERAGE_RECOVERY_PERCENT',
    }[off]
    monkeypatch.setenv(name, '0')
    before = deepcopy(late.rows)
    refused(late, late.send(), before)
    # Identity is independent: exact bytes are still released with settlement off.
    assert late.send(RECORD).status_code == (202 if off in ('settle', 'phase2') else 409)


def test_recent_upload_is_unchanged(late, append):
    recent = int(time()) - 600
    late.rows[UNIT]['capture_at'] = float(recent)
    seen = counts()
    response = late.send(at=recent)
    assert response.status_code == 503 and response.json()['code'] == 'record_capture_pending'
    assert append and counts() == seen and not late.world.bucket.rows


def test_shadow_proves_preserved_originals_without_custody(late, monkeypatch):
    monkeypatch.setattr(handoff_config, 'CLOSED_SETTLE_PERCENT', 0)
    monkeypatch.setenv('K_SERVICE', 'backend-sync')
    monkeypatch.setenv('RECORD_WAL_SETTLE_SHADOW_PERCENT', '100')
    seen = []
    observe = shadow.observe

    async def spy(**kwargs):
        seen.append(await observe(**kwargs))

    monkeypatch.setattr(shadow, 'observe', spy)
    before = deepcopy(late.rows)
    refused(late, late.send(), before)
    assert seen == ['covered']
    # The settlement switch also stops the shadow's proof of preserved originals.
    monkeypatch.setenv('RECORD_WAL_CLOSED_SETTLE_ENABLED', 'false')
    late.memo.clear()  # a remembered miss leaves the staged files in place, as before
    refused(late, late.send(), before)
    assert 'covered' not in seen[1:]


def test_receipt_route_accepts_the_same_identity(late, monkeypatch):
    # The shared receipt route expands to the same handler; prove only its identity decision here.
    monkeypatch.setattr(live, '_covered', lambda *_: True)
    seen = counts()['identity_accepted']
    response = late.post(route='receipt')
    assert response.status_code == 202, response.text
    assert counts()['identity_accepted'] == seen + 1


def test_settlement_percent_is_a_subset_of_the_recovery_cohort(monkeypatch):
    monkeypatch.delenv('RECORD_WAL_CLOSED_SETTLE_ENABLED', raising=False)
    monkeypatch.setenv('RECORD_WAL_HANDOFF_SETTLE_ENABLED', 'true')
    monkeypatch.setenv('SYNC_RECORD_COVERAGE_RECOVERY_PERCENT', '5')
    uids = [f'uid-{n}' for n in range(4000)]
    cohort = {uid for uid in uids if live.coverage_recovery_enabled(uid)}
    chosen = {uid for uid in uids if live.closed_settle_enabled(uid)}
    assert chosen < cohort and 0 < len(chosen) < 80
