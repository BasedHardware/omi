// Once a day per free account: can this phone transcribe by itself, and if not, why. It measures the
// share of free phones the phone-first plan works on before the plan reaches more people. Closed
// values only; it never asks for a permission and never affects transcription.
//
// Stored at 100%, not the 2% default, by a temporary waiver (David Zhang, 2026-12-23) until the free
// plan's 10% rollout finishes: then take it off the keep list in contracts/analytics/posthog.json.

import 'dart:io';

import 'package:clock/clock.dart';
import 'package:device_info_plus/device_info_plus.dart';
import 'package:flutter/foundation.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/models/subscription.dart';
import 'package:omi/services/devices/pairing_failure.dart' show iosMajorVersion;
import 'package:omi/services/live_preview/live_preview_setup.dart';
import 'package:omi/services/on_device/asr_model_catalog.dart';
import 'package:omi/services/on_device/on_device_model.dart';
import 'package:omi/services/on_device/on_device_transcription_controller.dart';
import 'package:omi/services/on_device/sherpa_on_device_model.dart';
import 'package:omi/utils/analytics/registry/events.g.dart';
import 'package:omi/utils/analytics/registry/typed_events.dart';
import 'package:omi/utils/logger.dart';

class OnDeviceCapabilityTelemetry {
  OnDeviceCapabilityTelemetry({
    OnDeviceTranscriptionController Function()? controller,
    Future<int?> Function()? readOsVersion,
    Future<LivePreviewPermission> Function()? readSpeechPermission,
    void Function(RegisteredEvent event)? emit,
  })  : _controller = controller ?? (() => OnDeviceTranscriptionController.instance),
        _readOsVersion = readOsVersion ?? _osVersion,
        _readSpeechPermission = readSpeechPermission ?? LivePreviewSetup.instance.permission,
        _emit = emit ?? const TypedEvents().emit;

  static final instance = OnDeviceCapabilityTelemetry();

  final OnDeviceTranscriptionController Function() _controller;
  final Future<int?> Function() _readOsVersion;
  final Future<LivePreviewPermission> Function() _readSpeechPermission;
  final void Function(RegisteredEvent event) _emit;
  bool _busy = false;

  /// Reports for a free [subscription] not reported today. Safe to call on every plan read.
  Future<void> report(UserSubscriptionResponse? subscription) async {
    final plan = subscription?.subscription.plan;
    final prefs = SharedPreferencesUtil();
    final uid = prefs.uid;
    if (_busy || plan == null || plan.isPaid || plan.isUnknown || uid.isEmpty) return;
    final today = clock.now().toUtc().toIso8601String().substring(0, 10);
    final key = 'onDeviceCapabilityReported:$uid';
    if (prefs.getString(key) == today) return;
    _busy = true;
    try {
      final controller = _controller();
      await controller.ensureLoaded();
      final model = controller.model;
      // Still finding the engine: a later plan read reports it.
      if (controller.runnerEnabled && !model.engineResolved && !model.detectionFailed) return;
      final osVersion = await _readOsVersion();
      final permission = await _readSpeechPermission();
      if (prefs.uid != uid) return;
      await prefs.saveString(key, today);
      _emit(OnDeviceCapabilityObserved(
        capable: controller.phoneFirstCapable,
        monthlyCloudMinutes: subscription!.hasMonthlyCloudMinutes,
        engine: _engine(model.engine),
        blockedReason: blockedReason(controller),
        modelState: _modelState(model.status.phase),
        speechPermission: switch (permission) {
          LivePreviewPermission.authorized => OnDeviceCapabilityObservedSpeechPermission.granted,
          LivePreviewPermission.notDetermined => OnDeviceCapabilityObservedSpeechPermission.notAsked,
          LivePreviewPermission.blocked => OnDeviceCapabilityObservedSpeechPermission.denied,
          // Android's engines run in the app and need no speech permission.
          LivePreviewPermission.unknown => OnDeviceCapabilityObservedSpeechPermission.unknown,
        },
        osVersion: osVersion,
      ));
    } catch (e) {
      Logger.debug('On-device capability not reported: $e');
    } finally {
      _busy = false;
    }
  }

  /// Why [controller]'s phone cannot honour phone-first; none when it can.
  @visibleForTesting
  static OnDeviceCapabilityObservedBlockedReason blockedReason(OnDeviceTranscriptionController controller) {
    if (!controller.runnerEnabled) return OnDeviceCapabilityObservedBlockedReason.runnerOff;
    final model = controller.model;
    if (model.detectionFailed) return OnDeviceCapabilityObservedBlockedReason.detectionFailed;
    if (!model.status.isSupported) {
      final device = model is SherpaOnDeviceModel ? model.device : null;
      return device == null ? OnDeviceCapabilityObservedBlockedReason.engineUnavailable : deviceBlockedReason(device);
    }
    if (!controller.phoneFirstActive) return OnDeviceCapabilityObservedBlockedReason.phoneFirstOff;
    return OnDeviceCapabilityObservedBlockedReason.none;
  }

  /// The [AsrDevice.supportsSherpa] condition that failed.
  @visibleForTesting
  static OnDeviceCapabilityObservedBlockedReason deviceBlockedReason(AsrDevice device) {
    if (device.androidSdk == null) return OnDeviceCapabilityObservedBlockedReason.osUnknown;
    if (device.androidSdk == 37) return OnDeviceCapabilityObservedBlockedReason.android17;
    if (!device.arm64) return OnDeviceCapabilityObservedBlockedReason.notArm64;
    return OnDeviceCapabilityObservedBlockedReason.engineUnavailable;
  }

  static OnDeviceCapabilityObservedEngine _engine(String? engine) {
    if (engine == null) return OnDeviceCapabilityObservedEngine.none;
    for (final value in OnDeviceCapabilityObservedEngine.values) {
      if (value.wireName == engine) return value;
    }
    return OnDeviceCapabilityObservedEngine.other;
  }

  static OnDeviceCapabilityObservedModelState _modelState(OnDeviceModelPhase phase) => switch (phase) {
        OnDeviceModelPhase.unsupported => OnDeviceCapabilityObservedModelState.unsupported,
        OnDeviceModelPhase.notDownloaded => OnDeviceCapabilityObservedModelState.notDownloaded,
        OnDeviceModelPhase.waitingForWifi => OnDeviceCapabilityObservedModelState.waitingForWifi,
        OnDeviceModelPhase.downloading => OnDeviceCapabilityObservedModelState.downloading,
        OnDeviceModelPhase.installed => OnDeviceCapabilityObservedModelState.installed,
        OnDeviceModelPhase.failed => OnDeviceCapabilityObservedModelState.failed,
      };

  /// The Android SDK level or the iOS major version; null when unknown. The platform is on every event.
  static Future<int?> _osVersion() async {
    try {
      if (Platform.isAndroid) return (await DeviceInfoPlugin().androidInfo).version.sdkInt;
      if (Platform.isIOS) return iosMajorVersion((await DeviceInfoPlugin().iosInfo).systemVersion);
    } catch (_) {
      // Reported without it.
    }
    return null;
  }
}
