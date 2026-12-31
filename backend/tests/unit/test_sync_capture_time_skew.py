"""Sync uploads whose capture clock runs ahead of the server stay admissible.

Prod evidence (24h to 2026-10-26): real phone live-capture uploads carried
filename timestamps a median 171 s / max 349 s ahead of the server clock and
were rejected with 400 ``invalid timestamp`` — released clients treat that as
terminal. The app names segments after the audio START, so the skew is plain
phone-clock error; admission now tolerates it through the shared
``SYNC_CAPTURE_MAX_FUTURE_SKEW_SECONDS`` bound, clamps stored times to now,
keeps refusing implausible stamps (years ahead, pre-2024) with a typed 400,
and counts every disposition in ``omi_sync_capture_time_total``.
"""

from datetime import datetime, timedelta, timezone
from io import BytesIO
from unittest.mock import MagicMock, patch

import pytest

from utils.observability.reasons import SyncCaptureTimeReason
from utils.request_validation import parse_sync_filename_timestamp
from utils.sync import capture_clock, lanes, legacy_segment_core
from utils.sync.capture_clock import CaptureTimeWindowError, capture_time_rejection
from utils.sync.clock_run import clock_run_from_path
from utils.sync.files import get_timestamp_from_path
from utils.sync.upload_names import canonical_sync_upload_filenames


def _filename(seconds_from_now: float) -> str:
    stamp = (datetime.now(timezone.utc) + timedelta(seconds=seconds_from_now)).timestamp()
    return f'audio_omi_opus_16000_1_fs160_{stamp:.0f}.bin'


@pytest.fixture(autouse=True)
def _default_skew(monkeypatch):
    monkeypatch.delenv('SYNC_CAPTURE_MAX_FUTURE_SKEW_SECONDS', raising=False)
    monkeypatch.delenv('SYNC_EARLY_CAPTURE_CLAMP_ENABLED', raising=False)
    monkeypatch.setenv('SYNC_FUTURE_CAPTURE_CLAMP_ENABLED', 'false')


# --- shared window ---


def test_within_tolerance_future_capture_time_is_admissible():
    assert parse_sync_filename_timestamp(_filename(170)) > datetime.now(timezone.utc).timestamp()
    assert capture_time_rejection(datetime.now(timezone.utc) + timedelta(seconds=170)) is None


def test_beyond_tolerance_future_capture_time_is_rejected_with_closed_reason():
    five_years_ahead = datetime.now(timezone.utc) + timedelta(days=5 * 365)
    assert capture_time_rejection(five_years_ahead) is SyncCaptureTimeReason.REJECTED_FUTURE
    with pytest.raises(CaptureTimeWindowError) as exc_info:
        parse_sync_filename_timestamp(_filename(5 * 365 * 86400))
    assert exc_info.value.capture_time_reason is SyncCaptureTimeReason.REJECTED_FUTURE
    assert str(exc_info.value) == 'invalid timestamp'


def test_pre_2024_capture_time_is_rejected_with_closed_reason():
    # Kill switch restores the original refusal policy at every admission seam.
    with patch.dict('os.environ', {'SYNC_EARLY_CAPTURE_CLAMP_ENABLED': 'false'}):
        _assert_pre_2024_rejected()


def _assert_pre_2024_rejected():
    assert capture_time_rejection(datetime(2023, 12, 31, tzinfo=timezone.utc)) is SyncCaptureTimeReason.REJECTED_EARLY
    with pytest.raises(CaptureTimeWindowError) as exc_info:
        parse_sync_filename_timestamp('audio_omi_opus_16000_1_fs160_1704067199.bin')
    assert exc_info.value.capture_time_reason is SyncCaptureTimeReason.REJECTED_EARLY


def test_tolerance_is_one_shared_setting_for_parser_and_lane_guard(monkeypatch):
    assert capture_clock.maximum_future_skew_seconds() == 600
    assert lanes.maximum_future_skew_seconds() == 600
    monkeypatch.setenv('SYNC_CAPTURE_MAX_FUTURE_SKEW_SECONDS', '60')
    assert capture_clock.maximum_future_skew_seconds() == 60
    with pytest.raises(CaptureTimeWindowError):
        parse_sync_filename_timestamp(_filename(170))


