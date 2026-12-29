"""Only windows still missing a receipt at settlement should page, once per socket."""

import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from database.legal_holds import DestructiveOperationInProgress
from routers import pusher
from tests.unit.test_audio_durable_outbox import Bucket, Socket, _audio_frames, host, inline_session, remote
from utils.other import audio_outbox, audio_outbox_metrics, live_audio_archive, storage


def counts():
    return {
        (sample.labels['reason'], sample.labels['bucket_mode']): sample.value
        for sample in audio_outbox_metrics.UNRECEIPTED_SESSIONS.collect()[0].samples
        if sample.name.endswith('_total')
    }


def test_counter_has_a_baseline_for_every_closed_label_pair():
    assert set(counts()) == {
        (reason, mode)
        for reason in ('deletion_gate', 'write_error', 'overlap', 'other')
        for mode in ('private', 'regional', 'unknown')
    }


@pytest.mark.asyncio
@pytest.mark.parametrize('error', [storage.audio_packs.CaptureDeleted, DestructiveOperationInProgress])
async def test_listen_terminal_disposition_across_two_channels(remote, monkeypatch, error):
    monkeypatch.setenv('LIVE_AUDIO_HOLD_ENABLED', 'off')
    before = counts()
    archive = live_audio_archive.LiveAudioArchive(host())
    if error is storage.audio_packs.CaptureDeleted:
        monkeypatch.setattr(storage.conversation_tombstones, 'is_deleted', lambda *a: True)
    else:
        monkeypatch.setattr(storage, 'owner_storage_write_gate', MagicMock(side_effect=error))
    for channel in range(2):
        await archive.append(b'\x01\x00', 'conversation', 1000, 1, channel)
    with pytest.raises(error):
        await archive.close()
    assert counts() == before
    with pytest.raises(error):
        await archive.leave()
    if error is DestructiveOperationInProgress:
        before['deletion_gate', 'private'] += 1
    assert counts() == before


@pytest.mark.asyncio
async def test_listen_tombstone_does_not_hide_another_failed_window(remote, monkeypatch):
    monkeypatch.setenv('LIVE_AUDIO_HOLD_ENABLED', 'off')
    archive = live_audio_archive.LiveAudioArchive(host())
    before = counts()

    def check(uid, cid):
        if cid == 'deleted':
            return True
        raise OSError('deletion authority unavailable')

    monkeypatch.setattr(storage.conversation_tombstones, 'is_deleted', check)
    for channel, cid in enumerate(('deleted', 'live')):
        await archive.append(b'\x01\x00', cid, 1000, 1, channel)
    with pytest.raises((storage.audio_packs.CaptureDeleted, OSError)):
        await archive.leave()
    before['write_error', 'private'] += 1
    assert counts() == before


@pytest.mark.asyncio
async def test_listen_projection_failure_keeps_pack_but_has_receipt(remote, monkeypatch):
    monkeypatch.setenv('LIVE_AUDIO_HOLD_ENABLED', 'off')
    before = counts()
    archive = live_audio_archive.LiveAudioArchive(host())
    monkeypatch.setattr(live_audio_archive, 'projection_debt_enabled', lambda: True)
    monkeypatch.setattr(live_audio_archive.record_projection_rebuild, 'mark_due', MagicMock(side_effect=OSError))
    await archive.append(b'\x01\x00', 'conversation', 1000, 1)
    with pytest.raises(OSError):
        await archive.leave()
    assert archive.uncommitted
    assert counts() == before


