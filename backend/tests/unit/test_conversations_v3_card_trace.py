"""Successful writes, retries and explicit preview deferrals carry the actual pass clock."""

import asyncio
import logging
from datetime import datetime, timezone

from utils.conversations.v3 import card_trace


def test_receipts_use_the_writing_pass_and_actual_transaction(monkeypatch, caplog):
    uid = 'private-owner'
    end = datetime.now(timezone.utc)
    row = dict(
        id='private-card',
        started_at=end,
        finished_at=end,
        status='completed',
        v3_derived=True,
        v3_recording_ids=['private-source'],
        _v3_claims={'private-source': [dict(start=end, end=end)]},
        transcript_segments=[{'text': 'private-words'}],
    )
    headers = {'x-cloudtasks-taskname': 'private-task', 'x-cloudtasks-queuename': 'queue'}
    monkeypatch.setattr(card_trace, 'sampled', lambda owner: True)
    ticks = iter(range(100, 200))
    monkeypatch.setattr(card_trace, 'time', type('Clock', (), {'time_ns': lambda: next(ticks) * 1_000_000}))
    caplog.set_level(logging.INFO, logger=card_trace.__name__)

    @card_trace.timed_pass
    async def run(uid, child=False):
        if not child:
            card_trace.record_batch(uid, [row], {}, 2)
            await run(uid, True)
        else:
            card_trace.record_batch(uid, [row], {}, 1, written={row['id']}, skipped={row['id']})
            card_trace.record_batch(uid, [row], {}, 1, written={row['id']})
            card_trace.record_batch(uid, [{**row, '_v3_preview_due_at': end}], {row['id']: row}, 1, written={row['id']})

            previous = {**row, 'v3_recording_ids': ['prior-source']}
            card_trace.record_batch(uid, [row], {row['id']: previous}, 1, written={row['id']})
            card_trace.record_batch(uid, [row], {row['id']: row}, 1, written={row['id']})

    assert 'card_wake_ms' in card_trace.wake_clock(uid, 1)
    with card_trace.delivery(uid, headers, 2, (90, 95)):
        asyncio.run(run(uid))
    asyncio.run(run(uid))
    logs = [r.getMessage() for r in caplog.records if 'event=v3_card_pass' in r.getMessage()]
    assert len(logs) == 4
    assert 'pass_ms=101' in logs[0] and 'birth=0 listed=0 decision=retry' in logs[0]
    assert 'pass_ms=103' in logs[1] and 'birth=1 listed=1 decision=publish' in logs[1]
    assert 'decision=defer' in logs[2] and 'delivery_retry=2' in logs[2]
    assert 'birth=0 listed=1 decision=publish' in logs[3]
    assert all('private-' not in line and len(line.encode()) < 500 for line in logs)
    monkeypatch.setattr(card_trace, 'sampled', lambda owner: False)
    assert card_trace.wake_clock(uid, 1) == {}
    with card_trace.delivery(uid, headers, 0, None):
        asyncio.run(run(uid))
    assert len(caplog.records) == 4