# --- lane classification ---


def test_within_tolerance_skew_stays_fresh_and_clamps_decision_times():
    decision = lanes.classify_sync_lane([_filename(170)], client_device_id='dev-1')
    assert decision.lane is lanes.SyncLane.FRESH
    assert decision.trust is lanes.CaptureTimeTrust.DEVICE_BOUND
    assert decision.reason == 'recent_capture'
    server_now = datetime.now(timezone.utc).timestamp()
    assert decision.newest_capture_at <= server_now
    assert decision.oldest_capture_at <= server_now


def test_beyond_tolerance_skew_is_untrusted_backfill():
    decision = lanes.classify_sync_lane([_filename(5 * 365 * 86400)], client_device_id='dev-1')
    assert decision.lane is lanes.SyncLane.BACKFILL
    assert decision.trust is lanes.CaptureTimeTrust.UNTRUSTED
    assert decision.reason == 'invalid_capture_time'


# --- v2 admission gate ---


class _Upload:
    def __init__(self, filename: str):
        self.filename = filename
        self.file = BytesIO(b'\x00' * 32)


# --- typed v2 route contract ---


# --- stored-time clamping ---


def test_clamp_capture_time_moves_only_future_times():
    now = datetime.now(timezone.utc).timestamp()
    assert capture_clock.clamp_capture_time(now - 10, now=now) == now - 10
    assert capture_clock.clamp_capture_time(now + 170, now=now) == now


EARLY_NAME = 'audio_omi_opus_16000_1_fs160_788918400.bin'  # 1995-01-01


def test_early_clock_uses_paced_recovery_without_expiring_bogus_age():
    now = int(datetime.now(timezone.utc).timestamp())
    decision = lanes.classify_sync_lane([EARLY_NAME], client_device_id='pendant', now=now)
    assert decision.lane is lanes.SyncLane.BACKFILL
    assert decision.trust is lanes.CaptureTimeTrust.UNTRUSTED
    assert decision.automatic_recovery_allowed
    assert decision.oldest_capture_at == decision.newest_capture_at == now
    sibling = f'audio_omi_opus_16000_1_fs160_{now - 31 * 86400}.bin'
    mixed = lanes.classify_sync_lane([EARLY_NAME, sibling], client_device_id='pendant', now=now)
    assert not mixed.automatic_recovery_allowed and mixed.reason == 'lookback_exceeded'


def test_early_request_offset_preserves_capture_order_and_duration():
    receipt = 1800000000.0
    # Distinct reset dates cannot preserve bogus decades of wall-clock gap.
    spans = [('later', 1685577600.0, 10.0), ('first', 788918400.0, 10.0)]
    offsets = capture_clock.early_capture_clock_offsets(spans, now=receipt)
    assert 788918400.0 - offsets['first'] == receipt - 20
    assert 1685577600.0 - offsets['later'] == receipt - 10
    assert (1685577610.0 - offsets['later']) == receipt


def test_early_offsets_follow_original_files_when_trimming_reverses_derived_starts():
    receipt = 1800000000.0
    spans = [('older-tail', 1704067209.0, 1.0), ('newer', 1704067195.0, 1.0)]
    offsets = capture_clock.early_capture_clock_offsets(
        spans, now=receipt, source_starts={'older-tail': 1704067190.0, 'newer': 1704067195.0}
    )
    assert 1704067209.0 - offsets['older-tail'] == receipt - 2
    assert 1704067195.0 - offsets['newer'] == receipt - 1


# --- one request-wide server-clock offset (fix round) ---


def test_capture_clock_offset_moves_only_time_ahead_of_server():
    now = datetime.now(timezone.utc).timestamp()
    assert capture_clock.capture_clock_offset(now + 180.5, now=now) == 180.5
    assert capture_clock.capture_clock_offset(now - 30, now=now) == 0


