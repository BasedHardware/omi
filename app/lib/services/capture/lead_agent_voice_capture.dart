// Owns TestFlight-only Lead Agent pendant voice-command capture policy (60 s cap and silence auto-stop).
// Upholds INV-CAP-1: only stops the copied voice-command buffer, never pauses or drops ambient pendant audio.

import 'dart:math' as math;
import 'dart:typed_data';

import 'package:opus_dart/opus_dart.dart';

import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/services/capture/voice_silence_detector.dart';
import 'package:omi/utils/app_channel.dart';
import 'package:omi/utils/logger.dart';

/// One pendant audio frame as 16 kHz mono samples, or null for a codec the detector cannot read.
typedef VoiceFrameDecoder = Int16List? Function(Uint8List frame, BleAudioCodec codec);

/// How a pendant voice question is captured while a Lead Agent may receive it (TestFlight only).
///
/// Production installs it in `composeProductionCaptureProvider`; a controller without one behaves as
/// the App Store build does. With a Lead Agent set, a question may run 60 s and ends by itself after
/// the person stops talking.
class LeadAgentVoiceCapture {
  LeadAgentVoiceCapture({
    required bool Function() leadAgentActive,
    AppChannel Function() channel = currentAppChannel,
    VoiceFrameDecoder? decode,
  })  : _leadAgentActive = leadAgentActive,
        _channel = channel,
        _decode = decode ?? _PendantFrameDecoder().call;

  static const defaultLimit = Duration(seconds: 15);
  static const leadAgentLimit = Duration(seconds: 60);

  /// Audio left out of silence detection at the start, in 16 kHz samples (500 ms): the pendant's
  /// 300 ms "speak now" buzz plus its Bluetooth delay. The microphone hears the motor, and that long
  /// a sound would count as speech and end the question while the person is still thinking. The
  /// question itself keeps this audio.
  static const _startBuzzSamples = 8000;

  final bool Function() _leadAgentActive;
  final AppChannel Function() _channel;
  final VoiceFrameDecoder _decode;
  VoiceSilenceDetector? _detector;
  int _buzzSamplesLeft = 0;

  bool get _beta => _channel() == AppChannel.beta;

  /// Tells the server the audio came from the pendant, so it may route it to the Lead Agent.
  String? get uploadSource => _beta ? 'pendant' : null;

  /// Starts a question and returns how long it may run. A device tutorial question goes to Omi, and
  /// a held button ends on release, so neither stops on silence.
  Duration begin({required bool tutorial, required bool held}) {
    final lead = !tutorial && _beta && _leadAgentActive();
    _detector = lead && !held ? VoiceSilenceDetector() : null;
    _buzzSamplesLeft = _startBuzzSamples;
    return lead ? leadAgentLimit : defaultLimit;
  }

  /// Adds one captured frame. True once the person has finished talking.
  bool questionEnded(List<int> frame, BleAudioCodec codec) {
    final detector = _detector;
    if (detector == null || frame.isEmpty) return false;
    final Int16List? samples;
    try {
      samples = _decode(frame is Uint8List ? frame : Uint8List.fromList(frame), codec);
    } catch (error) {
      // An unreadable frame is neither speech nor silence.
      Logger.debug('Voice question frame not decoded: ${error.runtimeType}');
      return false;
    }
    if (samples == null) return false;
    final skipped = math.min(_buzzSamplesLeft, samples.length);
    _buzzSamplesLeft -= skipped;
    if (!detector.addPcm(Int16List.sublistView(samples, skipped), 16000)) return false;
    _detector = null;
    return true;
  }
}

/// The pendant encodes with Opus DTX off, so packet size does not show silence: decode and measure.
/// The decoder is separate from capture's own and is kept for the life of the app.
class _PendantFrameDecoder {
  SimpleOpusDecoder? _opus;

  Int16List? call(Uint8List frame, BleAudioCodec codec) {
    if (codec.isOpusSupported()) {
      return (_opus ??= SimpleOpusDecoder(sampleRate: 16000, channels: 1)).decode(input: frame);
    }
    if (codec != BleAudioCodec.pcm16) return null;
    final bytes = ByteData.sublistView(frame);
    return Int16List.fromList([
      for (var i = 0; i + 1 < frame.length; i += 2) bytes.getInt16(i, Endian.little),
    ]);
  }
}
