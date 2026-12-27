import 'dart:convert';
import 'dart:math';

import 'package:collection/collection.dart';
import 'package:omi/utils/platform/platform_manager.dart';
import 'package:flutter/foundation.dart';
import 'package:flutter/material.dart';
import 'package:flutter/rendering.dart'
    show
        RenderAbstractViewport,
        RenderBox,
        RenderObject,
        RenderParagraph,
        RenderViewport,
        ViewportOffset,
        RenderSliverMultiBoxAdaptor,
        ScrollDirection,
        SliverMultiBoxAdaptorParentData;
import 'package:flutter/scheduler.dart';
import 'package:flutter/services.dart';
import 'package:flutter/gestures.dart' show HitTestResult, kTouchSlop, PointerDownEvent, PointerMoveEvent;

import 'package:omi/backend/schema/person.dart';
import 'package:omi/backend/schema/transcript_segment.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/gen/assets.gen.dart';
import 'package:omi/widgets/speaker_label.dart';
import 'package:omi/widgets/speaker_label_badge.dart';
import 'package:omi/providers/people_provider.dart';
import 'package:omi/utils/constants.dart';
import 'package:omi/utils/l10n_extensions.dart';
import 'package:provider/provider.dart';
import 'package:omi/services/experiments/experimental_design.dart';
import 'package:omi/ui/ui.dart';

part 'transcript_playback_scroll.dart';
part 'transcript_rows_viewport.dart';

// Use speaker colors from person.dart for bubble colors
final List<Color> _speakerColors = speakerColors;

typedef TranscriptSegmentBuilder = Widget Function(BuildContext context, TranscriptSegment segment, int index);

class TranscriptWidget extends StatefulWidget {
  final List<TranscriptSegment> segments;
  final bool unresolvedSpeakers;
  final bool horizontalMargin;
  final bool topMargin;
  final bool separator;
  final bool canDisplaySeconds;
  final bool isConversationDetail;
  final double bottomMargin;
  final Function(String, int)? editSegment;
  final List<String> taggingSegmentIds;
  final String searchQuery;
  final int currentResultIndex;
  final Function(ScrollController)? onScrollControllerReady;
  final VoidCallback? onTapWhenSearchEmpty;
  final Function(TranscriptSegment)? onSegmentTap;
  final Function(int segmentIndex)? onEditSegmentText;

  /// Keeps the newest line in view while the reader is at the end: new lines, and growth of
  /// [trailingItem], scroll the list to its end. A reader who scrolls away is left where they are and
  /// gets a jump-to-latest button; returning to the end (by hand or with the button) resumes the
  /// follow. The Listening page passes it always; the conversation page ([isConversationDetail])
  /// passes it only while its conversation is still in progress.
  final bool followLatest;
  final TranscriptScrollState? scrollState;
  final double jumpToLatestButtonBottom;

  /// Must change whenever the segments' ids or text change without the list instance or its length
  /// changing (an in-place edit). An update with the same list instance, length, version, leading
  /// items and layout identity skips re-indexing segment keys, so a caller that edits [segments] in
  /// place at constant length and keeps the default 0 leaves stale keys. Pass a fresh list instead.
  final int contentVersion;
  final String layoutIdentity;
  final List<Widget> leadingItems;
  final List<String> leadingItemIds;
  final Widget? trailingItem;
  final TranscriptSegmentBuilder? segmentBuilder;

  /// Lines shown before the server has them (custom STT provider text): drawn faded and inert,
  /// since they carry no server id for speaker or playback actions.
  final bool Function(TranscriptSegment segment)? isProvisional;

  /// Counts render objects inspected by scroll geometry reporting in tests.
  @visibleForTesting
  final VoidCallback? onScrollGeometryProbe;
  @visibleForTesting
  final VoidCallback? onScrollRevealProbe;

  /// Playback sync: the line containing the playhead is highlighted, and while
  /// [followCurrentSegment] the list keeps [followTargetSegmentId] near the top
  /// third. [playbackFollowRequest] re-triggers the scroll even when the target
  /// did not change (line tap, scrub, back-to-current).
  final String? currentSegmentId;

  /// When set, the current-line highlight follows this listenable and does not
  /// require the list to rebuild. [currentSegmentId] is the fallback.
  final ValueListenable<String?>? highlightedSegment;
  final String? followTargetSegmentId;
  final bool followCurrentSegment;
  final int playbackFollowRequest;

  /// The reader's gestures: fired once per drag on [onUserScroll], and with the
  /// topmost partially-visible segment during drags and at ballistic end on
  /// [onTopVisibleSegmentChanged]. Programmatic scrolls fire neither.
  final VoidCallback? onUserScroll;
  final ValueChanged<TranscriptSegment>? onTopVisibleSegmentChanged;

  /// "Yes" / "Not <name>" under the first line Omi named by voice. Both null hides the question
  /// and leaves only the Likely badge.
  final void Function(TranscriptSegment segment)? onConfirmSpeakerLabel;
  final void Function(TranscriptSegment segment)? onRejectSpeakerLabel;

  /// Selection mode of a saved conversation's lines: non-null [selectedSegmentIds] shows a check on
  /// every line, and a tap anywhere on a line toggles it instead of playing, naming or selecting text.
  final Set<String>? selectedSegmentIds;
  final ValueChanged<TranscriptSegment>? onToggleSegmentSelection;

  /// A press held on a line, with where the finger is on screen. When set, holding a line no longer
  /// selects its text: the caller opens its own menu there (experimental design).
  /// [lineRect] is where the line is on screen.
  final void Function(TranscriptSegment segment, Offset globalPosition, Rect lineRect)? onSegmentLongPress;

  /// When the conversation started. A saved conversation's lines show their clock time
  /// ("12:40 PM") from it; without it they show the offset into the recording.
  final DateTime? startedAt;

  const TranscriptWidget({
    super.key,
    required this.segments,
    this.unresolvedSpeakers = false,
    this.horizontalMargin = true,
    this.topMargin = true,
    this.separator = true,
    this.canDisplaySeconds = true,
    this.isConversationDetail = false,
    this.bottomMargin = 200,
    this.editSegment,
    this.taggingSegmentIds = const [],
    this.searchQuery = '',
    this.currentResultIndex = -1,
    this.onScrollControllerReady,
    this.onTapWhenSearchEmpty,
    this.onSegmentTap,
    this.onEditSegmentText,
    this.followLatest = false,
    this.scrollState,
    this.jumpToLatestButtonBottom = 16,
    this.contentVersion = 0,
    this.layoutIdentity = 'transcript',
    this.leadingItems = const [],
    this.leadingItemIds = const [],
    this.trailingItem,
    this.segmentBuilder,
    this.isProvisional,
    this.onScrollGeometryProbe,
    this.onScrollRevealProbe,
    this.onConfirmSpeakerLabel,
    this.onRejectSpeakerLabel,
    this.startedAt,
    this.currentSegmentId,
    this.highlightedSegment,
    this.followTargetSegmentId,
    this.followCurrentSegment = false,
    this.playbackFollowRequest = 0,
    this.onUserScroll,
    this.onTopVisibleSegmentChanged,
    this.selectedSegmentIds,
    this.onToggleSegmentSelection,
    this.onSegmentLongPress,
  }) : assert(leadingItems.length == leadingItemIds.length);

  /// Read after layout on the first detail result. Only inspect mounted rows and count a
  /// nonempty text paragraph hit on screen, excluding cached or overlay-obscured rows.
  static String? visiblePassageEndId(GlobalKey key, double endSeconds) {
    final state = key.currentState;
    if (state is! _TranscriptWidgetState || !state._scrollController.hasClients) return null;
    final viewId = View.of(state.context).viewId;
    for (final entry in state._builtSegmentRows()) {
      final segment = state.widget.segments[entry.index];
      if (!segment.start.isFinite ||
          !segment.end.isFinite ||
          segment.end <= segment.start ||
          segment.id.isEmpty ||
          (segment.end - endSeconds).abs() > 0.05 ||
          segment.text.trim().isEmpty) {
        continue;
      }
      bool hitText(RenderObject node) {
        if (node is RenderParagraph && node.hasSize && node.text.toPlainText().contains(segment.text.trim())) {
          final hit = HitTestResult();
          WidgetsBinding.instance.hitTestInView(hit, node.localToGlobal(node.size.center(Offset.zero)), viewId);
          return hit.path.any((entry) => identical(entry.target, node));
        }
        var hit = false;
        node.visitChildren((child) {
          if (!hit) hit = hitText(child);
        });
        return hit;
      }

      if (hitText(entry.row)) return segment.id;
    }
    return null;
  }