def test_internal_wal_clock_read_allows_derived_offsets_beyond_the_window():
    """Admission validates the source capture time once; derived names ride along.

    ``retrieve_vad_segments`` names each WAV after source capture time + speech
    offset, so a name derived from an admitted near-tolerance source can sit
    beyond the window; internal clock math (sorting, identity, the request
    offset) must still read it. The admission parser keeps refusing it.
    """
    from utils.sync.files import get_timestamp_from_path

    derived = _filename(650)  # e.g. an admitted +590 s source plus 60 s of speech offset

    with pytest.raises(CaptureTimeWindowError):
        parse_sync_filename_timestamp(derived)
    assert get_timestamp_from_path(derived) > datetime.now(timezone.utc).timestamp() + 600
    with pytest.raises(ValueError):
        get_timestamp_from_path('audio_omi_opus_16000_1_fs160_not-a-number.bin')


def test_offset_shifted_session_bounds_bind_the_live_conversation():
    """A +171 s skewed live capture must keep targeting its live conversation.

    The raw phone-clock audio bounds miss the 60 s trailing allowance in
    ``select_recording_session_target``; the same bounds on the server clock
    (the router shifts them by the one request offset) bind.
    """
    from utils.sync.recording_session_target import select_recording_session_target

    server_now = datetime.now(timezone.utc).timestamp()
    row = {
        'id': 'live',
        'started_at': datetime.fromtimestamp(server_now - 60, tz=timezone.utc),
        'finished_at': datetime.fromtimestamp(server_now - 10, tz=timezone.utc),
        'source': 'omi',
        'client_device_id': 'pendant',
        'external_data': {'recording_session_id': 'rec-live'},
    }
    raw_start, raw_end = server_now + 111, server_now + 161  # phone clock +171 s

    assert (
        select_recording_session_target(
            [row],
            'rec-live',
            source='omi',
            client_device_id='pendant',
            is_locked=False,
            audio_start_seconds=raw_start,
            audio_end_seconds=raw_end,
        )
        is None
    )

    offset = capture_clock.capture_clock_offset(raw_end)
    assert (
        select_recording_session_target(
            [row],
            'rec-live',
            source='omi',
            client_device_id='pendant',
            is_locked=False,
            audio_start_seconds=raw_start - offset,
            audio_end_seconds=raw_end - offset,
        )
        == 'live'
    )


@patch('utils.sync.legacy_segment_core.get_syncing_file_temporal_signed_url', return_value='url')
@patch('utils.sync.legacy_segment_core.prerecorded', return_value=(['word'], 'en'))
@patch('utils.sync.legacy_segment_core.postprocess_words')
@patch('utils.sync.legacy_segment_core.get_timestamp_from_path')
def _run_skewed_segment(
    raw_start, request_offset, bind_closest, mock_timestamp, mock_postprocess, _mock_prerecorded, _mock_signed_url
):
    """Run process_segment for a skewed-stamped file with the request offset applied.

    ``raw_start`` is the raw filename timestamp (capture clock), ``request_offset``
    the one request-wide offset the coordinator computed, and ``bind_closest``
    whether the closest-conversation lookup returns the seeded live row.
    Returns (store, response, errors, closest_seen, now_test); the live
    conversation runs on the server clock, 60 s back.
    """
    from copy import deepcopy
    from unittest.mock import MagicMock

    from models.transcript_segment import TranscriptSegment

    from tests.unit.fixtures.strict_firestore_transaction import StrictFirestore
    from tests.unit.test_sync_cross_job_assignment import chunk, intake

    now_test = datetime.now(timezone.utc).timestamp()
    mock_timestamp.return_value = raw_start
    mock_postprocess.return_value = [
        TranscriptSegment(text='Skewed capture speech', start=0.0, end=10.0, is_user=False)
    ]
    store = StrictFirestore()
    live = None
    if bind_closest:
        live = chunk('live', now_test - 60)
        live['sync_content_revision'] = 1  # discovered candidates must stay auto-mergeable
        store.rows[('users', 'u', 'conversations', 'live')] = deepcopy(live)
    closest_seen = {}

    def fake_closest(_uid, start, end, **_kwargs):
        closest_seen.update(start=start, end=end)
        return live if bind_closest else None

    response = {'new_memories': set(), 'updated_memories': set()}
    errors: list = []
    with patch(
        'utils.sync.legacy_segment_core.get_closest_conversation_to_timestamps', side_effect=fake_closest
    ), patch(
        'utils.conversations.lifecycle.ingest_sync_conversation',
        side_effect=lambda uid, incoming, **kw: intake(store, incoming, **kw),
    ), patch(
        'utils.sync.legacy_segment_core.identify_speakers_for_segments'
    ), patch(
        'utils.sync.legacy_segment_core.conversations_db.get_manual_speaker_receipt', return_value={}
    ), patch(
        'utils.sync.legacy_segment_core.get_wav_duration', return_value=10
    ):
        result = legacy_segment_core.process_segment(
            'seg_123.wav',
            'u',
            response,
            MagicMock(),
            errors,
            client_device_id='pendant',
            capture_time_offset=request_offset,
        )
    assert result and errors == []
    return store, response, closest_seen, now_test


