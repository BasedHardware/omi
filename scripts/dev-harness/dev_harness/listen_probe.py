"""Stream a known recording through the running stack's ``/v4/listen`` and check the words that come back.

    bash scripts/dev-harness/run-python.sh -m dev_harness.listen_probe [--codec opus] [--wav PATH]

The default recording is the LibriSpeech release-probe clip (FIXTURE_AUDIO.md).
Audio is sent at real time, as a phone does: PCM16 in 100 ms frames (the
phone microphone), or Opus in 20 ms packets (the pendant's codec). Exit 0 when
transcript segments arrive and, for the fixture, they recall at least
``--min-recall`` of the expected words; 1 otherwise. One JSON summary line is
printed last.

``--finish`` then ends the conversation the way the app does and checks that
it is finished like production's: ``end`` sends the End request
(``POST /v1/conversations``), ``silence`` keeps the stream open and quiet past
the session's silence timeout (120 s, its minimum). Either way the conversation
holding these words must reach ``completed`` with a title and an overview
within ``--finish-wait`` seconds.

It talks only to the harness backend on loopback, signed in through the
harness's local admin key, so it can never reach a production host.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import re
import sys
import time
import wave
from pathlib import Path
from typing import Any, Callable, Iterable, Mapping
from urllib.parse import urlencode

from . import config, fixture_audio, memory_scenarios, safety

PCM_FRAME_S = 0.1
OPUS_FRAME_SAMPLES = 320  # 20 ms at 16 kHz, the pendant's packet size
TRAILING_SILENCE_S = 2.0  # lets the stream's pause detection close the last utterance
QUIET_S = 3.0  # after the audio, stop once no segment has changed for this long
READY_TIMEOUT_S = 30.0
FINISH_MODES = ("none", "end", "silence")
# The session's silence timeout is at least 120 s and its lifecycle check runs every 5 s.
SILENCE_HOLD_S = 200.0
FINISH_POLL_S = 2.0
_WORD_RE = re.compile(r"[a-z0-9']+")


def words(text: str) -> list[str]:
    return _WORD_RE.findall(text.lower())


def recall(expected: str, heard: str) -> float:
    """Share of expected words present in what was heard (order-free; a smoke check, not WER)."""
    wanted = words(expected)
    if not wanted:
        return 1.0
    pool = words(heard)
    hits = 0
    for word in wanted:
        if word in pool:
            pool.remove(word)
            hits += 1
    return hits / len(wanted)


def read_pcm16_mono_16k(path: Path) -> bytes:
    with wave.open(str(path), "rb") as handle:
        if (handle.getnchannels(), handle.getsampwidth(), handle.getframerate()) != (1, 2, 16000):
            raise SystemExit(f"{path}: expected 16 kHz mono 16-bit PCM WAV")
        return handle.readframes(handle.getnframes())


def pcm_frames(pcm: bytes, frame_s: float = PCM_FRAME_S) -> list[bytes]:
    size = int(16000 * frame_s) * 2
    return [pcm[offset : offset + size] for offset in range(0, len(pcm), size)]


def opus_frames(pcm: bytes) -> list[bytes]:
    os.environ.update(config.native_library_env())  # Homebrew's libopus; ctypes reads this when opuslib loads
    import opuslib  # backend dependency; needs native libopus (brew install opus)

    encoder = opuslib.Encoder(16000, 1, opuslib.APPLICATION_VOIP)
    size = OPUS_FRAME_SAMPLES * 2
    padded = pcm + b"\0" * (-len(pcm) % size)
    return [
        encoder.encode(padded[offset : offset + size], OPUS_FRAME_SAMPLES) for offset in range(0, len(padded), size)
    ]


def transcript_segments(message: Any) -> list[dict[str, Any]]:
    """Segments in one listen frame: the stream sends a JSON list of segment objects."""
    if isinstance(message, list):
        return [item for item in message if isinstance(item, dict) and str(item.get("text") or "").strip()]
    return []


def api(backend_url: str, uid: str, path: str, *, method: str = "GET", body: Any = None) -> tuple[int, Any]:
    """One request to the harness backend as ``uid``: (HTTP status, decoded JSON or None)."""
    import urllib.error
    import urllib.request

    data = None if body is None else json.dumps(body).encode()
    headers = {"Authorization": f"Bearer {config.LOCAL_ADMIN_KEY}{uid}", "Content-Type": "application/json"}
    request = urllib.request.Request(f"{backend_url}{path}", data=data, method=method, headers=headers)
    try:
        with urllib.request.urlopen(request, timeout=120) as response:  # noqa: S310 - loopback, checked by the caller
            status, raw = response.status, response.read()
    except urllib.error.HTTPError as error:
        status, raw = error.code, error.read()
    try:
        return status, json.loads(raw or b"null")
    except json.JSONDecodeError:
        return status, None


def in_progress_rows(backend_url: str, uid: str) -> list[dict[str, Any]]:
    _status, rows = api(backend_url, uid, "/v1/conversations?limit=10&statuses=in_progress")
    return [row for row in rows if isinstance(row, dict)] if isinstance(rows, list) else []


def _segment_ids(row: Mapping[str, Any]) -> set[str]:
    return {
        str(segment.get("id"))
        for segment in (row.get("transcript_segments") or [])
        if isinstance(segment, dict) and segment.get("id")
    }


def in_progress_segment_ids(backend_url: str, uid: str) -> set[str]:
    """Segments the account's in-progress conversations already hold.

    A session that rejoins one resends them alongside new speech; they are not this recording's words.
    """
    return {segment_id for row in in_progress_rows(backend_url, uid) for segment_id in _segment_ids(row)}


def holding_conversation_id(rows: Iterable[Mapping[str, Any]], segment_ids: Iterable[str]) -> str | None:
    """The conversation that stores any of these streamed segments."""
    wanted = {str(segment_id) for segment_id in segment_ids}
    for row in rows:
        if wanted & _segment_ids(row) and row.get("id"):
            return str(row["id"])
    return None


def finished(row: Any) -> bool:
    """Finished as production finishes one: completed, with the summary step's title and overview."""
    if not isinstance(row, Mapping) or row.get("status") != "completed":
        return False
    structured = row.get("structured") or {}
    return bool(str(structured.get("title") or "").strip() and str(structured.get("overview") or "").strip())


