// Pages that asked the server or the device for something and got no usable answer: each says so and
// offers another try, instead of "up to date", "not made yet" or nothing at all.
// Pictures: flutter test --dart-define=OMI_RENDER_OUTPUT=<dir> test/widgets/failed_answer_pages_test.dart
import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:provider/provider.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/app.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/env/env.dart';
import 'package:omi/pages/apps/app_detail/app_detail.dart';
import 'package:omi/pages/apps/providers/add_app_provider.dart';
import 'package:omi/pages/episodes/live_episode_page.dart';
import 'package:omi/pages/home/firmware_mixin.dart';
import 'package:omi/pages/home/firmware_update.dart';
import 'package:omi/pages/home/omiglass_ota_update.dart';
import 'package:omi/pages/settings/settings_destinations.dart';
import 'package:omi/pages/settings/settings_drawer.dart';
import 'package:omi/pages/settings/settings_search_index.dart';
import 'package:omi/pages/settings/wrapped_2025_page.dart';
import 'package:omi/providers/app_provider.dart';
import 'package:omi/providers/capture_provider.dart';
import 'package:omi/providers/device_provider.dart';
import 'package:omi/providers/home_provider.dart';
import 'package:omi/services/devices/connectors/omiglass_connection.dart';
import 'package:omi/services/devices/models.dart';
import 'package:omi/services/wals/wal_interfaces.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/device.dart';
import 'package:omi/utils/enums.dart';
import 'package:omi/utils/platform/platform_manager.dart';

import '../../integration_test/visual_audit/fakes.dart';
import '../helpers/render_shells.dart';

class _EnvFields implements EnvFields {
  const _EnvFields();
  @override
  String? get apiBaseUrl => 'http://failed-answer.test/';
  @override
  dynamic noSuchMethod(Invocation invocation) => null;
}

final _glass = BtDevice(
    id: 'glass',
    name: 'OMI Glass',
    type: DeviceType.openglass,
    rssi: -40,
    modelNumber: 'OMI Glass',
    firmwareRevision: '2.3.2');

const _release = <String, dynamic>{
  'version': '2.4.0',
  'download_url': 'https://example.invalid/firmware.bin',
  'changelog': 'Faster photos',
};

class _Connection extends Fake implements OmiGlassConnection {
  bool otaSupported = true;
  void Function()? lost;
  void Function(OmiGlassOtaStatus status)? report;

  /// What the glasses answer when asked how the update stands.
  OmiGlassOtaStatus? otaStatus;

  @override
  Future<bool> isOtaSupported() async => otaSupported;

  /// The version the glasses report; null when it cannot be read.
  String? firmware;

  @override
  Future<String?> readFirmwareRevision() async => firmware;

  @override
  Future<OmiGlassOtaStatus?> getOtaStatus() async => otaStatus;

  @override
  Future<StreamSubscription?> subscribeToOtaStatus({
    required void Function(OmiGlassOtaStatus status) onStatusReceived,
    void Function()? onStreamEnded,
    void Function(dynamic error)? onStreamError,
  }) async {
    report = onStatusReceived;
    return null;
  }

  @override
  Future<bool> performOtaUpdate({
    required String ssid,
    required String password,
    required String firmwareUrl,
    void Function(OmiGlassOtaStatus status)? onStatusUpdate,
    void Function()? onConnectionLost,
  }) async {
    lost = onConnectionLost;
    report = onStatusUpdate;
    return true;
  }
}

class _Glasses extends AuditDeviceProvider {
  _Glasses() : super(connected: true, battery: 80, device: _glass);

  /// What the next firmware check learns; empty when the server gives no usable answer.
  Map<String, dynamic> answer = {};
  int checks = 0;

  @override
  Map<String, dynamic> latestOmiGlassFirmwareDetails = {};

  @override
  Future<bool> checkFirmwareUpdates({Object? session, int? generation}) async {
    checks++;
    latestOmiGlassFirmwareDetails = answer;
    return false;
  }
}

