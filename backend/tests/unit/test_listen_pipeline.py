"""Audio processing and channel configuration for the listen pipeline."""

import struct

from utils.listen_audio import build_channel_config, mix_n_channel_buffers, resample_pcm


class TestResamplePcm:
    """Test resample_pcm — sample duplication/decimation for audio rate conversion."""

    def _resample(self, pcm_data, source_rate, target_rate):
        return resample_pcm(pcm_data, source_rate, target_rate)

    def test_same_rate_passthrough(self):
        """Same source and target rate should return data unchanged."""
        data = struct.pack('<4h', 100, 200, 300, 400)
        result = self._resample(data, 16000, 16000)
        assert result == data

    def test_upsample_8k_to_16k(self):
        """8kHz → 16kHz should double sample count via duplication."""
        samples = [100, 200, 300, 400]
        data = struct.pack(f'<{len(samples)}h', *samples)
        result = self._resample(data, 8000, 16000)
        result_samples = struct.unpack(f'<{len(result)//2}h', result)
        assert len(result_samples) == 8  # doubled
        # Each original sample should appear twice
        assert result_samples[0] == 100
        assert result_samples[1] == 100
        assert result_samples[2] == 200
        assert result_samples[3] == 200

    def test_downsample_16k_to_8k(self):
        """16kHz → 8kHz should halve sample count via decimation."""
        samples = [100, 200, 300, 400, 500, 600, 700, 800]
        data = struct.pack(f'<{len(samples)}h', *samples)
        result = self._resample(data, 16000, 8000)
        result_samples = struct.unpack(f'<{len(result)//2}h', result)
        assert len(result_samples) == 4  # halved

    def test_empty_data(self):
        """Empty input should return empty output."""
        result = self._resample(b'', 8000, 16000)
        assert result == b''

    def test_single_byte_odd_length(self):
        """Odd-length data (not aligned to 2-byte samples) should handle gracefully."""
        result = self._resample(b'\x00', 8000, 16000)
        # num_samples = 0 for 1 byte → returns unchanged
        assert result == b'\x00'

    def test_flaw_large_ratio_upsample(self):
        """FLAW TEST: Extreme upsample ratio (8kHz → 48kHz = 6x) — check memory/correctness."""
        samples = list(range(100))
        data = struct.pack(f'<{len(samples)}h', *samples)
        result = self._resample(data, 8000, 48000)
        result_samples = struct.unpack(f'<{len(result)//2}h', result)
        assert len(result_samples) == 600  # 6x expansion
        # First and last samples should map correctly
        assert result_samples[0] == 0
        assert result_samples[-1] == 99


class TestMixNChannelBuffers:
    """Test mix_n_channel_buffers — multi-channel PCM mixing with clamping."""

    def _mix(self, buffers):
        return mix_n_channel_buffers(buffers)

    def test_single_channel_passthrough(self):
        """Single channel should pass through unchanged."""
        data = bytearray(struct.pack('<4h', 100, 200, 300, 400))
        result = self._mix([data])
        samples = struct.unpack(f'<{len(result)//2}h', result)
        assert samples == (100, 200, 300, 400)

    def test_two_channel_mix(self):
        """Two channels should sum sample-by-sample."""
        ch1 = bytearray(struct.pack('<2h', 100, 200))
        ch2 = bytearray(struct.pack('<2h', 300, 400))
        result = self._mix([ch1, ch2])
        samples = struct.unpack(f'<{len(result)//2}h', result)
        assert samples == (400, 600)

    def test_clamping_overflow(self):
        """FLAW TEST: Overflow should clamp to 32767, not wrap around."""
        ch1 = bytearray(struct.pack('<1h', 30000))
        ch2 = bytearray(struct.pack('<1h', 30000))
        result = self._mix([ch1, ch2])
        samples = struct.unpack(f'<{len(result)//2}h', result)
        assert samples[0] == 32767  # clamped, not 60000 or wrapped

    def test_clamping_underflow(self):
        """FLAW TEST: Underflow should clamp to -32768."""
        ch1 = bytearray(struct.pack('<1h', -30000))
        ch2 = bytearray(struct.pack('<1h', -30000))
        result = self._mix([ch1, ch2])
        samples = struct.unpack(f'<{len(result)//2}h', result)
        assert samples[0] == -32768  # clamped

    def test_different_lengths_uses_min(self):
        """Buffers of different lengths should use min_len."""
        ch1 = bytearray(struct.pack('<4h', 1, 2, 3, 4))
        ch2 = bytearray(struct.pack('<2h', 10, 20))
        result = self._mix([ch1, ch2])
        samples = struct.unpack(f'<{len(result)//2}h', result)
        assert len(samples) == 2
        assert samples == (11, 22)

    def test_empty_buffer(self):
        """Empty buffer list should return empty bytes."""
        result = self._mix([bytearray()])
        assert result == b''

    def test_sub_sample_data(self):
        """Buffer with only 1 byte (less than a sample) → empty output."""
        result = self._mix([bytearray(b'\x01')])
        assert result == b''

    def test_flaw_three_channels_overflow(self):
        """FLAW TEST: 3 channels near max → triple overflow, should clamp."""
        ch1 = bytearray(struct.pack('<1h', 20000))
        ch2 = bytearray(struct.pack('<1h', 20000))
        ch3 = bytearray(struct.pack('<1h', 20000))
        result = self._mix([ch1, ch2, ch3])
        samples = struct.unpack(f'<{len(result)//2}h', result)
        assert samples[0] == 32767  # 60000 clamped to 32767


class TestBuildChannelConfig:
    """Test build_channel_config — channel configuration by source type."""

    def _build(self, source):
        return build_channel_config(source)

    def test_phone_call_config(self):
        channels = self._build('phone_call')
        assert len(channels) == 2
        assert channels[0].label == 'mic'
        assert channels[0].is_user is True
        assert channels[1].label == 'remote'
        assert channels[1].is_user is False

    def test_desktop_config(self):
        channels = self._build('desktop')
        assert len(channels) == 2
        assert channels[0].label == 'mic'
        assert channels[1].label == 'system_audio'

    def test_unknown_source_defaults(self):
        """Unknown source should default to phone_call-style config."""
        channels = self._build('unknown_source')
        assert len(channels) == 2
        assert channels[0].channel_id == 0x01
        assert channels[1].channel_id == 0x02

    def test_omi_source_defaults(self):
        """'omi' source (most common) should also get default config."""
        channels = self._build('omi')
        assert len(channels) == 2
        assert channels[0].is_user is True

    def test_channel_config_speaker_assignment(self):
        """Multi-channel should assign speakers by channel index, not voice embedding."""
        configs = build_channel_config('phone_call')
        assert configs[0].speaker_label == 'SPEAKER_00'
        assert configs[1].speaker_label == 'SPEAKER_01'
