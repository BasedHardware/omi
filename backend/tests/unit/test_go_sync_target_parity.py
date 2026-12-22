"""A moved owner's upload is not refused only because an earlier sync upload marked the conversation."""

import json
from datetime import timedelta
from types import SimpleNamespace

from fastapi.responses import JSONResponse

import pytest

from database import batch_engine_pin as pins
from database.batch_pipeline_privacy import BatchPrivacyBlocked, privacy_owner_key
from tests.unit.fixtures.strict_firestore_transaction import StrictFirestore
from tests.unit.test_go_record_wal import (
    CID,
    OWNER,
    PIN,
    POLICY,
    TARGET,
    UID,
    UNIT,
    _install_store,  # pyright: ignore[reportPrivateUsage]
    enabled,  # pyright: ignore[reportUnusedImport]
)
from utils.batch_pipeline import go_session, go_session_intake, intake
from utils.batch_pipeline.audio import audio_unit
from utils.capture import batch_coverage
from utils.sync.upload_response_attribution import attribute

SWITCH = 'GO_BATCH_RECORD_WAL_ROUTE'
CONTENT = 'a' * 64
LEDGER = ('users', UID, 'sync_content_ledger_dev', CONTENT)
ROW = ('users', UID, 'conversations', CID)
SNAPSHOT = {'sync_record_snapshot': True}
pytestmark = pytest.mark.usefixtures('enabled')

# Each was refused on its own although it says nothing about whose audio this is.
REMOVED = {
    'backfill_lane': ({}, {'lane': 'backfill'}),
    'language_multi': ({'language': 'multi'}, {}),
    'language_blank': ({'language': None}, {}),
    'language_unsupported': ({'language': 'ja'}, {}),
    'partial': ({'record_audio_partial': True}, {}),
    'upload_failed': ({'record_upload_failed': True}, {}),
    'server_batch_only': ({'server_batch_only': True}, {}),
    'external_server_batch_only': ({'external_data': {'server_batch_only': True}}, {}),
    'cloud_sync_unset': ({'private_cloud_sync_enabled': None}, {}),
    'recovered_upload': ({}, {'context': {'upload_recovered': True}}),
}
KEPT = {
    'other_source': ({'source': 'phone'}, {}),
    'desktop': ({'source': 'desktop'}, {'source': 'desktop'}),
    'other_device': ({'client_device_id': 'foreign'}, {}),
    'no_device': ({'client_device_id': None}, {'client_device_id': None}),
    'other_session': (
        {'external_data': {'recording_session_id': 'first'}},
        {'context': {'recording_session_id': 'second'}},
    ),
    'unproven_session': ({}, {'context': {'recording_session_id': 'second'}}),
    'no_start': ({'started_at': None}, {}),
    'locked': ({'is_locked': True}, {}),
    'upload_must_lock': ({}, {'should_lock': True}),
    'deleted': ({'deleted': True}, {}),
    'merged': ({'deleted': True, 'sync_merged_into': 'survivor'}, {}),
    'discarded': ({'discarded': True}, {}),
    'custom_stt': ({'uses_custom_stt': True}, {}),
    'cloud_sync_off': ({'private_cloud_sync_enabled': False}, {}),
    'held_wal': ({'record_wal_handoff_present': True}, {}),
    'end_checkpoint': ({}, {'context': {'end_id': 'checkpoint'}}),
    'isolated_clock': ({}, {'context': {'capture_clock_policy': 'receipt'}}),
    'isolated_source': ({}, {'context': {'capture_source_conversation_id': 'source'}}),
    'repair': ({}, {'repair_job_id': 'bp_original'}),
    'live_record': ({'record_lane_owner': 'batch_live_v1'}, {}),
}


CAUSES = {
    'other_source': 'source',
    'desktop': 'desktop',
    'other_device': 'device',
    'no_device': 'device',
    'other_session': 'session',
    'unproven_session': 'session',
    'no_start': 'clock',
    'locked': 'lock',
    'upload_must_lock': 'lock',
    'deleted': 'gone',
    'merged': 'gone',
    'discarded': 'discarded',
    'custom_stt': 'custom_stt',
    'cloud_sync_off': 'privacy',
    'held_wal': 'custody',
    'end_checkpoint': 'end_checkpoint',
    'isolated_clock': 'clock',
    'isolated_source': 'clock',
    'repair': None,  # Refused earlier: no original job to repair.
    'live_record': None,  # The live Record handler answers and counts its own refusal.
}


async def refused(cause, sent):
    count = lambda: sum(
        m.value for m in go_session_intake.TARGET_REFUSED.collect()[0].samples if m.name[-6:] == '_total'
    )
    before = count()
    named = go_session_intake.TARGET_REFUSED.labels(cause)._value.get() if cause else 0
    response = await sent
    assert count() - before == bool(cause)
    assert not cause or go_session_intake.TARGET_REFUSED.labels(cause)._value.get() == named + 1
    return response


