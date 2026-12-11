"""Pins the `event=sync_opus_decode_failure` line (SCA-6694): bounded tokens only."""

import logging
import re

import pytest

from utils.sync.opus_decode_diagnostics import (
    classify_opus_error,
    filename_codec_fields,
    format_opus_decode_failure,
    log_opus_decode_failure,
)

LINE = re.compile(
    r'^event=sync_opus_decode_failure '
    r'error=(bad_arg|buffer_too_small|internal_error|corrupted_stream|invalid_packet|unimplemented'
    r'|invalid_state|alloc_fail|other) '
    r'error_code=(-[1-7]|none) '
    r'exception_type=[A-Za-z_][A-Za-z0-9_]* '
    r'frame_index=\d+ frame_len=\d+ toc_config=(\d+|none) toc_code=(\d|none) '
    r'frame0_toc_config=(\d+|none) codec=[a-z0-9_]+ fs=(\d+|none|other) decoded_frames=\d+$'
)

UID = 'uidSECRET123'
FILENAME = f'audio_{UID.lower()}device_opus_fs320_16000_1_fs320_1710000000.bin'


class FakeOpusError(Exception):
    """Shape of opuslib.exceptions.OpusError: keeps the code, str() is strerror."""

    def __init__(self, code: int, message: str):
        self.code = code
        self._message = message
        super().__init__()

    def __str__(self):
        return self._message


@pytest.mark.parametrize(
    'error, expected',
    [
        (FakeOpusError(-2, 'buffer too small'), ('buffer_too_small', -2)),
        (FakeOpusError(-4, 'corrupted stream'), ('corrupted_stream', -4)),
        (FakeOpusError(-1, 'invalid argument'), ('bad_arg', -1)),
        (FakeOpusError(-99, 'invalid packet'), ('invalid_packet', None)),
        (Exception('corrupted stream'), ('corrupted_stream', None)),
        (Exception(f'boom {UID} /syncing/{UID}/x.bin'), ('other', None)),
    ],
)
def test_error_maps_to_closed_vocabulary(error, expected):
    assert classify_opus_error(error) == expected


@pytest.mark.parametrize(
    'filename, expected',
    [
        ('audio_omi_opus_16000_1_fs160_1710000000.bin', ('opus', '160')),
        ('audio_omi_opus_fs320_16000_1_fs320_1710000000.bin', ('opus_fs320', '320')),
        ('audio_limitless_opus_16000_1_fs320_r12_3_1710000000123.bin', ('opus', '320')),
        ('audio_opus_aac_16000_1_fs1024_1710000000.bin', ('aac', '1024')),
        ('audio_omi_pcm16_16000_1_1710000000.bin', ('pcm16', 'none')),
        ('audio_device_1710000000.bin', ('none', 'none')),
        ('audio_omi_opus_16000_1_fs99999999_1710000000.bin', ('opus', 'other')),
    ],
)
def test_filename_codec_fields(filename, expected):
    assert filename_codec_fields(filename) == expected


def test_line_format_is_pinned_and_carries_no_identifiers():
    failing = bytes([0b01111_0_01]) + b'\x55' * 40  # config 15, code 1
    first = bytes([0b11111_0_00]) + b'\x00' * 10  # config 31
    line = format_opus_decode_failure(
        error=FakeOpusError(-4, 'corrupted stream'),
        filename=FILENAME,
        frame_index=37,
        frame=failing,
        first_frame=first,
        decoded_frames=37,
    )

    assert line == (
        'event=sync_opus_decode_failure error=corrupted_stream error_code=-4 exception_type=FakeOpusError '
        'frame_index=37 frame_len=41 toc_config=15 toc_code=1 frame0_toc_config=31 '
        'codec=opus_fs320 fs=320 decoded_frames=37'
    )
    assert LINE.match(line)
    lowered = line.lower()
    assert UID.lower() not in lowered
    assert 'device' not in lowered
    assert '1710000000' not in line
    assert '/' not in line and '.bin' not in line
    assert '55' not in line  # no audio bytes


def test_frame_zero_failure_reports_its_own_toc_as_frame0():
    frame = bytes([0x08]) + b'\x01'
    line = format_opus_decode_failure(
        error=FakeOpusError(-2, 'buffer too small'),
        filename='audio_omi_opus_16000_1_fs160_1710000000.bin',
        frame_index=0,
        frame=frame,
        first_frame=None,
        decoded_frames=0,
    )
    assert 'frame_index=0 frame_len=2 toc_config=1 toc_code=0 frame0_toc_config=1 ' in line
    assert line.endswith('codec=opus fs=160 decoded_frames=0')
    assert LINE.match(line)


def test_unmapped_message_never_reaches_the_line(caplog):
    logger = logging.getLogger('test.sync_opus_decode_diagnostics')
    with caplog.at_level(logging.WARNING, logger=logger.name):
        log_opus_decode_failure(
            logger,
            error=ValueError(f'path /syncing/{UID}/{FILENAME}'),
            filename=FILENAME,
            frame_index=3,
            frame=b'\x10\x00',
            first_frame=b'\x08',
            decoded_frames=3,
        )
    [record] = caplog.records
    assert record.levelno == logging.WARNING
    message = record.getMessage()
    assert LINE.match(message)
    assert 'error=other error_code=none exception_type=ValueError' in message
    assert UID.lower() not in message.lower()


def test_logging_helper_never_raises(caplog):
    logger = logging.getLogger('test.sync_opus_decode_diagnostics')
    with caplog.at_level(logging.WARNING, logger=logger.name):
        log_opus_decode_failure(logger, error=Exception('x'), filename=None, frame_index=0, frame=b'', first_frame=None, decoded_frames=0)  # type: ignore[arg-type]
    assert caplog.records[-1].getMessage() == 'event=sync_opus_decode_failure error=diagnostic_failed'
