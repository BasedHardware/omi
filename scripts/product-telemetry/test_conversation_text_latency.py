from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

SCRIPT = Path(__file__).with_name("conversation_text_latency.py")
SPEC = importlib.util.spec_from_file_location("conversation_text_latency", SCRIPT)
assert SPEC and SPEC.loader
latency = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = latency
SPEC.loader.exec_module(latency)

Piece, Conversation = latency.Piece, latency.Conversation
START, END = 1_000.0, 1_600.0  # a ten-minute conversation
TALK = Conversation("account", "conversation", START, END, ("rec-1",))


def piece(unit, captured_until, *, wait=20.0, queue=10.0, order=5.0, write=5.0, written=True, **extra):
    admitted = captured_until + wait
    ready = admitted + queue
    committed = ready + order
    values = dict(
        unit_id=unit,
        captured_from=extra.pop("captured_from", captured_until - 15),
        captured_until=captured_until,
        admitted_at=admitted,
        ready_at=ready,
        committed_at=committed if written else None,
        written_at=committed + write if written else None,
        recordings=("rec-1",) if written else (),
    )
    values.update(extra)
    return Piece(**values)


def outcome(*pieces, read_at=END + 86_400):
    ordered = sorted(pieces, key=lambda item: item.admitted_at)
    return latency.classify(TALK, ordered, read_at=read_at)


def test_time_buckets_follow_the_reported_edges():
    assert [latency.time_bucket(value) for value in (0, 300, 301, 1800, 1801, 7200, 7201, None)] == [
        "le_5m",
        "le_5m",
        "5_30m",
        "5_30m",
        "30m_2h",
        "30m_2h",
        "gt_2h",
        "not_complete",
    ]


def test_all_text_within_five_minutes_is_on_time_and_fresh():
    result = outcome(piece("a", START + 300), piece("b", END))
    assert (result.audio, result.bucket, result.side, result.pieces) == ("fresh", "le_5m", "", 2)


def test_last_piece_stuck_behind_recent_audio_is_a_device_miss_from_the_upload_queue():
    late = piece("b", END, wait=420)
    # Other recent audio of the same account kept going up while the last piece waited.
    other = Piece("x", END + 80, END + 95, END + 200, written_at=END + 230, recordings=("rec-2",))
    result = outcome(piece("a", START + 300), late, other)
    assert (result.audio, result.bucket, result.side) == ("fresh", "5_30m", "device")
    assert (result.device_cause, result.server_cause) == ("upload_queue", "")


def test_old_backlog_going_up_first_is_named():
    late = piece("b", END, wait=900)
    backlog = Piece("x", END - 50_000, END - 49_985, END + 300, written_at=END + 330, recordings=("rec-0",))
    result = outcome(piece("a", START + 300), late, backlog)
    assert (result.audio, result.side, result.device_cause) == ("old", "device", "older_audio_first")


def test_a_phone_that_delivered_nothing_is_silent():
    result = outcome(piece("a", START + 300), piece("b", END, wait=2_000))
    assert (result.bucket, result.side, result.device_cause) == ("30m_2h", "device", "phone_silent")


def test_refused_piece_keeps_the_conversation_incomplete_on_the_server():
    refused = Piece("r", END - 15, END, END + 20, refusal="unsupported_language")
    result = outcome(piece("a", START + 300), refused)
    assert (result.bucket, result.side, result.server_cause) == (
        "not_complete",
        "server",
        "refused_unsupported_language",
    )


def test_a_language_refusal_is_named_before_other_refusals():
    result = outcome(
        piece("a", START + 300),
        Piece("e", START + 100, START + 115, START + 130, refusal="word_clock"),
        Piece("r", END - 15, END, END + 20, refusal="unsupported_language"),
    )
    assert result.server_cause == "refused_unsupported_language"


def test_a_piece_the_recogniser_found_empty_is_not_missing_text():
    row = {"capture_at": 100.0, "enqueued_at": 140.0, "state": "quarantined", "worker_failure": {"reason": "empty_asr"}}
    assert latency.piece_from_row("unit", row) is None


def test_piece_still_in_the_pipeline_counts_as_waiting():
    waiting = Piece("w", END - 15, END, END + 20, open=True)
    result = outcome(piece("a", START + 300), waiting, read_at=END + 900)
    assert (result.bucket, result.side, result.server_cause) == ("not_complete", "server", "waiting_for_recognition")