def test_skewed_segment_merges_into_live_conversation_through_closest_lookup():
    """The ±120 s window must compare server-clock times, not the raw +171 s stamp."""
    from tests.unit.test_sync_cross_job_assignment import conversations

    now_test = datetime.now(timezone.utc).timestamp()
    store, _response, closest_seen, now_test = _run_skewed_segment(now_test + 171, 181.0, True)

    assert closest_seen['start'] == pytest.approx(now_test - 10, abs=1.0)
    assert closest_seen['end'] == pytest.approx(now_test, abs=1.0)
    # The skewed upload merged into the existing conversation; none was created.
    assert len(conversations(store)) == 1
    assert conversations(store)[0]['id'] == 'live'


def test_skewed_segment_stores_the_full_duration_pair():
    """A 10 s segment stamped +171 s keeps its 10 s duration and finishes by now."""
    from tests.unit.test_sync_cross_job_assignment import conversations

    now_test = datetime.now(timezone.utc).timestamp()
    store, _response, _closest_seen, now_test = _run_skewed_segment(now_test + 171, 181.0, False)

    (stored,) = conversations(store)
    duration = (stored['finished_at'] - stored['started_at']).total_seconds()
    assert duration == pytest.approx(10.0, abs=0.05)
    assert stored['started_at'].timestamp() == pytest.approx(now_test - 10, abs=1.0)
    assert stored['finished_at'].timestamp() <= datetime.now(timezone.utc).timestamp()


def test_1995_segment_stores_receipt_clock_pair_without_losing_duration():
    from tests.unit.test_sync_cross_job_assignment import conversations

    receipt = datetime.now(timezone.utc).timestamp()
    raw = 788918400.0
    offset = capture_clock.early_capture_clock_offsets([('seg', raw, 10.0)], now=receipt)['seg']
    store, _response, closest_seen, _now_test = _run_skewed_segment(raw, offset, False)
    (stored,) = conversations(store)
    assert stored['started_at'].timestamp() == pytest.approx(receipt - 10, abs=0.01)
    assert stored['finished_at'].timestamp() == pytest.approx(receipt, abs=0.01)
    assert (stored['finished_at'] - stored['started_at']).total_seconds() == pytest.approx(10)
    assert closest_seen['start'] == pytest.approx(receipt - 10, abs=0.01)


