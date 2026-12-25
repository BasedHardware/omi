import 'dart:math' as math;
import 'dart:typed_data';

import 'package:flutter_test/flutter_test.dart';

import 'package:omi/services/capture/voice_silence_detector.dart';

const _frame = Duration(milliseconds: 10);
const _speech = -28.0;
const _room = -62.0;

void main() {
  late VoiceSilenceDetector detector;
  setUp(() => detector = VoiceSilenceDetector());

  /// Feeds [length] of audio; returns how much was heard when the question ended, or null.
  Duration? feed(Duration length, double Function(int frame) level) {
    for (var i = 0; i < length.inMilliseconds ~/ _frame.inMilliseconds; i++) {
      if (detector.addLevel(level(i), _frame)) return _frame * (i + 1);
    }
    return null;
  }

  Duration? quiet(Duration length, [double db = _room]) => feed(length, (_) => db);

  /// Speech as it measures: syllables with short dips between them.
  Duration? speak(Duration length, [double db = _speech]) => feed(length, (i) => i % 30 < 22 ? db : _room + 6);

  test('silence before any speech never ends the question', () {
    expect(quiet(const Duration(seconds: 59)), isNull);
    expect(detector.heardSpeech, isFalse);
  });

  test('ends about 2.5 s after the person stops talking', () {
    expect(quiet(const Duration(seconds: 2)), isNull);
    expect(speak(const Duration(seconds: 3)), isNull);
    expect(detector.heardSpeech, isTrue);
    final stoppedAfter = quiet(const Duration(seconds: 5))!;
    expect(stoppedAfter.inMilliseconds, inInclusiveRange(2300, 2500));
  });

  test('a pause shorter than 2.5 s does not end it, and the count starts over', () {
    speak(const Duration(seconds: 1));
    for (var i = 0; i < 4; i++) {
      expect(quiet(const Duration(milliseconds: 2100)), isNull, reason: 'pause $i');
      expect(speak(const Duration(milliseconds: 600)), isNull, reason: 'phrase $i');
    }
    expect(quiet(const Duration(seconds: 3)), isNotNull);
  });

  test('the 100 ms tap buzz is not speech', () {
    feed(const Duration(milliseconds: 100), (_) => -20);
    expect(quiet(const Duration(seconds: 20)), isNull);
    expect(detector.heardSpeech, isFalse);
  });

  test('a click during the pause does not restart it', () {
    speak(const Duration(seconds: 1));
    expect(quiet(const Duration(seconds: 1)), isNull);
    feed(const Duration(milliseconds: 30), (_) => -25);
    expect(quiet(const Duration(milliseconds: 1600)), isNotNull);
  });

  test('speech resuming just before the limit is not cut off', () {
    speak(const Duration(seconds: 1));
    expect(quiet(const Duration(milliseconds: 2300)), isNull);
    expect(speak(const Duration(seconds: 2)), isNull);
  });

  test('a one-word question is heard', () {
    expect(feed(const Duration(milliseconds: 350), (_) => _speech), isNull);
    expect(quiet(const Duration(seconds: 3)), isNotNull);
  });

  test('steady noise in a loud room still lets the question end', () {
    final random = math.Random(7);
    double noise(int _) => -40 + random.nextDouble() * 5;
    expect(feed(const Duration(seconds: 4), noise), isNull);
    expect(feed(const Duration(seconds: 6), (i) => i % 30 < 22 ? -20 : noise(i)), isNull);
    expect(feed(const Duration(seconds: 6), noise), isNotNull);
  });

  test('someone talking without a break is never cut off', () {
    expect(speak(const Duration(seconds: 58)), isNull);
  });

  test('measures 16-bit samples', () {
    expect(VoiceSilenceDetector.levelDb(Int16List(160)), -96);
    expect(VoiceSilenceDetector.levelDb(Int16List.fromList(List.filled(160, 16384))), closeTo(-6.02, 0.01));
    expect(detector.addPcm(Int16List(0), 16000), isFalse);
  });
}
