import 'package:omi/utils/audio/audio_timeline_mapper.dart';

/// How far the detail player's skip buttons move, in seconds of heard audio.
const double kPlaybackSkipSeconds = 15;

/// The detail player's playback speeds, slowest first. 1× is the default.
const List<double> kPlaybackSpeeds = [0.75, 1.0, 1.25, 1.5, 1.75, 2.0];

/// [value] snapped to the nearest offered speed; anything unusable (a stored
/// value from another build, NaN, zero) reads as 1×.
double normalizePlaybackSpeed(double value) {
  if (!value.isFinite || value <= 0) return 1.0;
  var best = kPlaybackSpeeds.first;
  for (final speed in kPlaybackSpeeds) {
    if ((speed - value).abs() < (best - value).abs()) best = speed;
  }
  return best;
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
