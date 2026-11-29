import 'dart:async';

import 'package:flutter/foundation.dart';

import 'package:omi/backend/schema/transcript_segment.dart';

/// Performs a wall-clock seek on the detail player. [strict] selects the
/// no-gap-snap mapping (a transcript line tap); a scrub or reader reposition
/// snaps into the nearest captured span. [play] starts playback after the seek.
typedef ConversationPlaybackSeekHandler = Future<void> Function(double wallSeconds,
    {required bool play, required bool strict});

/// Pauses the detail player; the bar attaches it so a bounded listen (a
/// speaker clip) can stop at its end.
typedef ConversationPlaybackPauseHandler = Future<void> Function();

/// Whether the player can start strictly at a wall-clock point: it falls inside
/// a captured span of the audio the bar will play.
typedef ConversationPlayablePoint = bool Function(double wallSeconds);

/// A bounded stretch of the wall timeline played on its own: a speaker clip in
/// the naming sheet. Playback pauses when the playhead reaches [end].
@immutable
class PlaybackClip {
  const PlaybackClip({required this.start, required this.end});

  final double start;
  final double end;

  @override
  bool operator ==(Object other) => other is PlaybackClip && other.start == start && other.end == end;

  @override
  int get hashCode => Object.hash(start, end);
}

/// Playback state shared by the detail page's audio bar and its transcript.
///
/// The page owns and disposes this; the bottom bar attaches its seek handler
/// and reports player positions, and the transcript reads the highlight and
/// follow intent. Positions are wall-clock seconds — the same timeline the
/// transcript segments use — so silence and collapsed gaps behave the same on
/// both sides.
class ConversationPlaybackController extends ChangeNotifier {
  ConversationPlaybackController({List<TranscriptSegment> segments = const []}) : _segments = List.of(segments);

  List<TranscriptSegment> _segments;
  String? _currentSegmentId;
  String? _followTargetSegmentId;
  bool _isPlaying = false;
  bool _isLoaded = false;
  bool _isFollowing = true;
  int _followRequest = 0;
  int _intentGeneration = 0;

  /// Fine-grained playhead on the wall timeline; ticks on every position
  /// report without rebuilding the transcript.
  final ValueNotifier<double> wallPosition = ValueNotifier(0);

  /// The segment containing the playhead. Line widgets listen so a reader
  /// scroll can move the highlight without rebuilding the whole transcript.
  final ValueNotifier<String?> highlightedSegment = ValueNotifier<String?>(null);

  /// The clip playing from the speaker-naming sheet, or null. Cleared when it
  /// reaches its end, when playback stops, or by [stopClip].
  final ValueNotifier<PlaybackClip?> activeClip = ValueNotifier<PlaybackClip?>(null);

  /// The playhead has entered [activeClip]'s range since it started. Until
  /// then a stale position from before the clip's seek cannot end it.
  bool _clipEntered = false;

  /// Where the reader's view starts (the top visible line), last reported by a
  /// reader scroll. Tells the Back to Current pill which way the playing line is.
  double? _readerWall;
  bool _playingLineAbove = false;
  bool _failed = false;
  bool _clipFailed = false;
  ConversationPlaybackPauseHandler? _pauseHandler;
  ConversationPlayablePoint? _playableAt;

  double? _pendingWall;
  bool _pendingStrict = false;
  double? _pausedWall;
  bool _mapped = true;
  ConversationPlaybackSeekHandler? _seekHandler;

  bool _isDisposed = false;

  /// The segment containing the playhead on [start, end), or null through
  /// silence — never the nearest segment across a gap.
  String? get currentSegmentId => _currentSegmentId;

  /// Where the transcript should scroll while following: the containing
  /// segment, or the next one when the playhead sits in silence (the last one
  /// when it runs past the final segment).
  String? get followTargetSegmentId => _followTargetSegmentId;

  bool get isPlaying => _isPlaying;
  bool get isLoaded => _isLoaded;
  bool get isFollowing => _isFollowing;

  /// The detail player is in its two-row form: audio loaded and playing. The transcript's foot
  /// and the page's fade make room for the taller bar while this holds.
  bool get playerExpanded => _isLoaded && _isPlaying;