App _paidApp() => App(
      id: 'app-1',
      name: 'Meeting Notes',
      author: 'Example Studio',
      description: 'Turns every meeting into a short list of decisions and follow-ups.',
      image: '',
      capabilities: {'chat'},
      status: 'approved',
      category: 'productivity',
      approved: true,
      ratingCount: 0,
      enabled: true,
      deleted: false,
      isPaid: true,
      price: 4.99,
      isUserPaid: true,
      paymentLink: 'https://example.invalid/pay',
    );

class _PhoneSync {
  int getInFlightSeconds() => 0;
  List<dynamic> getSessionUnsyncedWals(int start) => const [];
  List<dynamic> getSessionWals(int start) => const [];
}

class _Syncs {
  final phone = _PhoneSync();
}

class _NoWals implements IWalService {
  @override
  dynamic getSyncs() => _Syncs();
  @override
  dynamic noSuchMethod(Invocation invocation) => null;
}

/// A phone recording the reader paused before any line arrived.
class _PausedPhone extends CaptureProvider {
  _PausedPhone() : super(walService: _NoWals()) {
    updateRecordingState(RecordingState.pause);
  }
  @override
  String? get liveCaptureSource => 'phone';
  @override
  bool get isPaused => true;
}

class _Apps extends AppProvider {
  @override
  Future<App?> getAppDetails(String id) async => _paidApp();
}