  /// The clear space every transcript keeps under its last row, on top of [bottomMargin].
  static const double footerHeight = 120;
  static const double provisionalOpacity = 0.6;

  /// A provisional line's look: faded, and inert since it has no server id to act on.
  static Widget provisional(Widget line) =>
      // omi-perf-allow: list-item-layer -- only unechoed provider lines get the layer, a few at a time
      IgnorePointer(child: Opacity(opacity: provisionalOpacity, child: line));

  @override
  State<TranscriptWidget> createState() => _TranscriptWidgetState();
}

class TranscriptScrollState {
  bool hasPosition = false;
  double offset = 0;
  bool isAtBottom = true;
  String? anchorSegmentId;
  int anchorSegmentIndex = 0;
  double anchorViewportOffset = 0;
  String? layoutIdentity;
  String? liveBoundarySegmentId;

  void update({
    required double offset,
    required bool isAtBottom,
    String? anchorSegmentId,
    int? anchorSegmentIndex,
    double? anchorViewportOffset,
    String? layoutIdentity,
  }) {
    hasPosition = true;
    this.offset = offset;
    this.isAtBottom = isAtBottom;
    if (anchorSegmentId != null) this.anchorSegmentId = anchorSegmentId;
    if (anchorSegmentIndex != null) this.anchorSegmentIndex = anchorSegmentIndex;
    if (anchorViewportOffset != null) this.anchorViewportOffset = anchorViewportOffset;
    if (layoutIdentity != null) this.layoutIdentity = layoutIdentity;
  }
}

/// Owns live-transcript scroll intent for one mounted page.
///
/// A new page gets a fresh store and therefore starts at the live edge. The
/// same page can still reuse its position when its transcript switches between
/// the text-only and photo timeline layouts.
class TranscriptScrollStateStore {
  String? _sessionId;
  TranscriptScrollState _state = TranscriptScrollState();

  TranscriptScrollState forSession(String sessionId) {
    if (_sessionId != sessionId) {
      _sessionId = sessionId;
      _state = TranscriptScrollState();
    }
    return _state;
  }
}

class _TranscriptWidgetState extends State<TranscriptWidget> {
  // Cache for person data to avoid repeated lookups
  // Cache for decoded text to avoid repeated decoding
  final Map<String, String> _decodedTextCache = {};

  // ScrollController to enable proper scrolling
  late final ScrollController _scrollController;

  // Playback-follow state: the last scrolled-to target and the last honoured
  // follow request, plus the generation that cancels an in-flight locate when
  // the reader takes the scroll back.
  String? _lastFollowTargetId;
  int _lastFollowRequest = -1;
  int _locateGeneration = 0;
  bool _userGestureNotified = false;
  TranscriptSegment? _lastReportedTopSegment;

  // Auto-scroll state management
  bool _userHasScrolled = false;
  bool _isAutoScrolling = false;
  bool _userInterruptedAutoScroll = false;
  bool _isUserScrolling = false;
  bool _isRestoringAnchor = false;
  bool _pendingAnchorRestore = false;
  bool _isAtBottom = true;
  bool _followAgain = false;
  // The conversation page's list is not painted while it is being placed at its end (on opening,
  // and when its lines first arrive), so the reader never sees it travel there.
  bool _placingAtEnd = false;
  bool _followingToEnd = false;
  Future<void>? _activeFollow;
  // Reader drag tracking: while a programmatic follow owns the scrollable,
  // the scrollable may ignore pointers or replace its recognizers, orphaning
  // a pending drag. The ancestor Listener below recovers that gesture.
  int? _readerDragPointer;
  Offset? _lastReaderPointerPosition;
  double _readerDragTravel = 0;
  bool _readerDragTakenOverByNative = false;
  bool _readerDragRecovered = false;

  // Search result tracking
  final Map<String, GlobalKey> _segmentKeys = {};
  final Map<String, int> _segmentIndices = {};
  final GlobalKey _listKey = GlobalKey();
  final List<RenderSliverMultiBoxAdaptor> _cachedListSlivers = [];
  final _liveCenterKey = const ValueKey('transcript_live_center');
  String? _liveBoundaryId;

  bool get _endAnchored => widget.followLatest && !widget.isConversationDetail;

  bool _isProvisional(TranscriptSegment segment) => widget.isProvisional?.call(segment) ?? false;

  // A provisional line retires when its echo arrives, so it cannot anchor the live boundary.
  String? _lastSettledSegmentId() => widget.segments.lastWhereOrNull((segment) => !_isProvisional(segment))?.id;

  // Keep the origin before the initially newest segment. Older rows grow upward;
  // appends grow downward without moving a reader's existing scroll coordinates.
  int get _liveBoundary {
    final index = _segmentIndices[_liveBoundaryId] ?? widget.segments.length;
    return widget.leadingItems.length + index + 1;
  }

  final List<GlobalKey> _matchKeys = [];
  int _previousSearchResultIndex = -1;

  Color _getSpeakerBubbleColor(bool isUser, int speakerId, Person? person) {
    if (OmiColors.isLight) {
      if (isUser) return OmiColors.surface2;
      // Keep anonymous speaker bubbles quiet on the light canvas. Known
      // speakers use a pale tint of their speaker colour so their bubbles remain
      // distinct without carrying the dark, saturated fill from dark mode.
      if (person == null) return OmiColors.surface2;
      final colorIndex = (person.colorIdx ?? speakerId) % _speakerColors.length;
      return Color.alphaBlend(_speakerColors[colorIndex].withValues(alpha: 0.15), OmiColors.surface1);
    }
    if (isUser) return OmiColors.surface3;
    final colorIndex = (person?.colorIdx ?? speakerId) % _speakerColors.length;
    return _speakerColors[colorIndex].withValues(alpha: 0.8);
  }

  Color _getSpeakerAvatarColor(bool isUser, int speakerId, Person? person) {
    if (isUser || speakerId == omiSpeakerId) return OmiColors.surface2;
    final colorIndex = (person?.colorIdx ?? speakerId) % _speakerColors.length;
    return _speakerColors[colorIndex].withValues(alpha: 0.3);
  }

  Widget _getSpeakerAvatar(int speakerId, bool isUser, Person? person) {
    if (speakerId == omiSpeakerId) {
      return Image.asset(Assets.images.herologo.path, height: 16, width: 16);
    }
    if (isUser) {
      return Image.asset(Assets.images.speaker0Icon.path, width: 24, height: 24);
    }
    // Always modulo by speakerImagePath.length to prevent index out of bounds
    final imageIndex = person != null
        ? (person.colorIdx ?? person.id.hashCode.abs()) % speakerImagePath.length
        : speakerId % speakerImagePath.length;
    return Image.asset(speakerImagePath[imageIndex], width: 24, height: 24);
  }

  @override
  void initState() {
    super.initState();
    _liveBoundaryId = widget.scrollState?.liveBoundarySegmentId ?? _lastSettledSegmentId();
    widget.scrollState?.liveBoundarySegmentId = _liveBoundaryId;
    final savedState = widget.scrollState;
    final shouldRestorePosition = savedState?.hasPosition == true && !savedState!.isAtBottom;
    final canUseRawOffset = savedState?.layoutIdentity == null || savedState?.layoutIdentity == widget.layoutIdentity;
    _pendingAnchorRestore = shouldRestorePosition && !canUseRawOffset;
    _scrollController = ScrollController(
      initialScrollOffset: shouldRestorePosition && canUseRawOffset ? savedState.offset : 0,
    );
    _userHasScrolled = shouldRestorePosition;
    _isAtBottom = !shouldRestorePosition;
    _syncSegmentKeys();
    _rebuildMatchKeys();

    // Add scroll listener to detect manual scrolling
    _scrollController.addListener(_onScroll);

    // Notify parent about scroll controller
    widget.onScrollControllerReady?.call(_scrollController);

    // A live transcript opens at its latest line; a saved conversation reads from the top.
    if ((widget.segments.isNotEmpty || widget.leadingItems.isNotEmpty || widget.trailingItem != null) &&
        widget.followLatest) {
      WidgetsBinding.instance.addPostFrameCallback((_) {
        if (!mounted) return;
        if (widget.followLatest && _userHasScrolled) {
          if (canUseRawOffset) {
            _setIsAtBottom(false);
          } else {
            _restoreAnchor();
          }
        } else if (widget.isConversationDetail) {
          _placeAtEndUnseen();
        } else {
          _scrollToBottomGently(animated: false);
        }
      });
      // Opening is a placement, not a movement: the page appears at its latest line.
      _placingAtEnd = widget.isConversationDetail && !_userHasScrolled;
    }

    if (widget.followCurrentSegment && widget.followTargetSegmentId != null) {
      WidgetsBinding.instance.addPostFrameCallback((_) {
        if (mounted) _followPlaybackTarget();
      });
    }
  }

