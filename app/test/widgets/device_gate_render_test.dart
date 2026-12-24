// Every screen of onboarding's connect step on a small and a standard iPhone, light and dark, at the
// default and the largest accessibility text: nothing overflows, the actions stay on screen at the
// default size and in reach at the largest. With `--dart-define=OMI_RENDER_OUTPUT=<dir>` it also writes
// the PNGs used as PR evidence.
import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:provider/provider.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/pages/capture/connect.dart';
import 'package:omi/pages/onboarding/device_gate/device_gate_menu.dart';
import 'package:omi/pages/onboarding/device_gate/device_gate_page.dart';
import 'package:omi/pages/onboarding/device_gate/device_waiting_room.dart';
import 'package:omi/pages/onboarding/variants/pocket/accessory_pairing_step.dart';
import 'package:omi/pages/onboarding/variants/pocket/pocket_wake_step.dart';
import 'package:omi/providers/device_provider.dart';
import 'package:omi/providers/home_provider.dart';
import 'package:omi/providers/onboarding_provider.dart';
import 'package:omi/services/devices/accessory_setup.dart';
import 'package:omi/services/devices/discovery/device_locator.dart';
import 'package:omi/utils/l10n_extensions.dart';

import '../../integration_test/visual_audit/fakes.dart' show AuditDeviceProvider;
import '../helpers/render_shells.dart';
import 'onboarding_polish_test.dart' show PairingHomeProvider, PairingProvider;

const _phones = {
  'iphone16': (size: Size(393, 852), top: 59.0, bottom: 34.0),
  'se': (size: Size(375, 667), top: 20.0, bottom: 0.0),
};

final _menu = DeviceGateMenu(onUseDifferentAccount: () async {});

PairingExit _exit(BuildContext context) => PairingExit(label: context.l10n.onboardingNoOmiYet, onPressed: () {});

BtDevice _device(String id) =>
    BtDevice(name: 'Omi', id: id, type: DeviceType.omi, rssi: 0, locator: DeviceLocator.bluetooth(deviceId: id));

/// Screen name: the screen, and the buttons that must be on it.
final _screens = <String, ({Widget Function(BuildContext context) build, List<String> actions})>{
  '05-turn-on-omi': (
    build: (context) => PocketWakeStep(onNext: () {}, exit: _exit(context), menu: _menu),
    actions: ['pairing_wake_next', 'pairing_wake_trouble', 'pairing_wake_exit'],
  ),
  '06-hold-omi-close': (
    build: (context) => AccessoryPairingStep(
          onConnected: () {},
          exit: _exit(context),
          menu: _menu,
          onBack: () {},
          pick: () => Completer<AccessoryPick>().future,
        ),
    actions: ['pairing_accessory_trouble', 'pairing_accessory_exit'],
  ),
  '07-connected': (
    build: (context) => AccessoryPairingStep(
          onConnected: () {},
          exit: _exit(context),
          menu: _menu,
          onBack: () {},
          pick: () async => AccessoryPick(AccessoryPickOutcome.picked, device: _device('ID-1')),
          connect: (_) async => true,
        ),
    actions: [],
  ),
  'no-omi-found': (
    build: (context) => AccessoryPairingStep(
          onConnected: () {},
          exit: _exit(context),
          menu: _menu,
          onBack: () {},
          pick: () async =>
              const AccessoryPick(AccessoryPickOutcome.cancelled, discovery: AccessoryDiscovery(filtered: true)),
        ),
    actions: ['pairing_accessory_try_again', 'pairing_accessory_trouble', 'pairing_accessory_exit'],
  ),
  'a-waiting-room': (
    build: (context) => DeviceWaitingRoom(
          ordered: false,
          onGetOmi: () async {},
          onOrderedChanged: (_) {},
          onTrackOrder: () {},
          onHaveOmi: () {},
          menu: _menu,
        ),
    actions: ['waiting_room_get_omi', 'waiting_room_ordered', 'waiting_room_have_omi'],
  ),
  'c-omi-on-its-way': (
    build: (context) => DeviceWaitingRoom(
          ordered: true,
          onGetOmi: () async {},
          onOrderedChanged: (_) {},
          onTrackOrder: () {},
          onHaveOmi: () {},
          menu: _menu,
        ),
    actions: ['waiting_room_track_order', 'waiting_room_arrived', 'waiting_room_not_ordered'],
  ),
  'c-omi-on-its-way-customer': (
    build: (context) => DeviceWaitingRoom(
          ordered: true,
          onGetOmi: () async {},
          onOrderedChanged: (_) {},
          onTrackOrder: () {},
          onHaveOmi: () {},
          menu: _menu,
          exit: PairingExit(label: context.l10n.notNow, onPressed: () {}),
        ),
    actions: ['waiting_room_arrived', 'waiting_room_not_ordered', 'waiting_room_exit'],
  ),
};

