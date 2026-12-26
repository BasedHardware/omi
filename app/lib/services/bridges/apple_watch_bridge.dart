import 'package:flutter/foundation.dart';

import 'package:omi/gen/pigeon_communicator.g.dart';

/// What the Watch says about the recording the app asked it for. [running]: it recorded before that.
enum WatchRecording { unknown, started, running, microphoneDenied, failed }

/// Public bridge that implements Pigeon callbacks and forwards them to Dart-side listeners.
class AppleWatchFlutterBridge implements WatchRecorderFlutterAPI {
  /// The Watch's answer since the app last asked it to record, which sets this to unknown. A Watch that recorded
  /// before sends no message, only sound.
  static final recording = ValueNotifier(WatchRecording.unknown);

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
    if (recording.value == WatchRecording.unknown) recording.value = WatchRecording.running;
    onChunk?.call(audioChunk, chunkIndex, isLast, sampleRate);
  }

  @override
  void onRecordingStarted() {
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
