#!/usr/bin/env python3
"""Read-only report: how long after the last speech a conversation had all its text.

For every conversation that Home lists and that ended by itself, the report
answers three questions from rows the pipeline already stores:

* **When was the text complete?** The latest "text written" time of the
  conversation's batch pieces, measured from the conversation's last speech,
  put into ``<= 5 min``, ``5-30 min``, ``30 min-2 h``, ``> 2 h`` or
  ``not complete`` (a piece still has no text when the report is read).
* **Was the audio fresh or old?** Fresh means every piece reached the server
  within ten minutes of the end of its capture; old means at least one piece
  arrived later.
* **Why did it miss five minutes?** The device side (the last piece reached
  the server late) or the server side (text took long after that), each with
  a named cause.

It reads times, states and ids only: no transcript text, titles or audio.
It never writes to Firestore, PostHog or feature flags, and it prints
aggregates only (no account ids).

Example::

    conversation_text_latency.py report --project my-project \
        --since 2026-12-02T00:00:00Z --until 2026-12-03T00:00:00Z --bucket hour \
        --accounts cohort=cohort-ids.txt --output report.json --hogql report.hogql

Authentication: a bearer token from ``FIRESTORE_ACCESS_TOKEN``, or the output
of ``gcloud auth print-access-token`` (``--gcloud-configuration`` selects a
named gcloud configuration).
"""

from __future__ import annotations

import argparse
import bisect
import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.request
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Iterable, Mapping, Sequence

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from backend.database.firestore_target import resolve_database_id  # noqa: E402

TARGET_SECONDS = 300.0
FRESH_ARRIVAL_SECONDS = 600.0
# A conversation cannot span more than the pipeline's window cap, so its row
# was created at most this long before its last speech.
MAX_CONVERSATION_SECONDS = 3 * 3600 + 600
TIME_BUCKETS = ("le_5m", "5_30m", "30m_2h", "gt_2h", "not_complete")
AUDIO_AGES = ("fresh", "old", "no_batch_audio", "all")
MEDIA_KINDS = ("media", "background")
REFUSED_STATE = "quarantined"
# The recogniser found no words in the piece: nothing is missing from the conversation.
NO_SPEECH_REFUSALS = ("empty_asr",)
QUEUE_CLASSES = {0: "fresh", 1: "recent", 2: "deep"}


@dataclass(frozen=True)
class Piece:
    """One batch unit of audio: where it spent its time."""

    unit_id: str
    captured_from: float
    captured_until: float
    admitted_at: float
    ready_at: float | None = None
    committed_at: float | None = None
    written_at: float | None = None
    recordings: tuple[str, ...] = ()
    refusal: str | None = None
    open: bool = False  # still in the pipeline: neither written, found silent, nor refused
    live_session: bool = False  # one long recording of a live session, not a phone file
    queue_class: str = ""
    promoted: bool = False
    route: str = ""

    @property
    def arrival_lag(self) -> float:
        return max(0.0, self.admitted_at - self.captured_until)


@dataclass(frozen=True)
class Conversation:
    account: str
    conversation_id: str
    started_at: float
    finished_at: float
    recordings: tuple[str, ...]
    text_landed_at: float | None = None  # the row's own "speech last landed" stamp
    document_created_at: float | None = None


@dataclass(frozen=True)
class Outcome:
    audio: str  # fresh | old | no_batch_audio | unknown
    bucket: str  # one of TIME_BUCKETS, or "unknown"
    side: str = ""  # "" when on time; device | server | both | unknown
    device_cause: str = ""
    server_cause: str = ""
    pieces: int = 0


def time_bucket(seconds: float | None) -> str:
    if seconds is None:
        return "not_complete"
    if seconds <= TARGET_SECONDS:
        return "le_5m"
    if seconds <= 1800:
        return "5_30m"
    if seconds <= 7200:
        return "30m_2h"
    return "gt_2h"


def conversation_pieces(conversation: Conversation, account_pieces: Sequence[Piece]) -> list[Piece]:
    """Pieces captured inside the conversation that belong to it.

    One recording can feed several conversations, so a piece counts only when
    it was captured between the conversation's first and last speech and
    either was written into one of its recordings, or has no recording yet
    because it was refused or is still in the pipeline. A piece that finished
    without a recording held no speech and belongs to no conversation. When no
    piece names one of the conversation's recordings (a recording merged into
    another keeps its old id on the piece), every speech piece captured inside
    the conversation is taken instead.
    """
    recordings = set(conversation.recordings)
    inside = [piece for piece in account_pieces if captured_within(piece, conversation)]
    textless = [piece for piece in inside if (piece.refusal or piece.open) and not piece.recordings]
    linked = [piece for piece in inside if recordings.intersection(piece.recordings)]
    if not linked:
        linked = [piece for piece in inside if piece.recordings]
    return linked + textless if linked else []