@pytest.mark.asyncio
@pytest.mark.parametrize(
    'failure',
    [
        'deleted',
        'reservation_deleted',
        'deletion_gate',
        'overlap',
        'write_error',
        'post_receipt',
        'refusal',
        'budget',
        'success',
    ],
)
async def test_pusher_session_end(inline_session, remote, monkeypatch, failure):
    before = counts()
    if failure == 'write_error':
        regional = Bucket()
        regional.name = 'regional'
        remote.client = SimpleNamespace(bucket=lambda name: regional)
        monkeypatch.setenv('BUCKET_AUDIO_CANONICAL_REGIONAL', regional.name)
        monkeypatch.setattr(audio_outbox, 'raw_live_regional_bucket', lambda: regional.name)
        monkeypatch.setattr(audio_outbox.raw_live_route_writes, 'reserve', lambda *a: {'bucket': regional.name})
        write = MagicMock(side_effect=OSError)
        monkeypatch.setattr(storage, 'archive_capture_bytes', write)
        before['write_error', 'regional'] += 1
    elif failure == 'deleted':
        monkeypatch.setattr(storage.conversation_tombstones, 'is_deleted', lambda *a: True)
    elif failure == 'reservation_deleted':
        monkeypatch.setattr(audio_outbox, 'raw_live_regional_bucket', lambda: 'regional')
        client = inline_session[0]
        client.document('users/owner/deleted_conversations/conversation').create({})
        monkeypatch.setattr(audio_outbox.raw_live_route_writes, 'get_firestore_client', lambda: client)
    elif failure == 'deletion_gate':
        monkeypatch.setattr(pusher, 'commit_pcm_window', MagicMock(side_effect=DestructiveOperationInProgress))
        before['deletion_gate', 'unknown'] += 1
    elif failure == 'overlap':
        monkeypatch.setattr(pusher, 'commit_pcm_window', MagicMock(side_effect=ValueError('capture frames overlap')))
        before['overlap', 'unknown'] += 1
    elif failure == 'post_receipt':
        monkeypatch.setattr(pusher.RecordProjectionQueue, 'stage_committed', MagicMock(side_effect=OSError))
    elif failure == 'budget':
        monkeypatch.setattr(pusher.ByteBudget, 'reserve', lambda *args: False)
        before['other', 'unknown'] += 1
    elif failure == 'refusal':
        monkeypatch.setattr(pusher.storage_pcm_budget, 'limit', 1)
        before['other', 'unknown'] += 1
    sock = Socket(_audio_frames('conversation', [b'\x01\x00' * 160]))
    await pusher._websocket_util_trigger(sock, 'owner', 16000, audio_custody=1)
    if failure in ('deleted', 'reservation_deleted'):
        assert sock.close_code == 1011 and not sock.sent
    if failure == 'write_error':
        write.assert_called_once()
        assert write.call_args.kwargs['bucket'] is regional
    assert counts() == before


def test_unreceipted_page_alerts_on_any_increase_and_on_missing_data():
    monitoring = Path(__file__).resolve().parents[2] / 'charts/monitoring'
    assert 'omi-live-audio-unreceipted' in json.loads((monitoring / 'live-alert-gate.json').read_text())['uids']
    rules = []
    for filename in ('alerts/pusher.json', 'alert-rules.json'):
        (rule,) = [
            r for r in json.loads((monitoring / filename).read_text()) if r['uid'] == 'omi-live-audio-unreceipted'
        ]
        rules.append(rule)
        assert rule['data'][0]['datasourceUid'] == 'prometheus'
        query, reduce, threshold = (item['model'] for item in rule['data'])
        assert query['expr'] == 'sum(increase(omi_live_audio_unreceipted_sessions_total[5m]))'
        assert query['instant'] and reduce['expression'] == query['refId']
        assert threshold['expression'] == reduce['refId'] and rule['condition'] == threshold['refId']
        assert threshold['conditions'][0]['evaluator'] == {'type': 'gt', 'params': [0]}
        assert rule['noDataState'] == 'Alerting' and not rule['isPaused'] and rule['for'] == '0s'
        # A failed query keeps the current state; the datasource canaries page for the outage.
        assert rule['execErrState'] == 'KeepLast'
        settings = rule['notification_settings']
        assert settings['receiver'] == 'Omi - Services Alerting (Telegram)'
        assert not settings.get('mute_time_intervals')
    assert rules[0] == rules[1]


def test_pending_after_close_warns_the_agent_without_paging():
    monitoring = Path(__file__).resolve().parents[2] / 'charts/monitoring'
    for filename in ('alerts/pusher.json', 'alert-rules.json'):
        (rule,) = [
            r for r in json.loads((monitoring / filename).read_text()) if r['uid'] == 'omi-listen-audio-after-close'
        ]
        assert rule['data'][0]['model']['expr'] == (
            'max(omi_listen_audio_hold_after_close_oldest_seconds{job="backend-listen-metrics"}) >= bool 180 or vector(0)'
        )
        assert rule['data'][2]['model']['conditions'][0]['evaluator'] == {'params': [0], 'type': 'gt'}
        assert not rule['isPaused'] and rule['for'] == '0s'
        assert rule['labels']['tier'] == 'agent' and rule['labels']['owner'] == 'two-lane-lead'
        assert rule['notification_settings']['mute_time_intervals'] == ['omi-tier-silent']
