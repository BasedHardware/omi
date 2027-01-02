// Home's real Connect page (iOS 18+) after Apple's accessory sheet closes: the checklist, Try Again
// and Having trouble? must sit above the page's own Get Omi / Connection guide bar on a small and a
// standard iPhone, and stay reachable at large text. With `--dart-define=OMI_RENDER_OUTPUT=<dir>`
// it also writes the PNGs used as PR evidence.
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:provider/provider.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/l10n/app_localizations_en.dart';
import 'package:omi/pages/capture/connect.dart';
import 'package:omi/pages/onboarding/device_gate/device_gate.dart';
import 'package:omi/pages/onboarding/device_gate/device_gate_menu.dart';
import 'package:omi/pages/onboarding/variants/pocket/accessory_pairing_step.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/providers/device_provider.dart';
import 'package:omi/providers/onboarding_provider.dart';
import 'package:omi/services/devices/accessory_setup.dart';

import '../../integration_test/visual_audit/fakes.dart' show AuditDeviceProvider;
import '../helpers/render_shells.dart';

final _l10n = AppLocalizationsEn();

/// Nothing connected; the page reads only these while the sheet is closed.
class _Pairing extends ChangeNotifier implements OnboardingProvider {
  @override
  bool isConnected = false;
  @override
  bool get isConnectingWatch => false;
  @override
  String deviceName = '';
  @override
  DeviceType? deviceType;

  @override
  dynamic noSuchMethod(Invocation invocation) => super.noSuchMethod(invocation);
}

/// Logical size and safe-area insets of the phones checked.
const _phones = {
  'se': (size: Size(375, 667), top: 20.0, bottom: 0.0),
  'iphone16': (size: Size(393, 852), top: 59.0, bottom: 34.0),
};

Future<void> _pumpClosedConnectPage(
  WidgetTester tester, {
  required String phone,
  required double textScale,
  required bool nothingFound,
}) async {
  final spec = _phones[phone]!;
  final previous = AccessorySetup.instance;
  AccessorySetup.instance = AccessorySetup(
    isIOS: true,
    debugLog: (_) {},
    invoke: (method, [args]) async => switch (method) {
      'isSupported' => true,
      'status' => {'active': true, 'accessories': const []},
      'nearby' => <String, int>{},
      'pick' => {
          'outcome': 'cancelled',
          if (nothingFound) 'discovery': {'filtered': true, 'rows': 0},
        },
      _ => null,
    },
  );
  addTearDown(() => AccessorySetup.instance = previous);
  tester.platformDispatcher.textScaleFactorTestValue = textScale;
  addTearDown(tester.platformDispatcher.clearTextScaleFactorTestValue);
  await pumpRenderApp(
    tester,
    const ConnectDevicePage(),
    viewport: spec.size,
    includeDefaultProviders: false,
    providers: [
      ChangeNotifierProvider<OnboardingProvider>(create: (_) => _Pairing()),
      ChangeNotifierProvider<DeviceProvider>(create: (_) => AuditDeviceProvider()),
    ],
  );
  tester.view.padding = FakeViewPadding(top: spec.top, bottom: spec.bottom);
  tester.view.viewPadding = FakeViewPadding(top: spec.top, bottom: spec.bottom);
  await settleRenderFrames(tester);
  await tester.tap(find.byKey(const Key('connect_accessory_add_device')));
  await settleRenderFrames(tester);
}

/// The part of the page's list the reader sees without scrolling.
Rect _visibleList(WidgetTester tester) => tester.getRect(find.byType(Scrollable).first);

void main() {
  setUpAll(loadFonts);
  setUp(() async {
    AccessoryPickerSession.current.reset();
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
  });

  for (final phone in _phones.keys) {
    testWidgets('$phone: connect-first onboarding offers a guide on the second empty sheet', (tester) async {
      final spec = _phones[phone]!;
      final suffix = phone == 'iphone16' ? '' : '-$phone';
      await pumpRenderApp(
        tester,
        OmiFreshChrome(
          progress: 0.54,
          onBack: () {},
          trailing: DeviceGateMenu(onUseDifferentAccount: () async {}),
          child: AccessoryPairingStep(
            gate: DeviceGate(exitLabel: _l10n.onboardingNoOmiYet, onExit: () {}),
            onConnected: () {},
            pick: () async =>
                const AccessoryPick(AccessoryPickOutcome.cancelled, discovery: AccessoryDiscovery(filtered: true)),
            connect: (_) async => true,
          ),
        ),
        viewport: spec.size,
        brightness: Brightness.light,
        fresh: true,
        includeDefaultProviders: false,
      );
      tester.view.padding = tester.view.viewPadding = FakeViewPadding(top: spec.top, bottom: spec.bottom);
      await settleRenderFrames(tester);
      expect(find.text(_l10n.pairingEmptyWake), findsOneWidget);
      expect(find.text(_l10n.connectionGuide), findsNothing);
      await captureRenderFrame(tester, 'ios-empty-picker-first$suffix');
      await tester.tap(find.byKey(const Key('pairing_accessory_try_again')));
      await settleRenderFrames(tester);
      expect(find.text(_l10n.connectionGuide).hitTestable(), findsOneWidget);
      await captureRenderFrame(tester, 'ios-empty-picker-recovery$suffix');
      final checklist = tester.getRect(find.byKey(const Key('pairing_accessory_closed_checklist')));
      expect(checklist.bottom, lessThanOrEqualTo(_visibleList(tester).bottom));
    });

    testWidgets('$phone: after a close, the checklist, Try Again and Having trouble fit without scrolling',
        (tester) async {
      await _pumpClosedConnectPage(tester, phone: phone, textScale: 1, nothingFound: true);
      expect(find.text(_l10n.findDeviceNoneTitle), findsOneWidget);
      expect(find.text(_l10n.setupGetOmiDevice), findsOneWidget, reason: 'the real page, with its bottom bar');
      final visible = _visibleList(tester);
      for (final key in [
        'connect_accessory_closed_checklist',
        'connect_accessory_add_device',
        'connect_accessory_trouble'
      ]) {
        final rect = tester.getRect(find.byKey(Key(key)));
        expect(rect.bottom, lessThanOrEqualTo(visible.bottom), reason: '$key is below the fold on $phone');
      }
      await captureRenderFrame(tester, 'connect-closed-$phone');
      await tester.tap(find.byKey(const Key('connect_accessory_add_device')));
      await settleRenderFrames(tester);
      expect(find.text(_l10n.connectionGuide), findsOneWidget);
      expect(find.text(_l10n.pairingHelpTitle).hitTestable(), findsOneWidget);
      await captureRenderFrame(tester, 'connect-repeated-$phone');
      await tester.tap(find.byKey(const Key('connect_accessory_trouble')));
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 600));
      expect(find.text(_l10n.pairingHelpLightRed), findsOneWidget);
    });

    testWidgets('$phone: at large text, Having trouble is reachable and opens Omi pairing help', (tester) async {
      await _pumpClosedConnectPage(tester, phone: phone, textScale: 1.35, nothingFound: false);
      await captureRenderFrame(tester, 'connect-closed-$phone-large-text');
      final trouble = find.byKey(const Key('connect_accessory_trouble'));
      await tester.scrollUntilVisible(trouble, 100, scrollable: find.byType(Scrollable).first);
      await tester.tap(trouble);
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 600));
      expect(find.text(_l10n.pairingHelpLightRed), findsOneWidget);
    });
  }
}