def captured_within(piece: Piece, conversation: Conversation) -> bool:
    return piece.captured_from < conversation.finished_at + 2 and piece.captured_until > conversation.started_at - 2


Span = tuple[float, float]


def _merge(spans: Iterable[Span]) -> list[Span]:
    merged: list[Span] = []
    for start, end in sorted(spans):
        if merged and start <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], end))
        else:
            merged.append((start, end))
    return merged


def _uncovered(target: Sequence[Span], covered: Sequence[Span]) -> float:
    """Seconds of ``target`` that ``covered`` leaves open (both merged)."""
    missing = 0.0
    for start, end in target:
        cursor = start
        for covered_start, covered_end in covered:
            if covered_end <= cursor or covered_start >= end:
                continue
            missing += max(0.0, covered_start - cursor)
            cursor = max(cursor, covered_end)
        missing += max(0.0, end - cursor)
    return missing


def first_cover(
    timed: Sequence[tuple[float, Piece]], spans: Mapping[str, Span], target: Sequence[Span], tolerance: float
) -> tuple[float | None, Piece | None, list[Piece]]:
    """The instant the pieces, taken in time order, first cover ``target``.

    Returns that instant, the piece that closed the last gap, and the pieces
    that added coverage on the way (a later copy of covered audio adds none).
    """
    covered: list[Span] = []
    contributors: list[Piece] = []
    open_before = _uncovered(target, covered)
    for moment, piece in sorted(timed, key=lambda item: item[0]):
        covered = _merge([*covered, spans[piece.unit_id]])
        open_after = _uncovered(target, covered)
        if open_before - open_after > 0.5:
            contributors.append(piece)
        open_before = open_after
        if open_after <= tolerance:
            return moment, piece, contributors
    return None, None, contributors


def upload_cause(piece: Piece, account_pieces_by_admission: Sequence[Piece], admissions: Sequence[float]) -> str:
    """What the phone delivered while ``piece`` waited on it.

    ``upload_queue``: only other recent audio went up, so the queue was behind.
    ``older_audio_first``: audio more than ten minutes old went up first.
    ``phone_silent``: nothing went up at all.
    """
    start = bisect.bisect_right(admissions, piece.captured_until + 1)
    end = bisect.bisect_left(admissions, piece.admitted_at - 3)
    others = account_pieces_by_admission[start:end]
    if not others:
        return "phone_silent"
    if any(other.arrival_lag >= FRESH_ARRIVAL_SECONDS for other in others):
        return "older_audio_first"
    return "upload_queue"


def device_cause(
    piece: Piece, conversation: Conversation, account_pieces_by_admission: Sequence[Piece], admissions: Sequence[float]
) -> str:
    """Why the piece that completed the audio reached the server when it did."""
    if piece.live_session:
        return "live_recording_closed_late"  # a live-session recording is sent only once it is sealed
    still_recording = piece.captured_until - conversation.finished_at
    if still_recording > 60 and still_recording >= piece.arrival_lag:
        return "piece_closed_late"  # the phone file kept recording long after the last speech
    return upload_cause(piece, account_pieces_by_admission, admissions)


def _refusal_rank(piece: Piece) -> tuple[int, str]:
    # Name the language refusal first: it is the one that loses whole stretches of speech.
    return (0 if piece.refusal == "unsupported_language" else 1, piece.refusal or "")


def missing_text_cause(pieces: Sequence[Piece]) -> str:
    """Why speech of the conversation still has no text."""
    missing = [piece for piece in pieces if piece.written_at is None]
    refused = sorted((piece for piece in missing if piece.refusal), key=_refusal_rank)
    if refused:
        return f"refused_{refused[0].refusal}"
    if any(piece.ready_at is None for piece in missing):
        return "waiting_for_recognition"
    return "text_not_written"