Future<void> _pump(
  WidgetTester tester,
  Widget Function(BuildContext context) build, {
  required String phone,
  Brightness brightness = Brightness.light,
  TargetPlatform platform = TargetPlatform.iOS,
  double textScale = 1,
  Locale locale = const Locale('en'),
}) async {
  final spec = _phones[phone]!;
  tester.view.padding = FakeViewPadding(top: spec.top, bottom: spec.bottom);
  tester.view.viewPadding = FakeViewPadding(top: spec.top, bottom: spec.bottom);
  tester.platformDispatcher.textScaleFactorTestValue = textScale;
  addTearDown(tester.platformDispatcher.clearTextScaleFactorTestValue);
  await pumpRenderApp(
    tester,
    Builder(
      builder: (context) => Localizations.override(
        context: context,
        locale: locale,
        delegates: AppLocalizations.localizationsDelegates,
        child: Builder(builder: build),
      ),
    ),
    brightness: brightness,
    platform: platform,
    viewport: spec.size,
    includeDefaultProviders: false,
    providers: [
      ChangeNotifierProvider<OnboardingProvider>(create: (_) => PairingProvider()),
      ChangeNotifierProvider<DeviceProvider>(create: (_) => AuditDeviceProvider()),
      ChangeNotifierProvider<HomeProvider>(create: (_) => PairingHomeProvider()),
    ],
  );
  await precacheRenderImages(tester);
  await settleRenderFrames(tester);
}

void main() {
  setUpAll(loadFonts);
  setUp(() async {
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
  });

  for (final phone in _phones.keys) {
    for (final entry in _screens.entries) {
      for (final brightness in Brightness.values) {
        testWidgets('${entry.key} on $phone, ${brightness.name}: every action on screen without scrolling',
            (tester) async {
          await _pump(tester, entry.value.build, phone: phone, brightness: brightness);
          expect(tester.takeException(), isNull);
          final spec = _phones[phone]!;
          for (final key in entry.value.actions) {
            final rect = tester.getRect(find.byKey(Key(key)));
            expect(rect.bottom, lessThanOrEqualTo(spec.size.height - spec.bottom), reason: key);
            expect(rect.height, greaterThanOrEqualTo(44), reason: key);
            expect(find.byKey(Key(key)).hitTestable(), findsOneWidget, reason: key);
          }
          await captureRenderFrame(tester, '${entry.key}-$phone-${brightness.name}');
          await tester.pump(const Duration(seconds: 1)); // the connected screen's hand-off
        });
      }

      testWidgets('${entry.key} on $phone at the largest text, in German: every action in reach', (tester) async {
        await _pump(tester, entry.value.build, phone: phone, textScale: 53 / 17, locale: const Locale('de'));
        expect(tester.takeException(), isNull);
        for (final key in entry.value.actions) {
          await tester.scrollUntilVisible(find.byKey(Key(key)), 120, scrollable: find.byType(Scrollable).first);
          expect(find.byKey(Key(key)).hitTestable(), findsOneWidget, reason: key);
        }
        await captureRenderFrame(tester, '${entry.key}-$phone-largest-text-de');
        await tester.pump(const Duration(seconds: 1));
      });
    }

    testWidgets("Android's list on $phone: the way out is under the search", (tester) async {
      await _pump(
        tester,
        (context) => ConnectDevicePage(onConnected: () {}, exit: _exit(context), menu: _menu),
        phone: phone,
        platform: TargetPlatform.android,
      );
      expect(tester.takeException(), isNull);
      expect(find.byKey(const Key('connect_exit')).hitTestable(), findsOneWidget);
      expect(find.byKey(const Key('get_omi_device_button')), findsNothing);
      expect(find.byKey(const Key('device_gate_menu')).hitTestable(), findsOneWidget);
      await captureRenderFrame(tester, 'android-connect-$phone');
    });
  }

  testWidgets('the account menu over the waiting room', (tester) async {
    await _pump(tester, _screens['a-waiting-room']!.build, phone: 'iphone16');
    await tester.tap(find.byKey(const Key('device_gate_menu')));
    await settleRenderFrames(tester);
    expect(find.byKey(const Key('device_gate_menu_account')).hitTestable(), findsOneWidget);
    await captureRenderFrame(tester, 'd-account-menu');
  });
}