@patch('utils.sync.legacy_segment_core.get_syncing_file_temporal_signed_url', return_value='url')
@patch('utils.sync.legacy_segment_core.prerecorded', return_value=(['word'], 'en'))
@patch('utils.sync.legacy_segment_core.postprocess_words')
@patch('utils.sync.legacy_segment_core.get_timestamp_from_path')
def test_minimal_redrive_attach_lookup_compares_on_server_clock(
    mock_timestamp, mock_postprocess, _mock_prerecorded, _mock_signed_url
):
    """The attach-first fallback lookup also receives server-clock bounds."""
    from models.transcript_segment import TranscriptSegment

    from tests.unit.fixtures.strict_firestore_transaction import StrictFirestore
    from tests.unit.test_sync_cross_job_assignment import conversations, intake

    now_test = datetime.now(timezone.utc).timestamp()
    mock_timestamp.return_value = now_test + 171
    mock_postprocess.return_value = [
        TranscriptSegment(text='Skewed capture speech', start=0.0, end=10.0, is_user=False)
    ]
    attached = {}

    def fake_attach(_uid, start, end, _capture):
        attached.update(start=start, end=end)
        return None

    response = {'new_memories': set(), 'updated_memories': set()}
    errors: list = []
    store = StrictFirestore()
    with patch.object(
        legacy_segment_core.minimal_redrive, 'select_service', lambda *a, **k: ('modulate', 'multi', 'velma-2')
    ), patch.object(legacy_segment_core.minimal_redrive, 'attach_target', fake_attach), patch(
        'utils.conversations.lifecycle.ingest_sync_conversation',
        side_effect=lambda uid, incoming, **kw: intake(store, incoming, **kw),
    ), patch(
        'utils.sync.legacy_segment_core.get_closest_conversation_to_timestamps', return_value=None
    ), patch(
        'utils.sync.legacy_segment_core.identify_speakers_for_segments'
    ), patch(
        'utils.sync.legacy_segment_core.conversations_db.get_manual_speaker_receipt', return_value={}
    ), patch(
        'utils.sync.legacy_segment_core.get_wav_duration', return_value=10
    ):
        result = legacy_segment_core.process_segment(
            'seg_123.wav',
            'u',
            response,
            MagicMock(),
            errors,
            redrive_mode='minimal',
            capture_time_offset=181.0,
        )
    assert result and errors == []
    assert attached['start'] == pytest.approx(now_test - 10, abs=1.0)
    assert attached['end'] == pytest.approx(now_test, abs=1.0)
    assert len(conversations(store)) == 1
    # The applied shift is kept beside the row end it describes, for the end-of-recording proof.
    (stored,) = conversations(store)
    hold_state = stored['sync_processing_hold']
    assert hold_state['content_clock_offset'] == 181.0
    assert hold_state['content_clock_end'] == pytest.approx(stored['finished_at'].timestamp(), abs=0.001)
    assert '_sync_capture_clock_offset' not in stored


# --- fix round 2: v1 staging keeps the pre-PR zero future tolerance ---


def test_capture_time_rejection_supports_a_stricter_caller_tolerance():
    """``future_skew_seconds`` lets v1 staging keep its pre-PR zero tolerance."""
    ahead = datetime.now(timezone.utc) + timedelta(seconds=170)
    assert capture_time_rejection(ahead) is None  # shared window admits skew
    assert capture_time_rejection(ahead, future_skew_seconds=0) is SyncCaptureTimeReason.REJECTED_FUTURE
    assert capture_time_rejection(datetime.now(timezone.utc) - timedelta(seconds=10), future_skew_seconds=0) is None


def test_v1_staging_rejects_any_future_capture_time(tmp_path, monkeypatch):
    """V1 (and the chat seams sharing ``retrieve_file_paths``) reject future stamps.

    The v1 inline pipeline runs ``process_segment`` at capture-time offset 0
    and is deprecated, so it keeps the simpler pre-PR contract — any future
    time is the legacy 400 — instead of propagating the request offset. V2
    owns skew admission and normalization.
    """
    from fastapi import HTTPException

    from utils.sync.files import retrieve_file_paths

    monkeypatch.chdir(tmp_path)
    with pytest.raises(HTTPException) as exc_info:
        retrieve_file_paths([_Upload(_filename(171))], 'u1')

    assert exc_info.value.status_code == 400
    assert 'invalid timestamp' in exc_info.value.detail

    past = _filename(-3600)
    assert retrieve_file_paths([_Upload(past)], 'u1') == [f'syncing/u1/{past}']


# --- fix round 2: the lineage planner compares on the server clock ---


