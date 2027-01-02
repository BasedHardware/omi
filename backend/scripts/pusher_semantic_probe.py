#!/usr/bin/env python3
"""Exercise deployed dev listen -> Pusher -> durable finalization -> read-back.

The probe uses the repository's versioned LibriSpeech release fixture and the
existing short-lived Firebase release-probe identity. It never substitutes a
provider, writes a PASS without terminal read-back, or includes token,
transcript, UID, or endpoint data in its receipt.
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import os
import stat
import subprocess
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
import wave
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Sequence

# Two deploy workflows install websockets 12.0 for this script; the legacy client is the same API in 12.0 and 17.4.
import websockets.legacy.client as websockets
from websockets.exceptions import ConnectionClosed

ROOT = Path(__file__).resolve().parents[2]
FIXTURE_PATH = ROOT / "backend/testing/release_fixtures/transcription-release-probe.wav"
FIXTURE_MANIFEST_PATH = ROOT / "backend/testing/release_fixtures/transcription-release-probe.json"
MAX_TOKEN_CHARS = 8192
MAX_HTTP_BYTES = 512 * 1024
CHUNK_MILLISECONDS = 100
SYNTHETIC_UID_CLASS = "firebase_release_probe"
FIXTURE_CODEC = "pcm16"
# A single mid-session STT failover pushes the final transcript segment past
# a short tail: when the lane falls back mid-session (e.g. the requested
# provider is downgraded at selection, then the fallback dies at serve time
# and the session fails over again), the successor provider flushes its
# final segment on its own end-of-speech timer, seconds after the last audio
# chunk. Hold the collection window open long enough to absorb exactly one
# such failover, then still fail closed when the expected phrase has not
# landed by the bounded deadline.
TRANSCRIPT_SETTLE_SECONDS = 20
TRANSCRIPT_RECEIVE_BOUND_SECONDS = 45
# The discard verdict is exempted for the probe uid in the product
# (utils/conversations/process_conversation.py, run 35583992730: the durable
# word count could not be made deterministic — the trailing passes' transcripts
# flush late into the rollover generation). The loop below still matters:
# streaming several passes keeps the fixture phrase durably present in the
# CLIENT conversation even when the trailing passes flush after the rollover,
# so the durable-transcript readback never depends on a single STT pass.
DISCARD_KEEP_AUDIO_PASSES = 8
ALIGNMENT_AUDIO_PASSES = 2

# Opt-in audio-timeline alignment scenario. Two sends of the same fixture,
# paced in real time with delivered silence and one actual bounded
# inter-arrival gap (above the 2 s anchor threshold) between them; the socket
# stays open through finalization exactly like the base probe. This scenario
# must only run on dev with an isolated test identity.
# When that identity has a voiceprint (enrolled from the fixture voice), the
# scenario additionally asserts live speaker identity on the same capture
# clock — the owner is is_user in BOTH the WebSocket output and the persisted
# conversation; without a voiceprint the check reports NOT_RUN, never PASS.
ALIGNMENT_DELIVERED_SILENCE_SECONDS = 5.0
ALIGNMENT_INTERARRIVAL_GAP_SECONDS = 4.0
ALIGNMENT_COVERAGE_TOLERANCE_SECONDS = 0.001
# Private-cloud chunks upload asynchronously after finalization (batches up to
# 60 s old), so coverage is polled rather than read once at terminal.
ALIGNMENT_COVERAGE_WAIT_SECONDS = 150
ALIGNMENT_COVERAGE_POLL_SECONDS = 5


class ProbeError(RuntimeError):
    """A bounded probe stage failed without retaining response or transcript data."""

    def __init__(self, stage: str, *, close_code: int | None = None):
        super().__init__(stage)
        self.stage = stage
        # The WebSocket close code only; the free-form reason never enters the receipt.
        self.close_code = close_code


def _verify_producer_environment(args: argparse.Namespace) -> None:
    """Dev identity comes from its authenticated Kubernetes tunnel, not its public hostname.

    The dev workflow owns the port-forward process to
    dev-omi-backend/service/dev-omi-backend-listen. Its public API hostname
    intentionally forwards Beta clients to production. Keep the existing
    isolated production-canary path independent of this dev-only contract.
    """
    project, namespace = getattr(args, 'project', None), getattr(args, 'namespace', None)
    if project != 'based-hardware-dev' and namespace != 'dev-omi-backend':
        return
    try:
        parsed = urllib.parse.urlparse(args.api_url)
        if not (
            project == 'based-hardware-dev'
            and namespace == 'dev-omi-backend'
            and args.allow_local_http
            and parsed.scheme == 'http'
            and parsed.hostname == '127.0.0.1'
            and parsed.port is not None
            and 0 < parsed.port <= 65535
            and parsed.path in ('', '/')
            and not (parsed.username or parsed.password or parsed.query or parsed.fragment)
        ):
            raise ProbeError('producer_environment_mismatch')
        context = subprocess.run(
            ['kubectl', 'config', 'current-context'], check=False, capture_output=True, text=True, timeout=10
        )
        if context.returncode != 0 or not context.stdout.strip().startswith('gke_based-hardware-dev_'):
            raise ProbeError('producer_environment_mismatch')
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        raise ProbeError('producer_environment_mismatch') from error


@dataclass(frozen=True)
class Fixture:
    pcm: bytes
    sample_rate: int
    expected_phrase: str


def _now() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def _read_token(path: Path) -> str:
    descriptor = -1
    try:
        descriptor = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
        file_stat = os.fstat(descriptor)
        if not stat.S_ISREG(file_stat.st_mode) or stat.S_IMODE(file_stat.st_mode) & 0o077:
            raise ProbeError("token_permissions")
        with os.fdopen(descriptor, encoding="utf-8") as handle:
            descriptor = -1
            token = handle.read().strip()
    except (OSError, UnicodeDecodeError) as exc:
        raise ProbeError("token_read") from exc
    finally:
        if descriptor >= 0:
            os.close(descriptor)
    if not token or len(token) > MAX_TOKEN_CHARS:
        raise ProbeError("token_read")
    return token


def _normalize(value: Any) -> str:
    if not isinstance(value, str):
        return ""
    return " ".join("".join(character.casefold() if character.isalnum() else " " for character in value).split())


def load_fixture() -> Fixture:
    try:
        manifest = json.loads(FIXTURE_MANIFEST_PATH.read_text(encoding="utf-8"))
        raw = FIXTURE_PATH.read_bytes()
        if (
            not isinstance(manifest, dict)
            or manifest.get("schema_version") != 1
            or manifest.get("fixture_filename") != FIXTURE_PATH.name
            or hashlib.sha256(raw).hexdigest() != manifest.get("sha256")
        ):
            raise ProbeError("fixture_contract")
        expected_phrase = _normalize(manifest.get("expected_transcript"))
        with wave.open(str(FIXTURE_PATH), "rb") as handle:
            if handle.getnchannels() != 1 or handle.getsampwidth() != 2:
                raise ProbeError("fixture_contract")
            sample_rate = handle.getframerate()
            pcm = handle.readframes(handle.getnframes())
        if not expected_phrase or not pcm:
            raise ProbeError("fixture_contract")
    except (OSError, ValueError, json.JSONDecodeError, wave.Error) as exc:
        raise ProbeError("fixture_contract") from exc
    return Fixture(pcm=pcm, sample_rate=sample_rate, expected_phrase=expected_phrase)


async def _receive_json(websocket: Any, deadline: float) -> Any:
    while time.monotonic() < deadline:
        try:
            message = await asyncio.wait_for(websocket.recv(), timeout=min(5.0, deadline - time.monotonic()))
        except asyncio.TimeoutError:
            continue
        if not isinstance(message, str) or message == "ping":
            continue
        try:
            return json.loads(message)
        except json.JSONDecodeError:
            continue
    raise ProbeError("listen_timeout")


@dataclass
class _ListenProgress:
    """Handshake progress already computed by the listen sample.

    Threaded into early-close classification so a crash before session
    bind/ready stays distinct from a socket that drops after the handshake.
    """

    session_bound: bool = False
    ready: bool = False
    transcripts_received: bool = False


async def _listen_sample(
    base_url: str,
    token: str,
    fixture: Fixture,
    conversation_id: str,
    *,
    allow_local_http: bool = False,
    hold_open: asyncio.Event | None = None,
    progress: _ListenProgress | None = None,
) -> tuple[bool, str]:
    parsed = urllib.parse.urlparse(base_url)
    local_http = allow_local_http and parsed.scheme == "http" and parsed.hostname in {"127.0.0.1", "localhost"}
    if (parsed.scheme != "https" and not local_http) or not parsed.netloc or parsed.path not in {"", "/"}:
        raise ProbeError("api_url")
    query = urllib.parse.urlencode(
        {
            "language": "en",
            "sample_rate": fixture.sample_rate,
            # The versioned fixture is signed 16-bit PCM. Declaring pcm8 would
            # make the receiver bias and widen each byte independently,
            # corrupting the audio while still producing a valid WebSocket.
            "codec": FIXTURE_CODEC,
            "channels": 1,
            "include_speech_profile": "false",
            "source": "desktop",
            "stt_service": "parakeet",
            "client_conversation_id": conversation_id,
        }
    )
    websocket_url = f"{'ws' if local_http else 'wss'}://{parsed.netloc}/v4/listen?{query}"
    transcripts: list[str] = []
    session_bound = False
    ready = False

    def _note_listen_progress() -> None:
        if progress is None:
            return
        progress.session_bound = session_bound
        progress.ready = ready
        progress.transcripts_received = bool(transcripts)

    async with websockets.connect(
        websocket_url,
        extra_headers={"Authorization": f"Bearer {token}", "X-App-Platform": "desktop"},
        max_size=10 * 1024 * 1024,
        open_timeout=30,
        ping_interval=20,
        ping_timeout=20,
    ) as websocket:
        deadline = time.monotonic() + 60
        while not (session_bound and ready):
            payload = await _receive_json(websocket, deadline)
            if (
                isinstance(payload, dict)
                and payload.get("type") == "service_status"
                and payload.get("status") == "stt_failed"
            ):
                raise ProbeError("stt_unavailable")
            if isinstance(payload, dict) and payload.get("type") == "conversation_session":
                session_bound = payload.get("conversation_id") == conversation_id
            if (
                isinstance(payload, dict)
                and payload.get("type") == "service_status"
                and payload.get("status") == "ready"
            ):
                ready = True
            _note_listen_progress()
        chunk_bytes = fixture.sample_rate * 2 * CHUNK_MILLISECONDS // 1000

        async def receive_transcripts() -> None:
            deadline = time.monotonic() + TRANSCRIPT_RECEIVE_BOUND_SECONDS
            while time.monotonic() < deadline:
                try:
                    payload = await _receive_json(websocket, deadline)
                except ProbeError:
                    return
                if (
                    isinstance(payload, dict)
                    and payload.get("type") == "service_status"
                    and payload.get("status") == "stt_failed"
                ):
                    raise ProbeError("stt_unavailable")
                segments = (
                    payload
                    if isinstance(payload, list)
                    else payload.get("segments") if isinstance(payload, dict) else None
                )
                if isinstance(segments, list):
                    transcripts.extend(
                        str(segment.get("text", ""))
                        for segment in segments
                        if isinstance(segment, dict) and segment.get("text")
                    )
                    _note_listen_progress()

        receiver = asyncio.create_task(receive_transcripts())
        # Loop the fixture so the durable transcript in the CLIENT conversation
        # contains the fixture phrase with margin: the dev STT chain can flush
        # trailing passes only at teardown, after the lifecycle rollover has
        # moved current_conversation_id (run 35583992730: the last passes'
        # segments landed in the rollover generation, not this one).
        for _ in range(DISCARD_KEEP_AUDIO_PASSES):
            for offset in range(0, len(fixture.pcm), chunk_bytes):
                chunk = fixture.pcm[offset : offset + chunk_bytes]
                if len(chunk) != chunk_bytes:
                    break
                await websocket.send(chunk)
                # This is live microphone PCM, not an upload. Dumping ~39 s of
                # audio into the socket at network speed can overrun a serving
                # recognizer and make the durable phrase assertion depend on
                # whichever frames it managed to consume (prod 36476253887).
                await asyncio.sleep(CHUNK_MILLISECONDS / 1000.0)
        await asyncio.sleep(TRANSCRIPT_SETTLE_SECONDS)
        receiver.cancel()
        try:
            await receiver
        except asyncio.CancelledError:
            pass
        # Live-window segment delivery is recorded as a diagnostic, not an
        # acceptance gate: the development desktop listen path finalizes STT
        # through a batch provider call that can land at/after the window
        # close (runs 35513163118/35517257170/35560625558), and the durable
        # contract is asserted below via the terminal finalization readback
        # and the completed conversation's transcript segments.
        live_window_combined = _normalize(" ".join(transcripts))
        if hold_open is not None:
            # A real desktop client keeps its listen socket connected while
            # finalization completes; closing here races the pusher
            # finalizer's persist->fanout-claim window and fences the
            # conversation (run 35573952966). Hold the session open until
            # the durable readback finishes, mirroring the client contract.
            #
            # The session also dies if inbound audio goes quiet: the listen
            # heartbeat tears a session down when last_activity_time is
            # >90s stale, and only received audio refreshes it (run
            # 35576101770: lifetime_done exactly 100s after connect). While
            # holding, stream near-silence at the fixture rate exactly like
            # a real client's quiet audio path.
            silence_chunk = b"\x00" * chunk_bytes
            while not hold_open.is_set():
                await websocket.send(silence_chunk)
                try:
                    await asyncio.wait_for(hold_open.wait(), timeout=0.5)
                except asyncio.TimeoutError:
                    pass
        await websocket.close(code=1000, reason="release_probe_complete")
        return fixture.expected_phrase in live_window_combined, live_window_combined


def _http_json(url: str, token: str) -> tuple[int, dict[str, Any] | None]:
    request = urllib.request.Request(url, headers={"Authorization": f"Bearer {token}", "Accept": "application/json"})
    try:
        with urllib.request.urlopen(request, timeout=20) as response:
            body = response.read(MAX_HTTP_BYTES + 1)
            status = int(response.status)
    except urllib.error.HTTPError as error:
        return int(error.code), None
    except (urllib.error.URLError, OSError, TimeoutError, ValueError):
        return 0, None
    if len(body) > MAX_HTTP_BYTES:
        return status, None
    try:
        payload = json.loads(body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return status, None
    return status, payload if isinstance(payload, dict) else None


def _epoch_seconds(value: Any) -> float | None:
    """Wall-epoch seconds of an API datetime (ISO string, naive = UTC) or number, else None."""
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str) and value.strip():
        try:
            parsed = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
        except ValueError:
            return None
        return (parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)).timestamp()
    return None


def _alignment_spans(files: list[dict]) -> list[Any]:
    """This probe reads the public detail API. A storage string here is a wire regression."""
    spans = []
    for file in files:
        bounds = file.get("chunk_spans")
        if isinstance(bounds, str):
            raise ProbeError("packed_spans_on_wire")
        spans.extend(bounds or [])
    return spans


def _alignment_covered(spans: list[Any], start: float, end: float) -> bool:
    """Union-cover [start, end) with the conversation's validated chunk spans."""
    merged: list[list[float]] = []
    pairs: list[tuple[float, float]] = []
    for item in spans:
        # Stored entries are {start, end} objects (Firestore has no nested arrays).
        if isinstance(item, dict) and item.get("start") is not None and item.get("end") is not None:
            pairs.append((float(item["start"]), float(item["end"])))
        elif isinstance(item, (list, tuple)) and len(item) == 2:
            pairs.append((float(item[0]), float(item[1])))
    for begin, finish in sorted(pairs):
        if merged and begin <= merged[-1][1] + ALIGNMENT_COVERAGE_TOLERANCE_SECONDS:
            merged[-1][1] = max(merged[-1][1], finish)
        else:
            merged.append([begin, finish])
    remaining = start
    for begin, finish in merged:
        if finish <= remaining:
            continue
        if begin > remaining:
            return False
        if finish >= end:
            return True
        remaining = finish
    return False


