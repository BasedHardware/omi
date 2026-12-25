part of 'capture_controller.dart';

/// The in-progress conversation poll: after a socket connects with no transcript yet, re-read the
/// conversation every 2 s (at most [CaptureController._maxInProgressConversationRefreshAttempts] times)
/// until segments arrive. It only refreshes what the screen shows, so it waits while the app is in the
/// background and runs once when the app returns (SCA-9445: a locked phone polled for a minute after
/// every connect).
extension _CaptureInProgressPoll on CaptureController {
  bool get _canRefreshInProgressConversation =>
      recordingDeviceServiceReady ||
      recordingState == RecordingState.initialising ||
      recordingState == RecordingState.interrupted ||
      recordingState == RecordingState.pause ||
      recordingState == RecordingState.deviceRecord;

  void _startInProgressConversationRefresh() {
    if (!_canRefreshInProgressConversation || segments.isNotEmpty || photos.isNotEmpty) return;
    if (_appSuspended) {
      _inProgressConversationRefreshDeferred = true;
      return;
    }
    // The socket calls this on every connect. If a cycle is already running, leave it
    // alone: restarting it resets the attempt counter, so a connection that reconnects
    // more often than the give-up window keeps this polling
    // GET /v1/conversations?...&statuses=in_progress forever instead of ever
    // reaching the cap.
    if (_inProgressConversationRefreshTimer?.isActive ?? false) return;

    _stopInProgressConversationRefresh();
    _inProgressConversationRefreshAttempts = 0;
    _inProgressConversationRefreshTimer =
        _scheduling.periodic(CaptureController._inProgressConversationRefreshInterval, (_) {
      _refreshInProgressConversationTick();
    });
  }

  void _stopInProgressConversationRefresh() {
    _inProgressConversationRefreshDeferred = false;
    _inProgressConversationRefreshTimer?.cancel();
    _inProgressConversationRefreshTimer = null;
    _inProgressConversationRefreshAttempts = 0;
    _isRefreshingInProgressConversation = false;
  }

  Future<void> _refreshInProgressConversationTick() async {
    if (_isRefreshingInProgressConversation) return;
    if (_appSuspended) {
      _inProgressConversationRefreshTimer?.cancel();
      _inProgressConversationRefreshTimer = null;
      _inProgressConversationRefreshDeferred = true;
      return;
    }
    if (!_canRefreshInProgressConversation ||
        segments.isNotEmpty ||
        photos.isNotEmpty ||
        _inProgressConversationRefreshAttempts >= CaptureController._maxInProgressConversationRefreshAttempts) {
      _stopInProgressConversationRefresh();
      return;
    }

    _inProgressConversationRefreshAttempts++;
    _isRefreshingInProgressConversation = true;
    final cycle = _inProgressConversationRefreshTimer;
    try {
      await _drainNativeBleTranscriptMessages();
      // Pausing defers this cycle. A resume during the drain already started its own catch-up.
      if (_appSuspended || cycle != _inProgressConversationRefreshTimer) return;
      if (segments.isEmpty && photos.isEmpty) {
        await _loadInProgressConversation();
      }
    } finally {
      if (cycle == _inProgressConversationRefreshTimer) _isRefreshingInProgressConversation = false;
    }

    if (segments.isNotEmpty ||
        photos.isNotEmpty ||
        _inProgressConversationRefreshAttempts >= CaptureController._maxInProgressConversationRefreshAttempts) {
      _stopInProgressConversationRefresh();
    }
  }

  void _deferInProgressConversationRefresh() {
    if (!(_inProgressConversationRefreshTimer?.isActive ?? false)) return;
    _stopInProgressConversationRefresh();
    _inProgressConversationRefreshDeferred = true;
  }

  void _resumeInProgressConversationRefresh() {
    final deferred = _inProgressConversationRefreshDeferred;
    _inProgressConversationRefreshDeferred = false;
    if (deferred) _startInProgressConversationRefresh();
    // One catch-up now (it drains native events first); the cycle continues on its normal 2 s cadence.
    if (deferred && (_inProgressConversationRefreshTimer?.isActive ?? false)) {
      unawaited(_refreshInProgressConversationTick());
      return;
    }
    // Native events (a close confirmation) queued while hidden are drained whatever the screen shows.
    unawaited(_drainNativeBleTranscriptMessages());
  }
}