def test_lineage_planner_binds_skewed_segment_on_server_clock(monkeypatch):
    """A +171 s raw span must bind its server-clock generation, not miss it.

    The planner's comparison spans and the ``started_before``/``finished_after``
    query bounds shift by the request offset; span keys keep the raw
    capture-clock segment identity. Without the shift the same span misses the
    server-clock row and falls through unbound.
    """
    from utils.sync import recording_lineage

    server_now = datetime.now(timezone.utc).timestamp()
    row = {
        'id': 'gen-live',
        'started_at': datetime.fromtimestamp(server_now - 70, tz=timezone.utc),
        'finished_at': datetime.fromtimestamp(server_now - 10, tz=timezone.utc),
        'source': 'omi',
        'client_device_id': 'pendant',
        'external_data': {'recording_session_id': 'rec-live'},
    }
    captured: dict = {}

    def fake_load_lineage(_uid, _origin, started_before, _client, finished_after, **_kwargs):
        captured['started_before'] = started_before.timestamp()
        captured['finished_after'] = finished_after.timestamp()
        return [dict(row)], None, False

    monkeypatch.setattr(recording_lineage, '_load_lineage', fake_load_lineage)

    raw_start = server_now + 101  # phone clock +171 s over the row's start
    duration = 30.0

    reasons: dict = {}
    targets = recording_lineage.plan_segment_targets(
        ['segment.wav'],
        lambda _p: raw_start,
        lambda _p: duration,
        'u',
        'rec-live',
        None,
        'omi',
        'pendant',
        False,
        'job-1',
        reasons,
        capture_time_offset=171.0,
    )

    assert targets['segment.wav'] == 'gen-live'
    assert reasons['segment.wav'] == 'bound'
    assert captured['finished_after'] == pytest.approx(server_now - 70, abs=1.0)
    assert captured['started_before'] == pytest.approx(server_now - 40 + recording_lineage.START_SKEW_SECONDS, abs=1.0)

    unshifted_reasons: dict = {}
    unshifted_targets = recording_lineage.plan_segment_targets(
        ['segment.wav'],
        lambda _p: raw_start,
        lambda _p: duration,
        'u',
        'rec-live',
        None,
        'omi',
        'pendant',
        False,
        'job-1',
        unshifted_reasons,
    )

    assert unshifted_targets['segment.wav'] is None
    assert unshifted_reasons['segment.wav'] == 'unbound'


@patch('utils.sync.legacy_segment_core.get_syncing_file_temporal_signed_url', return_value='url')
@patch('utils.sync.legacy_segment_core.prerecorded', return_value=(['word'], 'en'))
@patch('utils.sync.legacy_segment_core.postprocess_words')
@patch('utils.sync.legacy_segment_core.get_timestamp_from_path')
def test_lineage_bound_skewed_segment_never_consults_the_closest_lookup(
    mock_timestamp, mock_postprocess, _mock_prerecorded, _mock_signed_url
):
    """A lineage-bound target is explicit: the unqualified closest lookup stays out."""
    from models.transcript_segment import TranscriptSegment

    from tests.unit.fixtures.strict_firestore_transaction import StrictFirestore
    from tests.unit.test_sync_cross_job_assignment import chunk, conversations, intake

    now_test = datetime.now(timezone.utc).timestamp()
    mock_timestamp.return_value = now_test + 171
    mock_postprocess.return_value = [
        TranscriptSegment(text='Skewed capture speech', start=0.0, end=10.0, is_user=False)
    ]
    live = chunk('live', now_test - 60)
    live['sync_content_revision'] = 1
    store = StrictFirestore()
    store.rows[('users', 'u', 'conversations', 'live')] = dict(live)
    response = {'new_memories': set(), 'updated_memories': set()}
    errors: list = []
    with patch('utils.sync.legacy_segment_core.get_closest_conversation_to_timestamps') as mock_closest, patch(
        'utils.conversations.lifecycle.ingest_sync_conversation',
        side_effect=lambda uid, incoming, **kw: intake(store, incoming, **kw),
    ), patch('utils.sync.legacy_segment_core.identify_speakers_for_segments'), patch(
        'utils.sync.legacy_segment_core.conversations_db.get_manual_speaker_receipt', return_value={}
    ), patch(
        'utils.sync.legacy_segment_core.get_wav_duration', return_value=10
    ):
        result = legacy_segment_core.process_segment(
            'seg_123.wav',
            'u',
            response,
            MagicMock(),
            errors,
            # What the offset-shifted lineage planner produced for this span.
            target_conversation_id='live',
            client_device_id='pendant',
            capture_time_offset=181.0,
        )

    assert result and errors == []
    mock_closest.assert_not_called()
    assert len(conversations(store)) == 1
    assert conversations(store)[0]['id'] == 'live'


