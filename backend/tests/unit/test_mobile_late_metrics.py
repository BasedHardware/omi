"""No synthetic ID, billing amount or transcript may become a label."""

from datetime import datetime, timezone
from unittest.mock import Mock

import pytest

from database import mobile_late_metrics as metrics
from tests.unit.test_record_partial import ROW, audio as audio, finish, pending, source as source
from utils.batch_pipeline import record_partial


@pytest.mark.parametrize(
    'billed, seconds, expected',
    [
        (None, 0, 'unknown'),
        (True, 1, 'unknown'),
        (3, float('nan'), 'unknown'),
        (0, 0, 'unbilled'),
        (3, 3.2, 'billed'),
        (4, 3.2, 'excess'),
    ],
)
def test_page_usage_receipt_requires_committed_evidence(billed, seconds, expected):
    ledger = dict(allowance_billed_seconds=billed, usage_committed_seconds=seconds)
    assert metrics.usage_evidence(ledger) == 'page_usage_unknown'
    ledger.update(usage_committed_at=datetime.now(timezone.utc))
    assert metrics.usage_evidence(ledger) == 'page_usage_' + expected


@pytest.mark.parametrize(
    'case',
    [
        'visible',
        'registered_only',
        'other_target',
        'silent',
        'silent_then_text',
        'ordinary',
        'disabled',
        'wrong_job',
        'merged',
        'retargeted',
        'different_producer',
        'paid_twice',
        'unknown_other',
        'different_job',
        'read_failed',
        'cas_refresh',
    ],
)
async def test_first_page_observed_only_after_coordinator_advance(source, audio, monkeypatch, case):
    monkeypatch.setenv('MOBILE_LATE_UPLOAD_ENABLED', 'false' if case == 'disabled' else 'true')
    seen = []
    monkeypatch.setattr(metrics, 'observe', seen.append)
    if case == 'silent_then_text':
        for i in range(129):
            audio.add(100 + 40 * i, frames=16)
    else:
        audio.add(100)
    assert finish(source) == 'partial_finished'
    await audio.drain()
    await audio.drain()
    store, client, _ = source
    row = client.rows[ROW]
    row.update(
        external_data={'recording_session_id': 'session'},
        listen_batch_producer={'token': 'owner'},
        record_retry_partial={'version': 1, 'content_id': 'a' * 64},
        has_content=True,
    )
    if case == 'cas_refresh':
        update = record_partial.update_run

        def land_before_cas(*args, **kwargs):
            row['record_projection_revision'] = 1
            return update(*args, **kwargs)

        monkeypatch.setattr(record_partial, 'update_run', land_before_cas)
    elif case != 'registered_only':
        row['record_projection_revision'] = 1
    session = dict(conversation_id='record', listen_producer_token='owner', lifecycle_phase='completed')
    if case == 'merged':
        row['sync_merged_into'] = 'other'
    if case == 'retargeted':
        session['conversation_id'] = 'other'
    if case == 'different_producer':
        session['listen_producer_token'] = 'other'
    if case != 'ordinary':
        session.update(mobile_late_upload=None, mobile_late_claim=None)
    client.rows['users', 'synthetic', 'recording_sessions', 'session'] = session
    content = record_partial.page_content(pending(source)['partial_run'])
    result = dict(outcome='success', updated_memories=['other' if case == 'other_target' else 'record'])
    if case in ('silent', 'silent_then_text'):
        result = dict(outcome='expected_silence', updated_memories=[])
    ledger = dict(status='completed', job_id='other' if case == 'wrong_job' else 'bp_' + content, result=result)
    if case == 'read_failed':
        monkeypatch.setattr(client, 'get_all', Mock(side_effect=TimeoutError))
    if case in ('paid_twice', 'unknown_other', 'different_job'):
        ledger.update(
            allowance_billed_seconds=3, usage_committed_seconds=3, usage_committed_at=datetime.now(timezone.utc)
        )
        if case != 'unknown_other':
            original = metrics.sync_content_document(client, 'synthetic', 'a' * 64)
            client.rows[original.path] = {
                **ledger,
                'job_id': 'bp_' + 'a' * 64 if case == 'paid_twice' else ledger['job_id'],
            }
    store.run(lambda tx: tx.put('content', 'synthetic/' + content, ledger))
    assert not seen
    await audio.drain()
    if case == 'silent_then_text':
        assert seen == ['page_usage_unknown', 'first_page_silence']
        await audio.drain()
        content = record_partial.page_content(pending(source)['partial_run'])
        ledger.update(job_id='bp_' + content, result=dict(outcome='success', updated_memories=['record']))
        store.run(lambda tx: tx.put('content', 'synthetic/' + content, ledger))
        await audio.drain()
        assert pending(source)['partial_run']['complete']
        assert seen == ['page_usage_unknown', 'first_page_silence', 'page_usage_unknown', 'later_page_text']
        return
    assert pending(source)['partial_run']['complete']
    await audio.drain()
    if case in ('disabled', 'ordinary', 'retargeted', 'different_producer'):
        assert not seen
    elif case in ('paid_twice', 'unknown_other', 'different_job'):
        risk = 'source_also_billed_risk' if case == 'paid_twice' else 'source_debit_unconfirmed'
        assert seen == ['page_usage_billed', risk, 'first_page_text']
    elif case == 'read_failed':
        assert seen == ['page_observation_failed']
    elif case == 'wrong_job':
        assert seen == ['page_receipt_unknown']
    else:
        text = {'visible': 'first_page_text', 'cas_refresh': 'first_page_text', 'silent': 'first_page_silence'}.get(
            case, 'first_page_text_unconfirmed'
        )
        assert seen == ['page_usage_unknown', text]


def test_observation_failure_never_changes_the_result(monkeypatch):
    monkeypatch.setenv('MOBILE_LATE_UPLOAD_ENABLED', 'true')
    monkeypatch.setattr(metrics.EVENTS, 'labels', Mock(side_effect=RuntimeError))
    metrics.observe('coordinator_registered')
