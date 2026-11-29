import 'package:omi/utils/audio/audio_timeline_mapper.dart';

/// How far the detail player's skip buttons move, in seconds of heard audio.
const double kPlaybackSkipSeconds = 15;

/// The detail player's playback speeds, in the order a tap cycles through them. 1× is the default.
const List<double> kPlaybackSpeeds = [1.0, 1.5, 2.0];

/// [value] when it is one of [kPlaybackSpeeds]; anything else (a speed stored by an earlier
/// build, such as 1.25, or NaN) reads as 1×.
double normalizePlaybackSpeed(double value) => kPlaybackSpeeds.contains(value) ? value : 1.0;

/// The speed one tap moves to from [current]: 1× → 1.5× → 2× → 1×.
double nextPlaybackSpeed(double current) {
  final index = kPlaybackSpeeds.indexOf(normalizePlaybackSpeed(current));
  return kPlaybackSpeeds[(index + 1) % kPlaybackSpeeds.length];
}

/// The wall-clock point a skip of [deltaSeconds] from [currentWall] lands on.
///
/// The skip is measured in heard audio, not wall time: the dense artifact has
/// silence between parts collapsed out, so "back 15 s" replays the last
/// fifteen seconds the listener heard even when a long gap sits between them.
/// Measured on the wall clock instead, a skip that lands inside a collapsed
/// gap would snap forward to the span after it, and Back could leave the
/// playhead where it was. The result is clamped to the start and end of the
/// captured audio and returned on the wall timeline, which is what
/// `ConversationPlaybackController.seek` takes.
///
/// Without a [mapper] (parts that cannot be placed in time) the skip runs on
/// the wall clock, clamped to [0, wallEnd].
double skipWallTarget({
  required double currentWall,
  required double deltaSeconds,
  required AudioTimelineMapper? mapper,
  required double wallEnd,
}) {
  if (mapper == null || mapper.isEmpty) {
    final end = wallEnd > 0 ? wallEnd : 0.0;
    return (currentWall + deltaSeconds).clamp(0.0, end).toDouble();
  }
  final artifact = mapper.wallToArtifact(currentWall);
  final target = (artifact + deltaSeconds).clamp(0.0, mapper.capturedDuration).toDouble();
  return mapper.artifactToWall(target);
}