def discarded(row: Any) -> bool:
    """Completed without a summary and marked discarded, as production's discard step leaves it.

    The flag covers the model's verdict and the rule discards projected onto it (no speech, too short).
    The offline fake never discards; a real model (``PROVIDER_MODE=real``) can, as production does
    for a short or contentless recording such as the default 5 s fixture.
    """
    return isinstance(row, Mapping) and row.get("status") == "completed" and bool(row.get("discarded"))


DISCARDED_REASON = (
    "discarded by production's discard step (the model's verdict or a rule such as no speech; the stored "
    "reason is not read here); if the recording had real talk, pass --wav with a longer one that has "
    "something to remember"
)
# After the probe knows the id, a detail read of 404 means the row left the user's view: finalization
# failed (failed rows are hidden), or it was merged or deleted. Two in a row rule out a blip.
GONE_AFTER_404S = 2
GONE_REASON = (
    "the conversation is no longer visible (HTTP 404): finalization failed, or it was merged or deleted; "
    "see the backend and task-queue logs (make dev-logs)"
)


def describe(row: Any) -> dict[str, Any]:
    row = row if isinstance(row, Mapping) else {}
    structured = row.get("structured") or {}
    return {
        "id": row.get("id"),
        "status": row.get("status"),
        "discarded": bool(row.get("discarded")),
        "title": structured.get("title"),
        "overview": structured.get("overview"),
        "segments": len(row.get("transcript_segments") or []),
    }


def poll(
    fetch: Callable[[], Any],
    done: Callable[[Any], bool],
    timeout: float,
    *,
    interval: float = FINISH_POLL_S,
    clock: Callable[[], float] | None = None,
    sleep: Callable[[float], None] | None = None,
) -> Any:
    """Fetch until ``done`` holds or ``timeout`` passes; the last value either way."""
    # Looked up per call, not bound at import, so tests can patch ``time``.
    clock = clock or time.monotonic
    sleep = sleep or time.sleep
    deadline = clock() + timeout
    while True:
        value = fetch()
        if done(value) or clock() >= deadline:
            return value
        sleep(interval)


def is_ready(message: Any) -> bool:
    return isinstance(message, dict) and message.get("type") == "service_status" and message.get("status") == "ready"


def listen_url(backend_url: str, codec: str, language: str) -> str:
    ws = backend_url.replace("http://", "ws://", 1)
    query = urlencode(
        {"language": language, "sample_rate": 16000, "codec": codec, "source": "phone" if codec == "pcm16" else "omi"}
    )
    return f"{ws}/v4/listen?{query}"