class Upload:
    """One upload through the real intake, with the Go wire and the live Record handler recorded."""

    def __init__(self, monkeypatch, target, units=(UNIT,)):
        monkeypatch.setenv('OMI_ENV_STAGE', 'dev')
        self.monkeypatch, self.target = monkeypatch, {**TARGET, **target}
        self.client = StrictFirestore(
            {
                ('batch_pipeline_dev_owners', privacy_owner_key(UID)): OWNER,
                ('users', UID): {'private_cloud_sync_enabled': True},
                ROW: self.target,
            }
        )
        self.store = _install_store(monkeypatch, intake, self.client)
        self.wire: list[dict] = []
        self.record: list[dict] = []
        self.decoded = iter
        monkeypatch.setattr(intake, 'batch_artifact_authorize', self.authorize)
        monkeypatch.setattr(go_session, '_call', self.submit)
        monkeypatch.setattr(batch_coverage, 'decode_for_intake', lambda *a, **kw: self.decoded(units))

    def authorize(self, store, seed, *, snapshots):
        snapshots.update(user={'private_cloud_sync_enabled': True}, conversations={CID: self.target})
        return SimpleNamespace(generation=0)

    def submit(self, method, path, uid, body, **kwargs):
        self.wire.append(json.loads(body))
        return dict(version=1, disposition='accepted', upload_id='bp_go_' + self.wire[-1]['chunk_keys'][0])

    async def router(self, **kwargs):
        self.record.append(kwargs)
        return JSONResponse({'code': 'record_capture_pending'}, status_code=503)

    async def send(self, *, context=None, **changes) -> JSONResponse:
        response = await intake.accept_upload(
            **{
                **dict(
                    uid=UID,
                    job_id='original',
                    content_id=CONTENT,
                    paths=['one'],
                    lane='fresh',
                    recording_age_seconds=1,
                    source='omi',
                    should_lock=False,
                    conversation_id=CID,
                    client_device_id='device',
                    client_platform='ios',
                    policy=POLICY,
                    routing_pin=PIN,
                    record_router=self.router,
                    intake_context={**SNAPSHOT, **(context or {})},
                ),
                **changes,
            }
        )
        assert response is not None
        return response


@pytest.mark.asyncio
@pytest.mark.parametrize('switch', [None, 'narrow'])
@pytest.mark.parametrize('case', REMOVED)
async def test_marker_lane_language_or_flag_alone_reaches_go(monkeypatch, case, switch):
    target, changes = REMOVED[case]
    if switch:
        monkeypatch.setenv(SWITCH, switch)
    upload = Upload(monkeypatch, target)
    response = await upload.send(**changes)
    if switch:
        assert response.status_code == 503 and not upload.wire and len(upload.record) == 1
        return
    assert response.status_code == 202 and not upload.record
    [wire] = upload.wire
    meta = wire['chunks'][0]['meta']
    assert (wire['content_id'], wire['lane']) == (CONTENT, changes.get('lane', 'fresh'))
    # Still bound to its own conversation, under the epoch and privacy generation that authorized it.
    assert (meta['conversation_id'], meta['engine_epoch'], meta['privacy_generation']) == (CID, 3, 0)
    assert not any(tx.has_written for tx in upload.client.transactions)


@pytest.mark.asyncio
@pytest.mark.parametrize('switch', [None, 'narrow'])
@pytest.mark.parametrize('case', KEPT)
async def test_audio_not_proven_to_belong_is_still_refused(monkeypatch, case, switch):
    target, changes = KEPT[case]
    if case in ('locked', 'upload_must_lock'):
        # Outside the narrow route: that one never compared the lock and is unchanged.
        changes = {**changes, 'lane': 'backfill'}
    if switch:
        monkeypatch.setenv(SWITCH, switch)
    upload = Upload(monkeypatch, target)
    response = await refused(CAUSES[case], upload.send(**changes)) if not switch else await upload.send(**changes)
    assert response.status_code == (409 if case == 'repair' else 503) and not upload.wire
    assert not any(tx.has_written for tx in upload.client.transactions)


@pytest.mark.asyncio
@pytest.mark.parametrize('reason', ['conversation_deleted', 'recording_policy_changed'])
async def test_privacy_blocked_target_stays_a_terminal_409(monkeypatch, reason):
    upload = Upload(monkeypatch, {'language': 'multi'})

    def refuse(*args, **kwargs):
        raise BatchPrivacyBlocked(reason, conversation_id=CID)

    monkeypatch.setattr(intake, 'batch_artifact_authorize', refuse)
    response = await upload.send(lane='backfill')
    assert response.status_code == 409 and not upload.wire


@pytest.mark.asyncio
@pytest.mark.parametrize(
    'unit',
    [
        audio_unit(UNIT.capture_at - 60, bytes(32000)),
        SimpleNamespace(recovery_id='x', wav=UNIT.wav, capture_at=UNIT.capture_at, duration_seconds=1.0),
    ],
    ids=['before', 'untrusted'],
)
async def test_one_unit_outside_the_conversation_holds_the_whole_file(monkeypatch, unit):
    upload = Upload(monkeypatch, {'language': 'multi'}, units=(UNIT, unit))
    cause = 'untrusted_clock' if hasattr(unit, 'recovery_id') and unit.recovery_id else 'outside_time'
    response = await refused(cause, upload.send(lane='backfill'))
    assert attribute(response)[2] == 'go_record_target' and not upload.wire