# --- fix round 2: the request offset derives from admitted data only ---


# --- fix round 2: retained chunks persist their playback timing ---


def test_skewed_chunk_metadata_round_trips_playback_start():
    """The write seam stamps the normalized start; the parser rehydrates it.

    ``v2_playback_start`` only moves a start back onto the server clock, so a
    value ahead of the raw span start (or non-finite) is ignored and the span
    stays on the capture clock.
    """
    from database.audio_timeline import parse_span_blob_metadata

    raw_start = datetime.now(timezone.utc).timestamp() + 171
    normalized = raw_start - 171

    written = {
        'v2_start': repr(raw_start),
        'v2_samples': '160000',
        'v2_sample_rate': '16000',
        'v2_playback_start': repr(normalized),
    }
    assert parse_span_blob_metadata(written) == {
        'start': raw_start,
        'samples': 160000,
        'sample_rate': 16000,
        'playback_start': normalized,
    }

    ignored = dict(written, v2_playback_start=repr(raw_start + 1))
    assert 'playback_start' not in parse_span_blob_metadata(ignored)
    malformed = dict(written, v2_playback_start='not-a-number')
    assert 'playback_start' not in parse_span_blob_metadata(malformed)
    legacy = {'v2_start': repr(raw_start), 'v2_samples': '160000', 'v2_sample_rate': '16000'}
    assert 'playback_start' not in parse_span_blob_metadata(legacy)


def test_store_sync_audio_chunk_passes_playback_start_to_the_upload():
    """The store chain forwards the normalized start beside the raw chunk key."""
    from utils.sync.merge_audio import store_sync_audio_chunk

    uploaded: list[dict] = []

    def fake_upload(pcm, uid, conversation_id, timestamp, data_protection_level, playback_start=None):
        uploaded.append({'timestamp': timestamp, 'playback_start': playback_start, 'bytes': pcm})
        return 'chunks/u/c/1.0.opus'

    raw_start = datetime.now(timezone.utc).timestamp() + 171

    store_sync_audio_chunk(
        'u',
        'c',
        raw_start,
        b'wav-bytes',
        None,
        playback_start=raw_start - 171,
        decode_audio=lambda _b: b'\x00' * 3200,
        upload_audio=fake_upload,
    )

    assert uploaded == [{'timestamp': raw_start, 'playback_start': raw_start - 171, 'bytes': b'\x00' * 3200}]


@patch('utils.sync.legacy_segment_core.get_syncing_file_temporal_signed_url', return_value='url')
@patch('utils.sync.legacy_segment_core.prerecorded', return_value=(['word'], 'en'))
@patch('utils.sync.legacy_segment_core.postprocess_words')
@patch('utils.sync.legacy_segment_core.get_timestamp_from_path')
def test_skewed_private_cloud_chunk_persist_normalized_playback_start(
    mock_timestamp, mock_postprocess, _mock_prerecorded, _mock_signed_url
):
    """process_segment hands retained audio its server-clock playback basis."""
    from models.transcript_segment import TranscriptSegment

    from tests.unit.fixtures.strict_firestore_transaction import StrictFirestore
    from tests.unit.test_sync_cross_job_assignment import intake

    now_test = datetime.now(timezone.utc).timestamp()
    mock_timestamp.return_value = now_test + 171
    mock_postprocess.return_value = [
        TranscriptSegment(text='Skewed capture speech', start=0.0, end=10.0, is_user=False)
    ]
    stored: list[dict] = []

    def fake_store_intake_audio(*_args, **kwargs):
        stored.append(kwargs)

    response = {'new_memories': set(), 'updated_memories': set()}
    errors: list = []
    store = StrictFirestore()
    with patch('utils.sync.legacy_segment_core._store_intake_audio', side_effect=fake_store_intake_audio), patch(
        # The bridge finalize follows a real private-cloud conversation; the
        # store-chain kwargs under test are already captured by then.
        'utils.sync.legacy_segment_core.finish_sync_segment'
    ), patch(
        'utils.conversations.lifecycle.ingest_sync_conversation',
        side_effect=lambda uid, incoming, **kw: intake(store, incoming, **kw),
    ), patch(
        'utils.sync.legacy_segment_core.get_closest_conversation_to_timestamps', return_value=None
    ), patch(
        'utils.sync.legacy_segment_core.identify_speakers_for_segments'
    ), patch(
        'utils.sync.legacy_segment_core.conversations_db.get_manual_speaker_receipt', return_value={}
    ), patch(
        'utils.sync.legacy_segment_core.get_wav_duration', return_value=10
    ), patch(
        'utils.sync.legacy_segment_core._download_audio_bytes', return_value=b'wav'
    ):
        result = legacy_segment_core.process_segment(
            'seg_123.wav',
            'u',
            response,
            MagicMock(),
            errors,
            private_cloud_sync_enabled=True,
            capture_time_offset=181.0,
        )

    assert result and errors == []
    assert stored, 'retained audio must reach the store chain'
    assert stored[0]['playback_clock_offset'] == pytest.approx(181.0)
    # The raw +171 s stamp shifted by the request offset lands at the stored
    # pair's server-clock start (clamped to now at latest).
    assert stored[0]['playback_start'] == pytest.approx(now_test - 10, abs=1.0)
    assert stored[0]['playback_start'] <= datetime.now(timezone.utc).timestamp()