def slow_stage_cause(piece: Piece) -> str:
    """The longest server stage of the piece that completed the text."""
    ready = piece.ready_at if piece.ready_at is not None else piece.committed_at or piece.written_at
    committed = piece.committed_at if piece.committed_at is not None else piece.written_at
    parts = {
        "queue": max(0.0, (ready or 0.0) - piece.admitted_at),
        "order": max(0.0, (committed or 0.0) - (ready or 0.0)),
        "write": max(0.0, (piece.written_at or 0.0) - (committed or 0.0)),
    }
    largest = max(parts, key=lambda name: parts[name])
    if largest == "order":
        return "waited_for_earlier_piece"
    if largest == "write":
        return "write_into_conversation"
    if piece.route == "provider":
        return "outside_service_slow"
    if piece.arrival_lag >= FRESH_ARRIVAL_SECONDS:
        return "slow_queue_late_audio"
    if piece.queue_class == "fresh" or piece.promoted:
        return "fresh_queue_slow"
    return "slow_queue_new_audio"


def without_batch_audio(conversation: Conversation) -> Outcome:
    """A conversation whose text did not come through batch pieces (it was transcribed while streaming).

    Only the row's own stamp says when its speech last landed, and nothing says
    when the audio reached the server, so a miss here has no named side.
    """
    if conversation.text_landed_at is None:
        return Outcome(audio="unknown", bucket="unknown", side="unknown", server_cause="no_piece_found")
    bucket = time_bucket(max(0.0, conversation.text_landed_at - conversation.finished_at))
    if bucket == "le_5m":
        return Outcome(audio="no_batch_audio", bucket=bucket)
    return Outcome(audio="no_batch_audio", bucket=bucket, side="unknown", server_cause="streamed_text_late")


def speech_coverage(conversation: Conversation, pieces: Sequence[Piece]) -> tuple[dict[str, Span], list[Span], float]:
    """Capture spans, target speech intervals and allowed uncovered seconds for a matched conversation."""
    low, high = conversation.started_at - 2, conversation.finished_at + 2
    spans = {piece.unit_id: (max(piece.captured_from, low), min(piece.captured_until, high)) for piece in pieces}
    phone_files = [piece for piece in pieces if not piece.live_session]
    target = _merge(spans[piece.unit_id] for piece in (phone_files or pieces))
    tolerance = max(3.0, 0.02 * sum(end - start for start, end in target))
    return spans, target, tolerance


def classify(conversation: Conversation, account_pieces_by_admission: Sequence[Piece], *, read_at: float) -> Outcome:
    """Time bucket, audio age and cause for one conversation.

    The same audio often reaches the server twice: as short phone files and as
    one long live-session recording. The conversation's audio is "all there",
    and its text "complete", at the first instant its speech is covered by
    either copy, so a second copy that lands later changes nothing. The speech
    to cover is the span of the phone-file pieces (a piece with no speech has
    no recording and is left out); a conversation that came only through a
    live session uses that recording's span.
    """
    pieces = conversation_pieces(conversation, account_pieces_by_admission)
    if not pieces:
        return without_batch_audio(conversation)
    spans, target, tolerance = speech_coverage(conversation, pieces)

    arrived_at, last_needed, contributors = first_cover(
        [(piece.admitted_at, piece) for piece in pieces], spans, target, tolerance
    )
    last_needed = last_needed or max(pieces, key=lambda piece: piece.admitted_at)
    arrived_at = arrived_at if arrived_at is not None else last_needed.admitted_at
    audio = "old" if any(piece.arrival_lag >= FRESH_ARRIVAL_SECONDS for piece in contributors or pieces) else "fresh"
    device_wait = max(0.0, arrived_at - conversation.finished_at)

    written = [(piece.written_at, piece) for piece in pieces if piece.written_at is not None]
    complete_at, completing, _ = first_cover(written, spans, target, tolerance)
    complete = None if complete_at is None else max(0.0, complete_at - conversation.finished_at)
    bucket = time_bucket(complete)
    if bucket == "le_5m":
        return Outcome(audio=audio, bucket=bucket, pieces=len(pieces))
    waited = complete if complete is not None else max(0.0, read_at - conversation.finished_at)
    server_wait = max(0.0, waited - device_wait)
    device_late, server_late = device_wait > TARGET_SECONDS, server_wait > TARGET_SECONDS
    if complete is None and not device_late:
        server_late = True  # all the audio is on the server and part of it still has no text
    if device_late and server_late:
        side = "both"
    elif device_late:
        side = "device"
    elif server_late:
        side = "server"
    else:  # two shorter waits added up: name the longer one
        side = "device" if device_wait >= server_wait else "server"
    admissions = [piece.admitted_at for piece in account_pieces_by_admission]
    return Outcome(
        audio=audio,
        bucket=bucket,
        side=side,
        device_cause=(
            device_cause(last_needed, conversation, account_pieces_by_admission, admissions) if side != "server" else ""
        ),
        server_cause=(
            "" if side == "device" else slow_stage_cause(completing) if completing else missing_text_cause(pieces)
        ),
        pieces=len(pieces),
    )