  void _syncSegmentKeys() {
    _segmentIndices
      ..clear()
      ..addEntries(widget.segments.indexed.map((entry) => MapEntry(entry.$2.id, entry.$1)));
    final currentIds = _segmentIndices.keys.toSet();
    _segmentKeys.removeWhere((id, _) => !currentIds.contains(id));
    for (final segment in widget.segments) {
      _segmentKeys.putIfAbsent(segment.id, GlobalKey.new);
    }
  }

  void _rebuildMatchKeys() {
    _matchKeys.clear();
    if (widget.searchQuery.isEmpty) {
      _matchOffsetKey = null;
      _matchOffsetCache = const [0];
      _matchedTexts = const [];
      return;
    }
    final offsets = _matchOffsets();
    for (var i = 0; i < offsets.last; i++) {
      _matchKeys.add(GlobalKey());
    }
  }

  // The first search result index of each segment (plus the total), so a row
  // finds its results without counting every line above it.
  List<int> _matchOffsetCache = const [0];
  ({List<TranscriptSegment> segments, int length, int version, int edits, String query})? _matchOffsetKey;

  // A line edited in place (an optimistic text edit or its rollback) keeps the list, its length and
  // the caller's version, so the offsets also key on this revision, bumped when [_matchedTexts] no
  // longer match the lines. Stale offsets let two rows claim the same result index and GlobalKey.
  int _segmentEditRevision = 0;
  List<String> _matchedTexts = const [];

  bool _segmentTextsEditedInPlace() {
    final segments = widget.segments;
    if (!identical(_matchOffsetKey?.segments, segments) || _matchedTexts.length != segments.length) return false;
    for (var i = 0; i < segments.length; i++) {
      final text = segments[i].text;
      if (!identical(text, _matchedTexts[i]) && text != _matchedTexts[i]) return true;
    }
    return false;
  }

  List<int> _matchOffsets() {
    final key = (
      segments: widget.segments,
      length: widget.segments.length,
      version: widget.contentVersion,
      edits: _segmentEditRevision,
      query: widget.searchQuery,
    );
    final previous = _matchOffsetKey;
    if (previous != null &&
        identical(previous.segments, key.segments) &&
        previous.length == key.length &&
        previous.version == key.version &&
        previous.edits == key.edits &&
        previous.query == key.query) {
      return _matchOffsetCache;
    }
    _matchOffsetKey = key;
    _matchedTexts = [for (final segment in widget.segments) segment.text];
    return _matchOffsetCache = transcriptMatchOffsets(
      widget.segments.map((s) => _getDecodedText(s.text)),
      widget.searchQuery,
    );
  }

  @override
  void didUpdateWidget(TranscriptWidget oldWidget) {
    super.didUpdateWidget(oldWidget);
    _liveBoundaryId ??= _lastSettledSegmentId();
    widget.scrollState?.liveBoundarySegmentId = _liveBoundaryId;

    final contentChanged = widget.contentVersion != oldWidget.contentVersion ||
        widget.segments.length != oldWidget.segments.length ||
        widget.leadingItems.length != oldWidget.leadingItems.length ||
        widget.layoutIdentity != oldWidget.layoutIdentity;
    if (widget.followLatest && !oldWidget.followLatest && widget.isConversationDetail && _scrollController.hasClients) {
      // The follow was off (a line was playing, lines were being chosen): take the reader's place as
      // it is now, so the follow resumes only for a reader who is at the end.
      final position = _scrollController.position;
      _isAtBottom = position.maxScrollExtent - position.pixels <= 24;
      _userHasScrolled = !_isAtBottom;
      _userInterruptedAutoScroll = false;
    }
    // A saved conversation is read from where the reader is; one still in progress follows its end.
    final shouldFollow = !_userHasScrolled && (widget.followLatest || !widget.isConversationDetail);

    if (contentChanged && !shouldFollow) _pendingAnchorRestore = true;
    // The same list at the same length and version holds the ids already indexed. A live capture
    // re-renders this widget on every capture notify; re-indexing every line each time is
    // O(transcript) per notify.
    if (contentChanged || !identical(widget.segments, oldWidget.segments)) _syncSegmentKeys();

    if (widget.followCurrentSegment &&
        (widget.followTargetSegmentId != oldWidget.followTargetSegmentId ||
            widget.playbackFollowRequest != oldWidget.playbackFollowRequest)) {
      WidgetsBinding.instance.addPostFrameCallback((_) {
        if (mounted) _followPlaybackTarget();
      });
    }

    if (widget.searchQuery.isNotEmpty) {
      if (_segmentTextsEditedInPlace()) _segmentEditRevision++;
      if (widget.searchQuery == oldWidget.searchQuery) {
        // New lines or an edited line move the results: one key per result, never one shared by two.
        if (_matchOffsets().last != _matchKeys.length) _rebuildMatchKeys();
      }
    }

    if (widget.searchQuery != oldWidget.searchQuery) {
      _rebuildMatchKeys();
      _previousSearchResultIndex = -1;

      if (widget.searchQuery.isNotEmpty && widget.currentResultIndex >= 0) {
        WidgetsBinding.instance.addPostFrameCallback((_) {
          _scrollToSearchResult();
        });
      }
    }

    if (contentChanged) {
      // The lines of a conversation in progress arriving for the first time are an opening too.
      final firstLines = shouldFollow &&
          widget.followLatest &&
          widget.isConversationDetail &&
          oldWidget.segments.isEmpty &&
          widget.segments.isNotEmpty;
      if (firstLines) _placingAtEnd = true;
      WidgetsBinding.instance.addPostFrameCallback((_) {
        if (!mounted) return;
        if (firstLines) {
          _placeAtEndUnseen();
        } else if (shouldFollow) {
          _scrollToBottomGently();
        } else {
          _restoreAnchor();
        }
      });
    }

    // Handle search result navigation
    if (widget.currentResultIndex != _previousSearchResultIndex &&
        widget.currentResultIndex >= 0 &&
        widget.searchQuery.isNotEmpty) {
      _previousSearchResultIndex = widget.currentResultIndex;
      WidgetsBinding.instance.addPostFrameCallback((_) {
        _scrollToSearchResult();
      });
    }
  }

  @override
  void dispose() {
    _scrollController.removeListener(_onScroll);
    _scrollController.dispose();
    super.dispose();
  }

  void _onScroll() {
    if (!_scrollController.hasClients) return;

    final currentScroll = _scrollController.offset;
    final distanceFromBottom = _scrollController.position.maxScrollExtent - currentScroll;
    final isAtBottom = distanceFromBottom <= 24;
    if (!_isAutoScrolling && !_isRestoringAnchor && !_pendingAnchorRestore) {
      // Record the reader's intent on the first pixel of a drag. A live update
      // can arrive before Flutter emits the corresponding idle notification.
      final wasUserHasScrolled = _userHasScrolled;
      _userHasScrolled = !isAtBottom;
      if (isAtBottom && wasUserHasScrolled) {
        // The reader is demonstrably back at the live edge: a stale interrupt
        // from an earlier gesture must not keep blocking follow.
        _userInterruptedAutoScroll = false;
        widget.scrollState?.update(offset: currentScroll, isAtBottom: true, layoutIdentity: widget.layoutIdentity);
      }
    }
    // A follow in flight is on its way to the end: the jump button must not flash while it travels.
    if (!_followingToEnd || isAtBottom) _setIsAtBottom(isAtBottom);
  }

  /// Places the list at its end with nothing painted until it is there. A long list measures its
  /// rows as it reaches them, so the placement can take a few frames; the reader sees only the result.
  Future<void> _placeAtEndUnseen() async {
    if (!_placingAtEnd) setState(() => _placingAtEnd = true);
    try {
      await _scrollToBottomGently(animated: false);
    } finally {
      if (mounted) setState(() => _placingAtEnd = false);
    }
  }

  /// Cancels any in-flight follow on behalf of a reader gesture.
  ///
  /// Setting the flags alone is not enough: the running `animateTo` keeps
  /// driving the Scrollable and can yank the reader back to the live edge.
  /// Stopping at the current offset kills the driven activity immediately, and
  /// clearing [_activeFollow] lets a later follow (e.g. the jump button) start
  /// fresh instead of awaiting this cancelled one.
  void _interruptAutoScroll() {
    _userInterruptedAutoScroll = true;
    _followAgain = false;
    _activeFollow = null;
    if (_isAutoScrolling && _scrollController.hasClients) {
      _scrollController.jumpTo(_scrollController.offset);
    }
    _isAutoScrolling = false;
  }