# --- trailing collision sequence (released apps: `<stem>_<ts>_u<n>.bin`) ---
#
# Prod 10-31 18Z..11-01 18Z: 4,374 of 12,531 invalid_capture_time refusals
# (~367 of 428 users) were `rejected_malformed`, and their claimed audio start
# sat days in the past: a sound clock, refused only because the name ends in
# `u<n>`. Same file, same refusal, on every retry.


@pytest.mark.parametrize(
    'name, expected',
    [
        ('audio_omi_opus_16000_1_fs160_1761955200_u3.bin', 'audio_omi_opus_16000_1_fs160_u3_1761955200.bin'),
        (
            'audio_omi_opus_16000_1_fs160_clkeab12cd_1761955200_u0.bin',
            'audio_omi_opus_16000_1_fs160_u0_clkeab12cd_1761955200.bin',
        ),
        ('audio_omi_opus_16000_1_fs160_1761955200.5_u12.bin', 'audio_omi_opus_16000_1_fs160_u12_1761955200.5.bin'),
        # Already canonical, ordinary, or not a collision tail: untouched.
        ('audio_omi_opus_16000_1_fs160_u3_1761955200.bin', 'audio_omi_opus_16000_1_fs160_u3_1761955200.bin'),
        ('audio_omi_opus_16000_1_fs160_1761955200.bin', 'audio_omi_opus_16000_1_fs160_1761955200.bin'),
        ('audio_omi_opus_16000_1_fs160_not-a-number.bin', 'audio_omi_opus_16000_1_fs160_not-a-number.bin'),
        ('audio_omi_opus_16000_1_fs160_1761955200_ux.bin', 'audio_omi_opus_16000_1_fs160_1761955200_ux.bin'),
        ('', ''),
    ],
)
def test_canonical_name_moves_trailing_collision_sequence_before_capture_time(name, expected):
    assert canonical_sync_upload_filenames([name]) == [expected]


def test_canonical_name_keeps_capture_time_and_clock_run():
    original = 'audio_omi_opus_16000_1_fs160_clkeab12cd_1761955200_u3.bin'
    [canonical] = canonical_sync_upload_filenames([original])

    assert get_timestamp_from_path(canonical) == 1761955200
    assert clock_run_from_path(canonical) == 'ab12cd'
    with pytest.raises(ValueError):
        get_timestamp_from_path(original)


def test_canonical_names_never_collapse_two_uploads_into_one_staged_file():
    names = ['audio_omi_opus_16000_1_fs160_u3_1761955200.bin', 'audio_omi_opus_16000_1_fs160_1761955200_u3.bin']

    assert canonical_sync_upload_filenames(names) == names
