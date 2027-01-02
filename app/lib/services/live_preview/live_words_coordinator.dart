import 'dart:async';

import 'package:flutter/foundation.dart';
import 'package:flutter/widgets.dart';
import 'package:omi/services/sockets/listen_client_state.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/services/capture/local_stt_custody.dart';
import 'package:omi/services/live_preview/live_words_route.dart';
import 'package:omi/services/on_device/on_device_transcription_controller.dart';
import 'package:omi/services/live_preview/live_preview_controller.dart';
import 'package:omi/services/live_preview/live_words_log.dart';
import 'package:omi/services/live_preview/vendor_live_words.dart';
import 'package:omi/utils/enums.dart';

/// What the coordinator needs to know about capture, and the two things it asks of it. The capture
/// controller implements this; a test passes a fake.
abstract interface class LiveWordsCapture implements Listenable {
  RecordingState get recordingState;
  bool get isPaused;
  bool get liveWordsUseCustomStt;
  LiveWordsRoute get liveWordsRoute;

  /// The connection has no live words only because the device tour was running on it, and the tour is
  /// over. The phone's recogniser then fills in until the next connection asks for the grant.
  bool get liveWordsLeftOutByTour;

  /// The phone's recogniser runs because capture is active with the app in front (or no longer): the
  /// screens that show live words read this from capture and rebuild when it changes.
  void showLiveWordsInFront(bool value);
}

extension LiveWordsCapturing on LiveWordsCapture {
  /// Capture is running for live words: recording from the phone, an Omi or system audio, or
  /// interrupted mid-recording, and not paused. The one rule for every reason the phone's
  /// recogniser runs with capture (capture in front, onboarding's screen).
  bool get capturingForLiveWords {
    if (isPaused) return false;
    return switch (recordingState) {
      RecordingState.deviceRecord ||
      RecordingState.record ||
      RecordingState.interrupted ||
      RecordingState.systemAudioRecord =>
        true,
      _ => false,
    };
  }
}

/// A negotiated fallback opens only for a visible transcript.
/// Preserve the stream across a short foreground navigation, never across backgrounding.
/// Without a fallback, the phone can show words on the tour's connection for display only.
class LiveWordsCoordinator {
  LiveWordsCoordinator({
    required this.capture,
    required this.preview,
    required this.vendor,
    this.visibility,
    this.fallbackActive,
    String Function()? language,
    AppLifecycleState? Function()? lifecycleState,
    void Function(String event, Map<String, Object?> fields)? log,
    this.reportEvery = const Duration(seconds: 15),
  })  : _language = language ?? _preferredLanguage,
        _lifecycleState = lifecycleState ?? (() => WidgetsBinding.instance.lifecycleState),
        _log = log ?? ((event, fields) => LiveWordsLog.event(event, fields));

  final LiveWordsCapture capture;
  final LivePreviewController preview;
  final VendorLiveWords vendor;
  final ValueListenable<ListenClientStateSnapshot>? visibility;
  final bool Function()? fallbackActive;
  Timer? _hidden;
  bool _visible = false;
  final Duration reportEvery;
  final String Function() _language;
  final AppLifecycleState? Function() _lifecycleState;
  final void Function(String event, Map<String, Object?> fields) _log;

  static String _preferredLanguage() {
    final preferences = SharedPreferencesUtil();
    return preferences.hasSetPrimaryLanguage ? preferences.userPrimaryLanguage : 'multi';
  }

  // Exactly `resumed`. A start in the background has no lifecycle state yet, and that is not "in front".
  bool _inFront = false;
  bool _syncing = false;
  bool _started = false;
  bool _wasActive = false;
  Timer? _report;

  bool get inFront => _inFront;

  void start() {
    if (_started) return;
    _started = true;
    _inFront = _lifecycleState() == AppLifecycleState.resumed;
    capture.addListener(sync);
    visibility?.addListener(sync);
    SharedPreferencesUtil().sttWriting.addListener(sync);
    LocalSttCustody.route.addListener(sync);
    LocalSttCustody.changes.addListener(sync);
    capture.liveWordsRoute.addListener(sync);
    OnDeviceTranscriptionController.instance.addListener(sync);
    sync();
  }

  void dispose() {
    if (!_started) return;
    _started = false;
    capture.removeListener(sync);
    visibility?.removeListener(sync);
    _hidden?.cancel();
    SharedPreferencesUtil().sttWriting.removeListener(sync);
    LocalSttCustody.route.removeListener(sync);
    LocalSttCustody.changes.removeListener(sync);
    capture.liveWordsRoute.removeListener(sync);
    OnDeviceTranscriptionController.instance.removeListener(sync);
    _report?.cancel();
    _report = null;
    vendor.dispose();
  }

  void onLifecycle(AppLifecycleState state) {
    final front = state == AppLifecycleState.resumed;
    if (front == _inFront) return;
    _inFront = front;
    sync();
  }

  bool get _routeAllowed => capture.liveWordsRoute.allowsDisplay(customSocket: capture.liveWordsUseCustomStt);

  bool get _capturing => capture.capturingForLiveWords && _routeAllowed;

  /// Called on every capture change and lifecycle change. Cheap when nothing changed.
  void sync() {
    if (_syncing || !_started) return;
    _syncing = true;
    try {
      final capturingForWords = _capturing;
      final state = visibility?.value;
      final negotiated = fallbackActive?.call() == true;
      final fallback = negotiated && capturingForWords && state?.foreground == true;
      final visible = fallback && state!.transcriptVisible;
      if (!fallback || visible) {
        _hidden?.cancel();
        _hidden = null;
      } else if (_visible) {
        _hidden = Timer(const Duration(seconds: 15), () {
          _hidden = null;
          sync();
        });
      }
      _visible = visible;
      final capturing = visible || _hidden != null;
      final afterTour = !negotiated && _inFront && capturingForWords && capture.liveWordsLeftOutByTour;
      final language = capturing || afterTour ? _language() : 'multi';
      vendor.setState(capturing: capturing, inFront: capturing, language: language);
      preview.setFrontCapture(afterTour, language: language);
      if (capturing != _wasActive) {
        _wasActive = capturing;
        _log('active', {
          'active': capturing,
          'capturing': capturing,
          'in_front': _inFront,
          'state': capture.recordingState.name,
          'paused': capture.isPaused,
        });
        _report?.cancel();
        _report = capturing ? Timer.periodic(reportEvery, (_) => _reportCounters()) : null;
        if (!capturing) _reportCounters();
      }
      capture.showLiveWordsInFront(preview.frontAdmitted);
    } finally {
      _syncing = false;
    }
  }

  void _reportCounters() {
    _log('counters', {
      'own_phase': preview.phase.name,
      'own_results': preview.ownResultsHeard,
      'vendor_connected': vendor.connected,
      'vendor_sent_s': (vendor.totalSentMs / 1000).round(),
      'vendor_lines': vendor.linesReceived,
      'vendor_words': preview.vendorWordsSeen,
      'filled_words': preview.vendorFilledWords,
      'filled_speech_ms': preview.vendorFilledSpeechMs,
      'own_restarts': preview.watchdogRestarts,
      'dropped_connections': vendor.droppedConnections,
    });
  }
}
