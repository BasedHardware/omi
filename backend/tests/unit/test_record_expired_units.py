"""A receipt can outlive its unit rows. A late part must then be answered as if the receipt had expired too."""

from dataclasses import replace
from datetime import datetime, timedelta, timezone
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from database import batch_pipeline_intake
from database.batch_pipeline_store import FirestoreTransaction
from tests.unit.test_batch_pipeline_scheduler import item
from tests.unit.test_record_wal_handoff import CID, NS, ROW_PATH, UID, world  # noqa: F401
from utils.batch_pipeline import live_upload as live
from utils.batch_pipeline import record_lease_append
from utils.batch_pipeline.contracts import ProjectionBinding
from utils.batch_pipeline.retention import RECEIPT_RETENTION
from utils.sync import capture_receipt_telemetry

CONTENT, FIRST = live.record_identity(UID, CID)
SEGMENTS = [FIRST, 'second']
RECEIPT_PATH = (f'{NS}_intakes', 'bp_' + CONTENT)


@pytest.fixture
def late(world, monkeypatch):  # noqa: F811
    """A completed two-unit recording. The coverage check is a double that proves nothing."""
    now = datetime.now(timezone.utc)  # Per test: a clock read at import goes stale on a slow shard.
    expired = (now - RECEIPT_RETENTION - timedelta(minutes=1)).timestamp()
    monkeypatch.setenv('RECORD_WAL_HANDOFF_ENABLED', 'false')
    monkeypatch.setenv('RECORD_WAL_HANDOFF_SETTLE_ENABLED', 'false')
    monkeypatch.setattr(world.store, 'run_read_only', world.store.run)
    for name in ('gap_fill_enabled', 'coverage_wait_memo_enabled'):
        monkeypatch.setattr(live, name, lambda *_: False)
    monkeypatch.setattr(live, 'artifacts_for', lambda _: object())
    monkeypatch.setattr(live.record_wal_sample, 'observe', AsyncMock())
    monkeypatch.setattr(record_lease_append, 'retain_upload', AsyncMock())
    covered = Mock(return_value=False)
    monkeypatch.setattr(live, '_covered', covered)
    rows = world.client.rows
    rows[RECEIPT_PATH] = {
        'owner_id': UID,
        'conversation_id': CID,
        'content_id': CONTENT,
        'segment_ids': SEGMENTS,
        'accepted_at': expired,
    }
    for segment in SEGMENTS:
        rows[(f'{NS}_jobs', segment)] = {
            'segment_id': segment,
            'owner_id': UID,
            'conversation_id': CID,
            'privacy_generation': 0,
            'state': 'committed',
        }

    async def answer(end):
        before = dict(rows)
        response = await world.upload(audio_end_seconds=end)
        assert rows == before and not world.bucket.rows  # No receipt, job or stored audio appears.
        reason = getattr(response, capture_receipt_telemetry.MARKER_ATTR)[:2]
        return response.status_code, json.loads(response.body), reason

    return SimpleNamespace(
        answer=answer,
        rows=rows,
        covered=covered,
        client=world.client,
        store=world.store,
        now=now,
        old=now.timestamp() - 7200,
        recent=now.timestamp() - 60,
        expired=expired,
    )


def drop(late, *segments):
    for segment in segments:
        del late.rows[(f'{NS}_jobs', segment)]


@pytest.mark.parametrize('end,status', [('recent', 503), ('old', 409)])
@pytest.mark.parametrize('gone', [SEGMENTS, SEGMENTS[:1], SEGMENTS[1:]])
async def test_expired_units_answer_like_an_expired_receipt(late, gone, end, status):
    end = getattr(late, end)
    drop(late, *gone)
    kept = await late.answer(end)
    drop(late, *(segment for segment in SEGMENTS if segment not in gone))
    del late.rows[RECEIPT_PATH]
    assert kept == await late.answer(end)
    assert kept[0] == status and 'record_jobs_missing' in (kept[2][0], kept[2][1])
    late.covered.assert_not_called()


@pytest.mark.parametrize('gone', [[], SEGMENTS[1:]])
@pytest.mark.parametrize('patch', [{'owner_id': 'other'}, {'privacy_generation': 9}, {'audio_erased_at': 1.0}])
async def test_an_invalid_unit_still_fails_the_coverage_check(late, patch, gone):
    late.rows[(f'{NS}_jobs', FIRST)].update(patch)
    drop(late, *gone)
    late.covered.side_effect = ValueError('unreadable unit')
    status, _, reason = await late.answer(late.old)
    assert (status, reason[0]) == (503, 'coverage_check_failed')


@pytest.mark.parametrize('gone', [SEGMENTS, SEGMENTS[1:]])
@pytest.mark.parametrize('receipt', ['new', 'cancelled'])
async def test_a_unit_that_cannot_have_expired_is_not_reported_as_expired(late, receipt, gone):
    # The new receipt is 59 minutes short of expiry, so a slow test cannot cross the boundary.
    patch = {'accepted_at': late.expired + 3600} if receipt == 'new' else {'owner_cancelled_at': 1.0}
    late.rows[RECEIPT_PATH].update(patch)
    drop(late, *gone)
    late.covered.side_effect = ValueError('unreadable unit')
    status, _, reason = await late.answer(late.old)
    assert (status, reason[0]) == (503, 'coverage_check_failed')


async def test_present_units_are_still_compared(late):
    await late.answer(late.recent)
    assert [job['segment_id'] for job in late.covered.call_args.args[1]] == SEGMENTS


async def test_a_new_receipt_is_written_with_all_its_units(late, monkeypatch):
    monkeypatch.setenv('BATCH_PIPELINE_ENABLED', 'true')
    monkeypatch.setenv('BATCH_PIPELINE_UID_ALLOWLIST', UID)
    monkeypatch.setenv('BATCH_PIPELINE_RECORD_PROTOCOL_READY', 'true')
    monkeypatch.setattr(FirestoreTransaction, 'service_frontier', lambda *_: 0.0)  # A query the fake lacks.
    drop(late, *SEGMENTS)
    receipt = late.rows.pop(RECEIPT_PATH)
    late.rows[(f'{NS}_jobs', FIRST)] = {
        'state': 'record_pending',
        'owner_id': UID,
        'conversation_id': CID,
        'record_content_id': CONTENT,
        'privacy_generation': 0,
    }
    late.rows[ROW_PATH] = {**late.rows[ROW_PATH], 'finished_at': late.now - timedelta(minutes=1)}
    binding = ProjectionBinding(
        UID,
        'bp_' + CONTENT,
        CONTENT,
        tuple(SEGMENTS),
        native_record=True,
        record_origin=True,
        target_conversation_id=CID,
    )
    items = [
        replace(item(s, owner=UID, capture=late.now.timestamp() - 90), privacy_generation=0, conversation_id=CID)
        for s in SEGMENTS
    ]
    batch_pipeline_intake.admit(late.store, items, binding, late.now.timestamp(), namespace=NS, intake=receipt)
    commits = [{path for path, _ in tx.sets} for tx in late.client.transactions]
    units = {(f'{NS}_jobs', segment) for segment in SEGMENTS}
    assert [units <= paths for paths in commits if RECEIPT_PATH in paths] == [True]
    await late.answer(late.recent)
    assert [job['state'] for job in late.covered.call_args.args[1]] == ['ready', 'ready']
