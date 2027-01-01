import 'dart:async';
import 'dart:ui' show SemanticsFlag;

import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';

import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/l10n/app_localizations_en.dart';
import 'package:omi/pages/capture/accessory_connect_panel.dart';
import 'package:omi/pages/onboarding/variants/pocket/accessory_pairing_step.dart';
import 'package:omi/services/devices/accessory_setup.dart';
import 'package:omi/services/devices/discovery/device_locator.dart';
import 'package:omi/services/devices/models.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/widgets/connection_guide_sheet.dart';

Widget _host(Widget child) => MaterialApp(
      theme: buildOmiTheme(brightness: Brightness.dark),
      localizationsDelegates: AppLocalizations.localizationsDelegates,
      supportedLocales: const [Locale('en')],
      home: MediaQuery(
        data: const MediaQueryData(size: Size(393, 852), disableAnimations: true),
        child: Scaffold(body: child),
      ),
    );

AccessoryPick _picked(String id) => AccessoryPick(
      AccessoryPickOutcome.picked,
      device:
          BtDevice(name: 'Omi', id: id, type: DeviceType.omi, rssi: 0, locator: DeviceLocator.bluetooth(deviceId: id)),
    );

final _l10n = AppLocalizationsEn();

const _closedChecklistLines = [
  'No light? Press the button once to turn it on.',
  'Still no light? Charge it for a few minutes.',
  'Hold your device next to your phone, then try again.',
];

final _emptyChecklistLines = [_l10n.pairingEmptyWake, _l10n.pairingEmptyBlue, _l10n.pairingEmptyRed];