  /// The player could not load or play (the bar shows why). A clip in the
  /// naming sheet, which covers the bar, says so too.
  bool get playbackFailed => _failed;

  /// The last clip could not start: its line has no captured audio where the
  /// player would play it. Only the clip failed; the bar is untouched.
  bool get clipFailed => _clipFailed;

  /// A player is mounted that can say which points are playable. False while the
  /// bar is gone (the page drops it while the keyboard is up), when nothing could
  /// start a clip.
  bool get canPlay => _seekHandler != null && _playableAt != null;

  /// A clip starting at [wallSeconds] can play: a player is mounted and the
  /// point falls inside a captured span ([ConversationPlayablePoint]).
  bool canPlayAt(double wallSeconds) => canPlay && _playableAt!(wallSeconds);

  /// "Back to Current" is offered only while audio plays and the reader has
  /// taken the scroll away from the playing line. Paused, a reader scroll moves
  /// the read point itself ([readerMovedTo]), so there is nothing to go back to.
  bool get showBackToCurrent => _isLoaded && _isPlaying && !_isFollowing && _followTargetSegmentId != null;

  /// The playing line is above where the reader is looking (the pill points up);
  /// false when it is below or the reader has not scrolled.
  bool get playingLineAbove => _playingLineAbove;

  /// Bumped on every explicit follow trigger (line tap, scrub, back-to-current)
  /// so the transcript re-scrolls even when the target id did not change.
  int get followRequest => _followRequest;

  /// Monotonic intent counter: the bar compares it around awaited init/seek so
  /// only the latest user gesture lands.
  int get intentGeneration => _intentGeneration;

  bool get hasPending => _pendingWall != null;
  bool get pendingStrict => _pendingStrict;
  double? get pendingWallSeconds => _pendingWall;

  /// The wall point the next Play should start from. Right after a pause the
  /// paused position stands until the user scrolls again.
  double? get resumeWall => _pausedWall ?? _pendingWall;

  /// Consumes the pending point after the bar has applied it.
  void clearPending() {
    _pendingWall = null;
    _pendingStrict = false;
  }

  void updateSegments(List<TranscriptSegment> segments) {
    _segments = List.of(segments);
    // Deliberately no synchronous notifyListeners: callers invoke this from a
    // build. If the target ids move, the next reportPlayback picks it up.
    // While the player has no wall mapping, no line may be claimed current —
    // a rebuild must not re-mark one.
    if (_mapped) {
      _recomputeTargets();
    } else {
      _clearTargets();
    }
  }

  /// The bar's seek handler and, for clips, its [playableAt] check. Attaching or
  /// detaching changes [canPlay]; listeners hear about it once the current frame
  /// is done, since the bar attaches in initState and detaches in dispose.
  void attachSeekHandler(ConversationPlaybackSeekHandler handler, {ConversationPlayablePoint? playableAt}) {
    _seekHandler = handler;
    _playableAt = playableAt;
    _notifyAfterFrame();
  }

  void detachSeekHandler(ConversationPlaybackSeekHandler handler) {
    if (!identical(_seekHandler, handler)) return;
    _seekHandler = null;
    _playableAt = null;
    _notifyAfterFrame(clearClip: true);
  }

  /// Notifies (and clears the clip) after the current synchronous work: a
  /// widget's initState or dispose runs while the tree is locked, and a listener
  /// that rebuilds then would assert.
  void _notifyAfterFrame({bool clearClip = false}) {
    scheduleMicrotask(() {
      if (_isDisposed) return;
      if (clearClip && activeClip.value != null) activeClip.value = null;
      notifyListeners();
    });
  }

  void attachPauseHandler(ConversationPlaybackPauseHandler handler) {
    _pauseHandler = handler;
  }

  void detachPauseHandler(ConversationPlaybackPauseHandler handler) {
    if (identical(_pauseHandler, handler)) _pauseHandler = null;
  }

  /// The bar's load/play failure state, so surfaces over the bar can say so.
  void reportFailure(bool failed) {
    if (_isDisposed || _failed == failed) return;
    _failed = failed;
    // A failure while a clip plays pauses it too, so nothing keeps playing
    // behind the sheet.
    if (failed) stopClip();
    notifyListeners();
  }