def window_start(finished_at: float, *, bucket: str, day_offset_hours: int = 0) -> str:
    moment = datetime.fromtimestamp(finished_at, timezone.utc)
    if bucket == "total":
        return "total"
    if bucket == "hour":
        return moment.strftime("%Y-%m-%dT%H:00Z")
    shifted = moment - timedelta(hours=day_offset_hours)
    return shifted.strftime("%Y-%m-%d")


def aggregate(
    outcomes: Iterable[tuple[Conversation, Outcome]],
    *,
    bucket: str,
    segments: Mapping[str, frozenset[str]] | None = None,
    day_offset_hours: int = 0,
) -> list[dict[str, Any]]:
    """Rows of counts per window, segment and audio age (fresh, old, all)."""
    cells: dict[tuple[str, str, str], dict[str, Counter]] = defaultdict(
        lambda: {"buckets": Counter(), "sides": Counter(), "device": Counter(), "server": Counter()}
    )
    for conversation, outcome in outcomes:
        window = window_start(conversation.finished_at, bucket=bucket, day_offset_hours=day_offset_hours)
        names = ["all"] + [name for name, accounts in (segments or {}).items() if conversation.account in accounts]
        for name in names:
            for audio in (outcome.audio, "all"):
                cell = cells[(window, name, audio)]
                cell["buckets"][outcome.bucket] += 1
                if outcome.side:
                    cell["sides"][outcome.side] += 1
                if outcome.device_cause:
                    cell["device"][outcome.device_cause] += 1
                if outcome.server_cause:
                    cell["server"][outcome.server_cause] += 1
    rows = []
    for (window, segment, audio), cell in sorted(cells.items()):
        rows.append(
            {
                "window": window,
                "segment": segment,
                "audio": audio,
                "conversations": sum(cell["buckets"].values()),
                "time": dict(sorted(cell["buckets"].items())),
                "missed_by_side": dict(sorted(cell["sides"].items())),
                "device_causes": dict(sorted(cell["device"].items())),
                "server_causes": dict(sorted(cell["server"].items())),
            }
        )
    return rows


def _share(count: int, total: int) -> float:
    return round(100.0 * count / total, 1) if total else 0.0


def long_rows(rows: Sequence[Mapping[str, Any]]) -> list[tuple[str, str, str, str, str, float, int]]:
    """One line per measure: (window, segment, audio, group, measure, percent, conversations)."""
    out = []
    for row in rows:
        total = int(row["conversations"])
        key = (str(row["window"]), str(row["segment"]), str(row["audio"]))
        for name in TIME_BUCKETS + ("unknown",):
            if name in row["time"] or name in TIME_BUCKETS:
                out.append((*key, "time", name, _share(row["time"].get(name, 0), total), total))
        for group, field in (
            ("missed_by_side", "missed_by_side"),
            ("device_cause", "device_causes"),
            ("server_cause", "server_causes"),
        ):
            for name, count in row[field].items():
                out.append((*key, group, name, _share(count, total), total))
    return out


def render_hogql(rows: Sequence[Mapping[str, Any]]) -> str:
    """A HogQL query over a literal table, for a PostHog SQL insight.

    The numbers are computed here, not in PostHog: the query only carries them.
    """
    values = ", ".join(
        "('{}', '{}', '{}', '{}', '{}', {}, {})".format(*(str(part).replace("'", "") for part in line))
        for line in long_rows(rows)
    )
    return (
        "SELECT tupleElement(t, 1) AS window, tupleElement(t, 2) AS segment, tupleElement(t, 3) AS audio, "
        "tupleElement(t, 4) AS measure_group, tupleElement(t, 5) AS measure, tupleElement(t, 6) AS percent, "
        "tupleElement(t, 7) AS conversations "
        f"FROM (SELECT arrayJoin([{values}]) AS t) ORDER BY window, segment, audio, measure_group, measure"
    )


