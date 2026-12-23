"""Framing and decoder-compatibility checks for the CV1 codec settings. Host only."""

import os
import wave

import numpy as np
import pytest

from codec import FRAME, HERE, LOWDELAY, MAX_BYTES, RECORD, VOIP, Decoder, FirmwareOpus, parse_record

CLIP = HERE.parents[4] / "backend/testing/pipeline_lab/speakers/fixtures/public-libri/conversations/owner_and_person"
BITRATES = (12000, 16000, 20000, 24000, 32000)


@pytest.fixture(scope="module")
def pcm():
    with wave.open(str(CLIP / "audio.wav")) as w:
        speech = np.frombuffer(w.readframes(w.getnframes()), np.int16)
    # Quiet tail, so DTX has something to drop.
    noise = np.random.default_rng(3).normal(0, 30, 16000 * 5).astype(np.int16)
    joined = np.concatenate([speech, noise])
    return joined[: len(joined) // FRAME * FRAME]


@pytest.fixture(scope="module")
def celt(tmp_path_factory):
    return FirmwareOpus(tmp_path_factory.mktemp("celt"), silk=False)


@pytest.fixture(scope="module")
def silk(tmp_path_factory):
    return FirmwareOpus(tmp_path_factory.mktemp("silk"), silk=True)


@pytest.fixture(scope="module")
def decoder():
    return Decoder(os.environ.get("LIBOPUS"))


def test_compiled_settings(celt, silk):
    shipped, draft = celt.defaults(), silk.defaults()
    assert (shipped["application"], shipped["bitrate"], shipped["complexity"]) == (LOWDELAY, 32000, 3)
    assert (draft["application"], draft["bitrate"], draft["complexity"]) == (VOIP, 32000, 0)
    assert (shipped["mode"], draft["mode"]) == (1, 2)


def test_voip_without_silk_compiled_in_loses_all_audio(celt, pcm, decoder):
    packets = celt.encode(pcm, VOIP, 16000, 3, False)
    assert {len(p) for p in packets} == {2}
    assert np.abs(decoder.decode(packets)).max() <= 1


@pytest.mark.parametrize("dtx", (False, True))
@pytest.mark.parametrize("bitrate", BITRATES)
def test_silk_keeps_the_wire_contract(silk, pcm, decoder, bitrate, dtx):
    packets = silk.encode(pcm, VOIP, bitrate, 0, dtx)
    assert len(packets) == len(pcm) // FRAME  # one packet per 20 ms, so 50 fps timing holds
    assert max(map(len, packets)) <= MAX_BYTES
    # One mono 20 ms SILK frame per packet: config 1, 5 or 9, code 0.
    assert {p[0] for p in packets} <= {0x08, 0x28, 0x48}
    records = silk.pack(packets)
    assert all(len(r) == RECORD and r[-1] == 0 for r in records)
    assert [f for r in records for f in parse_record(r)] == packets
    assert len(decoder.decode(packets)) == len(pcm)
    if not dtx:
        assert min(map(len, packets)) > 3  # receiver.py drops <= 2 bytes


def test_dtx_packets_hit_the_live_receiver_drop(silk, pcm):
    packets = silk.encode(pcm, VOIP, 16000, 0, True)
    assert sum(len(p) <= 2 for p in packets) > 50


def test_celt_24k_keeps_the_wire_contract(celt, pcm, decoder):
    packets = celt.encode(pcm, LOWDELAY, 24000, 3, False)
    # Released apps (LegacyRingFrames, cv1_wal_repair.dart) expect exactly this first byte.
    assert {p[0] for p in packets} == {0xB8}
    assert 3 < min(map(len, packets)) and max(map(len, packets)) <= MAX_BYTES
    assert [f for r in celt.pack(packets) for f in parse_record(r)] == packets
    assert len(decoder.decode(packets)) == len(pcm)


def test_celt_and_silk_share_one_decoder(celt, silk, pcm, decoder):
    """A session that spans a firmware update must keep decoding 20 ms per packet."""
    half = len(pcm) // FRAME // 2 * FRAME
    packets = celt.encode(pcm[:half], LOWDELAY, 32000, 3, False) + silk.encode(pcm[half:], VOIP, 16000, 0, False)
    assert len(decoder.decode(packets)) == len(pcm)