def test_a_later_stretch_of_the_same_recording_is_another_conversation():
    later = piece("later", END + 3_600, written=True)  # same recording, captured an hour after this conversation
    result = outcome(piece("a", START + 300), piece("b", END), later)
    assert (result.bucket, result.pieces) == ("le_5m", 2)


def test_silent_piece_without_a_recording_belongs_to_no_conversation():
    silent = Piece("s", END - 15, END, END + 20, ready_at=END + 30)
    assert outcome(piece("a", START + 300), piece("b", END), silent).pieces == 2


def test_server_causes_name_the_longest_stage():
    def cause(**stage):
        return outcome(piece("a", START + 300), piece("b", END, **stage)).server_cause

    assert cause(queue=900, queue_class="recent") == "slow_queue_new_audio"
    assert cause(queue=900, queue_class="fresh", promoted=True) == "fresh_queue_slow"
    assert cause(queue=900, route="provider") == "outside_service_slow"
    assert cause(order=900) == "waited_for_earlier_piece"
    assert cause(write=900) == "write_into_conversation"


def test_late_audio_in_the_slow_queue_is_both_sides():
    result = outcome(piece("a", START + 300), piece("b", END, wait=1_200, queue=1_500, queue_class="recent"))
    assert (result.audio, result.side) == ("old", "both")
    assert (result.device_cause, result.server_cause) == ("phone_silent", "slow_queue_late_audio")


def test_two_shorter_waits_are_charged_to_the_longer_one():
    result = outcome(piece("a", START + 300), piece("b", END, wait=200, queue=150))
    assert (result.bucket, result.side) == ("5_30m", "device")


def test_conversation_without_any_piece_is_reported_as_unknown():
    result = latency.classify(TALK, [], read_at=END + 10)
    assert (result.audio, result.bucket, result.side) == ("unknown", "unknown", "unknown")


def test_streamed_conversation_is_timed_by_its_own_stamp():
    def streamed(landed_after):
        talk = Conversation("account", "conversation", START, END, ("rec-1",), END + landed_after)
        return latency.classify(talk, [], read_at=END + 86_400)

    assert (streamed(-30).audio, streamed(-30).bucket, streamed(-30).side) == ("no_batch_audio", "le_5m", "")
    late = streamed(900)
    assert (late.bucket, late.side, late.server_cause) == ("5_30m", "unknown", "streamed_text_late")


def test_aggregate_counts_every_conversation_once_per_segment_and_audio_age():
    other = Conversation("other", "c2", START, END + 3_600, ("rec-9",))
    rows = latency.aggregate(
        [
            (TALK, latency.Outcome(audio="fresh", bucket="le_5m", pieces=2)),
            (other, latency.Outcome(audio="old", bucket="5_30m", side="device", device_cause="upload_queue", pieces=1)),
        ],
        bucket="day",
        segments={"cohort": frozenset({"other"})},
    )
    by_key = {(row["segment"], row["audio"]): row for row in rows}
    assert by_key[("all", "all")]["conversations"] == 2
    assert by_key[("all", "fresh")]["time"] == {"le_5m": 1}
    assert by_key[("cohort", "all")]["conversations"] == 1
    assert by_key[("cohort", "old")]["device_causes"] == {"upload_queue": 1}
    assert ("cohort", "fresh") not in by_key


def test_hour_and_shifted_day_windows():
    moment = latency.parse_time("2026-12-03T01:30:00Z")
    assert latency.window_start(moment, bucket="hour") == "2026-12-03T01:00Z"
    assert latency.window_start(moment, bucket="day") == "2026-12-03"
    assert latency.window_start(moment, bucket="day", day_offset_hours=2) == "2026-12-02"
    assert latency.window_start(moment, bucket="total") == "total"


def test_parse_time_accepts_firestore_timestamps_and_numbers():
    assert latency.parse_time("2026-12-03T01:30:00.123456789Z") == latency.parse_time("2026-12-03T01:30:00.123456Z")
    assert latency.parse_time(12.5) == 12.5
    assert latency.parse_time(True) is None and latency.parse_time("soon") is None