  void _onReaderPointerDown(PointerDownEvent event) {
    if (_readerDragPointer != null) return;
    _readerDragPointer = event.pointer;
    _lastReaderPointerPosition = event.position;
    _readerDragTravel = 0;
    _readerDragTakenOverByNative = false;
    _readerDragRecovered = false;
  }

  void _onReaderPointerMove(PointerMoveEvent event) {
    if (_readerDragPointer != event.pointer) return;
    final last = _lastReaderPointerPosition;
    _lastReaderPointerPosition = event.position;
    if (last == null || !_scrollController.hasClients) return;

    final dy = event.position.dy - last.dy;
    if (_readerDragTakenOverByNative) return;

    if (_readerDragRecovered) {
      // The scrollable never saw this pointer's down event, so it cannot
      // drive the gesture natively; carry the drag manually.
      _driveReaderDrag(dy);
      return;
    }

    final programmaticScrollActive = _isAutoScrolling || _isRestoringAnchor || _pendingAnchorRestore;
    _readerDragTravel += dy.abs();
    if (!programmaticScrollActive || _readerDragTravel <= kTouchSlop) return;

    // A reader drag against a running programmatic scroll must interrupt it:
    // while a driven activity owns the scrollable this gesture may never be
    // delivered as a native drag, and the follow would yank the reader back
    // to the live edge and re-pin.
    _pendingAnchorRestore = false;
    _isUserScrolling = true;
    _userHasScrolled = true;
    _readerDragRecovered = true;
    _interruptAutoScroll();
    _noteUserGesture();
    _driveReaderDrag(dy);
  }

  void _driveReaderDrag(double dy) {
    if (!_scrollController.hasClients) return;
    final position = _scrollController.position;
    _scrollController.jumpTo((_scrollController.offset - dy).clamp(position.minScrollExtent, position.maxScrollExtent));
    _reportTopVisibleSegment();
  }

  void _endReaderDrag(int pointer) {
    if (_readerDragPointer != pointer) return;
    final recovered = _readerDragRecovered && !_readerDragTakenOverByNative;
    _readerDragPointer = null;
    _lastReaderPointerPosition = null;
    _readerDragTravel = 0;
    _readerDragTakenOverByNative = false;
    _readerDragRecovered = false;
    if (recovered && _isUserScrolling && !_isAutoScrolling && !_isRestoringAnchor) {
      _isUserScrolling = false;
      _captureCurrentPosition();
      _userGestureEnded();
    }
  }

  Future<void> _restoreAnchor() async {
    if (!_scrollController.hasClients) return;
    final scrollState = widget.scrollState;
    if (_isUserScrolling) {
      // The reader's active gesture owns the position; it re-anchors on its
      // own when the gesture goes idle.
      _pendingAnchorRestore = false;
      return;
    }
    if (scrollState == null || scrollState.isAtBottom || widget.segments.isEmpty) {
      _pendingAnchorRestore = false;
      _captureCurrentPosition();
      return;
    }

    var anchorIndex = widget.segments.indexWhere((segment) => segment.id == scrollState.anchorSegmentId);
    if (anchorIndex < 0) {
      anchorIndex = scrollState.anchorSegmentIndex.clamp(0, widget.segments.length - 1).toInt();
    }
    final anchorId = widget.segments[anchorIndex].id;

    _isAutoScrolling = true;
    _isRestoringAnchor = true;
    try {
      for (var attempt = 0; attempt < 20; attempt++) {
        if (!mounted || !_scrollController.hasClients || _isUserScrolling) return;
        final anchorContext = _segmentKeys[anchorId]?.currentContext;
        final anchor = anchorContext?.findRenderObject();
        if (anchor is RenderBox) {
          final anchorViewportOffset = _viewportTopOf(anchor);
          final correction = anchorViewportOffset - scrollState.anchorViewportOffset;
          if (correction.abs() <= 0.5) break;
          final target = (_scrollController.offset + correction).clamp(
            _scrollController.position.minScrollExtent,
            _scrollController.position.maxScrollExtent,
          );
          _scrollController.jumpTo(target);
          await WidgetsBinding.instance.endOfFrame;
          continue;
        }

        final itemIndex = widget.leadingItems.length + anchorIndex + 1;
        final itemCount = widget.leadingItems.length + widget.segments.length + 2;
        final fraction = itemIndex / max(1, itemCount - 1);
        _scrollController.jumpTo(_scrollController.position.minScrollExtent +
            (_scrollController.position.maxScrollExtent - _scrollController.position.minScrollExtent) * fraction);
        await WidgetsBinding.instance.endOfFrame;
      }
    } finally {
      _pendingAnchorRestore = false;
      _isRestoringAnchor = false;
      _isAutoScrolling = false;
    }

    if (!mounted || !_scrollController.hasClients) return;
    _userHasScrolled = true;
    scrollState.update(
      offset: _scrollController.offset,
      isAtBottom: false,
      anchorSegmentId: anchorId,
      anchorSegmentIndex: anchorIndex,
      anchorViewportOffset: scrollState.anchorViewportOffset,
      layoutIdentity: widget.layoutIdentity,
    );
    _setIsAtBottom(false);
  }

  void _setIsAtBottom(bool value) {
    if (_isAtBottom == value || !mounted) return;
    // Saved transcripts have no jump-to-latest control. Updating their scroll
    // bookkeeping must not rebuild the list and its whole-transcript resolver.
    if (widget.followLatest) {
      setState(() => _isAtBottom = value);
    } else {
      _isAtBottom = value;
    }
  }

  Future<void> _runFollowToBottom({required bool animated}) async {
    if (MediaQuery.maybeDisableAnimationsOf(context) ?? false) animated = false;
    _isAutoScrolling = true;
    _followingToEnd = true;
    _userInterruptedAutoScroll = false;
    var firstPass = true;
    try {
      do {
        _followAgain = false;

        // ListView.builder refines maxScrollExtent as previously lazy rows are
        // laid out. Follow that moving edge until both layout and queued content
        // updates settle.
        for (var attempt = 0; attempt < 20; attempt++) {
          final target = _scrollController.position.maxScrollExtent;
          final distance = (target - _scrollController.offset).abs();
          // On the conversation page an end that is far away (lines loaded in bulk, the app back from
          // the background) is a placement; only text arriving under the reader's eyes travels.
          if (widget.isConversationDetail && distance > _scrollController.position.viewportDimension * 1.5) {
            // Placed for the rest of this follow: the few points left once the rows are measured
            // are part of the same placement.
            animated = false;
          }
          if (animated) {
            // A line or two of new words settles quickly; a longer stretch takes the full half second.
            final near = distance <= 160;
            await _scrollController.animateTo(
              target,
              duration: Duration(milliseconds: firstPass ? (near ? 220 : 500) : 100),
              curve: firstPass && near ? Curves.easeOutCubic : Curves.easeInOut,
            );
          } else {
            _scrollController.jumpTo(target);
          }
          firstPass = false;

          if (_userInterruptedAutoScroll) return;

          await WidgetsBinding.instance.endOfFrame;
          if (!mounted || !_scrollController.hasClients || _userInterruptedAutoScroll) return;

          final remaining = _scrollController.position.maxScrollExtent - _scrollController.offset;
          if (remaining.abs() <= 0.5) break;
        }
      } while (_followAgain && !_userInterruptedAutoScroll);

      if (!mounted || !_scrollController.hasClients || _userInterruptedAutoScroll) return;
      final maxExtent = _scrollController.position.maxScrollExtent;
      if ((maxExtent - _scrollController.offset).abs() > 0.5) {
        _scrollController.jumpTo(maxExtent);
      }
      // Re-pin only when the follow truly finished at the live edge and the
      // reader never took the gesture back.
      if (!_userInterruptedAutoScroll &&
          (_scrollController.position.maxScrollExtent - _scrollController.offset).abs() <= 0.5) {
        _userHasScrolled = false;
        widget.scrollState?.update(offset: maxExtent, isAtBottom: true, layoutIdentity: widget.layoutIdentity);
        _setIsAtBottom(true);
      }
    } finally {
      _isAutoScrolling = false;
      _followingToEnd = false;
    }
  }

  Future<void> _scrollToBottomGently({bool animated = true, bool force = false}) {
    if (!_scrollController.hasClients) return Future.value();
    if (!force && widget.followLatest && (_userHasScrolled || _isUserScrolling || _userInterruptedAutoScroll)) {
      return Future.value();
    }
    _followAgain = true;
    final activeFollow = _activeFollow;
    if (activeFollow != null) return activeFollow;

    late final Future<void> trackedFollow;
    trackedFollow = _runFollowToBottom(animated: animated).whenComplete(() {
      if (identical(_activeFollow, trackedFollow)) _activeFollow = null;
    });
    _activeFollow = trackedFollow;
    return trackedFollow;
  }