def render_text(rows: Sequence[Mapping[str, Any]]) -> str:
    lines = []
    for row in rows:
        total = int(row["conversations"])
        times = "  ".join(f"{name} {_share(row['time'].get(name, 0), total):5.1f}%" for name in TIME_BUCKETS)
        lines.append(f"{row['window']}  {row['segment']:<10} {row['audio']:<7} n={total:<6} {times}")
        for title, field in (("missed by", "missed_by_side"), ("device", "device_causes"), ("server", "server_causes")):
            if row[field]:
                parts = "  ".join(
                    f"{name} {_share(count, total):.1f}%"
                    for name, count in sorted(row[field].items(), key=lambda item: -item[1])
                )
                lines.append(f"      {title}: {parts}")
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Firestore (REST, read-only)
# ---------------------------------------------------------------------------


def parse_time(value: Any) -> float | None:
    """Seconds since the epoch from a Firestore number or timestamp string."""
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    if not isinstance(value, str) or not value:
        return None
    text = value.strip().replace("Z", "+00:00")
    head, sep, tail = text.partition(".")
    if sep:  # trim nanoseconds to microseconds for older Pythons
        zone = tail.lstrip("0123456789")
        digits = tail[: len(tail) - len(zone)]
        text = f"{head}.{digits[:6]}{zone}"
    try:
        moment = datetime.fromisoformat(text)
    except ValueError:
        return None
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    return moment.timestamp()


def decode_value(value: Mapping[str, Any]) -> Any:
    kind, inner = next(iter(value.items()))
    if kind == "mapValue":
        return {name: decode_value(item) for name, item in inner.get("fields", {}).items()}
    if kind == "arrayValue":
        return [decode_value(item) for item in inner.get("values", [])]
    if kind == "integerValue":
        return int(inner)
    if kind == "nullValue":
        return None
    return inner


class Firestore:
    """The three read calls the report needs."""

    def __init__(self, project: str, token: Callable[[], str], *, database: str | None = None):
        database = resolve_database_id(project, database)
        self.base = f"https://firestore.googleapis.com/v1/projects/{project}/databases/{database}/documents"
        self.names = f"projects/{project}/databases/{database}/documents"
        self._token = token
        self.reads = 0

    def _post(self, url: str, body: Mapping[str, Any]) -> Any:
        last_error = "unknown"
        for attempt in range(5):
            request = urllib.request.Request(
                url,
                data=json.dumps(body).encode(),
                headers={"Authorization": f"Bearer {self._token()}", "Content-Type": "application/json"},
            )
            try:
                with urllib.request.urlopen(request, timeout=120) as response:
                    return json.load(response)
            except urllib.error.HTTPError as error:
                last_error = f"{error.code} {error.read().decode(errors='replace')[:300]}"
                expire = getattr(self._token, "expire", None)
                if error.code == 401 and attempt == 0 and expire:
                    # gcloud hands out its cached token, which can run out before our own cache does.
                    expire()
                    continue
                if error.code not in (429, 500, 503):
                    break
            except (urllib.error.URLError, TimeoutError) as error:
                last_error = str(error)[:300]
            time.sleep(2 * (attempt + 1))
        raise RuntimeError(f"Firestore read failed: {last_error}")

    def query(self, structured_query: Mapping[str, Any], *, parent: str = "") -> list[dict[str, Any]]:
        rows = []
        for item in self._post(f"{self.base}{parent}:runQuery", {"structuredQuery": structured_query}):
            if "error" in item:
                raise RuntimeError(f"Firestore query failed: {json.dumps(item['error'])[:300]}")
            document = item.get("document")
            if document:
                row = {name: decode_value(value) for name, value in document.get("fields", {}).items()}
                row["_path"] = document["name"].split("/documents/", 1)[1]
                rows.append(row)
        self.reads += max(1, len(rows))
        return rows

    def batch_get(self, collection: str, ids: Sequence[str], fields: Sequence[str]) -> dict[str, dict[str, Any]]:
        found = {}
        body = {
            "documents": [f"{self.names}/{collection}/{doc_id}" for doc_id in ids],
            "mask": {"fieldPaths": list(fields)},
        }
        for item in self._post(f"{self.base}:batchGet", body):
            document = item.get("found")
            if document:
                found[document["name"].rsplit("/", 1)[1]] = {
                    name: decode_value(value) for name, value in document.get("fields", {}).items()
                }
        self.reads += len(ids)
        return found


