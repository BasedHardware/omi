"""A refused held file whose conversation the live lane owns: compared and counted, never changed.

The release tests run the real worker, store transactions, recovery claim, intake decision and decoder; storage, the
engine pin and the Go hand-off are synthetic.
"""

from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import Mock
import wave

import pytest
from fastapi.responses import JSONResponse

from config.capture_retention import RETAINED_AT
from database import held_live_target
from tests.unit.test_processing_backlog_reservation import (  # noqa: F401
    GO_HANDLE,
    HOUR,
    MINUTE,
    NOW,
    UID,
    intake_wait_release,
    reservation,
    worker_reservation,
)
from utils.batch_pipeline import held_live_gap as gap, intake
from utils.batch_pipeline.audio import RATE
from utils.observability import held_content
from utils.observability.reasons import HeldLiveGapOutcome as Verdict

START = NOW - 50 * HOUR
SECONDS = 100


def target(spans=(), **fields):
    row = {
        'record_lane_owner': 'batch_live_v1',
        'status': 'completed',
        'finished_at': datetime.fromtimestamp(NOW - 40 * HOUR, timezone.utc),
        'record_audio_closed': True,
        'audio_files': [{'chunk_spans': [{'start': START + low, 'end': START + high} for low, high in spans]}],
    }
    return {**row, **fields}


FAR = ((-500, -400),)


def verdict(row, **kwargs):
    return gap.judge(row, START, START + SECONDS, now=NOW, **kwargs).verdict


@pytest.mark.parametrize(
    'spans, expected',
    (
        (FAR, Verdict.MISSING),
        (((0, 10),), Verdict.MISSING),
        (((0, 19),), Verdict.PARTLY),  # 20 seconds with the margin
        (((0, 50),), Verdict.PARTLY),
        (((0, 78),), Verdict.PARTLY),
        (((0, 40), (41, 90)), Verdict.COVERED),
        (((-10, 200),), Verdict.COVERED),
    ),
)
def test_only_a_file_the_lane_lacks_is_missing(spans, expected):
    assert verdict(target(spans)) is expected


@pytest.mark.parametrize(
    'fields, expected',
    (
        ({'status': 'in_progress'}, Verdict.NOT_CLOSED),
        ({'status': 'processing'}, Verdict.NOT_CLOSED),
        ({'record_audio_closed': False}, Verdict.NOT_CLOSED),
        ({'record_upload_sessions': {'pod': True}}, Verdict.NOT_CLOSED),
        ({'finished_at': datetime.fromtimestamp(NOW - 10 * MINUTE, timezone.utc)}, Verdict.NOT_CLOSED),
        ({'finished_at': None}, Verdict.NOT_CLOSED),
        ({'deleted': True}, Verdict.GONE),
        ({'deleted': True, 'status': 'in_progress'}, Verdict.GONE),
        ({'sync_merged_into': 'other'}, Verdict.GONE),
        ({'is_locked': True}, Verdict.ON_HOLD),
        ({'processing_deferred': True}, Verdict.ON_HOLD),
        ({'sync_processing_hold': {'reason': 'x'}}, Verdict.ON_HOLD),
        ({RETAINED_AT: None}, Verdict.ON_HOLD),
        ({'discarded': True}, Verdict.UNPROVEN),
        ({'record_audio_partial': {'version': 1}}, Verdict.UNPROVEN),
        ({'record_upload_failed': True}, Verdict.UNPROVEN),
        ({'record_lane_owner': 'batch_sync_v1'}, Verdict.UNPROVEN),
        ({'audio_files': []}, Verdict.UNPROVEN),
        ({'audio_files': [{'chunk_timestamps': [START - 500]}]}, Verdict.UNPROVEN),
        ({'audio_files': [{'chunk_spans': [{'start': START, 'end': 'x'}]}]}, Verdict.UNPROVEN),
    ),
)
def test_a_recording_that_is_open_deleted_on_hold_or_unclear_never_qualifies(fields, expected):
    assert verdict(target(FAR, **fields)) is expected
    assert verdict(None) is Verdict.GONE
    assert verdict(target(FAR), legal_hold=True) is Verdict.ON_HOLD


def test_a_deletion_marker_counts_as_gone_although_the_row_still_exists(monkeypatch):
    client = Mock()
    client.collection().document().collection().document().get.return_value = SimpleNamespace(
        exists=True, to_dict=lambda: target(FAR)
    )
    marked = Mock(return_value=True)
    monkeypatch.setattr(held_live_target.conversation_tombstones, 'is_deleted', marked)
    assert held_live_target.read(UID, 'conversation', firestore_client=client) is None
    marked.return_value = False
    assert held_live_target.read(UID, 'conversation', firestore_client=client)['status'] == 'completed'


