import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/models/plan_storefront.dart';
import 'package:omi/pages/conversation_capturing/capture_state_header.dart';
import 'package:omi/pages/conversations/capture_state_labels.dart';
import 'package:omi/pages/on_device/on_device_settings_page.dart';
import 'package:omi/services/on_device/on_device_model.dart';
import 'package:omi/services/on_device/on_device_settings.dart';
import 'package:omi/services/on_device/on_device_transcription_controller.dart';
import 'package:omi/services/on_device/phone_power_source.dart';
import 'package:omi/ui/ui.dart';

import '../helpers/render_shells.dart';
import '../support/on_device_fakes.dart';

/// Renders the three new live-capture statuses and the On-Device Transcription settings a
/// phone-first reader sees without the storefront flag, and checks each lays out without an
/// exception. With `--dart-define=OMI_RENDER_OUTPUT=<dir>` it writes the PR evidence PNGs.
void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  setUpAll(loadFonts);
  setUp(() async {
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
  });

  OnDeviceTranscriptionController phoneFirstController() => OnDeviceTranscriptionController(
        model: FakeOnDeviceModel(const OnDeviceModelStatus(phase: OnDeviceModelPhase.installed)),
        power: const UnknownPhonePowerSource(),
      )..debugActivate(settings: const OnDeviceSettings(), storefront: false, phoneFirst: true);

  testWidgets('live capture header: check key, refused audio, phone warm', (tester) async {
    Widget header(CaptureDisplayState state) => SizedBox(
          height: kToolbarHeight,
          child: ConversationStateAppBar(state: state, bufferingFor: const Duration(minutes: 3)),
        );
    await pumpRenderApp(
      tester,
      Builder(
        builder: (context) => Scaffold(
          backgroundColor: OmiColors.surface0,
          body: SafeArea(
            child: Column(
              children: [
                header(CaptureDisplayState.bufferingOffline),
                const SizedBox(height: OmiSpacing.md),
                header(CaptureDisplayState.checkSttKey),
                const SizedBox(height: OmiSpacing.md),
                header(CaptureDisplayState.sttAudioRefused),
                const SizedBox(height: OmiSpacing.md),
                header(CaptureDisplayState.phoneWarm),
              ],
            ),
          ),
        ),
      ),
      includeDefaultProviders: false,
    );
    expect(find.text('Check API key'), findsOneWidget);
    expect(find.text('Some audio not transcribed'), findsOneWidget);
    expect(find.text('Phone warm, pausing'), findsOneWidget);
    await captureRenderFrame(tester, '001-mobile-ios-live-capture-stt-statuses');
  });

  testWidgets('Transcription settings row for a phone-first reader', (tester) async {
    await pumpRenderApp(
      tester,
      Builder(
        builder: (context) => Scaffold(
          backgroundColor: OmiColors.surface0,
          body: SafeArea(
            child: Padding(
              padding: const EdgeInsets.all(OmiSpacing.md),
              child: OnDeviceSettingsEntry(controller: phoneFirstController()),
            ),
          ),
        ),
      ),
      platform: TargetPlatform.android,
      includeDefaultProviders: false,
    );
    expect(find.byKey(const Key('on_device_settings_entry')), findsOneWidget);
    await captureRenderFrame(tester, '002-mobile-android-on-device-settings-row');
  });

  testWidgets('On-Device Transcription page without the storefront', (tester) async {
    await pumpRenderApp(
      tester,
      OnDeviceSettingsView(
        controller: phoneFirstController(),
        usage: const StorefrontUsage(
          kind: 'usage_budget',
          percent: 80,
          resetLabel: 'resets Jan 1',
          meterLine: '80% used · resets Jan 1',
          hoursLeft: 3,
          moreLabel: 'Get more usage',
        ),
        plansSheetAvailable: true,
        showSaveUsage: false,
        pendingSeconds: 2400,
        pendingBytes: 48 * 1024 * 1024,
        onGetMoreUsage: () {},
      ),
      platform: TargetPlatform.android,
      includeDefaultProviders: false,
    );
    expect(find.byKey(const Key('on_device_settings_when')), findsOneWidget);
    expect(find.byKey(const Key('on_device_settings_enabled')), findsNothing);
    await captureRenderFrame(tester, '003-mobile-android-on-device-page-phone-first');
  });
}