  /// The bar could not map the active clip's start onto the audio. The clip
  /// ends and says so in the sheet; the bar keeps no failure and no pending
  /// point, so its own Play is unaffected.
  void reportClipUnplayable() {
    if (_isDisposed || activeClip.value == null) return;
    activeClip.value = null;
    _clipFailed = true;
    clearPending();
    notifyListeners();
  }

  /// Plays [start, end) of the wall timeline and pauses at [end]: a speaker
  /// clip. Seeks strict, like a line tap, so a clip never jumps into a later
  /// span. Tapping the playing clip again stops it ([stopClip]). Refused when
  /// no mounted player can play [start] ([canPlayAt]): it would never start.
  void playClip(double start, double end) {
    if (_isDisposed || end <= start || !canPlayAt(start)) return;
    if (_clipFailed) {
      _clipFailed = false;
      notifyListeners();
    }
    _seek(start, play: true, strict: true, clip: PlaybackClip(start: start, end: end));
  }

  /// Stops the clip that is playing, if any, and pauses the player.
  void stopClip() {
    if (_isDisposed || activeClip.value == null) return;
    activeClip.value = null;
    unawaited(_pauseHandler?.call() ?? Future<void>.value());
  }

  /// Ends the active clip when the playhead reaches its end, or when playback
  /// stopped after it began.
  void _trackClip(double wall, bool playing) {
    final clip = activeClip.value;
    if (clip == null) return;
    if (!_clipEntered) {
      if (playing && wall >= clip.start - 0.25 && wall < clip.end) _clipEntered = true;
      return;
    }
    if (!playing) {
      activeClip.value = null;
    } else if (wall >= clip.end || wall < clip.start - 0.25) {
      stopClip();
    }
  }

  /// Position/state report from the player, already mapped onto the wall
  /// timeline. Notifies only when the highlight, playing or loaded state
  /// changed — position ticks go through [wallPosition] alone — and only once
  /// every field is already updated. When the player has no wall mapping
  /// (parts without timestamps), [mapped] false drops the highlight targets:
  /// audio can still play, but no transcript line can be claimed as current.
  void reportPlayback({required double wallSeconds, required bool playing, required bool loaded, bool mapped = true}) {
    if (_isDisposed) return;
    wallPosition.value = wallSeconds;
    _mapped = mapped;
    var changed = mapped ? _recomputeTargets() : _clearTargets();
    if (loaded != _isLoaded) {
      _isLoaded = loaded;
      changed = true;
    }
    if (playing != _isPlaying) {
      if (_isPlaying && !playing) _pausedWall = wallSeconds;
      _isPlaying = playing;
      if (playing) _pausedWall = null;
      changed = true;
    }
    if (_refreshJumpDirection()) changed = true;
    if (changed) notifyListeners();
    _trackClip(wallSeconds, playing);
  }

  /// The player widget was torn down (dispose, conversation change, retry):
  /// playback state no longer exists, but the reader's point survives. The
  /// current wall becomes the resume point only when no newer pending intent
  /// or paused point already does. [notify] is off during widget disposal —
  /// listeners may already be gone.
  void playerDetached({bool notify = true}) {
    if (_isDisposed) return;
    if (_pendingWall == null && _pausedWall == null) _pausedWall = wallPosition.value;
    final changed = _isPlaying || _isLoaded;
    _isPlaying = false;
    _isLoaded = false;
    if (notify) {
      if (activeClip.value != null) activeClip.value = null;
      if (changed) notifyListeners();
    } else if (activeClip.value != null) {
      // Widget disposal: the clip's listeners must not rebuild inside it.
      _notifyAfterFrame(clearClip: true);
    }
  }

  /// A reader gesture owns the scroll: playback keeps going, following stops.
  void suspendFollowing() {
    if (_isDisposed || !_isFollowing) return;
    _isFollowing = false;
    _refreshJumpDirection();
    notifyListeners();
  }

  /// Scroll back to the current line and keep following it.
  void backToCurrent() {
    if (_isDisposed) return;
    _isFollowing = true;
    _followRequest++;
    _intentGeneration++;
    notifyListeners();
  }

