"""What Go Batch's new conversations need from Python: upload facts, Home's rule and the crash sweep's marks."""

import asyncio
from datetime import datetime, timezone
import json
from pathlib import Path
import time
from types import SimpleNamespace

import pytest

from config.enrichment import max_age_hours
from database import conversation_terminal_title
from utils.batch_pipeline import go_session
from utils.conversations import historical_batch, historical_projection, home_step, summary_delivery

UID = 'synthetic-owner'
# session.go summaryRepairWindow
GO_DUE_SECONDS = 72 * 3600


def test_upload_facts_reach_the_new_conversation_and_never_cost_the_audio(monkeypatch):
    from utils.batch_pipeline import go_session_intake

    place = {'latitude': 1.5, 'longitude': 2.5, 'google_place_id': 'p', 'captured_at': '2025-12-17T19:33:20'}
    facts = asyncio.run(go_session_intake.capture_facts({'geolocation': place}, 'ios'))
    assert facts['client_platform'] == 'ios' and facts['geolocation']['latitude'] == 1.5
    assert facts['geolocation']['captured_at'] == '2025-12-17T19:33:20Z'  # workerd requires the zone
    assert asyncio.run(go_session_intake.capture_facts(None, None)) == {}
    assert asyncio.run(go_session_intake.capture_facts({}, 'x' * 65)) == {}

    sent = []
    receipt = lambda *_args, **options: sent.append(options.get('capture'))
    monkeypatch.setattr(go_session, '_call', receipt)
    for bound in (facts, {'geolocation': {'address': 'x' * 5000}}):
        upload = go_session.Upload(UID)
        upload.bind_capture(bound)
        with pytest.raises(Exception):
            go_session._submit(UID, b'{}', 'handle', capture=upload._capture)
        upload.close()
    assert json.loads(sent[0]) == facts and sent[1] is None


def _first_text(now, **changes):
    """The row workerd leaves after its first text (batchconv completeFirstText)."""
    captured = datetime.fromtimestamp(now - 600, timezone.utc)
    return {
        'status': 'completed',
        'has_content': True,
        'created_at': captured,
        'started_at': captured,
        'finished_at': captured,
        'structured': {'title': 'Recording', 'title_provenance': 'server_minimum', 'overview': ''},
        'summary_title_provenance': 'server_minimum',
        'summary_output_present': False,
        'summary_first_pending_at': now,
        'summary_due_at': now + GO_DUE_SECONDS,
        'transcript_segments': [{'text': 'We agreed to ship the report on Friday morning.', 'start': 0, 'end': 9}],
        **changes,
    }


def test_home_keeps_a_completed_go_upload_that_waits_for_its_summary():
    now = time.time()
    assert home_step.classify(_first_text(now)) == home_step.WRITING_NOTES
    # Completed without the debt is what Home hides.
    assert home_step.classify(_first_text(now, summary_due_at=None)) == home_step.NOISE
    written = _first_text(now, summary_completed_at=datetime.now(timezone.utc), summary_output_present=True)
    assert home_step.classify(written) == home_step.READY


def test_an_old_go_upload_keeps_its_speech_on_home_and_offers_the_summary():
    """batchconv session_placeholder_test.go checks that workerd stores this row."""
    now = time.time()
    captured = datetime.fromtimestamp(now - GO_DUE_SECONDS - 60, timezone.utc)
    clocks = {'created_at': captured, 'started_at': captured, 'finished_at': captured}
    owed = _first_text(now, **clocks)
    # The age gate counts from the capture, so a debt on an old upload is dead on arrival.
    assert summary_delivery.repair_window_closed(owed, now=now) and home_step.classify(owed) == home_step.NOISE

    stamps = json.loads((Path(__file__).parents[1] / 'fixtures/go_old_upload_row.json').read_text())
    python_row = _first_text(now, **clocks)
    python_row['structured'] = {**python_row['structured'], 'title': ''}
    historical_batch.stamp_batch(python_row)
    stored = {**python_row, 'title_provenance': python_row['structured']['title_provenance']}
    assert {field: stored.get(field) for field in stamps} == stamps
    assert python_row['structured']['title'] == 'We agreed to ship the report on Friday morning.'
    assert home_step.classify(python_row) == home_step.READY
    assert historical_projection.summary_on_open(python_row)


def test_the_repair_never_reaches_a_go_upload_still_waiting():
    # The repair reads rows already due and pending for less than its window. Go's debt is due as that window ends.
    now = time.time()
    row = _first_text(now)
    assert GO_DUE_SECONDS == float(max_age_hours()) * 3600
    assert not summary_delivery.repair_window_closed(row, now=now + 60) and row['summary_due_at'] > now + 60
    assert summary_delivery.repair_window_closed(row, now=row['summary_due_at'] + 1)


def test_the_crash_sweep_marks_an_empty_go_placeholder_as_go_expects():
    # batchconv openPlaceholder and its sweptPlaceholder fixture rely on these marks.
    row = {
        'id': 'session',
        'status': 'processing',
        'source': 'omi',
        'has_content': False,
        'transcript_segments': [],
        'structured': {'title': 'Recording', 'title_provenance': 'server_minimum'},
    }
    ref = SimpleNamespace(id='session', path='users/synthetic-owner/conversations/session')
    update = conversation_terminal_title.kept_row_terminal_update(
        UID, row, ref, {'status': 'completed'}, None, assess_empty_transcript=False
    )
    assert update['status'] == 'completed' and update['discarded'] is False
    decision = update['relevance_decision']
    assert (decision['trigger'], decision['decided_by']) == ('orphan_terminal', 'policy')