  @override
  void didChangeDependencies() {
    super.didChangeDependencies();
  }

  void _scrollToSearchResult() {
    if (!_scrollController.hasClients) {
      return;
    }

    if (widget.searchQuery.isEmpty) {
      return;
    }

    if (widget.currentResultIndex < 0 || widget.currentResultIndex >= _matchKeys.length) {
      return;
    }

    if (widget.followLatest) {
      _interruptAutoScroll();
      _userHasScrolled = true;
    }

    final matchKey = _matchKeys[widget.currentResultIndex];
    final context = matchKey.currentContext;

    if (context != null) {
      _scrollToContext(context);
    } else {
      // A lazy match may be many viewports away. Start locating now: another
      // post-frame callback alone does not schedule a frame on an idle list.
      _scrollToSearchResultFallback();
    }
  }

  void _scrollToContext(BuildContext context) {
    _isAutoScrolling = true;
    final renderObject = context.findRenderObject();
    final Future<void> scroll;
    if (_endAnchored && renderObject is RenderBox) {
      final position = _scrollController.position;
      final target = (position.pixels + _viewportTopOf(renderObject) - position.viewportDimension * 0.35)
          .clamp(position.minScrollExtent, position.maxScrollExtent);
      scroll = _scrollController.animateTo(target,
          duration: const Duration(milliseconds: 400), curve: Curves.easeInOutCubic);
    } else {
      scroll = Scrollable.ensureVisible(context,
          duration: const Duration(milliseconds: 400), curve: Curves.easeInOutCubic, alignment: 0.35);
    }
    scroll.then((_) {
      _isAutoScrolling = false;
    });
  }

  void _scrollToSearchResultFallback() {
    final searchQuery = widget.searchQuery.toLowerCase();
    int currentMatchIndex = 0;
    int targetSegmentIndex = -1;

    for (int segmentIndex = 0; segmentIndex < widget.segments.length; segmentIndex++) {
      final text = _getDecodedText(widget.segments[segmentIndex].text).toLowerCase();
      final matches = RegExp(RegExp.escape(searchQuery), caseSensitive: false).allMatches(text);

      if (currentMatchIndex + matches.length > widget.currentResultIndex) {
        targetSegmentIndex = segmentIndex;
        break;
      }
      currentMatchIndex += matches.length;
    }

    if (targetSegmentIndex >= 0 && targetSegmentIndex < widget.segments.length) {
      final segment = widget.segments[targetSegmentIndex];
      final segmentContext = _segmentKeys[segment.id]?.currentContext;
      if (segmentContext != null) {
        _scrollToContext(segmentContext);
        return;
      }

      // The match lives in an unbuilt row far away: locate it by paging, then
      // ensure the matched span itself once the row exists. A reader gesture or
      // a changed query cancels the follow-up reveal.
      final query = widget.searchQuery;
      final resultIndex = widget.currentResultIndex;
      final future = _locateSegment(segment.id, alignment: 0.35);
      final generation = _locateGeneration;
      future.then((_) {
        if (!mounted) return;
        if (generation != _locateGeneration) return;
        if (widget.searchQuery != query || widget.currentResultIndex != resultIndex) return;
        if (resultIndex < 0 || resultIndex >= _matchKeys.length) return;
        final matchContext = _matchKeys[resultIndex].currentContext;
        if (matchContext != null && matchContext.mounted) _scrollToContext(matchContext);
      });
    }
  }

  String _getDecodedText(String text) {
    if (!_decodedTextCache.containsKey(text)) {
      _decodedTextCache[text] = tryDecodingText(text);
    }
    return _decodedTextCache[text]!;
  }

  // Create highlighted text spans
  List<InlineSpan> _highlightSearchMatchesWithKeys(String text, String searchQuery, int segmentIndex) {
    if (searchQuery.isEmpty) {
      return [TextSpan(text: text)];
    }

    final spans = <InlineSpan>[];
    final lowerText = text.toLowerCase();
    final lowerQuery = searchQuery.toLowerCase();

    final offsets = _matchOffsets();
    int globalMatchIndex = segmentIndex < offsets.length ? offsets[segmentIndex] : offsets.last;

    int start = 0;
    final matches = RegExp(RegExp.escape(lowerQuery), caseSensitive: false).allMatches(lowerText);

    for (final match in matches) {
      final matchStart = match.start;
      final matchEnd = match.end;

      if (matchStart > start) {
        spans.add(TextSpan(text: text.substring(start, matchStart)));
      }

      final currentGlobalIndex = globalMatchIndex;
      final isCurrentResult = currentGlobalIndex == widget.currentResultIndex;

      final matchKey = currentGlobalIndex < _matchKeys.length ? _matchKeys[currentGlobalIndex] : null;

      spans.add(
        WidgetSpan(
          child: Container(
            key: matchKey,
            decoration: BoxDecoration(
              color: isCurrentResult ? OmiColors.highlight : OmiColors.surface3,
              borderRadius: const BorderRadius.all(Radius.circular(2)),
            ),
            padding: const EdgeInsets.symmetric(horizontal: 1),
            child: Text(
              text.substring(matchStart, matchEnd),
              style: TextStyle(
                color: OmiColors.textPrimary,
                fontWeight: FontWeight.bold,
              ),
            ),
          ),
        ),
      );

      start = matchEnd;
      globalMatchIndex++;
    }

    if (start < text.length) {
      spans.add(TextSpan(text: text.substring(start)));
    }

    return spans;
  }

  @override
  Widget build(BuildContext context) {
    final people = context.watch<PeopleProvider?>()?.people ?? SharedPreferencesUtil().cachedPeople;
    // One resolver per build: every bubble is named with the conversation's dense numbering.
    final askSegmentIds = widget.onConfirmSpeakerLabel != null && widget.onRejectSpeakerLabel != null
        ? firstAutoLabelSegmentIds(widget.segments)
        : const <String>{};
    final names = SpeakerNames.forSegments(
      widget.isProvisional == null ? widget.segments : widget.segments.whereNot(_isProvisional).toList(),
      people: people,
      l10n: context.l10n,
      unresolved: widget.unresolvedSpeakers,
      // Live-capture naming belongs to the Listening page; the conversation page names stored lines.
      deferShortVoices: _endAnchored,
    );
    final searchBarHeight = widget.searchQuery.isNotEmpty ? 100.0 : 0.0;
    Widget buildRow(BuildContext context, int idx) {
      if (idx == 0) {
        return SizedBox(
            key: const ValueKey('transcript_header'),
            height: (widget.topMargin ? 32 : 0) + (_endAnchored ? searchBarHeight : 0));
      }

      final leadingIndex = idx - 1;
      if (leadingIndex < widget.leadingItems.length) {
        return KeyedSubtree(
          key: ValueKey('transcript-leading-${widget.leadingItemIds[leadingIndex]}'),
          child: widget.leadingItems[leadingIndex],
        );
      }

      final segmentIndex = idx - widget.leadingItems.length - 1;
      if (segmentIndex == widget.segments.length) {
        const key = ValueKey('transcript_bottom_spacing');
        final trailing = widget.trailingItem;
        final height = widget.bottomMargin + TranscriptWidget.footerHeight;
        if (trailing == null) return SizedBox(key: key, height: height);
        return Column(
          key: key,
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [trailing, SizedBox(height: height)],
        );
      }

      final segment = widget.segments[segmentIndex];
      final customSegment = widget.segmentBuilder?.call(context, segment, segmentIndex);
      Widget child = customSegment == null
          ? _buildSegmentItem(segmentIndex, people, names, askSegmentIds)
          : Container(key: _segmentKeys[segment.id], child: customSegment);
      // Padding, not a Column: a Column centers by default and hands its child loose
      // width, so a line narrower than the list (a short reply without a name row)
      // rendered centered instead of at the start like every other line.
      // A custom builder fades its own line, so dividers and cards around it stay tappable.
      if (customSegment == null && _isProvisional(segment)) child = TranscriptWidget.provisional(child);
      if (widget.separator && segmentIndex > 0) {
        child = Padding(padding: const EdgeInsets.only(top: 4), child: child);
      }
      return KeyedSubtree(key: ValueKey('transcript-segment-${segment.id}'), child: child);
    }

    final transcriptList = NotificationListener<ScrollMetricsNotification>(
      onNotification: _onScrollMetrics,
      child: NotificationListener<ScrollNotification>(
        onNotification: _onScrollNotification,
        child: Listener(
          onPointerDown: _onReaderPointerDown,
          onPointerMove: _onReaderPointerMove,
          onPointerUp: (event) => _endReaderDrag(event.pointer),
          onPointerCancel: (event) => _endReaderDrag(event.pointer),
          child: GestureDetector(
            behavior: HitTestBehavior.translucent,
            onTap: () {
              if (widget.searchQuery.isEmpty && widget.onTapWhenSearchEmpty != null) {
                widget.onTapWhenSearchEmpty!();
              }
            },
            child: _endAnchored
                ? _LiveTranscriptScrollView(
                    key: _listKey,
                    controller: _scrollController,
                    startAtLatest: !_userHasScrolled,
                    center: _liveCenterKey,
                    slivers: [
                      SliverList(
                        delegate: SliverChildBuilderDelegate(
                          (context, index) => buildRow(context, _liveBoundary - 1 - index),
                          childCount: _liveBoundary,
                          findChildIndexCallback: (key) {
                            final index = _findChildIndex(key);
                            return index == null || index >= _liveBoundary ? null : _liveBoundary - 1 - index;
                          },
                        ),
                      ),
                      SliverList(
                        key: _liveCenterKey,
                        delegate: SliverChildBuilderDelegate(
                          (context, index) => buildRow(context, _liveBoundary + index),
                          childCount: widget.leadingItems.length + widget.segments.length + 2 - _liveBoundary,
                          findChildIndexCallback: (key) {
                            final index = _findChildIndex(key);
                            return index == null || index < _liveBoundary ? null : index - _liveBoundary;
                          },
                        ),
                      ),
                    ],
                  )
                : ListView.builder(
                    key: _listKey,
                    controller: _scrollController,
                    padding: EdgeInsets.only(top: searchBarHeight),
                    itemCount: widget.leadingItems.length + widget.segments.length + 2,
                    findChildIndexCallback: _findChildIndex,
                    itemBuilder: buildRow,
                  ),
          ),
        ),
      ),
    );

    final list = Opacity(opacity: _placingAtEnd ? 0 : 1, child: transcriptList);
    // Experimental design: no jump-to-latest button over the transcript.
    if (!widget.followLatest || ExperimentalDesign.of(context)) return list;

    return Stack(
      children: [
        Positioned.fill(child: list),
        PositionedDirectional(
          end: 16,
          bottom: widget.jumpToLatestButtonBottom,
          child: AnimatedSwitcher(
            duration: const Duration(milliseconds: 180),
            transitionBuilder: (child, animation) => FadeTransition(
              opacity: animation,
              child: ScaleTransition(scale: animation, child: child),
            ),
            child: _isAtBottom || _placingAtEnd
                ? const SizedBox.shrink(key: ValueKey('transcript_jump_to_latest_hidden'))
                : Semantics(
                    button: true,
                    label: context.l10n.jumpToLatestMessage,
                    child: FloatingActionButton.small(
                      key: const ValueKey('transcript_jump_to_latest'),
                      heroTag: null,
                      tooltip: context.l10n.jumpToLatestMessage,
                      backgroundColor: OmiColors.surface3,
                      foregroundColor: OmiColors.textPrimary,
                      onPressed: () => _scrollToBottomGently(force: true),
                      child: const Icon(Icons.keyboard_arrow_down_rounded),
                    ),
                  ),
          ),
        ),
      ],
    );
  }