def test_rows_from_firestore_become_pieces():
    row = {
        "capture_at": 100.0,
        "duration_seconds": 15.0,
        "enqueued_at": 140.0,
        "state": "quarantined",
        "priority": 0,
        "admitted_priority": 1,
        "worker_failure": {"reason": "unsupported_language"},
        "policy": {"stt_route": "parakeet"},
    }
    built = latency.piece_from_row("unit", row)
    assert (built.captured_until, built.arrival_lag, built.refusal, built.promoted, built.route, built.open) == (
        115.0,
        25.0,
        "unsupported_language",
        True,
        "parakeet",
        False,
    )
    assert latency.piece_from_row("parked", {**row, "state": "allowance_held"}) is None
    written = latency.with_text_times(
        latency.piece_from_row("unit", {**row, "state": "committed"}),
        {"committed_at": 150.0, "projection": {"persisted_at": 160.0, "conversation_id": "rec-1"}},
    )
    assert (written.written_at, written.recordings) == (160.0, ("rec-1",))


def test_listed_conversation_rule():
    row = {"v3_derived": True, "home_list_visible": True, "status": "completed", "kind": "conversation"}
    assert latency.listed_conversation(row)
    for change in (
        {"manual_end": True},
        {"home_list_visible": False},
        {"kind": "media"},
        {"status": "in_progress"},
        {"discarded": True},
    ):
        assert not latency.listed_conversation({**row, **change})


def test_hogql_carries_the_shares_as_a_literal_table():
    rows = latency.aggregate([(TALK, latency.Outcome(audio="fresh", bucket="le_5m", pieces=2))], bucket="day")
    query = latency.render_hogql(rows)
    assert query.startswith("SELECT tupleElement(t, 1) AS window")
    assert "('1970-01-01', 'all', 'fresh', 'time', 'le_5m', 100.0, 1)" in query
    assert "('1970-01-01', 'all', 'all', 'time', 'gt_2h', 0.0, 1)" in query


def live_copy(unit, *, admitted, written=None, captured_until=END + 600):
    """One long recording of the live session that covers the whole conversation and runs on after it."""
    return Piece(
        unit,
        START - 60,
        captured_until,
        admitted,
        ready_at=None if written is None else written - 10,
        committed_at=None if written is None else written - 5,
        written_at=written,
        recordings=("rec-1",),
        live_session=True,
    )


def test_second_copy_that_lands_later_does_not_delay_the_conversation():
    late_copy = live_copy("live", admitted=END + 700, written=END + 3_600)
    result = outcome(piece("a", START + 300), piece("b", END), late_copy)
    assert (result.audio, result.bucket, result.side) == ("fresh", "le_5m", "")


def test_live_copy_that_lands_first_completes_the_conversation():
    slow_file = piece("b", END, queue=5_000, queue_class="recent")
    result = outcome(
        piece("a", START + 300),
        slow_file,
        live_copy("live", admitted=END + 30, written=END + 90, captured_until=END + 20),
    )
    assert (result.bucket, result.side) == ("le_5m", "")


def test_refused_phone_file_covered_by_the_other_copy_is_not_missing():
    refused = Piece("r", END - 15, END, END + 20, refusal="unsupported_language")
    copy = live_copy("live", admitted=END + 30, written=END + 120, captured_until=END + 20)
    assert outcome(piece("a", START + 300), refused, copy).bucket == "le_5m"


def test_conversation_that_came_only_through_a_live_session_waits_for_its_recording():
    result = outcome(live_copy("live", admitted=END + 900, written=END + 960))
    assert (result.bucket, result.side, result.device_cause) == ("5_30m", "device", "live_recording_closed_late")


def test_phone_file_that_kept_recording_after_the_last_speech_is_named():
    result = outcome(piece("a", START + 300), piece("b", END + 400, captured_from=END - 10))
    assert (result.side, result.device_cause) == ("device", "piece_closed_late")


def test_pieces_are_taken_by_capture_time_when_no_recording_matches():
    renamed = piece("a", END, recordings=("merged-away",))
    assert outcome(renamed).pieces == 1
    assert latency.classify(TALK, [piece("s", END, recordings=())], read_at=END + 10).bucket == "unknown"


def test_first_cover_ignores_a_copy_that_adds_nothing():
    first, second = piece("a", END), live_copy("live", admitted=END + 700, written=END + 900)
    spans = {"a": (END - 15, END), "live": (START, END)}
    moment, closing, contributors = latency.first_cover(
        [(first.admitted_at, first), (second.admitted_at, second)], spans, [(END - 15, END)], 3.0
    )
    assert (moment, closing.unit_id, [item.unit_id for item in contributors]) == (first.admitted_at, "a", ["a"])