def _field_filter(field: str, op: str, value: Mapping[str, Any]) -> dict[str, Any]:
    return {"fieldFilter": {"field": {"fieldPath": field}, "op": op, "value": value}}


def _all_of(*filters: Mapping[str, Any]) -> dict[str, Any]:
    return {"compositeFilter": {"op": "AND", "filters": list(filters)}}


def _iso(moment: float) -> str:
    return datetime.fromtimestamp(moment, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


CONVERSATION_FIELDS = (
    "started_at",
    "finished_at",
    "status",
    "v3_derived",
    "home_list_visible",
    "kind",
    "manual_end",
    "discarded",
    "deleted",
    "v3_recording_ids",
    "v3_speech_landed_at",
)
PIECE_FIELDS = (
    "capture_at",
    "duration_seconds",
    "enqueued_at",
    "ready_at",
    "state",
    "conversation_ids",
    "priority",
    "admitted_priority",
    "worker_failure.reason",
    "record_origin",
    "stt_route.stt_route",
    "policy.stt_route",
)
RESULT_FIELDS = ("committed_at", "projection.persisted_at", "projection.conversation_id")
PAGE = 4000


def listed_conversation(row: Mapping[str, Any]) -> bool:
    """A real conversation that Home lists and that ended by itself."""
    return bool(
        row.get("v3_derived")
        and row.get("home_list_visible")
        and row.get("manual_end") is not True
        and not row.get("discarded")
        and not row.get("deleted")
        and row.get("status") != "in_progress"
        and row.get("kind") not in MEDIA_KINDS
    )


def read_conversations(store: Firestore, since: float, until: float, *, workers: int = 12) -> list[Conversation]:
    """Listed conversations whose last speech is in ``[since, until)``, every account."""

    def fetch(lo: float, hi: float) -> list[dict[str, Any]]:
        field = {"fieldPath": "created_at"}
        rows = store.query(
            {
                "from": [{"collectionId": "conversations", "allDescendants": True}],
                "where": _all_of(
                    _field_filter("created_at", "GREATER_THAN_OR_EQUAL", {"timestampValue": _iso(lo)}),
                    _field_filter("created_at", "LESS_THAN", {"timestampValue": _iso(hi)}),
                ),
                # The collection-group index is (created_at, id); the order makes the query use it.
                "orderBy": [
                    {"field": field, "direction": "ASCENDING"},
                    {"field": {"fieldPath": "id"}, "direction": "ASCENDING"},
                ],
                "select": {"fields": [{"fieldPath": name} for name in CONVERSATION_FIELDS]},
                "limit": PAGE,
            }
        )
        if len(rows) >= PAGE and hi - lo > 20:
            middle = lo + (hi - lo) / 2
            return fetch(lo, middle) + fetch(middle, hi)
        return rows

    start = since - MAX_CONVERSATION_SECONDS
    slices = [(lo, min(lo + 600, until)) for lo in _steps(start, until, 600)]
    conversations = []
    with ThreadPoolExecutor(workers) as pool:
        for rows in pool.map(lambda bounds: fetch(*bounds), slices):
            for row in rows:
                parts = row["_path"].split("/")
                finished, started = parse_time(row.get("finished_at")), parse_time(row.get("started_at"))
                if len(parts) != 4 or parts[0] != "users" or finished is None or not since <= finished < until:
                    continue
                if listed_conversation(row):
                    recordings = tuple(str(item) for item in row.get("v3_recording_ids") or ())
                    landed = parse_time(row.get("v3_speech_landed_at"))
                    conversations.append(
                        Conversation(parts[1], parts[3], started or finished, finished, recordings, landed)
                    )
    return conversations


def _steps(start: float, stop: float, step: float) -> list[float]:
    out, value = [], start
    while value < stop:
        out.append(value)
        value += step
    return out


def piece_from_row(unit_id: str, row: Mapping[str, Any]) -> Piece | None:
    captured, admitted = parse_time(row.get("capture_at")), parse_time(row.get("enqueued_at"))
    if captured is None or admitted is None or row.get("state") == "allowance_held":
        return None  # a piece parked for the plan allowance is not a pipeline wait
    failure = row.get("worker_failure")
    refusal = None
    if row.get("state") == REFUSED_STATE:
        refusal = str(failure.get("reason")) if isinstance(failure, Mapping) and failure.get("reason") else "unknown"
        if refusal in NO_SPEECH_REFUSALS:
            return None
    route = ""
    for name in ("stt_route", "policy"):
        value = row.get(name)
        if isinstance(value, Mapping) and value.get("stt_route"):
            route = str(value["stt_route"])
            break
    duration = row.get("duration_seconds")
    return Piece(
        unit_id=unit_id,
        captured_from=captured,
        captured_until=captured + (float(duration) if isinstance(duration, (int, float)) else 0.0),
        admitted_at=admitted,
        ready_at=parse_time(row.get("ready_at")),
        recordings=tuple(str(item) for item in row.get("conversation_ids") or ()),
        refusal=refusal,
        open=row.get("state") not in ("committed", REFUSED_STATE),
        live_session=bool(row.get("record_origin")),
        queue_class=QUEUE_CLASSES.get(row.get("priority"), ""),
        promoted=row.get("admitted_priority") == 1 and row.get("priority") == 0,
        route=route,
    )


def read_account_pieces(store: Firestore, collection: str, account: str, since: float) -> list[Piece]:
    """An account's pieces admitted after ``since``, in admission order."""
    pieces: dict[str, Piece] = {}
    lower = since
    while True:
        rows = store.query(
            {
                "from": [{"collectionId": collection}],
                "where": _all_of(
                    _field_filter("owner_id", "EQUAL", {"stringValue": account}),
                    _field_filter("enqueued_at", "GREATER_THAN_OR_EQUAL", {"doubleValue": lower}),
                ),
                "orderBy": [{"field": {"fieldPath": "enqueued_at"}, "direction": "ASCENDING"}],
                "select": {"fields": [{"fieldPath": name} for name in PIECE_FIELDS]},
                "limit": PAGE,
            }
        )
        for row in rows:
            unit_id = row["_path"].rsplit("/", 1)[1]
            piece = piece_from_row(unit_id, row)
            if piece is not None:
                pieces[unit_id] = piece
        if len(rows) < PAGE:
            break
        last = parse_time(rows[-1].get("enqueued_at"))
        if last is None or last <= lower:
            raise RuntimeError("an account admitted more pieces in one instant than a page holds")
        lower = last
    return sorted(pieces.values(), key=lambda piece: piece.admitted_at)


def with_text_times(piece: Piece, result: Mapping[str, Any] | None) -> Piece:
    if not result:
        return piece
    projection = result.get("projection") if isinstance(result.get("projection"), Mapping) else {}
    recordings = piece.recordings
    if projection.get("conversation_id") and str(projection["conversation_id"]) not in recordings:
        recordings = (*recordings, str(projection["conversation_id"]))  # the result names the recording first
    return replace(
        piece,
        committed_at=parse_time(result.get("committed_at")),
        written_at=parse_time(projection.get("persisted_at")),
        recordings=recordings,
    )


def build_report(
    store: Firestore,
    *,
    since: float,
    until: float,
    read_at: float,
    bucket: str,
    jobs_collection: str,
    results_collection: str,
    segments: Mapping[str, frozenset[str]] | None = None,
    day_offset_hours: int = 0,
    workers: int = 12,
) -> dict[str, Any]:
    conversations = read_conversations(store, since, until, workers=workers)
    by_account: dict[str, list[Conversation]] = defaultdict(list)
    for conversation in conversations:
        by_account[conversation.account].append(conversation)

    def account_outcomes(item: tuple[str, list[Conversation]]) -> list[tuple[Conversation, Outcome]]:
        account, owned = item
        earliest = min(conversation.started_at for conversation in owned)
        pieces = read_account_pieces(store, jobs_collection, account, earliest - 60)
        # Every piece captured inside one of the conversations: its result row says where the text went.
        needed = {
            piece.unit_id
            for piece in pieces
            if not piece.refusal and any(captured_within(piece, conversation) for conversation in owned)
        }
        ids = sorted(needed)
        results: dict[str, dict[str, Any]] = {}
        for index in range(0, len(ids), 100):
            results.update(store.batch_get(results_collection, ids[index : index + 100], RESULT_FIELDS))
        pieces = [
            with_text_times(piece, results.get(piece.unit_id)) if piece.unit_id in needed else piece for piece in pieces
        ]
        return [(conversation, classify(conversation, pieces, read_at=read_at)) for conversation in owned]

    outcomes: list[tuple[Conversation, Outcome]] = []
    with ThreadPoolExecutor(workers) as pool:
        for part in pool.map(account_outcomes, by_account.items()):
            outcomes.extend(part)
    rows = aggregate(outcomes, bucket=bucket, segments=segments, day_offset_hours=day_offset_hours)
    return {
        "schema": "conversation-text-latency.v1",
        "since": _iso(since),
        "until": _iso(until),
        "read_at": _iso(read_at),
        "bucket": bucket,
        "target_seconds": TARGET_SECONDS,
        "fresh_arrival_seconds": FRESH_ARRIVAL_SECONDS,
        "conversations": len(conversations),
        "accounts": len(by_account),
        "document_reads": store.reads,
        "rows": rows,
    }


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def token_source(configuration: str | None) -> Callable[[], str]:
    cached = {"value": os.environ.get("FIRESTORE_ACCESS_TOKEN", ""), "at": time.time()}
    fixed = bool(cached["value"])

    def token() -> str:
        if fixed:
            return str(cached["value"])
        if not cached["value"] or time.time() - float(cached["at"]) > 1500:
            command = ["gcloud", "auth", "print-access-token"]
            if configuration:
                command += ["--configuration", configuration]
            cached["value"] = subprocess.check_output(command, stderr=subprocess.DEVNULL).decode().strip()
            cached["at"] = time.time()
        return str(cached["value"])

    def expire() -> None:
        if not fixed:
            cached["value"] = ""

    token.expire = expire  # type: ignore[attr-defined]
    return token


def read_segments(specs: Sequence[str]) -> dict[str, frozenset[str]]:
    segments = {}
    for spec in specs:
        name, sep, path = spec.partition("=")
        if not sep or not name or name == "all":
            raise SystemExit(f"--accounts takes name=file (and the name 'all' is taken): {spec}")
        segments[name] = frozenset(Path(path).read_text().split())
    return segments


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = parser.add_subparsers(dest="command", required=True)
    report = sub.add_parser("report", help="read Firestore and print the report")
    report.add_argument("--project", required=True, help="Google Cloud project that holds the Firestore database")
    report.add_argument("--database", help="Firestore database ID")
    report.add_argument("--since", required=True, help="UTC start of the last-speech window, e.g. 2026-12-02T00:00:00Z")
    report.add_argument("--until", required=True, help="UTC end of the last-speech window (exclusive)")
    report.add_argument("--bucket", choices=("hour", "day", "total"), default="day")
    report.add_argument(
        "--day-offset-hours", type=int, default=0, help="start each day this many hours after 00:00 UTC"
    )
    report.add_argument(
        "--accounts", action="append", default=[], metavar="NAME=FILE", help="extra segment: account ids, one per line"
    )
    report.add_argument("--jobs-collection", default="batch_pipeline_prod_jobs")
    report.add_argument("--results-collection", default="batch_pipeline_prod_results")
    report.add_argument("--gcloud-configuration", default=None)
    report.add_argument("--workers", type=int, default=12)
    report.add_argument("--output", type=Path, help="write the report as JSON")
    report.add_argument("--hogql", type=Path, help="write a HogQL literal-table query for a PostHog SQL insight")
    args = parser.parse_args(argv)

    since, until = parse_time(args.since), parse_time(args.until)
    if since is None or until is None or until <= since:
        raise SystemExit("--since and --until must be UTC times with --until after --since")
    read_at = time.time()
    try:
        store = Firestore(args.project, token_source(args.gcloud_configuration), database=args.database)
    except ValueError as error:
        parser.error(str(error))
    result = build_report(
        store,
        since=since,
        until=min(until, read_at),
        read_at=read_at,
        bucket=args.bucket,
        jobs_collection=args.jobs_collection,
        results_collection=args.results_collection,
        segments=read_segments(args.accounts),
        day_offset_hours=args.day_offset_hours,
        workers=args.workers,
    )
    print(
        f"window {result['since']} .. {result['until']}, read {result['read_at']}: "
        f"{result['conversations']} conversations of {result['accounts']} accounts, {result['document_reads']} document reads"
    )
    print(render_text(result["rows"]))
    if args.output:
        args.output.write_text(json.dumps(result, indent=1, sort_keys=True) + "\n")
    if args.hogql:
        args.hogql.write_text(render_hogql(result["rows"]) + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