  int? _findChildIndex(Key key) {
    if (key == const ValueKey('transcript_header')) return 0;
    if (key == const ValueKey('transcript_bottom_spacing')) {
      return widget.leadingItems.length + widget.segments.length + 1;
    }
    if (key is! ValueKey<String>) return null;

    const leadingPrefix = 'transcript-leading-';
    const segmentPrefix = 'transcript-segment-';
    if (key.value.startsWith(leadingPrefix)) {
      final id = key.value.substring(leadingPrefix.length);
      final index = widget.leadingItemIds.indexOf(id);
      return index < 0 ? null : index + 1;
    }
    if (key.value.startsWith(segmentPrefix)) {
      final id = key.value.substring(segmentPrefix.length);
      final index = _segmentIndices[id];
      return index == null ? null : widget.leadingItems.length + index + 1;
    }
    return null;
  }

  /// The avatar (and name) of a speaker other than Omi opens the sheet that names them.
  Widget _speakerTarget(TranscriptSegment data, Widget child) {
    if (data.speakerId == omiSpeakerId && !data.isUser) return ExcludeSemantics(child: child);
    void open() {
      widget.editSegment?.call(data.id, data.speakerId);
      PlatformManager.instance.analytics.tagSheetOpened();
    }

    return Semantics(
      button: true,
      label: context.l10n.identifySpeaker,
      onTap: open,
      excludeSemantics: true,
      child: GestureDetector(onTap: open, child: child),
    );
  }

  Widget _buildSegmentItem(int segmentIdx, List<Person> people, SpeakerNames names, Set<String> askSegmentIds) {
    if (widget.isConversationDetail) return _buildDetailLine(segmentIdx, people, names, askSegmentIds);
    final data = widget.segments[segmentIdx];
    final Person? person = personById(people, data.personId);
    final isTagging = widget.taggingSegmentIds.contains(data.id);
    final bool isUser = data.isUser;
    final previous = segmentIdx > 0 ? widget.segments[segmentIdx - 1] : null;
    // The badge marks the start of a speaker's turn, not every line of it.
    final startsTurn = previous == null ||
        previous.isUser ||
        previous.speakerId != data.speakerId ||
        previous.isUnplacedSpeech != data.isUnplacedSpeech ||
        previous.personId != data.personId ||
        previous.speakerLabelSource != data.speakerLabelSource;
    final confirm = widget.onConfirmSpeakerLabel;
    final reject = widget.onRejectSpeakerLabel;
    final asksToConfirm =
        person != null && confirm != null && reject != null && !isTagging && askSegmentIds.contains(data.id);
    return Container(
      key: _segmentKeys[data.id],
      child: Padding(
        padding: EdgeInsetsDirectional.fromSTEB(
          widget.horizontalMargin ? 16 : 0,
          4.0,
          widget.horizontalMargin ? 16 : 0,
          4.0,
        ),
        child: Row(
          crossAxisAlignment: CrossAxisAlignment.end,
          children: [
            if (!isUser) ...[
              // Avatar for other speakers (left side)
              _speakerTarget(
                data,
                Column(
                  children: [
                    CircleAvatar(
                      radius: 16,
                      backgroundColor: _getSpeakerAvatarColor(isUser, data.speakerId, person),
                      child: _getSpeakerAvatar(data.speakerId, isUser, person),
                    ),
                    const SizedBox(height: 2),
                  ],
                ),
              ),
              const SizedBox(width: 8),
            ],

            // Message bubble
            Expanded(
              child: Column(
                crossAxisAlignment: isUser ? CrossAxisAlignment.end : CrossAxisAlignment.start,
                children: [
                  if (!isUser && data.sttProvider?.startsWith('on_device:') != true) ...[
                    Padding(
                      padding: const EdgeInsets.only(left: 4, bottom: 2),
                      child: Row(
                        mainAxisSize: MainAxisSize.min,
                        children: [
                          if (!widget.isConversationDetail &&
                              startsTurn &&
                              data.speakerId != omiSpeakerId &&
                              widget.editSegment != null &&
                              (SpeakerLabelSource.isConfirmed(data.speakerLabelSource) ||
                                  data.speakerLabelSource == SpeakerLabelSource.auto))
                            OmiButton.tertiary(
                              key: ValueKey('edit_speaker_label_${data.id}'),
                              label: names.forSegment(data, person: person),
                              leading: startsTurn && person != null && !isTagging
                                  ? SpeakerLabelBadge(source: data.speakerLabelSource)
                                  : null,
                              size: OmiButtonSize.compact,
                              onPressed: () {
                                widget.editSegment!(data.id, data.speakerId);
                                PlatformManager.instance.analytics.tagSheetOpened();
                              },
                            )
                          else ...[
                            Flexible(
                                child: GestureDetector(
                              // The avatar carries the "Identify speaker" semantics; the name is a
                              // larger visual target for the same action.
                              excludeFromSemantics: true,
                              onTap: data.speakerId == omiSpeakerId
                                  ? null
                                  : () {
                                      widget.editSegment?.call(data.id, data.speakerId);
                                      PlatformManager.instance.analytics.tagSheetOpened();
                                    },
                              child: Text(
                                names.forSegment(data, person: person),
                                style: OmiType.footnote.copyWith(
                                  color: data.speakerId == omiSpeakerId || person != null
                                      ? OmiColors.textPrimary
                                      : OmiColors.textSecondary,
                                  fontWeight: FontWeight.w500,
                                ),
                              ),
                            )),
                            if (startsTurn && person != null && !isTagging) ...[
                              const SizedBox(width: 4),
                              SpeakerLabelBadge(source: data.speakerLabelSource),
                            ],
                          ],
                          if (isTagging) ...[const SizedBox(width: 6), const OmiSpinner(size: OmiSpinnerSize.small)],
                        ],
                      ),
                    ),
                  ],

                  // Chat bubble
                  Row(
                    mainAxisAlignment: isUser ? MainAxisAlignment.end : MainAxisAlignment.start,
                    children: [
                      Flexible(
                        child: Container(
                          constraints: BoxConstraints(maxWidth: MediaQuery.of(context).size.width * 0.75),
                          padding: const EdgeInsets.symmetric(horizontal: 14, vertical: 10),
                          decoration: BoxDecoration(
                            color: _getSpeakerBubbleColor(isUser, data.speakerId, person),
                            borderRadius: BorderRadius.only(
                              topLeft: Radius.circular(
                                isUser
                                    ? 18
                                    : (segmentIdx > 0 && !widget.segments[segmentIdx - 1].isUser)
                                        ? 6
                                        : 18,
                              ),
                              topRight: Radius.circular(isUser ? 18 : 18),
                              bottomLeft: const Radius.circular(18),
                              bottomRight: Radius.circular(isUser ? 6 : 18),
                            ),
                            boxShadow: [
                              BoxShadow(
                                color: Colors.black.withValues(alpha: 0.15),
                                blurRadius: 4,
                                offset: const Offset(0, 1),
                              ),
                            ],
                          ),
                          child: SelectionArea(
                            child: GestureDetector(
                              behavior: HitTestBehavior.translucent,
                              onDoubleTap: widget.isConversationDetail && widget.onEditSegmentText != null
                                  ? () {
                                      HapticFeedback.mediumImpact();
                                      widget.onEditSegmentText!(segmentIdx);
                                    }
                                  : null,
                              child: Column(
                                crossAxisAlignment: CrossAxisAlignment.start,
                                mainAxisSize: MainAxisSize.min,
                                children: [
                                  _buildSegmentText(data, segmentIdx, isUser),
                                  if (data.translations.isNotEmpty) ...[
                                    const SizedBox(height: 8),
                                    ...data.translations.map(
                                      (translation) => Padding(
                                        padding: const EdgeInsets.only(top: 4),
                                        child: Text(
                                          _getDecodedText(translation.text),
                                          style: OmiType.footnote.copyWith(
                                            color: OmiColors.textSecondary,
                                            fontStyle: FontStyle.italic,
                                            height: 1.3,
                                          ),
                                          textAlign: TextAlign.start,
                                        ),
                                      ),
                                    ),
                                    const SizedBox(height: 4),
                                    _buildTranslationNotice(),
                                  ],
                                  // Start time as a recording offset, and play from this line.
                                  if (widget.canDisplaySeconds || widget.onSegmentTap != null)
                                    _buildSegmentFooter(data, isUser),
                                ],
                              ),
                            ),
                          ),
                        ),
                      ),
                    ],
                  ),
                  // Under the line it asks about.
                  if (asksToConfirm)
                    Padding(
                      padding: const EdgeInsets.only(top: OmiSpacing.xxs),
                      child: SpeakerLikelyConfirm(
                        name: person.name,
                        onYes: () => confirm(data),
                        onNot: () => reject(data),
                      ),
                    ),
                ],
              ),
            ),

            if (isUser) ...[
              const SizedBox(width: 8),
              // Avatar for user (right side)
              _speakerTarget(
                data,
                Column(
                  children: [
                    CircleAvatar(
                      radius: 16,
                      backgroundColor: _getSpeakerAvatarColor(isUser, data.speakerId, person),
                      child: _getSpeakerAvatar(data.speakerId, isUser, person),
                    ),
                    const SizedBox(height: 2),
                  ],
                ),
              ),
            ],
          ],
        ),
      ),
    );
  }