def write_wav(path, seconds=SECONDS):
    with wave.open(str(path), 'wb') as audio:
        audio.setparams((1, 2, RATE, 0, 'NONE', 'not compressed'))
        audio.writeframes(b''.join(second.to_bytes(2, 'little') * RATE for second in range(1, seconds + 1)))


@pytest.fixture
def release(intake_wait_release, monkeypatch):  # noqa: F811
    """``newest`` belongs to a closed live conversation without its minutes; ``live`` is an ordinary held file."""
    r = intake_wait_release
    r.live_owned.add('newest')
    r.pins['engine'] = 'go'
    hold = gap_hold()
    monkeypatch.setattr(hold, 'read_audio', lambda uid, row, path: write_wav(path))
    monkeypatch.setattr(
        hold,
        'metadata',
        lambda uid, row: dict(
            origin='live', source='omi', timestamp=START, target_conversation_id=row['name'], client_device_id='phone'
        ),
    )
    r.target = target(FAR)
    monkeypatch.setattr(held_live_target, 'read', lambda uid, cid: r.target if cid == 'newest' else 1 / 0)
    r.legal = {'hold': False}
    monkeypatch.setattr(held_live_target, 'on_legal_hold', lambda uid: r.legal['hold'])
    r.uploads = []
    real = intake.admit_session_upload

    async def admit(uid, *args, **kwargs):
        if kwargs['record_owned']:
            return await real(uid, *args, **kwargs)
        r.uploads.append(next(a for a in args if hasattr(a, 'capture_source_conversation_id')).conversation_id)
        return JSONResponse(status_code=202, content={'job_id': GO_HANDLE})

    monkeypatch.setattr(intake, 'admit_session_upload', admit)
    return r


def gap_hold():
    from utils.sync import cap_hold

    return cap_hold


def counted():
    return {
        o.value: held_content.LIVE_GAP_FILES.labels(outcome=o.value)._value.get()
        for o in Verdict
        if held_content.LIVE_GAP_FILES.labels(outcome=o.value)._value.get()
    }


@pytest.fixture(autouse=True)
def fresh_counts():
    for outcome in Verdict:
        held_content.LIVE_GAP_FILES.labels(outcome=outcome.value)._value.set(0)
        for part in ('all', 'lost'):
            held_content.LIVE_GAP_SECONDS.labels(outcome=outcome.value, part=part)._value.set(0)


def lost(outcome):
    return held_content.LIVE_GAP_SECONDS.labels(outcome=outcome, part='lost')._value.get()


@pytest.mark.parametrize(
    'change, outcome, seconds',
    (
        ({}, 'missing', 100),
        (dict(audio_files=target(((0, 49),))['audio_files']), 'partly', 50),
        (dict(audio_files=target(((0, 99),))['audio_files']), 'covered', 0),
        (dict(status='in_progress'), 'not_closed', 0),
        (dict(deleted=True), 'gone', 0),
        (dict(is_locked=True), 'on_hold', 0),
        (dict(audio_files=[]), 'unproven', 0),
    ),
)
async def test_every_file_is_counted_once_and_passed_over_as_before(release, change, outcome, seconds):
    release.target.update(change)
    await release.sweep(10 * MINUTE)
    assert counted() == {outcome: 1} and lost(outcome) == seconds
    assert held_content.LIVE_GAP_SECONDS.labels(outcome=outcome, part='all')._value.get() == SECONDS
    # Passed over, hours given back, audio held, the next file taken in.
    assert release.uploads == ['live'] and release.newest['state'] == 'held' and release.choice['remaining'] == 18.0


async def test_an_account_on_legal_hold_is_not_compared(release):
    release.legal['hold'] = True
    await release.sweep(10 * MINUTE)
    assert counted() == {'on_hold': 1} and release.newest['state'] == 'held'


async def test_a_failed_read_changes_nothing(release, monkeypatch):
    monkeypatch.setattr(held_live_target, 'read', Mock(side_effect=OSError('synthetic')))
    await release.sweep(10 * MINUTE)
    assert counted() == {'unproven': 1} and release.uploads == ['live']
    assert release.newest['state'] == 'held' and release.choice['remaining'] == 18.0


async def test_off_go_the_file_is_counted_too(release):
    release.pins['engine'] = 'python'
    release.unsure['on'] = True
    await release.sweep(MINUTE)
    assert counted() == {'missing': 1} and release.uploads == [] and release.newest['state'] == 'held'
