"""Commit three 15-second Listen packs into the same isolated store as the HTTP gauntlet."""

import asyncio
import sys
from pathlib import Path
from types import SimpleNamespace

from . import admission_app  # installs loopback-only storage and identity bindings
from routers.listen.realtime_demand import RealtimeDemandTracker
from utils.other.live_audio_archive import LiveAudioArchive
from utils.other.raw_audio import wal_packets


async def seed(uid, conversation, root, timestamp, wal):
    tracker = RealtimeDemandTracker()
    tracker.observe({'foreground': True, 'transcript_visible': True})
    events = []
    host = SimpleNamespace(
        private_cloud_sync_enabled=True,
        is_multi_channel=False,
        state=SimpleNamespace(realtime_demand=tracker),
        send_event=events.append,
        spawn=lambda coro, **kwargs: asyncio.create_task(coro),
        request=SimpleNamespace(
            uid=uid,
            codec='pcm16',
            sample_rate=16000,
            source='omi',
            client_device_context=None,
            websocket=SimpleNamespace(headers={}, query_params={'audio_custody': '1', 'capture_receipts': '1'}),
        ),
    )
    archive = LiveAudioArchive(host)
    samples = 0
    for ordinal, packet in enumerate(wal_packets(wal)):
        if samples >= 45 * 16000:
            break
        count = len(packet) // 2
        await archive.append(
            packet,
            conversation,
            timestamp + samples / 16000,
            count,
            decoded=packet,
            source_frame={'capture_root': root, 'clock_epoch': 0, 'source_frame': ordinal},
        )
        samples += count
        if samples % (15 * 16000) == 0:
            await archive.ensure_durable()
    await archive.close()
    # This runs as a plain script, so a bare assert prints no values. Name them: five red
    # runs to 2026-12-10 could not say whether a receipt was short, missing or split.
    receipts = [event.receipt['samples'] for event in events]
    assert receipts == [240000] * 3, f'expected three 240000-sample receipts, observed {receipts}'


if __name__ == '__main__':
    uid, cid, root, timestamp, path, *device = sys.argv[1:]
    asyncio.run(seed(uid, cid, root, int(timestamp), Path(path).read_bytes()))

    if device:
        from routers.listen.coverage import record_committed
        from utils.committed_capture import PROOF_KIND

        assert record_committed(
            uid,
            cid,
            {
                'proof': PROOF_KIND,
                'runs': [
                    {
                        'capture_root': root,
                        'channel': 'mono',
                        'clock_epoch': 0,
                        'source_frame_start': 0,
                        'source_frame_end': 450,
                    }
                ],
            },
            device_id=device[0],
        )
