"""Stream a known recording through the running stack's ``/v4/listen`` and check the words that come back.

    bash scripts/dev-harness/run-python.sh -m dev_harness.listen_probe [--codec opus] [--wav PATH]

The default recording is the LibriSpeech release-probe clip (FIXTURE_AUDIO.md).
Audio is sent at real time, as a phone does: PCM16 in 100 ms frames (the
phone microphone), or Opus in 20 ms packets (the pendant's codec). Exit 0 when
transcript segments arrive and, for the fixture, they recall at least
``--min-recall`` of the expected words; 1 otherwise. One JSON summary line is
printed last.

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
from typing import Any, Iterable
from urllib.parse import urlencode

from . import config, fixture_audio, memory_scenarios, safety

PCM_FRAME_S = 0.1
OPUS_FRAME_SAMPLES = 320  # 20 ms at 16 kHz, the pendant's packet size
TRAILING_SILENCE_S = 2.0  # lets the stream's pause detection close the last utterance
QUIET_S = 3.0  # after the audio, stop once no segment has changed for this long
READY_TIMEOUT_S = 30.0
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


def in_progress_segment_ids(backend_url: str, uid: str) -> set[str]:
    """Segments the account's in-progress conversations already hold.

    A session that rejoins one resends them alongside new speech; they are not this recording's words.
    """
    import urllib.request

    request = urllib.request.Request(
        f"{backend_url}/v1/conversations?limit=10&statuses=in_progress",
        headers={"Authorization": f"Bearer {config.LOCAL_ADMIN_KEY}{uid}"},
    )
    with urllib.request.urlopen(request, timeout=15) as response:  # noqa: S310 - loopback, checked by the caller
        rows = json.loads(response.read() or b"[]")
    return {
        str(segment.get("id"))
        for row in (rows if isinstance(rows, list) else [])
        for segment in (row.get("transcript_segments") or [])
        if isinstance(segment, dict) and segment.get("id")
    }


def is_ready(message: Any) -> bool:
    return isinstance(message, dict) and message.get("type") == "service_status" and message.get("status") == "ready"


def listen_url(backend_url: str, codec: str, language: str) -> str:
    ws = backend_url.replace("http://", "ws://", 1)
    query = urlencode(
        {"language": language, "sample_rate": 16000, "codec": codec, "source": "phone" if codec == "pcm16" else "omi"}
    )
    return f"{ws}/v4/listen?{query}"


async def run(
    url: str, uid: str, frames: Iterable[bytes], frame_s: float, wait_s: float, earlier: set[str] = frozenset()
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """(segments this audio produced, segments replayed from a resumed in-progress conversation)."""
    import websockets

    segments: dict[str, dict[str, Any]] = {}
    changed = {"at": 0.0}
    ready = asyncio.Event()
    headers = {"Authorization": f"Bearer {config.LOCAL_ADMIN_KEY}{uid}"}
    async with websockets.connect(url, extra_headers=headers, max_size=None, open_timeout=30) as ws:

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
    else:
        frames, frame_s = pcm_frames(pcm), PCM_FRAME_S
    url = listen_url(cfg.backend_url, args.codec, args.language)
    began = time.monotonic()
    earlier = in_progress_segment_ids(cfg.backend_url, args.uid)
    segments, resumed = asyncio.run(run(url, args.uid, frames, frame_s, args.wait, earlier))
    text = " ".join(str(segment["text"]).strip() for segment in segments)
    for segment in segments:
        print(f"[{segment.get('start')}-{segment.get('end')}] {segment.get('speaker')}: {segment['text']}")
    score = recall(expected, text) if expected else None
    ok = bool(segments) and (score is None or score >= args.min_recall)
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
                "elapsed_s": round(time.monotonic() - began, 1),
            }
        )
    )
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
