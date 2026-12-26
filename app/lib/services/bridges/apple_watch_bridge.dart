import 'dart:async';

import 'package:flutter/foundation.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/gen/pigeon_communicator.g.dart';
import 'package:omi/utils/logger.dart';

/// What the Watch says about the recording the app asked it for. [running]: it recorded before that.
enum WatchRecording { unknown, started, running, microphoneDenied, failed }

/// Public bridge that implements Pigeon callbacks and forwards them to Dart-side listeners.
class AppleWatchFlutterBridge implements WatchRecorderFlutterAPI {
  /// The Watch's answer since the app last asked it to record, which sets this to unknown. A Watch that recorded
  /// before sends no message, only sound.
  static final recording = ValueNotifier(WatchRecording.unknown);

  /// Who was signed in when the Watch began its recording: its live sound is theirs, as its file is.
  /// Kept on the phone too: sound the Watch could not send yet may come after the app was closed.
  static String? _recordedFor;
  static const recordedForKey = 'watchRecordedFor';

  /// The number of the next piece of sound of the recording that began last. Each recording counts from 0, so a
  /// piece out of turn is left over from an older one. Null while every piece is taken.
  static int? _nextPiece;

  /// Pieces of 1.5 seconds that may be missing in between.
  static const _missingPieces = 20;

  static String? get _lastRecordedFor {
    if (_recordedFor == null) {
      final stored = SharedPreferencesUtil().getString(recordedForKey);
      if (stored.isNotEmpty) _recordedFor = stored;
    }
    return _recordedFor;
  }

  /// As in an app that was just opened.
  @visibleForTesting
  static void resetForTesting() => _recordedFor = _nextPiece = null;

  /// Ends what the Watch records at sign-out. Only in reach: the iPhone would hold the stop for later, where it
  /// could end a recording of the next account.
  static Future<void> stopAtSignOut() async {
    final watch = WatchRecorderHostAPI();
    try {
      if (await watch.isWatchReachable()) await watch.stopRecording();
    } catch (e) {
      Logger.debug('Apple Watch: not stopped at sign-out: $e');
    }
  }

  final void Function(Uint8List bytes, int chunkIndex, bool isLast, double sampleRate)? onChunk;
  final void Function()? onRecordingStartedCb;
  final void Function()? onRecordingStoppedCb;
  final void Function(String error)? onRecordingErrorCb;
  final void Function(bool granted)? onMicPermissionCb;
  final void Function(bool granted)? onMainAppMicPermissionCb;
  final void Function(double batteryLevel, int batteryState)? onBatteryUpdateCb;

  AppleWatchFlutterBridge({
    this.onChunk,
    this.onRecordingStartedCb,
    this.onRecordingStoppedCb,
    this.onRecordingErrorCb,
    this.onMicPermissionCb,
    this.onMainAppMicPermissionCb,
    this.onBatteryUpdateCb,
  });

  @override
  void onAudioData(Uint8List audioData) {}

  @override
  void onAudioChunk(Uint8List audioChunk, int chunkIndex, bool isLast, double sampleRate) {
    if ((_lastRecordedFor ?? SharedPreferencesUtil().uid) != SharedPreferencesUtil().uid) return;
    final next = _nextPiece;
    if (next != null) {
      if (chunkIndex < next || chunkIndex > (next == 0 ? 0 : next + _missingPieces)) return;
      _nextPiece = chunkIndex + 1;
    }
    if (recording.value == WatchRecording.unknown) recording.value = WatchRecording.running;
    onChunk?.call(audioChunk, chunkIndex, isLast, sampleRate);
  }

  @override
  void onRecordingStarted() {
    final uid = SharedPreferencesUtil().uid;
    if (_nextPiece != null || (_lastRecordedFor ?? uid) != uid) _nextPiece = 0;
    _recordedFor = uid;
    if (uid.isNotEmpty) unawaited(SharedPreferencesUtil().saveString(recordedForKey, uid));
    recording.value = WatchRecording.started;
    onRecordingStartedCb?.call();
  }

  @override
  void onRecordingStopped() {
    recording.value = WatchRecording.unknown;
    onRecordingStoppedCb?.call();
  }

  @override
  void onRecordingError(String error) {
    // The text WatchAudioRecorderViewModel sends.
    recording.value = error == 'Microphone permission denied' ? WatchRecording.microphoneDenied : WatchRecording.failed;
    onRecordingErrorCb?.call(error);
  }

  @override
  void onMicrophonePermissionResult(bool granted) {
    onMicPermissionCb?.call(granted);
  }

  @override
  void onMainAppMicrophonePermissionResult(bool granted) {
    onMainAppMicPermissionCb?.call(granted);
  }

  @override
  void onWatchBatteryUpdate(double batteryLevel, int batteryState) {
    onBatteryUpdateCb?.call(batteryLevel, batteryState);
  }
}
