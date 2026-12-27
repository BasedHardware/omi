part of 'capture_controller.dart';

/// Only changes that overlapped this GET may fill holes in its answer. The next
/// GET starts clean, so it can remove a line without a socket deletion event.
class _TranscriptRead {
  _TranscriptRead({required this.startedEmpty});

  final bool startedEmpty;
  final replaced = <String, Set<String>>{};
  final deleted = <String>{};
  final assigned = <String>{};

  void merge(List<TranscriptSegment> server, List<TranscriptSegment> current) {
    if (deleted.isNotEmpty) server.removeWhere((line) => deleted.contains(line.id));
    if (replaced.isEmpty && assigned.isEmpty) return;
    final live = {
      for (final line in current)
        if (replaced.containsKey(line.id) || assigned.contains(line.id)) line.id: line
    };
    for (final line in server) {
      final update = live.remove(line.id);
      if (update == null) continue;
      // Recognition may arrive without a text change. Never replace a manual decision
      // or transfer a name when diarization has moved the line to another voice.
      if (line.speakerLabelSource != 'manual' &&
          !line.isUser &&
          (line.personId?.isEmpty ?? true) &&
          (update.isUser || (update.personId?.isNotEmpty ?? false)) &&
          line.sameRecordingVoice(update)) {
        line.isUser = update.isUser;
        line.personId = update.personId;
        line.speakerLabelSource = update.speakerLabelSource;
      }
      // A speaker assignment alone cannot restore missing words or revise text.
      if (!replaced.containsKey(line.id)) continue;
      // No revision number on the wire. Only advance text we actually saw
      // replaced while waiting. A distinct server correction wins.
      if (line.text != update.text && line.originalText == null && replaced[line.id]!.contains(line.text)) {
        line.text = update.text;
        line.start = update.start;
        line.end = update.end;
        line.translations = update.translations;
      } else if (line.text == update.text && line.translations.isEmpty) {
        line.translations = update.translations;
      }
    }
    server.addAll(live.values.where((line) => replaced.containsKey(line.id)));
  }
}

/// Server transcript reads and ordered projection, separate from preview text.
extension _CaptureTranscriptSnapshot on CaptureController {
  Future<void> _loadInProgressConversation({bool Function()? stillCurrent}) async {
    if (_inProgressConversationLoader != null) {
      await _inProgressConversationLoader!();
      return;
    }
    // Record the epoch at request start: a refresh whose request predates an
    // exclusion acknowledgement may carry the old manual label, so its install
    // must not retire that exclusion even though it lands later.
    final requestEpoch = ++_snapshotEpoch;
    final window = _conversationWindowRevision;
    final session = _sessionOwner?.token;
    final read = _transcriptReads[requestEpoch] = _TranscriptRead(startedEmpty: segments.isEmpty && photos.isEmpty);
    try {
      final fetch = CaptureController.inProgressConversationFetchForTesting;
      final result = fetch != null
          ? await fetch()
          : await getConversationsResult(statuses: [ConversationStatus.in_progress], limit: 1);
      // Failed reads say nothing about the current transcript. A newer successful
      // read retires earlier reads, including those in the same capture window.
      if (!result.ok ||
          !_transcriptReads.containsKey(requestEpoch) ||
          _captureControllerDisposed ||
          window != _conversationWindowRevision ||
          !_captureSessionIsCurrent(session) ||
          (stillCurrent != null && !stillCurrent())) return;
      _transcriptReads.removeWhere((epoch, _) => epoch < requestEpoch);
      final next = result.items.firstOrNull;
      if (next == null && read.replaced.isNotEmpty) return;
      applyInProgressConversation(next, requestEpoch: requestEpoch);
    } finally {
      _transcriptReads.remove(requestEpoch);
    }
  }

  void _trackTranscriptUpdates(List<TranscriptSegment> incoming, {bool translation = false}) {
    if (_transcriptReads.isEmpty) return;
    final ids = incoming.map((line) => line.id).toSet();
    final previous = {
      for (final line in segments)
        if (ids.contains(line.id)) line.id: line.text
    };
    // Translation events update existing lines only. A late translation
    // for a deleted line must not cancel its deletion.
    for (final id in translation ? previous.keys : ids) {
      for (final read in _transcriptReads.values) {
        final replaced = read.replaced.putIfAbsent(id, () => <String>{});
        if (previous[id] case final text?) replaced.add(text);
        read.deleted.remove(id);
      }
    }
  }

  Future<void> _processNewSegmentReceived(List<TranscriptSegment> newSegments) async {
    if (newSegments.isEmpty) return;
    final arrivedAt = _nowSeconds;
    for (final segment in newSegments) {
      _segmentArrivals[segment.id] = arrivedAt;
    }
    _recordingTelemetry.observeTranscript();
    final deviceId = _recordingDevice?.id;
    if (deviceId != null) _wedgeMonitor.onTranscriptObserved(deviceId);

    Future<void>? refresh;
    if (segments.isEmpty) {
      // Phone recording starts explicitly. A pendant transcript can arrive
      // after an automatic reconnect, so only refresh an existing grant.
      unawaited(_conversationLocationCapture.captureAndUpload(promptIfDenied: _capture.readModel.phoneOwnsCapture));
      refresh = _loadInProgressConversation();
    }

    // Publish even the first batch in socket order, before yielding to the GET.
    _trackTranscriptUpdates(newSegments);
    retainManualLiveLabels(segments, newSegments, _manualSpeakerDefaults);
    final remainSegments = TranscriptSegment.updateSegments(segments, newSegments);
    segments.addAll(remainSegments);
    segments.sort((a, b) => a.start.compareTo(b.start));

    for (final segment in newSegments) {
      // A persisted manual positive label for an excluded speaker means the
      // server's manual receipt may have a newer authoritative assignment
      // (another surface replaced the exclusion; the receipt projects
      // exclusions as unlabeled, never as manual). The socket path carries no
      // assignment generation, so provenance alone cannot order a stale
      // pre-exclusion label against the exclusion: keep the exclusion and let
      // an authoritative snapshot decide. applyInProgressConversation retires
      // the local exclusion when the persisted snapshot really does carry the
      // newer manual positive.
      if (segment.hasManualName &&
          (_excludedSpeakers.contains(segment.speakerId) || _clearedLinesAtEpoch.containsKey(segment.id))) {
        _scheduleExclusionReconcileRefresh();
      }
    }
    // Excluded ("Not a person") speakers stay unlabeled as live segments for
    // them arrive: a live label must not resurrect an acknowledged exclusion.
    _dropExcludedLabels();

    // Refresh people cache if we see unknown personIds (backend-created persons)
    // Check all newSegments, not just remainSegments, to catch updates to existing segments
    if (_peopleRefreshFuture == null && _hasMissingPerson(newSegments)) {
      _peopleRefreshFuture = externalActions.refreshPeople().whenComplete(() {
        _peopleRefreshFuture = null;
      }).catchError((Object error, StackTrace stack) {
        Logger.debug('People cache refresh failed: ${error.runtimeType}');
        return _reportDetachedCaptureError('capture_people_refresh_segments', error, stack);
      });
    }

    _segmentsPhotosVersion++; // Bump version so Selector rebuilds
    hasTranscripts = true;
    _publishCaptureChange();
    if (refresh != null) await refresh;
  }
}