  /// The user dragged or flung the transcript to [segment].
  ///
  /// While playing this only suspends following — the audio keeps its place.
  /// Paused or idle it becomes the new read point: the pending wall moves to
  /// the segment's start, the waveform playhead follows, and an already-loaded
  /// player seeks (without starting playback).
  void readerMovedTo(TranscriptSegment segment) {
    if (_isDisposed) return;
    _intentGeneration++;
    _readerWall = segment.start;
    if (_isPlaying) {
      final turned = _refreshJumpDirection();
      if (_isFollowing) {
        suspendFollowing();
      } else if (turned) {
        notifyListeners();
      }
      return;
    }
    _pausedWall = null;
    _pendingWall = segment.start;
    _pendingStrict = false;
    wallPosition.value = segment.start;
    _recomputeTargets();
    notifyListeners();
    // An unloaded reader scroll moves the read point without loading audio;
    // a loaded one repositions the paused player without starting playback.
    if (_isLoaded) unawaited(_invokeSeek(segment.start, play: false, strict: false));
  }

  /// An explicit playback seek: a transcript line tap ([strict], [play]), a
  /// waveform scrub, or a programmatic jump. Always resumes following and
  /// answers the gesture immediately: the wall playhead and targets move even
  /// before the player exists. When the player is not loaded yet the intent is
  /// also recorded as pending so a later Play applies it; [play] forwards to
  /// the seek handler anyway, which initializes the player then seeks.
  void seek(double wallSeconds, {bool play = false, bool strict = false}) =>
      _seek(wallSeconds, play: play, strict: strict, clip: null);

  /// [clip] is the clip this seek starts, set before the seek handler runs so
  /// the bar can tell a clip from a line tap; any other seek ends a clip.
  void _seek(double wallSeconds, {required bool play, required bool strict, required PlaybackClip? clip}) {
    if (_isDisposed) return;
    _intentGeneration++;
    _clipEntered = false;
    if (activeClip.value != clip) activeClip.value = clip;
    _pausedWall = null;
    // Pending is kept on every explicit seek — a stale in-flight seek must
    // never drop the newest intent; the bar clears it only after applying it.
    _pendingWall = wallSeconds;
    _pendingStrict = strict;
    wallPosition.value = wallSeconds;
    _recomputeTargets();
    _isFollowing = true;
    _followRequest++;
    notifyListeners();
    if (_isLoaded || play) {
      unawaited(_invokeSeek(wallSeconds, play: play, strict: strict));
    }
  }

  Future<void> _invokeSeek(double wallSeconds, {required bool play, required bool strict}) =>
      _seekHandler?.call(wallSeconds, play: play, strict: strict) ?? Future<void>.value();

  /// Recomputes which way the playing line lies from the reader's view; true
  /// when it flipped.
  bool _refreshJumpDirection() {
    final reader = _readerWall;
    final targetId = _followTargetSegmentId;
    var above = false;
    if (reader != null && targetId != null) {
      for (final segment in _segments) {
        if (segment.id == targetId) {
          above = segment.start < reader;
          break;
        }
      }
    }
    if (above == _playingLineAbove) return false;
    _playingLineAbove = above;
    return true;
  }

  bool _clearTargets() {
    if (_currentSegmentId == null && _followTargetSegmentId == null) return false;
    _currentSegmentId = null;
    _followTargetSegmentId = null;
    _syncHighlight(null);
    return true;
  }

  void _syncHighlight(String? id) {
    if (highlightedSegment.value != id) highlightedSegment.value = id;
  }

  bool _recomputeTargets() {
    final wall = wallPosition.value;
    String? current;
    String? follow;
    for (final segment in _segments) {
      if (wall >= segment.start && wall < segment.end) {
        current = segment.id;
        break;
      }
    }
    if (current != null) {
      follow = current;
    } else {
      for (final segment in _segments) {
        if (segment.start > wall) {
          follow = segment.id;
          break;
        }
      }
      follow ??= _segments.isEmpty ? null : _segments.last.id;
    }
    if (current != _currentSegmentId || follow != _followTargetSegmentId) {
      _currentSegmentId = current;
      _followTargetSegmentId = follow;
      _syncHighlight(current);
      return true;
    }
    return false;
  }

  @override
  void dispose() {
    _isDisposed = true;
    wallPosition.dispose();
    highlightedSegment.dispose();
    activeClip.dispose();
    super.dispose();
  }
}
