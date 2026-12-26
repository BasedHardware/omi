import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';

import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/l10n/app_localizations_en.dart';
import 'package:omi/pages/capture/accessory_connect_panel.dart';
import 'package:omi/pages/onboarding/variants/pocket/accessory_pairing_step.dart';
import 'package:omi/services/devices/accessory_setup.dart';
import 'package:omi/services/devices/discovery/device_locator.dart';
import 'package:omi/services/devices/models.dart';
import 'package:omi/ui/ui.dart';

import '../helpers/render_shells.dart';

/// Renders the iOS 18+ pairing screens with devices already set up: the hint under Pair a New Device
/// says those devices are listed above and won't appear in Apple's sheet (Connect page and
/// onboarding), and the list stays after the sheet is closed. With
/// `--dart-define=OMI_RENDER_OUTPUT=<dir>` it writes the PNGs used as PR evidence.
final _l10n = AppLocalizationsEn();

BtDevice _device(String id) =>
    BtDevice(name: 'Omi', id: id, type: DeviceType.omi, rssi: 0, locator: DeviceLocator.bluetooth(deviceId: id));

void main() {
  setUpAll(loadFonts);

  testWidgets('Connect page: the hint under Pair a New Device, before and after closing the sheet', (tester) async {
    var loads = 0;
    await pumpRenderApp(
      tester,
      // Built inside the app so the surface color is read from the render palette.
      Builder(
        builder: (context) => Scaffold(
          backgroundColor: OmiColors.surface0,
          appBar: AppBar(title: const Text('Connect')),
          body: ListView(children: [
            AccessoryConnectPanel(
              onConnected: () {},
              pick: (_) async => const AccessoryPick(AccessoryPickOutcome.cancelled),
              connect: (_) async => true,
              devices: () async {
                loads++;
                return [
                  _device('A1B2C3D4-0000-4000-8000-00000000A7F1'),
                  _device('A1B2C3D4-0000-4000-8000-00000000C2D9')
                ];
              },
              // The pendant in hand shows up once the closed sheet triggers a recheck.
              nearby: (_) async => loads > 1 ? {'A1B2C3D4-0000-4000-8000-00000000A7F1': -52} : const {},
            ),
          ]),
        ),
      ),
      // The panel needs none; the default onboarding provider cannot be disposed without the services.
      includeDefaultProviders: false,
    );
    expect(find.text(_l10n.pairingNewDeviceHint), findsOneWidget);
    await captureRenderFrame(tester, '001-mobile-ios-connect-new-device-hint');

    await tester.tap(find.byKey(const Key('connect_accessory_add_device')));
    await settleRenderFrames(tester);
    expect(loads, 2);
    expect(find.text(_l10n.pairingYourDevices), findsOneWidget);
    expect(find.text(_l10n.pairingDeviceNearby), findsOneWidget);
    expect(find.text(_l10n.pairingNewDeviceHint), findsOneWidget);
    await captureRenderFrame(tester, '002-mobile-ios-connect-sheet-closed-recheck');
  });

  testWidgets('onboarding: Your devices with the hint under Pair a New Device', (tester) async {
    const id = 'A1B2C3D4-0000-4000-8000-00000000A7F1';
    final previous = AccessorySetup.instance;
    AccessorySetup.instance = AccessorySetup(
      isIOS: true,
      debugLog: (_) {},
      invoke: (method, [args]) async => switch (method) {
        'isSupported' => true,
        'status' => {
            'active': true,
            'accessories': [
              {'bluetoothId': id, 'state': 'authorized', 'name': 'Omi', 'serviceUuid': omiServiceUuid},
            ],
          },
        'nearby' => {id: -52},
        _ => null,
      },
    );
    addTearDown(() => AccessorySetup.instance = previous);
    await pumpRenderApp(
      tester,
      OnboardingStepShell(
        backdrop: OnboardingBackdrop.general,
        child: AccessoryPairingStep(onConnected: () {}, onSkip: () {}, connect: (_) async => true),
      ),
      // The step runs without them; the default onboarding provider cannot be disposed without the services.
      includeDefaultProviders: false,
    );
    await precacheRenderImages(tester);
    await settleRenderFrames(tester);
    expect(find.text(_l10n.pairingYourDevices), findsOneWidget);
    expect(find.byKey(const Key('pairing_accessory_new_hint')), findsOneWidget);
    await captureRenderFrame(tester, '003-mobile-ios-onboarding-new-device-hint');
  });
}
