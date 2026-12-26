import 'package:flutter_test/flutter_test.dart';

import 'package:clock/clock.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/models/subscription.dart';
import 'package:omi/services/live_preview/live_preview_setup.dart';
import 'package:omi/services/on_device/asr_model_catalog.dart';
import 'package:omi/services/on_device/on_device_capability_telemetry.dart';
import 'package:omi/services/on_device/on_device_model.dart';
import 'package:omi/services/on_device/on_device_settings.dart';
import 'package:omi/services/on_device/on_device_transcription_controller.dart';
import 'package:omi/utils/analytics/registry/events.g.dart';

import '../support/on_device_fakes.dart';

UserSubscriptionResponse _plan(PlanType plan) => UserSubscriptionResponse(
      subscription: Subscription(plan: plan, status: SubscriptionStatus.active),
      transcriptionSecondsUsed: 0,
      transcriptionSecondsLimit: 18000,
      wordsTranscribedUsed: 0,
      insightsGainedUsed: 0,
    );

void main() {
  var now = DateTime.utc(2026, 12, 23, 12);
  late List<RegisteredEvent> events;

  setUp(() async {
    SharedPreferences.setMockInitialValues({'uid': 'owner-a'});
    await SharedPreferencesUtil.init();
    now = DateTime.utc(2026, 12, 23, 12);
    events = [];
  });

  OnDeviceTranscriptionController controller(FakeOnDeviceModel model, {bool phoneFirst = true}) {
    final value =
        OnDeviceTranscriptionController(model: model, power: FakePhonePowerSource(), manageNativeCustody: false)
          ..debugActivate(settings: const OnDeviceSettings(), storefront: false, phoneFirst: phoneFirst);
    addTearDown(value.dispose);
    return value;
  }

  OnDeviceCapabilityTelemetry telemetry(OnDeviceTranscriptionController value) => OnDeviceCapabilityTelemetry(
      controller: () => value,
      readOsVersion: () async => 26,
      readSpeechPermission: () async => LivePreviewPermission.notDetermined,
      emit: events.add);

  Future<void> report(OnDeviceCapabilityTelemetry value, {PlanType plan = PlanType.basic}) =>
      withClock(Clock(() => now), () => value.report(_plan(plan)));

  test('one event per free account and UTC day', () async {
    final value = telemetry(controller(
        FakeOnDeviceModel(const OnDeviceModelStatus(phase: OnDeviceModelPhase.installed), 'speech_analyzer')));
    await Future.wait([report(value), report(value)]);
    await report(value);
    expect(events.single.wireName, 'On Device Capability Observed');
    expect(events.single.properties, {
      'capable': true,
      'monthly_cloud_minutes': true,
      'engine': 'speech_analyzer',
      'blocked_reason': 'none',
      'model_state': 'installed',
      'speech_permission': 'not_asked',
      'os_version': 26,
    });
    now = now.add(const Duration(days: 1));
    await report(value);
    expect(events, hasLength(2));
    SharedPreferencesUtil().uid = 'owner-b';
    await report(value);
    expect(events, hasLength(3));
  });

  test('never for a paid plan, or before the engine is known', () async {
    final model = FakeOnDeviceModel(const OnDeviceModelStatus(phase: OnDeviceModelPhase.notDownloaded), null, false);
    final value = telemetry(controller(model));
    await report(value, plan: PlanType.unlimited);
    await report(value);
    expect(events, isEmpty);
    model.engineResolved = true;
    await report(value);
    expect(events.single.properties, containsPair('engine', 'none'));
  });

  test('says why a phone is blocked', () {
    OnDeviceCapabilityObservedBlockedReason of(FakeOnDeviceModel model, {bool phoneFirst = true}) =>
        OnDeviceCapabilityTelemetry.blockedReason(controller(model, phoneFirst: phoneFirst));
    const unsupported = OnDeviceModelStatus(phase: OnDeviceModelPhase.unsupported);
    expect(of(FakeOnDeviceModel(unsupported)), OnDeviceCapabilityObservedBlockedReason.engineUnavailable);
    expect(
        of(FakeOnDeviceModel(unsupported, null, true, true)), OnDeviceCapabilityObservedBlockedReason.detectionFailed);
    expect(of(FakeOnDeviceModel(), phoneFirst: false), OnDeviceCapabilityObservedBlockedReason.phoneFirstOff);

    for (final (sdk, arm64, reason) in [
      (37, true, OnDeviceCapabilityObservedBlockedReason.android17),
      (36, false, OnDeviceCapabilityObservedBlockedReason.notArm64),
      (null, true, OnDeviceCapabilityObservedBlockedReason.osUnknown),
    ]) {
      final device = AsrDevice(androidSdk: sdk, arm64: arm64, ramMiB: 8000);
      expect(device.supportsSherpa, isFalse);
      expect(OnDeviceCapabilityTelemetry.deviceBlockedReason(device), reason);
    }
  });
}
