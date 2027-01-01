"""Prove original-frame identity and failure behavior across the Listen/Sync boundary."""

import asyncio
import hashlib
import struct
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from tests.unit.test_audio_durable_outbox import host, remote
from utils import omi_flags
from utils.capture import shared_receipts as receipts
from utils.other.live_audio_archive import LiveAudioArchive

ROOT = 'a510fb4e-c653-4be0-87b6-a70aca0bd699'


@pytest.mark.parametrize('codec', ['opus', 'pcm16'])
def test_commits_partial_ranges_and_recovers_the_exact_wal(remote, monkeypatch, codec):
    monkeypatch.setenv('AUDIO_CUSTODY_FRAMED_PERCENT', '0')
    key = 'shared_capture_receipts'
    rule = omi_flags.FlagRule(key=key, active=True, allow_uids=frozenset({'owner'}), surfaces=('mobile',))
    monkeypatch.setattr(omi_flags, 'snapshot', lambda: omi_flags.Snapshot(1, {key: rule}))
    monkeypatch.setattr(receipts.users, 'get_user_private_cloud_sync_enabled', lambda uid: True)
    monkeypatch.setattr(receipts, 'get_firestore_client', lambda: None)
    fence = Mock()
    monkeypatch.setattr(receipts, 'assert_batch_write_allowed', fence)
    listener = host()
    listener.request.codec = codec
    listener.request.websocket.query_params['capture_receipts'] = '1'
    listener.state = SimpleNamespace(realtime_demand=SimpleNamespace(reported=True, in_background=False))
    frames = [bytes([i]) * 3200 for i in range(160)]

    async def write():
        archive = LiveAudioArchive(listener)
        for i, packet in enumerate(frames[:150]):
            await archive.append(
                packet,
                'conversation',
                i / 10,
                1600,
                decoded=packet,
                source_frame=dict(capture_root=ROOT, clock_epoch=1, source_frame=i),
            )
        await archive.ensure_durable()
        assert len(listener.events) == 1

    asyncio.run(write())

    def wire(parts):
        return b''.join(struct.pack('<I', len(p)) + p for p in parts)

    q = receipts.ReceiptQuery(conversation='conversation', root=ROOT, epoch=1, first=0, count=len(frames), hour=0)
    assert receipts.probe('owner', q) == [[0, 150]]
    fence.assert_called_once_with(None, None, 'owner', conversation_ids=('conversation',), allow_token_mint=False)
    assert receipts.probe('other', q) == []
    assert fence.call_count == 1
    assert receipts.probe('owner', q.model_copy(update={'epoch': 2})) == []
    original = wire(frames)
    sparse = wire([b''] * 150 + frames[150:])
    digest = hashlib.sha256(original).hexdigest()
    assert receipts.recover('owner', q, sparse, digest) == original
    for wrong in [wire([b''] * 151 + frames[151:]), sparse[:-1], sparse + b'x']:
        with pytest.raises(ValueError):
            receipts.recover('owner', q, wrong, digest)
    with pytest.raises(ValueError, match='stale receipt'):
        receipts.recover('owner', q, sparse, '0' * 64)
    media = next(blob for blob in remote.blobs.values() if blob.name.startswith('raw-live/'))
    media.data = b'corrupt'
    with pytest.raises(ValueError, match='media checksum'):
        receipts.recover('owner', q, sparse, digest)


@pytest.mark.parametrize(
    'change',
    [
        dict(active=False),
        dict(deny_uids={'owner'}),
        dict(allow_uids=set(), rollout_percentage=0),
        dict(surfaces=('web-app',)),
    ],
)
def test_server_receipt_pilot_refuses_accounts_the_mobile_rule_does_not_enroll(monkeypatch, change):
    key = 'shared_capture_receipts'
    rule = omi_flags.FlagRule(key=key, active=True, allow_uids=frozenset({'owner'}), surfaces=('mobile',))
    monkeypatch.setattr(omi_flags, 'snapshot', lambda: omi_flags.Snapshot(1, {key: replace(rule, **change)}))
    assert not omi_flags.admits_shared_capture_receipts('owner')


def test_server_receipt_pilot_admits_the_accounts_the_phone_is_told_are_enrolled(monkeypatch):
    key = 'shared_capture_receipts'
    rule = omi_flags.FlagRule(key=key, active=True, allow_uids=frozenset({'named'}), surfaces=('mobile',))
    rules = {key: rule}
    monkeypatch.setattr(omi_flags, 'snapshot', lambda: omi_flags.Snapshot(1, rules))
    uids = [f'account-{i}' for i in range(400)]

    def admitted():
        return {uid for uid in uids if omi_flags.admits_shared_capture_receipts(uid)}

    def told_enrolled(platform):
        return {uid for uid in uids if omi_flags.evaluate(rules[key], uid, platform).enabled}

    assert omi_flags.admits_shared_capture_receipts('named') and not admitted()
    rules[key] = replace(rule, rollout_percentage=25)
    quarter = admitted()
    assert 60 < len(quarter) < 140 and quarter == told_enrolled('ios') == told_enrolled('android')
    rules[key] = replace(rule, rollout_percentage=100)
    assert admitted() == set(uids)
    # A platform limit keeps the other platform's phones out; the server still admits every phone that is told yes.
    rules[key] = replace(rule, rollout_percentage=25, platforms=('ios',))
    assert admitted() == quarter == told_enrolled('ios') and not told_enrolled('android')
    assert omi_flags.admits_shared_capture_receipts('named')


def test_receipt_opt_out_stops_sync_before_any_media_read(monkeypatch):
    monkeypatch.setenv('AUDIO_CUSTODY_FRAMED_PERCENT', '0')
    monkeypatch.setattr(omi_flags, 'admits_shared_capture_receipts', lambda uid: True)
    monkeypatch.setattr(receipts.users, 'get_user_private_cloud_sync_enabled', lambda uid: False)
    assert not receipts.check_read('owner', 'conversation')


def test_mixed_epochs_or_missing_source_do_not_publish_a_contiguous_pack():
    def f(i, epoch):
        return {'source': dict(capture_root=ROOT, clock_epoch=epoch, source_frame=i)}

    assert receipts.pack_index([f(0, 1), f(1, 2)]) == {}
    assert receipts.pack_index([f(0, 1), f(2, 1)]) == {}
    assert receipts.pack_index([f(0, 1), {}]) == {}