  /// One line of a saved conversation (Omi v8 `.tt`): who spoke and when, then what they said, with
  /// no bubble or avatar. The name and time are 13/600 in the tertiary ink (the owner's in the
  /// primary ink, a voice nobody has named underlined with dots); the words are 17 pt at a 1.5 line
  /// in 80 % ink (the owner's in the primary ink). Tapping the name names the speaker; tapping the
  /// line plays the recording from there; double-tapping the words edits them.
  Widget _buildDetailLine(int segmentIdx, List<Person> people, SpeakerNames names, Set<String> askSegmentIds) {
    final data = widget.segments[segmentIdx];
    return _SegmentHighlight(
      segmentId: data.id,
      highlighted: widget.highlightedSegment,
      staticCurrent: data.id == widget.currentSegmentId,
      builder: (context, isCurrent) => _buildHighlightedDetailLine(segmentIdx, people, names, askSegmentIds, isCurrent),
    );
  }

  Widget _buildHighlightedDetailLine(
    int segmentIdx,
    List<Person> people,
    SpeakerNames names,
    Set<String> askSegmentIds,
    bool isCurrent,
  ) {
    final data = widget.segments[segmentIdx];
    final Person? person = personById(people, data.personId);
    final isTagging = widget.taggingSegmentIds.contains(data.id);
    final previous = segmentIdx > 0 ? widget.segments[segmentIdx - 1] : null;
    // The badge marks the start of a speaker's turn, not every line of it.
    final startsTurn = previous == null ||
        previous.isUser != data.isUser ||
        previous.speakerId != data.speakerId ||
        previous.isUnplacedSpeech != data.isUnplacedSpeech ||
        previous.personId != data.personId ||
        (data.speakerId == omiSpeakerId && !data.isUser);
    final selected = widget.selectedSegmentIds;
    final toggle = widget.onToggleSegmentSelection;
    final selecting = selected != null && toggle != null;
    final confirm = widget.onConfirmSpeakerLabel;
    final reject = widget.onRejectSpeakerLabel;
    final asksToConfirm = !selecting &&
        person != null &&
        confirm != null &&
        reject != null &&
        !isTagging &&
        askSegmentIds.contains(data.id);
    final isOmi = data.speakerId == omiSpeakerId && !data.isUser;
    final unnamed = !data.isUser && !isOmi && (person == null || person.name.trim().isEmpty);
    final labelColor = data.isUser ? OmiColors.textPrimary : OmiColors.textTertiary;
    final label = OmiType.footnote.copyWith(color: labelColor, fontWeight: FontWeight.w600, height: 1.3);
    final seek = widget.onSegmentTap;
    void play() {
      HapticFeedback.lightImpact();
      seek!(data);
    }

    final startedAt = widget.startedAt;
    final time = !widget.canDisplaySeconds
        ? null
        : startedAt == null
            ? OmiDuration.offset(data.start)
            : OmiDateFormat.of(context).time(startedAt.add(Duration(milliseconds: (data.start * 1000).round())));

    final who = !startsTurn
        ? isTagging
            ? const Row(children: [OmiSpinner(size: OmiSpinnerSize.small)])
            : const SizedBox.shrink()
        : Row(
            crossAxisAlignment: CrossAxisAlignment.baseline,
            textBaseline: TextBaseline.alphabetic,
            children: [
              Flexible(
                child: _speakerTarget(
                  data,
                  Text(
                    names.forSegment(data, person: person),
                    maxLines: 1,
                    overflow: TextOverflow.ellipsis,
                    style: label.copyWith(
                      decoration: unnamed ? TextDecoration.underline : null,
                      decorationStyle: TextDecorationStyle.dotted,
                      decorationColor: labelColor,
                    ),
                  ),
                ),
              ),
              if (startsTurn && person != null && !isTagging) ...[
                const SizedBox(width: 4),
                SpeakerLabelBadge(source: data.speakerLabelSource),
              ],
              if (time != null) ...[
                const SizedBox(width: 8),
                Text(
                  time,
                  style: label.copyWith(
                    fontWeight: FontWeight.w400,
                    fontFeatures: const [FontFeature.tabularFigures()],
                  ),
                ),
              ],
              if (isTagging) ...[const SizedBox(width: 6), const OmiSpinner(size: OmiSpinnerSize.small)],
            ],
          );

    final text = Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      mainAxisSize: MainAxisSize.min,
      children: [
        _buildSegmentText(
          data,
          segmentIdx,
          data.isUser,
          style: OmiType.body.copyWith(
            color: data.isUser || isCurrent ? OmiColors.textPrimary : OmiColors.textPrimary.withValues(alpha: 0.8),
            letterSpacing: 0.0,
            height: 1.5,
          ),
        ),
        if (data.translations.isNotEmpty) ...[
          for (final translation in data.translations)
            Padding(
              padding: const EdgeInsets.only(top: 4),
              child: Text(
                _getDecodedText(translation.text),
                style: OmiType.subhead.copyWith(color: OmiColors.textSecondary, fontStyle: FontStyle.italic),
                textAlign: TextAlign.start,
              ),
            ),
          const SizedBox(height: 4),
          _buildTranslationNotice(),
        ],
      ],
    );
    // The tap lives inside the selection area too: its own tap recognizer would otherwise win a tap
    // on the words over the line's. A long press still selects.
    final hold = selecting ? null : widget.onSegmentLongPress;
    final Widget tappable = GestureDetector(
      behavior: HitTestBehavior.translucent,
      onTap: seek == null ? null : play,
      onDoubleTap: widget.onEditSegmentText == null
          ? null
          : () {
              HapticFeedback.mediumImpact();
              widget.onEditSegmentText!(segmentIdx);
            },
      child: text,
    );
    // With a hold menu the hold belongs to the line, so the words are not a text selection.
    final words = selecting
        ? text
        : hold != null
            ? tappable
            : SelectionArea(child: tappable);