async def run(
    url: str,
    uid: str,
    frames: Iterable[bytes],
    frame_s: float,
    wait_s: float,
    earlier: set[str] = frozenset(),
    *,
    hold: Callable[[set[str]], bool] | None = None,
    silence: bytes = b"",
    hold_s: float = 0.0,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """(segments this audio produced, segments replayed from a resumed in-progress conversation).

    With ``hold``, the stream then stays open sending ``silence`` frames, as a phone does through a pause,
    until ``hold(segment ids heard)`` returns True or ``hold_s`` passes.
    """
    from websockets.legacy.client import connect

    segments: dict[str, dict[str, Any]] = {}
    changed = {"at": 0.0}
    ready = asyncio.Event()
    headers = {"Authorization": f"Bearer {config.LOCAL_ADMIN_KEY}{uid}"}
    async with connect(url, extra_headers=headers, max_size=None, open_timeout=30) as ws:

        async def receive() -> None:
            async for raw in ws:
                if not isinstance(raw, str):
                    continue
                try:
                    payload = json.loads(raw)
                except json.JSONDecodeError:
                    continue
                if is_ready(payload):
                    ready.set()
                for segment in transcript_segments(payload):
                    key = str(segment.get("id") or f"{segment.get('start')}-{segment.get('end')}")
                    segments[key] = segment  # a later frame for the same id replaces an interim one
                    changed["at"] = time.monotonic()

        receiver = asyncio.create_task(receive())
        await asyncio.wait_for(ready.wait(), timeout=READY_TIMEOUT_S)
        started = time.monotonic()
        for index, frame in enumerate(frames):
            await ws.send(frame)
            await asyncio.sleep(max(0.0, started + (index + 1) * frame_s - time.monotonic()))
        audio_done = time.monotonic()
        while time.monotonic() < audio_done + wait_s and not receiver.done():
            await asyncio.sleep(0.25)
            if segments and time.monotonic() - max(changed["at"], audio_done) >= QUIET_S:
                break
        if hold is not None and segments:
            held, checked, index = time.monotonic(), 0.0, 0
            while time.monotonic() < held + hold_s and not receiver.done():
                await ws.send(silence)
                index += 1
                await asyncio.sleep(max(0.0, held + index * frame_s - time.monotonic()))
                if time.monotonic() - checked >= FINISH_POLL_S:
                    checked = time.monotonic()
                    if await asyncio.to_thread(hold, set(segments) - set(earlier)):
                        break
        receiver.cancel()

    def ordered(keys) -> list[dict[str, Any]]:
        return sorted((segments[key] for key in keys), key=lambda s: float(s.get("start") or 0.0))

    resumed = set(segments) & set(earlier)
    return ordered(set(segments) - resumed), ordered(resumed)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Stream a WAV through the local /v4/listen and print the transcript.")
    parser.add_argument("--wav", type=Path, help="16 kHz mono PCM16 WAV (default: the LibriSpeech release-probe clip)")
    parser.add_argument("--codec", choices=("pcm16", "opus"), default="pcm16")
    parser.add_argument("--uid", default=memory_scenarios.ALICE_USER_ID)
    parser.add_argument("--language", default="en", help="the app sends 'multi' until the user picks a language")
    parser.add_argument("--wait", type=float, default=20.0, help="seconds to wait for segments after the audio ends")
    parser.add_argument("--min-recall", type=float, default=0.8)
    parser.add_argument(
        "--finish",
        choices=FINISH_MODES,
        default="none",
        help="then end the conversation: 'end' as the app's End, 'silence' through the silence timeout",
    )
    parser.add_argument("--finish-wait", type=float, default=120.0, help="seconds to wait for it to be finished")
    args = parser.parse_args(argv)

    repo_root = Path(__file__).resolve().parents[3]
    cfg = config.load_config(repo_root)
    if not safety.is_loopback_host(cfg.backend_url.split("//", 1)[-1]):
        raise SystemExit(f"refusing non-loopback backend {cfg.backend_url}")
    expected = ""
    if args.wav is None:
        fixture = fixture_audio.load_known_audio_fixture(repo_root)
        wav, expected = fixture.path, fixture.expected_transcript
    else:
        wav = args.wav
    pcm = read_pcm16_mono_16k(wav) + b"\0" * int(16000 * TRAILING_SILENCE_S) * 2
    if args.codec == "opus":
        frames, frame_s = opus_frames(pcm), OPUS_FRAME_SAMPLES / 16000
        silence = opus_frames(b"\0" * OPUS_FRAME_SAMPLES * 2)[0]
    else:
        frames, frame_s = pcm_frames(pcm), PCM_FRAME_S
        silence = b"\0" * int(16000 * PCM_FRAME_S) * 2
    url = listen_url(cfg.backend_url, args.codec, args.language)
    began = time.monotonic()
    earlier = in_progress_segment_ids(cfg.backend_url, args.uid)
    holding: dict[str, str | None] = {"id": None}

    def timed_out(heard: set[str]) -> bool:
        """Silence mode: True once the conversation holding these words has left in_progress."""
        if holding["id"] is None:
            holding["id"] = holding_conversation_id(in_progress_rows(cfg.backend_url, args.uid), heard)
            return False
        _status, row = api(cfg.backend_url, args.uid, f"/v1/conversations/{holding['id']}")
        return isinstance(row, dict) and row.get("status") != "in_progress"

    segments, resumed = asyncio.run(
        run(
            url,
            args.uid,
            frames,
            frame_s,
            args.wait,
            earlier,
            hold=timed_out if args.finish == "silence" else None,
            silence=silence,
            hold_s=SILENCE_HOLD_S,
        )
    )
    text = " ".join(str(segment["text"]).strip() for segment in segments)
    for segment in segments:
        print(f"[{segment.get('start')}-{segment.get('end')}] {segment.get('speaker')}: {segment['text']}")
    score = recall(expected, text) if expected else None
    ok = bool(segments) and (score is None or score >= args.min_recall)
    finish: dict[str, Any] | None = None
    if args.finish != "none" and ok:
        finish = finish_conversation(cfg.backend_url, args.uid, args.finish, segments, holding["id"], args.finish_wait)
        ok = bool(finish["finished"])
        if args.finish == "end":
            # The socket is closed by now, so the disconnect path alone could finish it: insist End worked.
            ok = ok and 200 <= int(finish.get("end_http") or 0) < 300
    print(
        json.dumps(
            {
                "ok": ok,
                "codec": args.codec,
                "wav": str(wav),
                "segments": len(segments),
                "resumed_segments": len(resumed),
                "transcript": text,
                "expected": expected or None,
                "recall": None if score is None else round(score, 3),
                "providers": sorted({str(s.get("stt_provider")) for s in segments if s.get("stt_provider")}),
                "finish": finish,
                "elapsed_s": round(time.monotonic() - began, 1),
            }
        )
    )
    return 0 if ok else 1


def finish_conversation(
    backend_url: str, uid: str, mode: str, segments: list[dict[str, Any]], known_id: str | None, wait_s: float
) -> dict[str, Any]:
    """End (or find the timed-out) conversation holding ``segments`` and wait until it is finished."""
    heard = {str(segment.get("id")) for segment in segments if segment.get("id")}
    conversation_id = known_id or holding_conversation_id(in_progress_rows(backend_url, uid), heard)
    result: dict[str, Any] = {"mode": mode, "conversation_id": conversation_id}
    if mode == "end":
        status, body = api(backend_url, uid, "/v1/conversations", method="POST", body={})
        answered = body.get("conversation") if isinstance(body, dict) else None
        result["end_http"] = status
        result["end_answer_status"] = answered.get("status") if isinstance(answered, dict) else None
        conversation_id = conversation_id or (answered.get("id") if isinstance(answered, dict) else None)
        result["conversation_id"] = conversation_id
    if not conversation_id:
        return {**result, "finished": False, "reason": "no conversation holds the recorded words"}
    started = time.monotonic()
    misses = 0

    def fetch() -> Any:
        nonlocal misses
        status, body = api(backend_url, uid, f"/v1/conversations/{conversation_id}")
        misses = misses + 1 if status == 404 else 0
        return body

    row = poll(fetch, lambda value: finished(value) or discarded(value) or misses >= GONE_AFTER_404S, wait_s)
    result = {
        **result,
        "finished": finished(row),
        "conversation": describe(row),
        "finished_after_s": round(time.monotonic() - started, 1),
    }
    if discarded(row):
        result["reason"] = DISCARDED_REASON
    elif misses >= GONE_AFTER_404S:
        result["reason"] = GONE_REASON
    return result


if __name__ == "__main__":
    sys.exit(main())