void main() {
  setUp(AccessoryPickerSession.current.reset);

  group('AccessoryPairingStep (onboarding, iOS 18+)', () {
    testWidgets('closing the sheet offers Try again, Having trouble and Not now, never the scan list', (tester) async {
      final picks = <AccessoryPick>[const AccessoryPick(AccessoryPickOutcome.cancelled), _picked('ID-1')];
      final connected = <String>[];
      var done = false;
      await tester.pumpWidget(_host(AccessoryPairingStep(
        onConnected: () => done = true,
        onSkip: () {},
        pick: () async => picks.removeAt(0),
        connect: (device) async {
          connected.add(device.id);
          return true;
        },
      )));
      await tester.pump();
      await tester.pump();

      expect(find.text(_l10n.pairingPickerClosed), findsOneWidget);
      final checklist = find.byKey(const Key('pairing_accessory_closed_checklist'));
      expect(checklist, findsOneWidget);
      for (final line in _closedChecklistLines) {
        expect(find.descendant(of: checklist, matching: find.text(line)), findsOneWidget);
      }
      expect(find.byKey(const Key('pairing_accessory_try_again')), findsOneWidget);
      expect(find.byKey(const Key('pairing_accessory_trouble')), findsOneWidget);
      expect(find.byKey(const Key('pairing_accessory_not_now')), findsOneWidget);
      expect(find.byKey(const Key('pairing_accessory_use_list')), findsNothing);
      expect(find.text('Show nearby devices'), findsNothing); // the removed scan-list fallback

      await tester.tap(find.byKey(const Key('pairing_accessory_try_again')));
      await tester.pump();
      await tester.pump();
      expect(connected, ['ID-1']);
      expect(find.text(_l10n.pairingReadyTitle), findsOneWidget);
      expect(find.byKey(const Key('pairing_accessory_closed_checklist')), findsNothing);
      await tester.pump(const Duration(seconds: 1));
      expect(done, isTrue);
    });

    testWidgets('only a repeated empty picker offers the device guide directly', (tester) async {
      await tester.pumpWidget(_host(AccessoryPairingStep(
        onConnected: () {},
        onSkip: () {},
        pick: () async =>
            const AccessoryPick(AccessoryPickOutcome.cancelled, discovery: AccessoryDiscovery(filtered: true)),
        connect: (_) async => true,
      )));
      await tester.pump();
      await tester.pump();
      for (final line in _emptyChecklistLines) {
        expect(find.text(line), findsOneWidget);
      }
      expect(find.text(_l10n.connectionGuide), findsNothing);
      await tester.tap(find.byKey(const Key('pairing_accessory_try_again')));
      await tester.pump();
      await tester.pump();
      expect(find.text(_l10n.pairingPickerClosed), findsNothing);
      await tester.tap(find.text(_l10n.connectionGuide));
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 600));
      expect(find.byType(ConnectionGuideSheet), findsOneWidget);
    });

    testWidgets('a sheet that listed nothing is titled No Omi Found; a plain close keeps the title', (tester) async {
      final picks = <AccessoryPick>[
        const AccessoryPick(AccessoryPickOutcome.cancelled, discovery: AccessoryDiscovery(filtered: true)),
        const AccessoryPick(AccessoryPickOutcome.cancelled, discovery: AccessoryDiscovery(filtered: true, rows: 1)),
      ];
      await tester.pumpWidget(_host(AccessoryPairingStep(
        onConnected: () {},
        onSkip: () {},
        pick: () async => picks.removeAt(0),
        connect: (_) async => true,
      )));
      await tester.pump();
      await tester.pump();
      expect(find.text(_l10n.findDeviceNoneTitle), findsOneWidget);
      expect(find.text(_l10n.pairingPickerClosed), findsNothing);
      expect(find.byKey(const Key('pairing_accessory_closed_checklist')), findsOneWidget);

      await tester.tap(find.byKey(const Key('pairing_accessory_try_again')));
      await tester.pump();
      await tester.pump();
      expect(find.text(_l10n.pairingHoldCloseTitle), findsOneWidget);
      expect(find.text(_l10n.findDeviceNoneTitle), findsNothing);
    });

    testWidgets('closing the picker updates one live region with the status and checklist', (tester) async {
      final pending = Completer<AccessoryPick>();
      await tester.pumpWidget(_host(AccessoryPairingStep(
        onConnected: () {},
        onSkip: () {},
        pick: () => pending.future,
        connect: (_) async => true,
      )));
      await tester.pump();
      await tester.pump();

      final pickingRegion = tester.getSemantics(find.bySemanticsLabel(_l10n.pairingLookingForOmi));
      final pickingRegionId = pickingRegion.id;

      pending.complete(const AccessoryPick(AccessoryPickOutcome.cancelled));
      await tester.pump();
      await tester.pump();

      final announcement = ['The pairing window was closed.', ..._closedChecklistLines].join('\n');
      final liveRegion = find.bySemanticsLabel(announcement);
      expect(liveRegion, findsOneWidget);
      final closedRegion = tester.getSemantics(liveRegion);
      expect(closedRegion.id, pickingRegionId);
      expect(closedRegion.getSemanticsData().hasFlag(SemanticsFlag.isLiveRegion), isTrue);
    });

    testWidgets('a sheet that listed nothing announces No Omi Found in the live region', (tester) async {
      final handle = tester.ensureSemantics();
      await tester.pumpWidget(_host(AccessoryPairingStep(
        onConnected: () {},
        onSkip: () {},
        pick: () async =>
            const AccessoryPick(AccessoryPickOutcome.cancelled, discovery: AccessoryDiscovery(filtered: true)),
        connect: (_) async => true,
      )));
      await tester.pump();
      await tester.pump();
      final announcement = [_l10n.findDeviceNoneTitle, ..._emptyChecklistLines].join('\n');
      final region = tester.getSemantics(find.bySemanticsLabel(announcement));
      expect(region.getSemanticsData().flagsCollection.isLiveRegion, isTrue);
      handle.dispose();
    });

    testWidgets('a pick that does not connect explains it and offers Try again', (tester) async {
      var skipped = false;
      await tester.pumpWidget(_host(AccessoryPairingStep(
        onConnected: () {},
        onSkip: () => skipped = true,
        pick: () async => _picked('ID-1'),
        connect: (_) async => false,
      )));
      await tester.pump();
      await tester.pump();
      expect(find.text(_l10n.pairingConnectFailed), findsOneWidget);
      expect(find.byKey(const Key('pairing_accessory_try_again')), findsOneWidget);
      expect(find.byKey(const Key('pairing_accessory_closed_checklist')), findsNothing);
      await tester.tap(find.byKey(const Key('pairing_accessory_not_now')));
      expect(skipped, isTrue);
    });

    testWidgets('a wrong pick leads with Choose a different device, which gives it back and opens the sheet',
        (tester) async {
      var picks = 0;
      final released = <String>[];
      await tester.pumpWidget(_host(AccessoryPairingStep(
        onConnected: () {},
        onSkip: () {},
        pick: () async => _picked(++picks == 1 ? 'WRONG' : 'RIGHT'),
        connect: (device) async => device.id == 'RIGHT',
        release: (device) async => released.add(device.id),
      )));
      await tester.pump();
      await tester.pump();
      expect(find.byKey(const Key('pairing_accessory_choose_different')), findsOneWidget);
      expect(find.byKey(const Key('pairing_accessory_try_again')), findsOneWidget, reason: 'the same one, again');
      await tester.tap(find.byKey(const Key('pairing_accessory_choose_different')));
      await tester.pump();
      await tester.pump();
      expect(released, ['WRONG']);
      expect(picks, 2);
      expect(find.text(_l10n.pairingConnected), findsOneWidget);
      await tester.pump(const Duration(seconds: 1)); // the connected screen's hand-off
    });

    testWidgets('a connect that runs long says so and offers another device; back is always there', (tester) async {
      final pending = Completer<bool>();
      var back = false;
      await tester.pumpWidget(_host(AccessoryPairingStep(
        onConnected: () {},
        onSkip: () {},
        onBack: () => back = true,
        pick: () async => _picked('ID-1'),
        connect: (_) => pending.future,
        release: (_) async {},
      )));
      await tester.pump();
      await tester.pump();
      expect(find.text(_l10n.pairingConnecting), findsOneWidget);
      expect(find.byKey(const Key('pairing_accessory_closed_checklist')), findsNothing);
      expect(find.byKey(const Key('pairing_accessory_choose_different')), findsNothing);
      await tester.pump(const Duration(seconds: 21));
      expect(find.text(_l10n.pairingStillConnecting), findsOneWidget);
      expect(find.byKey(const Key('pairing_accessory_closed_checklist')), findsNothing);
      expect(find.byKey(const Key('pairing_accessory_choose_different')), findsOneWidget);
      await tester.tap(find.byKey(const Key('pairing_accessory_back')));
      expect(back, isTrue);
      pending.complete(false);
      await tester.pump();
    });

    testWidgets('Having trouble opens Omi pairing help, with every other device one tap away', (tester) async {
      await tester.pumpWidget(_host(AccessoryPairingStep(
        onConnected: () {},
        onSkip: () {},
        pick: () async => const AccessoryPick(AccessoryPickOutcome.cancelled),
        connect: (_) async => false,
      )));
      await tester.pump();
      await tester.pump();
      await tester.tap(find.byKey(const Key('pairing_accessory_trouble')));
      // The blinking-red sample never settles; step the sheet's entrance instead.
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 600));
      expect(find.text(_l10n.pairingHelpLightRed), findsOneWidget);
      expect(find.text(_l10n.pairingHelpTurnOff), findsOneWidget);
      expect(find.text('Bee'), findsNothing, reason: 'other brands wait behind the link');
      await tester.scrollUntilVisible(find.byKey(const Key('pairing_help_other_devices')), 100,
          scrollable: find.byType(Scrollable).last);
      await tester.tap(find.byKey(const Key('pairing_help_other_devices')));
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 600));
      expect(find.text(_l10n.connectionGuide), findsOneWidget);
    });

    testWidgets('a sheet that cannot open says so instead of falling back to a scan', (tester) async {
      await tester.pumpWidget(_host(AccessoryPairingStep(
        onConnected: () {},
        onSkip: () {},
        pick: () async => const AccessoryPick(AccessoryPickOutcome.unavailable),
        connect: (_) async => true,
      )));
      await tester.pump();
      await tester.pump();
      expect(find.text(_l10n.pairingPickerUnavailable), findsOneWidget);
      expect(find.byKey(const Key('pairing_accessory_try_again')), findsOneWidget);
      expect(find.byKey(const Key('pairing_accessory_closed_checklist')), findsNothing);
    });

    testWidgets('no checklist while the sheet is up', (tester) async {
      final pending = Completer<AccessoryPick>();
      await tester.pumpWidget(_host(AccessoryPairingStep(
        onConnected: () {},
        onSkip: () {},
        pick: () => pending.future,
        connect: (_) async => true,
      )));
      await tester.pump();
      await tester.pump();
      expect(find.text(_l10n.pairingLookingForOmi), findsOneWidget);
      expect(find.byKey(const Key('pairing_accessory_closed_checklist')), findsNothing);
      pending.complete(const AccessoryPick(AccessoryPickOutcome.cancelled));
      await tester.pump();
      await tester.pump();
      expect(find.byKey(const Key('pairing_accessory_closed_checklist')), findsOneWidget);
    });
  });

  testWidgets('onboarding with devices set up: the hint says they are not in the sheet, and closing it keeps the list',
      (tester) async {
    const id = 'A1B2C3D4-0000-4000-8000-00000000BEEF';
    final calls = <String>[];
    final previous = AccessorySetup.instance;
    AccessorySetup.instance = AccessorySetup(
      isIOS: true,
      debugLog: (_) {},
      invoke: (method, [args]) async {
        calls.add(method);
        return switch (method) {
          'isSupported' => true,
          'status' => {
              'active': true,
              'accessories': [
                {'bluetoothId': id, 'state': 'authorized', 'name': 'Omi', 'serviceUuid': omiServiceUuid},
              ],
            },
          'nearby' => <String, int>{},
          'pick' => {'outcome': 'cancelled'},
          _ => null,
        };
      },
    );
    addTearDown(() => AccessorySetup.instance = previous);
    await tester.pumpWidget(_host(AccessoryPairingStep(onConnected: () {}, onSkip: () {}, connect: (_) async => true)));
    for (var i = 0; i < 4; i++) {
      await tester.pump();
    }
    expect(find.text(_l10n.pairingYourDevices), findsOneWidget);
    expect(find.byKey(const Key('pairing_accessory_new_hint')), findsOneWidget);
    expect(find.text(_l10n.pairingNewDeviceHint), findsOneWidget);
    expect(calls.where((c) => c == 'pick'), isEmpty, reason: 'set-up devices are listed, the sheet stays closed');
    final statusCalls = calls.where((c) => c == 'status').length;

    await tester.tap(find.byKey(const Key('pairing_accessory_pair_new')));
    for (var i = 0; i < 4; i++) {
      await tester.pump();
    }
    expect(calls.where((c) => c == 'pick'), hasLength(1));
    expect(calls.where((c) => c == 'status').length, greaterThan(statusCalls),
        reason: 'a closed sheet rechecks what is set up and nearby');
    expect(find.text(_l10n.pairingYourDevices), findsOneWidget, reason: 'the list stays after the sheet closes');
    expect(find.text('Omi · BEEF'), findsOneWidget);
    expect(find.byKey(const Key('pairing_accessory_pair_new')), findsOneWidget);
    expect(find.byKey(const Key('pairing_accessory_new_hint')), findsOneWidget);
  });

  testWidgets('onboarding with devices set up: an empty sheet closed under the list is not No Omi Found',
      (tester) async {
    const id = 'A1B2C3D4-0000-4000-8000-00000000BEEF';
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
        'nearby' => <String, int>{},
        'pick' => {
            'outcome': 'cancelled',
            'discovery': {'filtered': true, 'rows': 0},
          },
        _ => null,
      },
    );
    addTearDown(() => AccessorySetup.instance = previous);
    await tester.pumpWidget(_host(AccessoryPairingStep(onConnected: () {}, onSkip: () {}, connect: (_) async => true)));
    for (var i = 0; i < 4; i++) {
      await tester.pump();
    }
    await tester.tap(find.byKey(const Key('pairing_accessory_pair_new')));
    for (var i = 0; i < 4; i++) {
      await tester.pump();
    }
    expect(find.text(_l10n.pairingYourDevices), findsOneWidget);
    expect(find.text(_l10n.findDeviceNoneTitle), findsNothing, reason: 'the sheet never shows a listed device');
    expect(find.text(_l10n.pairingHoldCloseTitle), findsOneWidget);
    expect(find.byKey(const Key('pairing_accessory_closed_checklist')), findsNothing);
  });

  group('AccessoryConnectPanel (Home Connect page, iOS 18+)', () {
    testWidgets('closing the sheet from Pair a New Device rechecks the list and keeps it, under the hint',
        (tester) async {
      BtDevice device(String id) =>
          BtDevice(name: 'Omi', id: id, type: DeviceType.omi, rssi: 0, locator: DeviceLocator.bluetooth(deviceId: id));
      var loads = 0;
      var picks = 0;
      await tester.pumpWidget(_host(AccessoryConnectPanel(
        onConnected: () {},
        pick: (_) async {
          picks++;
          return const AccessoryPick(AccessoryPickOutcome.cancelled);
        },
        connect: (_) async => true,
        devices: () async {
          loads++;
          return [device('AAAA-0001')];
        },
        nearby: (_) async => loads > 1 ? {'AAAA-0001': -50} : const {},
      )));
      for (var i = 0; i < 3; i++) {
        await tester.pump();
      }
      expect(find.byKey(const Key('connect_accessory_new_hint')), findsOneWidget);
      expect(find.text(_l10n.pairingNewDeviceHint), findsOneWidget);
      expect(find.text(_l10n.pairingDeviceNearby), findsNothing);
      final before = loads;

      await tester.tap(find.byKey(const Key('connect_accessory_add_device')));
      for (var i = 0; i < 3; i++) {
        await tester.pump();
      }
      expect(picks, 1);
      expect(loads, before + 1, reason: 'a closed sheet rechecks what is set up and nearby');
      expect(find.text(_l10n.pairingYourDevices), findsOneWidget);
      expect(find.text(_l10n.pairingDeviceNearby), findsOneWidget, reason: 'the device in hand now shows as nearby');
      expect(find.byKey(const Key('connect_accessory_new_hint')), findsOneWidget);
      expect(find.byKey(const Key('connect_accessory_trouble')), findsNothing, reason: 'the list is the next step');
      expect(find.byKey(const Key('connect_accessory_closed_checklist')), findsNothing);
    });

    testWidgets('Add Device opens the sheet only when tapped, then connects the pick', (tester) async {
      final pending = Completer<AccessoryPick>();
      var picks = 0;
      var connected = false;
      await tester.pumpWidget(_host(AccessoryConnectPanel(
        onConnected: () => connected = true,
        pick: (_) {
          picks++;
          return pending.future;
        },
        connect: (_) async => true,
      )));
      await tester.pump();
      expect(picks, 0);
      expect(find.text(_l10n.pairingPowerOnTitle), findsOneWidget, reason: 'nothing set up yet: a titled intro');
      expect(find.byKey(const Key('connect_accessory_not_now')), findsNothing, reason: 'Home has no skip');

      await tester.tap(find.byKey(const Key('connect_accessory_add_device')));
      await tester.pump();
      expect(picks, 1);
      expect(find.text(_l10n.pairingLookingForDevice), findsOneWidget);
      expect(find.byType(OmiSpinner), findsOneWidget, reason: 'the status line is the only spinner while busy');

      pending.complete(_picked('ID-1'));
      await tester.pump();
      await tester.pump();
      expect(find.text('Omi · ID1'), findsOneWidget, reason: 'says which device');
      expect(find.text(_l10n.deviceReadyToUse), findsOneWidget);
      await tester.pump(const Duration(seconds: 1));
      expect(connected, isTrue);
    });

    testWidgets('lists the set-up devices, nearby first, and connects the one tapped without the sheet',
        (tester) async {
      BtDevice device(String id) =>
          BtDevice(name: 'Omi', id: id, type: DeviceType.omi, rssi: 0, locator: DeviceLocator.bluetooth(deviceId: id));
      final connected = <String>[];
      var picks = 0;
      await tester.pumpWidget(_host(AccessoryConnectPanel(
        onConnected: () {},
        pick: (_) async {
          picks++;
          return _picked('NEW-0009');
        },
        connect: (picked) async {
          connected.add(picked.id);
          return true;
        },
        devices: () async => [device('AAAA-0001'), device('BBBB-0002')],
        nearby: (_) async => {'BBBB-0002': -60},
      )));
      await tester.pump();
      await tester.pump();
      await tester.pump();

      expect(picks, 0, reason: 'set-up devices are listed, never handed back unseen');
      final near = find.text('Omi · 0002');
      final far = find.text('Omi · 0001');
      expect(near, findsOneWidget);
      expect(far, findsNothing, reason: 'devices not near the phone are folded under one row');
      await tester.tap(find.text(_l10n.pairingNotNearbyCount(1)));
      await tester.pump();
      expect(far, findsOneWidget);
      expect(tester.getTopLeft(near).dy, lessThan(tester.getTopLeft(far).dy), reason: 'nearby first');
      expect(find.text(_l10n.pairingDeviceNearby), findsOneWidget);
      expect(find.text(_l10n.pairingDeviceNotNearby), findsOneWidget);
      expect(find.byKey(const Key('accessory_device_image_BBBB-0002')), findsOneWidget);
      expect(find.byKey(const Key('connect_accessory_add_device')), findsOneWidget, reason: 'Pair a New Device');

      await tester.tap(far);
      await tester.pump();
      await tester.pump();
      expect(connected, ['AAAA-0001']);
      expect(picks, 0);
      await tester.pump(const Duration(seconds: 1));
    });

    testWidgets('closing the sheet shows what to check, Try Again and Having trouble, then pairs on retry',
        (tester) async {
      final picks = <AccessoryPick>[
        const AccessoryPick(AccessoryPickOutcome.cancelled),
        const AccessoryPick(AccessoryPickOutcome.cancelled, discovery: AccessoryDiscovery(filtered: true)),
        _picked('ID-1'),
      ];
      var connected = false;
      await tester.pumpWidget(_host(AccessoryConnectPanel(
        onConnected: () => connected = true,
        pick: (_) async => picks.removeAt(0),
        connect: (_) async => true,
      )));
      await tester.pump();
      expect(find.byKey(const Key('connect_accessory_closed_checklist')), findsNothing);
      expect(find.byKey(const Key('connect_accessory_trouble')), findsNothing, reason: 'nothing to help with yet');
      expect(find.text(_l10n.pairingAddDevice), findsOneWidget);

      // Closed: the same title, what to check instead of the one line, Try Again and Having trouble.
      await tester.tap(find.byKey(const Key('connect_accessory_add_device')));
      await tester.pump();
      await tester.pump();
      expect(find.text(_l10n.pairingPowerOnTitle), findsOneWidget);
      expect(find.text(_l10n.pairingPowerOnSubtitle), findsNothing);
      final checklist = find.byKey(const Key('connect_accessory_closed_checklist'));
      for (final line in _closedChecklistLines) {
        expect(find.descendant(of: checklist, matching: find.text(line)), findsOneWidget);
      }
      expect(find.text(_l10n.tryAgain), findsOneWidget);
      expect(find.byKey(const Key('connect_accessory_trouble')), findsOneWidget);

      // Having trouble opens Omi's pairing help; closing it leaves the checklist and Try Again.
      await tester.tap(find.byKey(const Key('connect_accessory_trouble')));
      // The blinking-red sample never settles; step the sheet's entrance and exit instead.
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 600));
      expect(find.text(_l10n.pairingHelpLightRed), findsOneWidget);
      Navigator.of(tester.element(find.text(_l10n.pairingHelpLightRed))).pop();
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 600));
      expect(find.text(_l10n.pairingHelpLightRed), findsNothing);

      // Closed again with nothing on the sheet: the title says no Omi was found.
      await tester.tap(find.byKey(const Key('connect_accessory_add_device')));
      await tester.pump();
      await tester.pump();
      expect(find.text(_l10n.findDeviceNoneTitle), findsOneWidget);
      expect(checklist, findsOneWidget);

      // Try Again opens the sheet again and pairs the pick.
      await tester.tap(find.byKey(const Key('connect_accessory_add_device')));
      await tester.pump();
      await tester.pump();
      expect(find.text(_l10n.deviceReadyToUse), findsOneWidget);
      expect(checklist, findsNothing);
      expect(find.byKey(const Key('connect_accessory_trouble')), findsNothing);
      await tester.pump(const Duration(seconds: 1));
      expect(connected, isTrue);
    });

    testWidgets('a closed sheet is announced: header title over a live region with what to check', (tester) async {
      final handle = tester.ensureSemantics();
      await tester.pumpWidget(_host(AccessoryConnectPanel(
        onConnected: () {},
        pick: (_) async =>
            const AccessoryPick(AccessoryPickOutcome.cancelled, discovery: AccessoryDiscovery(filtered: true)),
        connect: (_) async => true,
        devices: () async => const [],
        nearby: (_) async => const {},
      )));
      await tester.pump();
      expect(find.bySemanticsLabel(_l10n.pairingPowerOnTitle), findsOneWidget);
      await tester.tap(find.byKey(const Key('connect_accessory_add_device')));
      await tester.pump();
      await tester.pump();
      final title = tester.getSemantics(find.bySemanticsLabel(_l10n.findDeviceNoneTitle));
      expect(title.getSemanticsData().flagsCollection.isHeader, isTrue);
      final region =
          tester.getSemantics(find.bySemanticsLabel([_l10n.findDeviceNoneTitle, ..._emptyChecklistLines].join('\n')));
      expect(region.getSemanticsData().flagsCollection.isLiveRegion, isTrue);
      handle.dispose();
    });

    testWidgets('Try Again after a close is disabled while the sheet is up again', (tester) async {
      final picks = <Completer<AccessoryPick>>[Completer(), Completer()];
      var opened = 0;
      await tester.pumpWidget(_host(AccessoryConnectPanel(
        onConnected: () {},
        pick: (_) => picks[opened++].future,
        connect: (_) async => true,
      )));
      await tester.pump();
      await tester.tap(find.byKey(const Key('connect_accessory_add_device')));
      picks[0].complete(const AccessoryPick(AccessoryPickOutcome.cancelled));
      await tester.pump();
      await tester.pump();
      OmiButton button() => tester.widget<OmiButton>(find.byKey(const Key('connect_accessory_add_device')));
      expect(button().label, _l10n.tryAgain);
      expect(button().onPressed, isNotNull);

      await tester.tap(find.byKey(const Key('connect_accessory_add_device')));
      await tester.pump();
      expect(opened, 2);
      expect(button().onPressed, isNull, reason: 'one sheet at a time');
      await tester.tap(find.byKey(const Key('connect_accessory_add_device')), warnIfMissed: false);
      await tester.pump();
      expect(opened, 2);
      expect(find.byKey(const Key('connect_accessory_closed_checklist')), findsNothing);
      expect(find.byKey(const Key('connect_accessory_trouble')), findsNothing);
      picks[1].complete(const AccessoryPick(AccessoryPickOutcome.cancelled));
      await tester.pump();
      await tester.pump();
      expect(button().onPressed, isNotNull);
    });

    testWidgets('a failed connect turns the button into Try Again', (tester) async {
      await tester.pumpWidget(_host(AccessoryConnectPanel(
        onConnected: () {},
        onSkip: () {},
        pick: (_) async => _picked('ID-1'),
        connect: (_) async => false,
      )));
      await tester.tap(find.byKey(const Key('connect_accessory_add_device')));
      await tester.pump();
      await tester.pump();
      expect(find.text(_l10n.pairingConnectFailed), findsOneWidget);
      expect(find.text(_l10n.tryAgain), findsOneWidget);
      expect(find.byKey(const Key('connect_accessory_not_now')), findsOneWidget);
      expect(find.byKey(const Key('connect_accessory_trouble')), findsNothing, reason: 'only for a closed sheet');
    });
  });
}