@pytest.mark.asyncio
async def test_audio_after_a_finished_conversation_is_refused(monkeypatch):
    late = audio_unit(UNIT.capture_at + 600, bytes(32000))
    finished = TARGET['started_at'] + timedelta(seconds=30)
    upload = Upload(monkeypatch, {'language': 'multi', 'finished_at': finished}, units=(late,))
    response = await refused('outside_time', upload.send())
    assert attribute(response)[2] == 'go_record_target' and not upload.wire


@pytest.mark.asyncio
@pytest.mark.parametrize('change', ['deleted', 'merged', 'pin', 'accepted'])
async def test_change_during_decode_is_refused(monkeypatch, change):
    upload = Upload(monkeypatch, {'language': 'multi'})

    def decode(units):
        yield from units
        if change == 'pin':
            upload.client.rows['batch_pipeline_dev_owners', privacy_owner_key(UID)] = {
                **OWNER,
                'batch_engine': 'to_python',
            }
        elif change == 'accepted':
            upload.client.rows[LEDGER] = {'dispatch_protocol': 'batch_v1', 'job_id': 'bp_other'}
        else:
            merged = {'sync_merged_into': 'survivor'} if change == 'merged' else {}
            upload.client.rows[ROW] = {**upload.target, 'deleted': True, **merged}

    upload.decoded = decode
    assert (await upload.send(lane='backfill')).status_code in (409, 503) and not upload.wire


@pytest.mark.asyncio
@pytest.mark.parametrize('switch', [None, 'narrow'])
async def test_fully_covered_audio_gets_the_ordinary_answer(monkeypatch, switch):
    if switch:
        monkeypatch.setenv(SWITCH, switch)
    upload = Upload(monkeypatch, {}, units=())
    response = await upload.send()
    assert response.status_code == (503 if switch else 200) and not upload.wire


@pytest.mark.asyncio
@pytest.mark.parametrize('switch', [None, 'narrow'])
@pytest.mark.parametrize('gone', [None, {'deleted': True}, {'deleted': True, 'sync_merged_into': 'survivor'}])
async def test_file_python_already_accepted_gets_its_job_status(monkeypatch, switch, gone):
    if switch:
        monkeypatch.setenv(SWITCH, switch)
    upload = Upload(monkeypatch, gone or {})
    upload.client.rows[LEDGER] = {'dispatch_protocol': 'batch_v1', 'job_id': 'bp_original'}
    status = dict(
        job_id='bp_original', status='processing', total_files=1, total_segments=1, poll_after_ms=3000, lane='fresh'
    )
    monkeypatch.setattr(intake, 'durable_status', lambda store, uid, job: dict(status, job_id=job))
    response = await upload.send(lane='backfill')
    assert not upload.wire
    if switch or gone:
        assert response.status_code == 503 and len(upload.record) == 1
    else:
        assert response.status_code == 202 and json.loads(bytes(response.body))['job_id'] == 'bp_original'
        assert not upload.record


@pytest.mark.parametrize('switch', [None, 'narrow'])
def test_live_record_receipts_keep_the_record_handler(monkeypatch, switch):
    if switch:
        monkeypatch.setenv(SWITCH, switch)
    replays = go_session_intake.replays_through_record
    assert replays({'record_lane_owner': 'batch_live_v1'}, {})
    assert replays({'record_lane_owner': 'legacy_final_pass_v1'}, {})
    assert replays(TARGET, {'record_content_id': 'record'})
    assert not replays({}, {})


@pytest.mark.parametrize('engine', ['python', 'to_python', 'to_go', 'go'])
def test_only_a_moved_owner_takes_the_wider_route(engine):
    refused = ('batch_sync_v1', None)
    route = go_session_intake.moved_owner_route(
        refused,
        pins.EnginePin(engine, 3),
        {**TARGET, 'language': 'multi'},
        'omi',
        'device',
        False,
        SNAPSHOT,
        True,
        False,
        intake.LegacySyncMode.DARK,
    )
    assert (route == refused) is (engine in ('python', 'to_python'))


@pytest.mark.parametrize('missing', ['snapshot', 'eligible', 'byok', 'legacy'])
def test_router_proof_and_custody_gates_stay_required(missing):
    refused = ('batch_sync_v1', None)
    assert (
        go_session_intake.moved_owner_route(
            refused,
            PIN,
            TARGET,
            'omi',
            'device',
            False,
            {} if missing == 'snapshot' else SNAPSHOT,
            missing != 'eligible',
            missing == 'byok',
            intake.LegacySyncMode.ON if missing == 'legacy' else intake.LegacySyncMode.DARK,
        )
        == refused
    )
