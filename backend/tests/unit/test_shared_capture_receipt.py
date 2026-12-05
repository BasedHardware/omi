"""Prove original-frame identity and failure behavior across the Listen/Sync boundary."""

import asyncio
import hashlib
import struct
from types import SimpleNamespace

import pytest

from tests.unit.test_audio_durable_outbox import host, remote
from utils.capture import shared_receipts as receipts
from utils.other.live_audio_archive import LiveAudioArchive

ROOT = 'a510fb4e-c653-4be0-87b6-a70aca0bd699'


@pytest.mark.parametrize('codec', ['opus', 'pcm16'])
def test_commits_partial_ranges_and_recovers_the_exact_wal(remote, monkeypatch, codec):
    monkeypatch.setenv('AUDIO_CUSTODY_FRAMED_PERCENT', '100')
    monkeypatch.setattr(receipts, 'check_read', lambda uid, conversation: True)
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
    assert receipts.probe('other', q) == []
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


def test_mixed_epochs_or_missing_source_do_not_publish_a_contiguous_pack():
    def f(i, epoch):
        return {'source': dict(capture_root=ROOT, clock_epoch=epoch, source_frame=i)}

    assert receipts.pack_index([f(0, 1), f(1, 2)]) == {}
    assert receipts.pack_index([f(0, 1), f(2, 1)]) == {}
    assert receipts.pack_index([f(0, 1), {}]) == {}
