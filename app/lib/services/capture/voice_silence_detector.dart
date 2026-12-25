import 'dart:math' as math;
import 'dart:typed_data';

/// Hears when a person has finished a spoken question, from the loudness of each audio frame.
///
/// Time is audio time (the frames' own length), so a Bluetooth burst or gap never counts as silence.
/// It says nothing until it has heard speech: thinking after the tap never ends a question. When
/// unsure it keeps listening, because a question cut short is lost and a late stop only costs time.
class VoiceSilenceDetector {
  VoiceSilenceDetector({this.quietToStop = const Duration(milliseconds: 2500)});

  /// Continuous quiet after speech that ends the question.
  final Duration quietToStop;

  /// Quieter than this is never speech, however quiet the room is.
  static const minSpeechDb = -50.0;

  /// How far above the room's own noise speech sits.
  static const speechMarginDb = 9.0;

  /// Loud audio needed before it counts as speech. The tap itself must not count;
  /// [LeadAgentVoiceCapture] leaves out the pendant's longer start buzz.
  static const speechToStart = Duration(milliseconds: 250);

  /// Loud audio that ends a pause. A shorter click does not.
  static const speechToResume = Duration(milliseconds: 60);

  /// How fast the noise estimate climbs when the room gets louder. Falling is immediate enough that
  /// the gaps between words hold it down while someone talks.
  static const _noiseRiseDbPerSecond = 3.0;

  double _noiseDb = -60;
  int _loudUs = 0;
  int _quietUs = 0;
  bool _heardSpeech = false;

  bool get heardSpeech => _heardSpeech;

  /// Adds one frame of mono 16-bit audio. True once the question is over.
  bool addPcm(Int16List samples, int sampleRate) => samples.isEmpty
      ? false
      : addLevel(levelDb(samples), Duration(microseconds: samples.length * 1000000 ~/ sampleRate));

  /// Adds one frame of [length] at [db] (dBFS). True once the question is over.
  bool addLevel(double db, Duration length) {
    final us = length.inMicroseconds;
    final loud = db >= math.max(_noiseDb + speechMarginDb, minSpeechDb);
    _noiseDb =
        db < _noiseDb ? _noiseDb + (db - _noiseDb) * 0.3 : math.min(db, _noiseDb + _noiseRiseDbPerSecond * us / 1e6);
    // Loud time drains rather than resets, so the dips inside a word do not start it over.
    _loudUs = loud ? _loudUs + us : math.max(0, _loudUs - us ~/ 2);
    if (!_heardSpeech) {
      if (_loudUs >= speechToStart.inMicroseconds) {
        _heardSpeech = true;
        _loudUs = 0;
      }
      return false;
    }
    if (_loudUs > speechToResume.inMicroseconds) _loudUs = speechToResume.inMicroseconds;
    // Loud audio is never pause time: speech resuming just before the limit must not be cut off.
    // Only a lasting sound starts the pause over.
    if (loud) {
      if (_loudUs == speechToResume.inMicroseconds) _quietUs = 0;
      return false;
    }
    _quietUs += us;
    return _quietUs >= quietToStop.inMicroseconds;
  }

  /// RMS loudness in dBFS, floored at -96 (digital silence).
  static double levelDb(Int16List samples) {
    var sum = 0.0;
    for (final sample in samples) {
      sum += sample * sample;
    }
    final rms = math.sqrt(sum / samples.length) / 32768;
    return rms <= 0 ? -96 : math.max(-96, 20 * math.log(rms) / math.ln10);
  }
}