void main() {
  setUpAll(() async {
    await loadFonts();
    Env.init(const _EnvFields());
    PlatformManager.initializeForLocalHarness();
  });

  setUp(() async {
    SharedPreferences.setMockInitialValues({'uid': 'failed-answer-user'});
    await SharedPreferencesUtil.init();
  });

  const upToDate = 'Your device is up to date';
  const checkFailed = "Couldn't check for updates.";
  const notConfirmed =
      "OMI Glass didn't confirm that the update finished. Wait a moment, then try again to check its version.";

  Future<(_Glasses, _Connection)> openGlassPage(
    WidgetTester tester, {
    Map<String, dynamic>? details,
    Map<String, dynamic> answer = const {},
    bool otaSupported = true,
    Brightness brightness = Brightness.dark,
  }) async {
    final provider = _Glasses()..answer = answer;
    final connection = _Connection()..otaSupported = otaSupported;
    await pumpRenderApp(
      tester,
      OmiGlassOtaUpdate(device: _glass, latestFirmwareDetails: details, connect: (_) async => connection),
      brightness: brightness,
      providers: [ChangeNotifierProvider<DeviceProvider>.value(value: provider)],
    );
    return (provider, connection);
  }

  Future<void> tapTryAgain(WidgetTester tester) async {
    await tester.tap(find.text('Try Again'));
    await settleRenderFrames(tester);
  }

  for (final details in <Map<String, dynamic>?>[
    null,
    {},
    {'version': null},
    {'version': ''}
  ]) {
    testWidgets('OpenGlass does not claim to be up to date on $details', (tester) async {
      final (provider, _) = await openGlassPage(tester, details: details);
      expect(find.text(upToDate), findsNothing);
      expect(find.text(checkFailed), findsOneWidget);
      expect(provider.checks, 1);

      provider.answer = DeviceUtils.firmwareNoNewer;
      await tapTryAgain(tester);
      expect(find.text(upToDate), findsOneWidget);
      expect(find.text(checkFailed), findsNothing);
    });
  }

  testWidgets('OpenGlass is up to date when the server has nothing newer, and offers what it does have',
      (tester) async {
    final (provider, _) = await openGlassPage(tester, details: DeviceUtils.firmwareNoNewer);
    expect(find.text(upToDate), findsOneWidget);
    expect(provider.checks, 0);

    await tester.pumpWidget(const SizedBox.shrink());
    await openGlassPage(tester, answer: _release);
    expect(find.text(upToDate), findsNothing);
    expect(find.text('2.4.0'), findsOneWidget);
  });

  testWidgets('Try Again on glasses that cannot update over Wi-Fi does not end in "up to date"', (tester) async {
    await openGlassPage(tester, details: _release, otaSupported: false);
    expect(find.text("This firmware can't be updated over Wi-Fi."), findsOneWidget);
    await tapTryAgain(tester);
    expect(find.text(upToDate), findsNothing);
    expect(find.text("This firmware can't be updated over Wi-Fi."), findsOneWidget);
  });

  Future<(_Glasses, _Connection)> updateTo95(WidgetTester tester, {Brightness brightness = Brightness.dark}) async {
    final (provider, connection) = await openGlassPage(tester, details: _release, brightness: brightness);
    final fields = find.byType(TextField);
    await tester.enterText(fields.at(0), 'Home');
    await tester.enterText(fields.at(1), 'example-password');
    final start = find.byKey(const Key('omiglass_ota_install'));
    await tester.ensureVisible(start);
    await tester.tap(start);
    await settleRenderFrames(tester);
    connection.report!(OmiGlassOtaStatus(otaStatusInstalling, 95));
    await tester.pump();
    return (provider, connection);
  }

  test('only an explicit installation status confirms success', () {
    expect(OmiGlassOtaStatus(otaStatusRebooting, 100).isSuccess, isFalse);
    expect(OmiGlassOtaStatus(otaStatusInstallComplete, 100).isSuccess, isTrue);
  });

  testWidgets('reboot waits for a fresh normalized target revision', (tester) async {
    final (_, connection) = await updateTo95(tester);
    connection.report!(OmiGlassOtaStatus(otaStatusRebooting, 100));
    await tester.pump(const Duration(seconds: 5));
    expect(find.text('Firmware Updated'), findsNothing);
    expect(find.text('Update Not Confirmed'), findsNothing);
    connection.firmware = ' v2.4.0 ';
    await tester.pump(const Duration(seconds: 5));
    expect(find.text('Firmware Updated'), findsOneWidget);
  });

  testWidgets('a different revision on reconnect cannot confirm the target', (tester) async {
    final (_, connection) = await updateTo95(tester);
    connection.firmware = '2.3.9';
    connection.lost!();
    await tester.pump();
    expect(find.text('Update Not Confirmed'), findsOneWidget);
  });

  testWidgets('reboot keeps retrying while the pre-reboot link still reports the old revision', (tester) async {
    final (_, connection) = await updateTo95(tester);
    connection.firmware = '2.3.2';
    connection.report!(OmiGlassOtaStatus(otaStatusRebooting, 100));
    await tester.pump(const Duration(seconds: 15));
    expect(find.text('Update Not Confirmed'), findsNothing);
    expect(find.text('Firmware Updated'), findsNothing);

    connection.firmware = '2.4.0';
    connection.lost!();
    await tester.pump();
    expect(find.text('Firmware Updated'), findsOneWidget);
  });

  testWidgets('a mismatched revision fails only after an actual disconnect during reboot', (tester) async {
    final (_, connection) = await updateTo95(tester);
    connection.firmware = '2.3.2';
    connection.report!(OmiGlassOtaStatus(otaStatusRebooting, 100));
    await tester.pump(const Duration(seconds: 6));
    expect(find.text('Update Not Confirmed'), findsNothing);

    connection.lost!();
    await tester.pump();
    expect(find.text('Update Not Confirmed'), findsOneWidget);
  });

  testWidgets('a late install failure wins over reboot verification', (tester) async {
    final (_, connection) = await updateTo95(tester);
    connection.report!(OmiGlassOtaStatus(otaStatusRebooting, 100));
    connection.report!(OmiGlassOtaStatus(otaStatusInstallFailed, 0));
    connection.firmware = '2.4.0';
    await tester.pump(const Duration(seconds: 6));
    expect(find.text('Update Failed'), findsOneWidget);
    expect(find.text('Firmware Updated'), findsNothing);
  });

  testWidgets('repeated reboot notifications do not extend the three minute deadline', (tester) async {
    final (_, connection) = await updateTo95(tester);
    connection.report!(OmiGlassOtaStatus(otaStatusRebooting, 100));
    await tester.pump(const Duration(minutes: 2));
    connection.report!(OmiGlassOtaStatus(otaStatusRebooting, 100));
    await tester.pump(const Duration(minutes: 1));
    expect(find.text('Update Not Confirmed'), findsOneWidget);
  });

  testWidgets('silence near the end of an OpenGlass update is not success', (tester) async {
    final (_, connection) = await updateTo95(tester);
    await tester.pump(const Duration(seconds: 6));
    expect(find.text('Firmware Updated'), findsNothing);
    await tester.pump(const Duration(seconds: 25));
    expect(find.text('Update Not Confirmed'), findsOneWidget);
    expect(find.text(notConfirmed), findsOneWidget);
    expect(find.textContaining("Couldn't connect"), findsNothing);

    // The glasses were only slow: their next word is shown, whichever way it went.
    connection.report!(OmiGlassOtaStatus(otaStatusInstallFailed, 0));
    await tester.pump();
    expect(find.text('Update Failed'), findsOneWidget);
    expect(find.text('Installation failed. Your device is still on its current firmware.'), findsOneWidget);
  });

  testWidgets('Try Again after silence offers no second install while the glasses are still installing',
      (tester) async {
    final (_, connection) = await updateTo95(tester);
    await tester.pump(const Duration(seconds: 31));
    connection.otaStatus = OmiGlassOtaStatus(otaStatusInstalling, 0);
    connection.report = null;
    await tapTryAgain(tester);
    expect(find.byKey(const Key('omiglass_ota_install')), findsNothing);
    expect(find.text('Installing Firmware'), findsOneWidget);

    // Silent again: the page still does not know. Then the glasses say how it went.
    await tester.pump(const Duration(seconds: 31));
    expect(find.text('Update Not Confirmed'), findsOneWidget);
    await tapTryAgain(tester);
    connection.report!(OmiGlassOtaStatus(otaStatusInstallComplete, 100));
    await tester.pump();
    expect(find.text('Firmware Updated'), findsOneWidget);
  });

  testWidgets('Try Again after silence checks the version once the glasses are done', (tester) async {
    // The app's own copy still says 2.3.2: only the glasses know.
    final (_, connection) = await updateTo95(tester);
    await tester.pump(const Duration(seconds: 31));
    connection.otaStatus = OmiGlassOtaStatus(otaStatusIdle, 0);
    await tapTryAgain(tester);
    expect(find.text('Unable to determine current firmware version'), findsOneWidget);
    expect(find.byKey(const Key('omiglass_ota_install')), findsNothing);

    connection.firmware = '2.4.0';
    await tapTryAgain(tester);
    expect(find.text(upToDate), findsOneWidget);
    expect(find.text('2.4.0'), findsOneWidget);
  });

  testWidgets('an OpenGlass update the glasses confirm is a success', (tester) async {
    final (_, connection) = await updateTo95(tester);
    connection.report!(OmiGlassOtaStatus(otaStatusInstallComplete, 100));
    await tester.pump();
    expect(find.text('Update Not Confirmed'), findsNothing);
    expect(find.text('OMI Glass is updated and will restart on its own.'), findsOneWidget);
    await tester.pump(const Duration(seconds: 31));
    expect(find.text('Update Not Confirmed'), findsNothing);
  });

  testWidgets('Wrapped that could not be read does not offer to make a new one', (tester) async {
    // Flutter's test HTTP client answers every request with 400.
    await pumpRenderApp(tester, const Wrapped2025Page());
    await tester.pump(const Duration(seconds: 5));
    await settleRenderFrames(tester);
    expect(find.byKey(const ValueKey('wrapped_generate_button')), findsNothing);
    expect(find.text("Couldn't load this page. Check your connection and try again."), findsOneWidget);
    expect(find.text('Try Again'), findsOneWidget);
  });

  Future<void> openWhatsNew(WidgetTester tester, {Brightness brightness = Brightness.dark}) async {
    await pumpSheetOnShell(
      tester,
      (context) => openSettingsDestination(context, SettingsDestination.whatsNew),
      background: Scaffold(
          backgroundColor: OmiColors.forBrightness(brightness).surface0, body: const SafeArea(child: SettingsDrawer())),
      brightness: brightness,
    );
    await tester.pump(const Duration(seconds: 5));
    await settleRenderFrames(tester);
  }

  testWidgets("What's New that could not be loaded says so instead of closing itself", (tester) async {
    await openWhatsNew(tester);
    expect(find.text("Couldn't load what's new"), findsOneWidget);
    expect(find.text('Try Again'), findsOneWidget);
  });

  Future<void> startWithUnreadLanguage(WidgetTester tester, {Brightness brightness = Brightness.dark}) async {
    SharedPreferencesUtil().onboardingCompleted = true;
    final home = HomeProvider();
    await pumpHomeShell(tester,
        brightness: brightness, providers: [ChangeNotifierProvider<HomeProvider>.value(value: home)]);
    var done = false;
    home.setupUserPrimaryLanguage().whenComplete(() => done = true);
    for (var i = 0; i < 50 && !done; i++) {
      await tester.pump(const Duration(milliseconds: 200));
    }
    expect(done, isTrue);
    await tester.pump(const Duration(seconds: 1));
    await settleRenderFrames(tester);
  }

  testWidgets('a language that could not be read does not open the "tell us your language" sheet', (tester) async {
    await startWithUnreadLanguage(tester);
    expect(find.text('Tell us your primary language'), findsNothing);
  });

  Future<void> openPaidApp(
    WidgetTester tester, {
    Future<Map<String, dynamic>?> Function(String)? subscription,
    Brightness brightness = Brightness.dark,
  }) async {
    await pumpRenderApp(
      tester,
      AppDetailPage(
        app: _paidApp(),
        preventAutoOpenHomePage: true,
        appDetailsLoader: (_) async => null,
        subscriptionLoader: subscription ?? (_) async => null,
      ),
      brightness: brightness,
      providers: [
        ChangeNotifierProvider<AppProvider>.value(value: _Apps()),
        ChangeNotifierProvider<AddAppProvider>(create: (_) => AddAppProvider()),
      ],
    );
    await settleRenderFrames(tester);
  }

  testWidgets('a paid app whose subscription could not be read says so, and Try Again brings Cancel back',
      (tester) async {
    Map<String, dynamic>? answer;
    await openPaidApp(tester, subscription: (_) async => answer);
    expect(find.text('Cancel Subscription'), findsNothing);
    final retry = find.byKey(const Key('app-detail-retry'));
    expect(retry, findsOneWidget);

    answer = {
      'has_cancellable_subscription': true,
      'subscription': {'status': 'active', 'cancel_at_period_end': false},
    };
    await tester.ensureVisible(retry);
    await tester.tap(retry);
    await settleRenderFrames(tester);
    expect(retry, findsNothing);
    expect(find.text('Cancel Subscription'), findsOneWidget);
  });

  group('pictures', () {
    for (final brightness in Brightness.values) {
      final mode = brightness.name;

      testWidgets('OpenGlass check failed ($mode)', (tester) async {
        await openGlassPage(tester, brightness: brightness);
        await captureRenderFrame(tester, 'openglass-check-failed-$mode', pixelRatio: 2);
      });

      testWidgets('OpenGlass update not confirmed ($mode)', (tester) async {
        await updateTo95(tester, brightness: brightness);
        await tester.pump(const Duration(seconds: 31));
        await settleRenderFrames(tester);
        await captureRenderFrame(tester, 'openglass-not-confirmed-$mode', pixelRatio: 2);
      });

      testWidgets('OpenGlass still installing, after Try Again ($mode)', (tester) async {
        final (_, connection) = await updateTo95(tester, brightness: brightness);
        await tester.pump(const Duration(seconds: 31));
        connection.otaStatus = OmiGlassOtaStatus(otaStatusInstalling, 0);
        final retry = find.text('Try Again');
        if (retry.evaluate().isNotEmpty) await tapTryAgain(tester);
        await captureRenderFrame(tester, 'openglass-still-installing-$mode', pixelRatio: 2);
        await tester.pumpWidget(const SizedBox.shrink());
      });

      testWidgets('OpenGlass without Wi-Fi updates, after Try Again ($mode)', (tester) async {
        await openGlassPage(tester, details: _release, otaSupported: false, brightness: brightness);
        await tapTryAgain(tester);
        await captureRenderFrame(tester, 'openglass-not-supported-retry-$mode', pixelRatio: 2);
      });

      testWidgets("What's New not loaded ($mode)", (tester) async {
        await openWhatsNew(tester, brightness: brightness);
        await captureRenderFrame(tester, 'whats-new-not-loaded-$mode', pixelRatio: 2);
      });

      testWidgets('Home when the language could not be read ($mode)', (tester) async {
        await startWithUnreadLanguage(tester, brightness: brightness);
        await captureRenderFrame(tester, 'home-language-not-read-$mode', pixelRatio: 2);
      });

      testWidgets('paid app without its subscription ($mode)', (tester) async {
        await openPaidApp(tester, brightness: brightness);
        // The app's icon comes from the network and never loads here, so nothing is precached.
        await captureRenderFrame(tester, 'paid-app-subscription-not-read-$mode', pixelRatio: 2, precache: false);
      });

      testWidgets('paused recording with no lines ($mode)', (tester) async {
        await pumpRenderApp(tester, const LiveEpisodePage(),
            brightness: brightness,
            providers: [ChangeNotifierProvider<CaptureProvider>(create: (_) => _PausedPhone())]);
        await captureRenderFrame(tester, 'live-page-paused-$mode', pixelRatio: 2);
        await tester.pumpWidget(const SizedBox.shrink());
      });

      testWidgets('Wrapped not loaded ($mode)', (tester) async {
        await pumpRenderApp(tester, const Wrapped2025Page(), brightness: brightness);
        await tester.pump(const Duration(seconds: 5));
        await settleRenderFrames(tester);
        await captureRenderFrame(tester, 'wrapped-not-loaded-$mode', pixelRatio: 2);
      });

      testWidgets('pendant update stopped by Bluetooth ($mode)', (tester) async {
        final pendant = sampleRenderPendant;
        await pumpRenderApp(
          tester,
          FirmwareUpdate(device: pendant),
          brightness: brightness,
          platform: TargetPlatform.android,
          providers: [
            ChangeNotifierProvider<DeviceProvider>.value(
                value: AuditDeviceProvider(connected: true, battery: 82, device: pendant)),
          ],
        );
        await tester.pump(const Duration(seconds: 5));
        final state = tester.state(find.byType(FirmwareUpdate)) as FirmwareMixin;
        // ignore: invalid_use_of_protected_member
        state.setState(() => state.updateFailure = _bluetoothOffFailure);
        await settleRenderFrames(tester);
        await captureRenderFrame(tester, 'pendant-bluetooth-off-android-$mode', pixelRatio: 2);
      });
    }
  });
}

/// `install` is what Android reported before; `--dart-define=BEFORE=1` draws that picture.
const _bluetoothOffFailure =
    bool.hasEnvironment('BEFORE') ? FirmwareUpdateFailure.install : FirmwareUpdateFailure.bluetoothOff;