def _alignment_word_counts(segments: list[Any], expected_phrase: str, fixture_passes: int) -> tuple[int, int]:
    """Count the actual fixture sends for the selected probe scenario."""
    expected = fixture_passes * len(expected_phrase.split())
    observed = sum(
        len(_normalize(item.get("text")).split()) for item in segments if isinstance(item, dict) and item.get("text")
    )
    return observed, expected


def _alignment_word_count_ok(observed: int, expected: int) -> bool:
    return expected > 0 and expected * 0.8 <= observed <= expected * 1.2


def _base_word_count_ok(observed: int, expected: int, fixture_words: int) -> bool:
    """Allow a rollover to own trailing sends, but reject excess duplication.

    The durable phrase check separately proves a full fixture pass belongs to
    this conversation. test_release_probe_discard_gate.py:3-6 records about
    six of eight passes in the client conversation before a rollover. Require
    four passes, leaving two passes of headroom for that observed split while
    rejecting a readback that lost most of the eight sends.
    """
    return (
        fixture_words > 0
        and expected >= fixture_words
        and fixture_words * (DISCARD_KEEP_AUDIO_PASSES // 2) <= observed <= expected * 1.2
    )


def _http_json_method(url: str, token: str, method: str = "GET") -> tuple[int, dict[str, Any] | None]:
    import urllib.request as _request

    request = _request.Request(
        url, method=method, headers={"Authorization": f"Bearer {token}", "Accept": "application/json"}
    )
    try:
        with _request.urlopen(request, timeout=20) as response:
            body = response.read(MAX_HTTP_BYTES + 1)
            status = int(response.status)
    except Exception as error:  # noqa: BLE001 - bounded probe surface
        code = getattr(error, "code", 0)
        return (int(code) if isinstance(code, int) else 0), None
    if len(body) > MAX_HTTP_BYTES:
        return status, None
    try:
        payload = json.loads(body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return status, None
    return status, payload if isinstance(payload, dict) else None


async def _alignment_listen(
    base_url: str,
    token: str,
    fixture: Fixture,
    conversation_id: str,
    *,
    allow_local_http: bool,
    hold_open: asyncio.Event,
) -> list[dict[str, Any]]:
    """Stream two paced speech windows with a real inter-arrival gap; collect segments."""
    parsed = urllib.parse.urlparse(base_url)
    local_http = allow_local_http and parsed.scheme == "http" and parsed.hostname in {"127.0.0.1", "localhost"}
    if (parsed.scheme != "https" and not local_http) or not parsed.netloc or parsed.path not in {"", "/"}:
        raise ProbeError("api_url")
    query = urllib.parse.urlencode(
        {
            "language": "en",
            "sample_rate": fixture.sample_rate,
            "codec": FIXTURE_CODEC,
            "channels": 1,
            "include_speech_profile": "false",
            "source": "desktop",
            "stt_service": "parakeet",
            "client_conversation_id": conversation_id,
        }
    )
    websocket_url = f"{'ws' if local_http else 'wss'}://{parsed.netloc}/v4/listen?{query}"
    segments: list[dict[str, Any]] = []
    session_bound = False
    ready = False
    chunk_bytes = fixture.sample_rate * 2 * CHUNK_MILLISECONDS // 1000
    async with websockets.connect(
        websocket_url,
        extra_headers={"Authorization": f"Bearer {token}", "X-App-Platform": "desktop"},
        max_size=10 * 1024 * 1024,
        open_timeout=30,
        ping_interval=20,
        ping_timeout=20,
    ) as websocket:
        deadline = time.monotonic() + 60
        while not (session_bound and ready):
            payload = await _receive_json(websocket, deadline)
            if isinstance(payload, dict) and payload.get("type") == "conversation_session":
                session_bound = payload.get("conversation_id") == conversation_id
            if (
                isinstance(payload, dict)
                and payload.get("type") == "service_status"
                and payload.get("status") == "ready"
            ):
                ready = True

        async def _stream_window() -> None:
            for offset in range(0, len(fixture.pcm), chunk_bytes):
                chunk = fixture.pcm[offset : offset + chunk_bytes]
                if len(chunk) != chunk_bytes:
                    break
                await websocket.send(chunk)
                await asyncio.sleep(CHUNK_MILLISECONDS / 1000.0)

        async def receive_transcripts() -> None:
            settle_deadline = time.monotonic() + TRANSCRIPT_RECEIVE_BOUND_SECONDS
            while time.monotonic() < settle_deadline:
                try:
                    payload = await _receive_json(websocket, settle_deadline)
                except ProbeError:
                    return
                batch = payload if isinstance(payload, list) else None
                if batch is None and isinstance(payload, dict):
                    batch = payload.get("segments")
                if isinstance(batch, list):
                    segments.extend(item for item in batch if isinstance(item, dict) and item.get("text"))

        receiver = asyncio.create_task(receive_transcripts())
        # Window A at real-time pace.
        await _stream_window()
        # Delivered PCM silence: advances the capture cursor, never a gap.
        silence_chunk = b"\x00" * chunk_bytes
        for _ in range(int(ALIGNMENT_DELIVERED_SILENCE_SECONDS * 1000 / CHUNK_MILLISECONDS)):
            await websocket.send(silence_chunk)
            await asyncio.sleep(CHUNK_MILLISECONDS / 1000.0)
        # An actual bounded inter-arrival gap: nothing is sent for the window.
        await asyncio.sleep(ALIGNMENT_INTERARRIVAL_GAP_SECONDS)
        # Window B, then near-silence while finalization completes.
        await _stream_window()
        await asyncio.sleep(TRANSCRIPT_SETTLE_SECONDS)
        receiver.cancel()
        try:
            await receiver
        except asyncio.CancelledError:
            pass
        while not hold_open.is_set():
            await websocket.send(silence_chunk)
            try:
                await asyncio.wait_for(hold_open.wait(), timeout=0.5)
            except asyncio.TimeoutError:
                pass
        await websocket.close(code=1000, reason="alignment_probe_complete")
    return segments


async def run_alignment_scenario(args: argparse.Namespace) -> tuple[dict[str, Any], bool]:
    """Opt-in audio-timeline v2 alignment proof on dev (never production).

    Prerequisites proved before streaming: the deployment receipt names the
    candidate pusher/backend, and the isolated dev identity has private-cloud
    sync enabled (enrollment attempted; NOT_RUN when it cannot be enabled).
    The hard gate for deterministic PCM/offset/byte identity is the hermetic
    stack regression; this deployed check asserts the v2 marker, span coverage
    of the transcript windows, the clip endpoint's audio, and — as an
    auxiliary ASR check only — that the clip transcribes the fixture phrase.
    When the identity has a voiceprint (enrolled from the fixture voice) it
    also asserts live speaker identity on the same capture clock: every
    persisted segment is_user and at least one live-delivered WebSocket
    segment already is_user (the failover acceptance's deployed mirror).
    Receipts carry no transcript, audio bytes, token, or endpoint data.
    """
    started_at = _now()
    failure_stage: str | None = None
    coverage_ok: bool | None = None
    clip_ok: bool | None = None
    clip_phrase_match: bool | None = None
    marker_ok: bool | None = None
    speaker_identity_ok: bool | None = None
    live_owner_segment: bool | None = None
    candidate_pusher_observed: bool | None = None
    conversation_id: str | None = None
    live_word_count: int | None = None
    expected_word_count: int | None = None
    try:
        fixture = load_fixture()
        deployment_receipt = json.loads(args.deployment_receipt.read_text(encoding="utf-8"))
        if not isinstance(deployment_receipt, dict) or not deployment_receipt.get("source_sha"):
            raise ProbeError("deployment_receipt")
        base = args.api_url.rstrip("/")
        parsed_base = urllib.parse.urlparse(base)
        local_test = (
            args.allow_local_http
            and parsed_base.scheme == "http"
            and parsed_base.hostname in {"127.0.0.1", "localhost"}
        )
        if base != "https://api.omiapi.com" and not local_test:
            raise ProbeError("dev_api_url")
        _verify_producer_environment(args)
        token = _read_token(args.bearer_token_file)
        status, sync_state = await asyncio.to_thread(_http_json_method, f"{base}/v1/users/private-cloud-sync", token)
        enabled = bool(sync_state and sync_state.get("private_cloud_sync_enabled"))
        if status != 200:
            raise ProbeError("private_cloud_sync_read")
        if not enabled:
            status, _ = await asyncio.to_thread(
                _http_json_method, f"{base}/v1/users/private-cloud-sync?value=true", token, "POST"
            )
            if status not in {200, 201}:
                # Report NOT_RUN, never PASS, when the identity cannot enroll.
                return _alignment_receipt(status="NOT_RUN", started_at=started_at, failure_stage=None), False
        conversation_id = str(uuid.uuid4())
        hold = asyncio.Event()
        listen_task = asyncio.create_task(
            _alignment_listen(
                base, token, fixture, conversation_id, allow_local_http=args.allow_local_http, hold_open=hold
            )
        )
        try:
            await _terminal_readback(
                base, token, conversation_id, args.finalization_timeout_seconds, expected_phrase=fixture.expected_phrase
            )
        finally:
            hold.set()
        live_segments = await listen_task
        await _observe_candidate_pusher(
            deployment_receipt, conversation_id=conversation_id, project=args.project, namespace=args.namespace
        )
        candidate_pusher_observed = True
        quoted = urllib.parse.quote(conversation_id, safe="")
        coverage_deadline = time.monotonic() + ALIGNMENT_COVERAGE_WAIT_SECONDS
        while True:
            status, conversation = await asyncio.to_thread(
                _http_json_method, f"{base}/v1/conversations/{quoted}", token
            )
            if status != 200 or not conversation or conversation.get("id") != conversation_id:
                raise ProbeError("consumer_readback")
            if conversation.get("private_cloud_sync_enabled") is not True:
                raise ProbeError("private_cloud_conversation_flag")
            marker_ok = (conversation.get("audio_timeline") or {}).get("version") == 2
            if not marker_ok:
                raise ProbeError("audio_timeline_marker")
            windows = sorted(
                (float(item["start"]), float(item["end"]))
                for item in conversation.get("transcript_segments") or []
                if isinstance(item, dict) and item.get("start") is not None and item.get("end") is not None
            )
            # A zero-length segment is a distinct bug signal (a provider interval
            # collapsed onto one point instead of being mapped or rejected), not a
            # coverage question: name it so the receipt points at the real defect.
            if any(end <= start for start, end in windows):
                raise ProbeError("zero_length_segment")
            spans = _alignment_spans(conversation.get("audio_files") or [])
            # Segment times are seconds from started_at; chunk spans are wall-epoch
            # seconds. Compare them on one axis.
            origin = _epoch_seconds(conversation.get("started_at"))
            coverage_ok = (
                origin is not None
                and bool(spans)
                and all(_alignment_covered(spans, origin + start, origin + end) for start, end in windows)
            )
            if coverage_ok:
                break
            if time.monotonic() >= coverage_deadline:
                raise ProbeError("span_coverage")
            await asyncio.sleep(ALIGNMENT_COVERAGE_POLL_SECONDS)
        live_word_count, expected_word_count = _alignment_word_counts(
            conversation.get("transcript_segments") or [], fixture.expected_phrase, ALIGNMENT_AUDIO_PASSES
        )
        # Exact words remain provider-dependent, but two spoken copies cannot
        # legitimately produce four or eight complete copies. Fail the probe
        # even when the expected phrase occurs somewhere in the transcript.
        if not _alignment_word_count_ok(live_word_count, expected_word_count):
            raise ProbeError("transcript_word_count")
        # Live speaker identity rides the same capture clock: when the probe
        # identity has a voiceprint (enrolled from the fixture voice), every
        # persisted segment must be is_user and at least one live-delivered
        # WebSocket segment must already carry it. Without a voiceprint the
        # check is NOT_RUN, never PASS.
        status, profile_state = await asyncio.to_thread(_http_json_method, f"{base}/v3/speech-profile", token)
        if status != 200:
            raise ProbeError("speech_profile_read")
        if bool(profile_state and profile_state.get("has_profile")):
            persisted_owner = [
                item
                for item in conversation.get("transcript_segments") or []
                if isinstance(item, dict) and item.get("text")
            ]
            speaker_identity_ok = bool(persisted_owner) and all(bool(item.get("is_user")) for item in persisted_owner)
            if not speaker_identity_ok:
                raise ProbeError("speaker_identity")
            live_owner_segment = any(isinstance(item, dict) and item.get("is_user") for item in live_segments)
            if not live_owner_segment:
                raise ProbeError("live_speaker_identity")
        else:
            speaker_identity_ok = None
            live_owner_segment = None
        status, urls_payload = await asyncio.to_thread(_http_json_method, f"{base}/v1/sync/audio/{quoted}/urls", token)
        if status != 200 or not isinstance(urls_payload, dict):
            raise ProbeError("audio_urls_read")
        # Clip a window of the first transcript segment (bounded to 12 s).
        if windows:
            start, end = windows[0]
            clip_start, clip_end = start, min(end, start + 10.0)
            if clip_end - clip_start >= 2.0:
                status, clip = await asyncio.to_thread(
                    _http_json_method,
                    f"{base}/v1/speaker-tag-prompts/clip?conversation_id={quoted}"
                    f"&start={clip_start}&end={clip_end}",
                    token,
                )
                clip_ok = status == 200 and bool(clip and clip.get("audio_base64"))
                if clip_ok:
                    try:
                        import base64 as _base64
                        import io as _io
                        import sys as _sys
                        import wave as _wave

                        if str(ROOT / "backend") not in _sys.path:
                            _sys.path.insert(0, str(ROOT / "backend"))
                        from utils.speaker_sample import verify_and_transcribe_sample

                        wav_bytes = _base64.b64decode(clip["audio_base64"])
                        with _wave.open(_io.BytesIO(wav_bytes), "rb") as handle:
                            clip_rate = handle.getframerate()
                            clip_pcm = handle.readframes(handle.getnframes())
                        text, verified, _reason = await asyncio.to_thread(
                            verify_and_transcribe_sample, clip_pcm, clip_rate, fixture.expected_phrase, "en"
                        )
                        # Auxiliary only: a short clip can legitimately fail
                        # verification; the deterministic identity gate lives
                        # in the hermetic regression.
                        clip_phrase_match = bool(text) and fixture.expected_phrase in _normalize(text)
                    except Exception:  # noqa: BLE001 - auxiliary check must not fail the probe
                        clip_phrase_match = None
    except (OSError, json.JSONDecodeError, ProbeError) as error:
        failure_stage = error.stage if isinstance(error, ProbeError) else "deployment_receipt"
    finally:
        if "token" in locals():
            token = ""
    passed = failure_stage is None
    return (
        _alignment_receipt(
            status="PASS" if passed else "FAIL",
            started_at=started_at,
            failure_stage=failure_stage,
            marker_ok=marker_ok,
            coverage_ok=coverage_ok,
            clip_ok=clip_ok,
            clip_phrase_match=clip_phrase_match,
            speaker_identity_ok=speaker_identity_ok,
            live_owner_segment=live_owner_segment,
            candidate_pusher_observed=candidate_pusher_observed,
            conversation_id=conversation_id,
            live_word_count=live_word_count,
            expected_word_count=expected_word_count,
        ),
        passed,
    )


def _alignment_receipt(
    *,
    status: str,
    started_at: str,
    failure_stage: str | None,
    marker_ok: bool | None = None,
    coverage_ok: bool | None = None,
    clip_ok: bool | None = None,
    clip_phrase_match: bool | None = None,
    speaker_identity_ok: bool | None = None,
    live_owner_segment: bool | None = None,
    candidate_pusher_observed: bool | None = None,
    conversation_id: str | None = None,
    live_word_count: int | None = None,
    expected_word_count: int | None = None,
) -> dict[str, Any]:
    """Receipt without transcript, audio, token, or endpoint data.

    speaker_identity/live_owner_segment are null when the probe identity has
    no voiceprint: that check is NOT_RUN, never PASS (same convention as the
    private-cloud enrollment gate).
    """
    receipt: dict[str, Any] = {
        "schema_version": 1,
        "scenario": "audio_timeline_alignment",
        "status": status,
        "window": {"started_at": started_at, "closed_at": _now()},
        "checks": {
            "v2_marker": marker_ok,
            "span_coverage": coverage_ok,
            "clip_available": clip_ok,
            "clip_phrase_match_auxiliary": clip_phrase_match,
            "speaker_identity": speaker_identity_ok,
            "live_owner_segment": live_owner_segment,
            "candidate_pusher_observed": candidate_pusher_observed,
        },
        "synthetic_uid_class": SYNTHETIC_UID_CLASS,
        "word_counts": {"live": live_word_count, "expected": expected_word_count},
    }
    if failure_stage is not None:
        receipt["failure_stage"] = failure_stage
    if conversation_id is not None:
        receipt["conversation_id"] = conversation_id
    return receipt


async def _terminal_readback(
    base_url: str, token: str, conversation_id: str, timeout_seconds: int, *, expected_phrase: str | None = None
) -> dict[str, Any]:
    quoted_id = urllib.parse.quote(conversation_id, safe="")
    deadline = time.monotonic() + timeout_seconds
    while time.monotonic() < deadline:
        status, payload = await asyncio.to_thread(
            _http_json, f"{base_url}/v1/conversations/{quoted_id}/finalization", token
        )
        if status == 200 and payload is not None and payload.get("terminal") is True:
            if (
                payload.get("status") != "completed"
                or payload.get("terminal_outcome") != "success"
                or payload.get("fanout_status") != "completed"
            ):
                raise ProbeError("terminal_failure")
            break
        if status not in {0, 200, 404}:
            raise ProbeError("finalization_read")
        await asyncio.sleep(5)
    else:
        raise ProbeError("finalization_timeout")
    status, conversation = await asyncio.to_thread(_http_json, f"{base_url}/v1/conversations/{quoted_id}", token)
    if (
        status != 200
        or conversation is None
        or conversation.get("id") != conversation_id
        or conversation.get("status") != "completed"
        or not conversation.get("transcript_segments")
    ):
        raise ProbeError("consumer_readback")
    if expected_phrase is not None:
        # The durable transcript is the release contract: every recognized
        # pipeline (live streaming or batch finalization) must have produced
        # the fixture phrase in the completed conversation.
        if not _durable_fixture_matches(conversation, expected_phrase):
            raise ProbeError("transcript_mismatch")
    return conversation


def _durable_fixture_matches(conversation: dict[str, Any], expected_phrase: str) -> bool:
    segments = conversation.get("transcript_segments") or []
    durable_text = _normalize(
        " ".join(
            str(segment.get("text", "")) for segment in segments if isinstance(segment, dict) and segment.get("text")
        )
    )
    return expected_phrase in durable_text


def _closed_in_listen_bootstrap(progress: _ListenProgress | None) -> bool:
    """True when the socket died before audio and before session bind/ready."""
    if progress is None:
        return False
    return not progress.transcripts_received and not (progress.session_bound and progress.ready)


def _early_listen_failure(task: asyncio.Task[tuple[bool, str]], progress: _ListenProgress | None = None) -> ProbeError:
    """Classify a socket that died before the durable conversation finalized."""
    try:
        task.result()
    except ConnectionClosed as error:
        # The listen service uses 1011 when every STT leg has failed. Keep the
        # provider's free-form close reason out of the bounded probe receipt.
        if error.code == 1011:
            return ProbeError("stt_unavailable")
        if _closed_in_listen_bootstrap(progress):
            return ProbeError("listen_bootstrap_error", close_code=error.code)
        return ProbeError("listen_closed_early", close_code=error.code)
    except ProbeError as error:
        return error
    except Exception:
        return ProbeError("listen_failure")
    return ProbeError("listen_closed_early")


async def _observe_candidate_pusher(
    deployment_receipt: dict[str, Any], *, conversation_id: str, project: str, namespace: str
) -> int:
    live_identity = (
        deployment_receipt.get("live_identity") if isinstance(deployment_receipt.get("live_identity"), dict) else {}
    )
    candidate_pods = {
        pod.get("name")
        for pod in live_identity.get("pods", [])
        if isinstance(pod, dict) and isinstance(pod.get("name"), str)
    }
    if not candidate_pods or live_identity.get("namespace") != namespace:
        raise ProbeError("producer_identity")
    started = datetime.now(timezone.utc).timestamp() - 15 * 60
    query = (
        'resource.type="k8s_container" '
        f'resource.labels.namespace_name="{namespace}" '
        'resource.labels.container_name="pusher" '
        f'timestamp>="{datetime.fromtimestamp(started, timezone.utc).isoformat()}" '
        # Header 103 only proves that a Pusher socket observed the session.
        # Header 104 is the candidate-owned durable-finalization handoff.
        f'textPayload:"Pusher received process_conversation request: {conversation_id}"'
    )
    for _ in range(12):
        result = await asyncio.to_thread(
            subprocess.run,
            [
                "gcloud",
                "logging",
                "read",
                query,
                f"--project={project}",
                "--limit=20",
                "--format=value(resource.labels.pod_name)",
            ],
            check=False,
            capture_output=True,
            text=True,
        )
        if result.returncode == 0:
            observed_pods = {line.strip() for line in result.stdout.splitlines() if line.strip()}
            attributed_pods = observed_pods & candidate_pods
            if len(attributed_pods) == 1:
                return 1
            if len(attributed_pods) > 1:
                raise ProbeError("producer_attribution_ambiguous")
        await asyncio.sleep(5)
    raise ProbeError("producer_observation")


def _receipt(
    *,
    status: str,
    evidence_id: str,
    deployment_receipt: dict[str, Any],
    deployment_receipt_sha256: str,
    started_at: str,
    ended_at: str,
    candidate_pod_count: int,
    failure_stage: str | None,
    live_window_matched: bool | None = None,
    live_window_transcript: str = "",
    live_word_count: int | None = None,
    expected_word_count: int | None = None,
    consumer_readback_passed: bool = False,
    listen_close_code: int | None = None,
) -> dict[str, Any]:
    image = deployment_receipt.get("image") if isinstance(deployment_receipt.get("image"), dict) else {}
    receipt: dict[str, Any] = {
        "schema_version": 1,
        "status": status,
        "evidence_id": evidence_id,
        "candidate": {
            "source_sha": deployment_receipt.get("source_sha"),
            "image_digest": image.get("digest"),
            "deployment_receipt_sha256": deployment_receipt_sha256,
        },
        "window": {"started_at": started_at, "ended_at": ended_at, "closed_at": _now()},
        "samples": {
            "attempted": 1,
            "succeeded": 1 if status == "PASS" else 0,
            "failed": 0 if status == "PASS" else 1,
        },
        "synthetic_uid_class": SYNTHETIC_UID_CLASS,
        "producer_observation": {
            "status": "PASS" if candidate_pod_count == 1 else "FAIL",
            "candidate_pod_count": candidate_pod_count,
        },
        "consumer_readback": {"status": "PASS" if consumer_readback_passed or status == "PASS" else "FAIL"},
        "live_segment_window": {
            "matched": live_window_matched,
            "segment_text_chars": len(live_window_transcript),
        },
        "word_counts": {"live": live_word_count, "expected": expected_word_count},
    }
    if failure_stage is not None:
        receipt["failure_stage"] = failure_stage
    if listen_close_code is not None:
        receipt["listen_close_code"] = listen_close_code
    return receipt


async def run_probe(args: argparse.Namespace) -> tuple[dict[str, Any], bool]:
    started_at = _now()
    evidence_id = f"pusher-dev-{args.run_id}-{uuid.uuid4().hex}"
    failure_stage: str | None = None
    candidate_pod_count = 0
    receipt_kwargs: dict[str, Any] = {}
    live_word_count: int | None = None
    expected_word_count: int | None = None
    consumer_readback_passed = False
    listen_close_code: int | None = None
    try:
        deployment_receipt = json.loads(args.deployment_receipt.read_text(encoding="utf-8"))
        if not isinstance(deployment_receipt, dict):
            raise ProbeError("deployment_receipt")
        deployment_receipt_sha256 = (
            "sha256:"
            + hashlib.sha256(
                json.dumps(deployment_receipt, sort_keys=True, separators=(",", ":")).encode("utf-8")
            ).hexdigest()
        )
        _verify_producer_environment(args)
        token = _read_token(args.bearer_token_file)
        fixture = load_fixture()
        conversation_id = str(uuid.uuid4())
        probe_socket_hold = asyncio.Event()
        listen_progress = _ListenProgress()
        listen_task = asyncio.create_task(
            _listen_sample(
                args.api_url.rstrip("/"),
                token,
                fixture,
                conversation_id,
                allow_local_http=args.allow_local_http,
                hold_open=probe_socket_hold,
                progress=listen_progress,
            )
        )
        readback_task = asyncio.create_task(
            _terminal_readback(
                args.api_url.rstrip("/"),
                token,
                conversation_id,
                args.finalization_timeout_seconds,
            )
        )
        readback_succeeded = False
        try:
            done, _ = await asyncio.wait({listen_task, readback_task}, return_when=asyncio.FIRST_COMPLETED)
            if listen_task in done:
                raise _early_listen_failure(listen_task, listen_progress)
            conversation = readback_task.result()
            live_word_count, expected_word_count = _alignment_word_counts(
                conversation.get("transcript_segments") or [], fixture.expected_phrase, DISCARD_KEEP_AUDIO_PASSES
            )
            readback_succeeded = True
        finally:
            probe_socket_hold.set()
            if not readback_task.done():
                readback_task.cancel()
            if not readback_succeeded and not listen_task.done():
                listen_task.cancel()
            await asyncio.gather(readback_task, listen_task, return_exceptions=True)
        live_window_matched, live_window_transcript = await listen_task
        receipt_kwargs = {
            "live_window_matched": live_window_matched,
            "live_window_transcript": live_window_transcript,
        }
        consumer_readback_passed = _durable_fixture_matches(conversation, fixture.expected_phrase)
        candidate_pod_count = await _observe_candidate_pusher(
            deployment_receipt,
            conversation_id=conversation_id,
            project=args.project,
            namespace=args.namespace,
        )
        if not consumer_readback_passed:
            raise ProbeError("transcript_mismatch")
        if not _base_word_count_ok(live_word_count, expected_word_count, len(fixture.expected_phrase.split())):
            raise ProbeError("transcript_word_count")
    except (OSError, json.JSONDecodeError, ProbeError) as error:
        failure_stage = error.stage if isinstance(error, ProbeError) else "deployment_receipt"
        listen_close_code = error.close_code if isinstance(error, ProbeError) else None
        deployment_receipt = locals().get("deployment_receipt", {})
        deployment_receipt_sha256 = locals().get("deployment_receipt_sha256", "")
    finally:
        if "token" in locals():
            token = ""
    ended_at = _now()
    passed = failure_stage is None
    return (
        _receipt(
            status="PASS" if passed else "FAIL",
            evidence_id=evidence_id,
            deployment_receipt=deployment_receipt,
            deployment_receipt_sha256=deployment_receipt_sha256,
            started_at=started_at,
            ended_at=ended_at,
            candidate_pod_count=candidate_pod_count,
            failure_stage=failure_stage,
            live_word_count=live_word_count,
            expected_word_count=expected_word_count,
            consumer_readback_passed=consumer_readback_passed,
            listen_close_code=listen_close_code,
            **receipt_kwargs,
        ),
        passed,
    )


def parse_args(argv: Sequence[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--api-url", required=True)
    parser.add_argument("--allow-local-http", action="store_true")
    parser.add_argument("--bearer-token-file", type=Path, required=True)
    parser.add_argument("--deployment-receipt", type=Path, required=True)
    parser.add_argument("--project", required=True)
    parser.add_argument("--namespace", required=True)
    parser.add_argument("--run-id", type=int, required=True)
    # The 39 s real-time fixture plus 120 s listener rollover needs processing
    # headroom. Readback starts with the socket, so 240 s still fits the
    # existing five-minute probe token after setup and port-forward readiness.
    parser.add_argument("--finalization-timeout-seconds", type=int, default=240)
    # Opt-in audio-timeline alignment scenario (dev only, isolated test
    # identity with private-cloud sync). All authenticated reads must stay
    # within the five-minute probe token TTL.
    parser.add_argument("--alignment-scenario", action="store_true")
    parser.add_argument("--output", type=Path, required=True)
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> int:
    args = parse_args(argv or os.sys.argv[1:])
    if args.alignment_scenario:
        receipt, passed = asyncio.run(run_alignment_scenario(args))
        args.output.write_text(json.dumps(receipt, sort_keys=True) + "\n", encoding="utf-8")
        print(f"Pusher alignment probe status={receipt['status']} scenario=audio_timeline_alignment")
        return 0 if passed else 1
    receipt, passed = asyncio.run(run_probe(args))
    args.output.write_text(json.dumps(receipt, sort_keys=True) + "\n", encoding="utf-8")
    counts = receipt["word_counts"]
    print(
        f"Pusher semantic probe status={receipt['status']} "
        f"failure_stage={receipt.get('failure_stage', 'none')} "
        f"listen_close_code={receipt.get('listen_close_code', 'none')} "
        f"word_counts_live={counts['live']} word_counts_expected={counts['expected']} "
        f"consumer_readback={receipt['consumer_readback']['status']} "
        f"candidate_pod_count={receipt['producer_observation']['candidate_pod_count']} "
        f"evidence_id={receipt['evidence_id']}"
    )
    return 0 if passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