    // 8 above and below, plus the list's 4 between segments: the design's 20 between lines.
    Widget line = Padding(
      padding: const EdgeInsets.symmetric(vertical: 8),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          if (startsTurn || isTagging) ...[who, const SizedBox(height: 3)],
          words,
          if (asksToConfirm)
            Padding(
              padding: const EdgeInsets.only(top: OmiSpacing.xxs),
              child: SpeakerLikelyConfirm(name: person.name, onYes: () => confirm(data), onNot: () => reject(data)),
            ),
        ],
      ),
    );
    if (selected != null && toggle != null) {
      final isSelected = selected.contains(data.id);
      // The line's own targets (the name, the words) stand down: a tap anywhere toggles the check.
      line = Semantics(
        button: true,
        selected: isSelected,
        child: GestureDetector(
          key: ValueKey('transcript_select_${data.id}'),
          behavior: HitTestBehavior.opaque,
          onTap: () {
            OmiHaptics.selection();
            toggle(data);
          },
          child: Row(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              Padding(
                padding: const EdgeInsetsDirectional.only(top: 8, end: OmiSpacing.sm),
                child: Icon(
                  isSelected ? Icons.check_circle : Icons.radio_button_unchecked,
                  size: 22,
                  color: isSelected ? OmiColors.accent : OmiColors.textTertiary,
                ),
              ),
              Expanded(child: IgnorePointer(child: line)),
            ],
          ),
        ),
      );
    } else if (seek != null) {
      line = Semantics(
        hint: context.l10n.playFromHere,
        child: GestureDetector(
          key: ValueKey('transcript_seek_${data.id}'),
          behavior: HitTestBehavior.opaque,
          onTap: play,
          child: line,
        ),
      );
    }
    if (hold != null) {
      line = GestureDetector(
        key: ValueKey('transcript_hold_${data.id}'),
        behavior: HitTestBehavior.opaque,
        onLongPressStart: (details) {
          HapticFeedback.mediumImpact();
          final box = _segmentKeys[data.id]?.currentContext?.findRenderObject();
          final rect = box is RenderBox && box.hasSize
              ? box.localToGlobal(Offset.zero) & box.size
              : Rect.fromCenter(center: details.globalPosition, width: 1, height: 1);
          hold(data, details.globalPosition, rect);
        },
        child: line,
      );
    }
    // Reserve the same inset on every line. Moving the playhead must not reflow the transcript.
    line = Padding(padding: const EdgeInsets.symmetric(horizontal: OmiSpacing.sm), child: line);
    if (isCurrent) {
      line = Semantics(
        selected: true,
        child: DecoratedBox(
          decoration: BoxDecoration(color: OmiColors.surface2, borderRadius: OmiRadius.smAll),
          child: KeyedSubtree(key: ValueKey('transcript_current_${data.id}'), child: line),
        ),
      );
    }
    return Container(
      key: _segmentKeys[data.id],
      padding: EdgeInsets.symmetric(horizontal: widget.horizontalMargin ? 16 - OmiSpacing.sm : 0),
      child: line,
    );
  }

  Widget _buildSegmentText(TranscriptSegment data, int segmentIdx, bool isUser, {TextStyle? style}) {
    final richText = RichText(
      textAlign: TextAlign.start,
      text: TextSpan(
        style: style ?? OmiType.subhead.copyWith(letterSpacing: 0.0, height: 1.4),
        children: widget.searchQuery.isNotEmpty
            ? _highlightSearchMatchesWithKeys(_getDecodedText(data.text), widget.searchQuery, segmentIdx)
            : [TextSpan(text: _getDecodedText(data.text))],
      ),
    );
    return richText;
  }

  Widget _buildSegmentFooter(TranscriptSegment data, bool isUser) {
    final color =
        isUser ? OmiColors.textSecondary : (OmiColors.isLight ? OmiColors.textPrimary : OmiColors.textTertiary);
    return Row(
      mainAxisSize: MainAxisSize.min,
      children: [
        if (widget.onSegmentTap != null)
          OmiIconButton(
            icon: const Icon(Icons.play_circle_outline, size: 18),
            label: context.l10n.playFromHere,
            color: color,
            onPressed: () {
              HapticFeedback.lightImpact();
              widget.onSegmentTap?.call(data);
            },
          ),
        if (widget.canDisplaySeconds)
          Text(OmiDuration.offset(data.start), style: OmiType.caption.copyWith(color: color)),
      ],
    );
  }

  Widget _buildTranslationNotice() {
    return Semantics(
      button: true,
      child: GestureDetector(
        onTap: () {
          showOmiAlert(context, title: context.l10n.translationNotice, message: context.l10n.translationNoticeMessage);
        },
        child: Row(
          mainAxisSize: MainAxisSize.min,
          children: [
            Icon(Icons.check_circle, size: 12, color: OmiColors.textTertiary),
            const SizedBox(width: 4),
            Text(
              context.l10n.translatedByOmi,
              style: OmiType.caption.copyWith(color: OmiColors.textTertiary, fontStyle: FontStyle.italic),
            ),
          ],
        ),
      ),
    );
  }
}

class LiteTranscriptWidget extends StatelessWidget {
  final List<TranscriptSegment> segments;

  const LiteTranscriptWidget({super.key, required this.segments});

  static String? _processText(List<TranscriptSegment> segments) {
    if (segments.isEmpty) return null;

    var text = getLastTranscript(segments, maxCount: 70, includeTimestamps: false);
    text = text.replaceAll(RegExp(r"\s+|\n+"), " ");
    // Ellipsis at the start: there is more before.
    return '…$text';
  }

  @override
  Widget build(BuildContext context) {
    final processedText = _processText(segments);
    if (processedText == null) {
      return const SizedBox.shrink();
    }

    return Padding(
      padding: const EdgeInsets.fromLTRB(7, 0, 8, 0),
      child: Text(
        processedText,
        maxLines: 1,
        overflow: TextOverflow.ellipsis,
        style: OmiType.footnote.copyWith(color: OmiColors.textTertiary, height: 1.3),
        textAlign: TextAlign.right,
      ),
    );
  }
}

String getLastTranscript(
  List<TranscriptSegment> transcriptSegments, {
  int? maxCount,
  bool generate = false,
  bool includeTimestamps = true,
}) {
  // Only the last 50 segments are rendered, but speakers are numbered across the whole
  // conversation so "Speaker 2" here is "Speaker 2" everywhere else.
  var transcript = TranscriptSegment.segmentsAsString(
    transcriptSegments.sublist(transcriptSegments.length >= 50 ? transcriptSegments.length - 50 : 0),
    includeTimestamps: includeTimestamps,
    numberingSegments: transcriptSegments,
  );
  if (maxCount != null) transcript = transcript.substring(max(transcript.length - maxCount, 0));
  return tryDecodingText(transcript);
}

// Cache for decoded text
final Map<String, String> _decodedTextCache = {};

/// Cumulative search-result offsets: entry `i` is the global index of segment
/// `i`'s first match of [query] (case-insensitive); the last entry is the total.
List<int> transcriptMatchOffsets(Iterable<String> texts, String query) {
  final offsets = <int>[0];
  if (query.isEmpty) {
    for (final _ in texts) {
      offsets.add(0);
    }
    return offsets;
  }
  final pattern = RegExp(RegExp.escape(query.toLowerCase()), caseSensitive: false);
  var total = 0;
  for (final text in texts) {
    total += pattern.allMatches(text.toLowerCase()).length;
    offsets.add(total);
  }
  return offsets;
}

String tryDecodingText(String text) {
  if (!_decodedTextCache.containsKey(text)) {
    try {
      _decodedTextCache[text] = utf8.decode(text.toString().codeUnits);
    } catch (e) {
      _decodedTextCache[text] = text;
    }
  }
  return _decodedTextCache[text]!;
}
