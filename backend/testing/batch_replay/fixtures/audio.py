"""Local PCM16LE fixture recipes shared by the corpus and replay driver."""

from functools import lru_cache
from pathlib import Path
import hashlib
import wave

SAMPLE_RATE = 16_000
LAB = Path(__file__).resolve().parents[2] / 'pipeline_lab' / 'speakers' / 'fixtures'
PUBLIC_CLIP = LAB / 'public-libri/conversations/three_speakers_short_turns/audio.wav'
PUBLIC_CASSETTE = LAB / ('stt_cassette/6e/6ee66af78f6b035eff4861c3a1c22d8680446c868ab588035050cdba3817f3ba.json')
CLIP_SAMPLES = 555_424


@lru_cache(maxsize=1)
def public_pcm() -> bytes:
    with wave.open(str(PUBLIC_CLIP), 'rb') as wav:
        if (wav.getnchannels(), wav.getsampwidth(), wav.getframerate(), wav.getnframes()) != (
            1,
            2,
            SAMPLE_RATE,
            CLIP_SAMPLES,
        ):
            raise ValueError('unexpected public fixture PCM format')
        return wav.readframes(CLIP_SAMPLES)


def pcm_chunks(spec: dict):
    """Yield exact sample bytes with bounded memory, including long silence cases."""
    generator = spec['generator']
    remaining = round(spec['seconds'] * SAMPLE_RATE)
    if generator == 'public_libri':
        offset = spec['seed']
        clip = public_pcm()[offset * 2 :]
        block_samples = len(clip) // 2
        if not 0 <= offset < CLIP_SAMPLES:
            raise ValueError('public fixture offset is outside the clip')
        # Each repeat starts on a whole 35-second boundary.
        block_padding = (-block_samples) % (35 * SAMPLE_RATE)
        block = clip + bytes(2 * block_padding)
    elif generator == 'silence':
        block = bytes(2 * SAMPLE_RATE)
    else:
        raise ValueError('unknown replay audio generator')
    muted = set(spec.get('silent_repeats', ()))
    index = 0
    while remaining > 0:
        chunk = block[: remaining * 2]
        yield bytes(len(chunk)) if index in muted else chunk
        remaining -= len(chunk) // 2
        index += 1


def pcm_digest(spec: dict) -> str:
    digest = hashlib.sha256()
    for chunk in pcm_chunks(spec):
        digest.update(chunk)
    return digest.hexdigest()


def pcm_bytes(spec: dict) -> bytes:
    pcm = b''.join(pcm_chunks(spec))
    if hashlib.sha256(pcm).hexdigest() != spec['sha256']:
        raise ValueError('replay PCM digest mismatch')
    return pcm
