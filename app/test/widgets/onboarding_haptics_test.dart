import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';

import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/pages/onboarding/about_you/about_you_step.dart';
import 'package:omi/pages/onboarding/permissions/fresh_permissions_step.dart';
import 'package:omi/pages/onboarding/permissions/onboarding_permissions_panel.dart';
import 'package:omi/pages/onboarding/variants/pocket/accessory_pairing_step.dart';
import 'package:omi/services/devices/accessory_setup.dart';
import 'package:omi/ui/ui.dart';

class _FakePermissions implements OnboardingPermissionsSource {
  _FakePermissions(this.statuses);

  final Map<OnboardingPermission, OmiPermissionStatus> statuses;

  @override
  List<OnboardingPermission> get permissions => statuses.keys.toList();

  @override
  Future<OmiPermissionStatus> status(OnboardingPermission permission) async => statuses[permission]!;

  @override
  Future<void> request(OnboardingPermission permission) async {
    statuses[permission] = OmiPermissionStatus.granted;
  }
}

Widget _wrapFresh(Widget child) {
  OmiColors.active = OmiPalette.fresh;
  return MaterialApp(
    localizationsDelegates: AppLocalizations.localizationsDelegates,
    supportedLocales: AppLocalizations.supportedLocales,
    home: OmiFreshScope(child: Scaffold(body: child)),
  );
}

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  final messenger = TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger;
  late List<String> haptics;

  setUp(() {
    haptics = <String>[];
    messenger.setMockMethodCallHandler(OmiHaptics.channel, (call) async {
      haptics.add(call.method);
      return null;
    });
  });

  tearDown(() {
    messenger.setMockMethodCallHandler(OmiHaptics.channel, null);
  });

  testWidgets('AboutYouStep fires rigid on chips and medium on Continue', (tester) async {
    var nextCalls = 0;
    await tester.pumpWidget(_wrapFresh(AboutYouStep(goNext: () => nextCalls++, emit: (_) {})));
    await tester.pumpAndSettle();

    await tester.tap(find.byKey(const Key('about_you_founder')));
    await tester.pump();
    expect(haptics, ['rigid']);

    await tester.tap(find.byKey(const Key('about_you_continue')));
    await tester.pump();
    expect(haptics, ['rigid', 'medium']);
    expect(nextCalls, 1);
  });

  testWidgets('AboutYouStep stays silent on Skip', (tester) async {
    var nextCalls = 0;
    await tester.pumpWidget(_wrapFresh(AboutYouStep(goNext: () => nextCalls++, emit: (_) {})));
    await tester.pumpAndSettle();

    await tester.tap(find.byKey(const Key('about_you_skip')));
    await tester.pump();
    expect(haptics, isEmpty);
    expect(nextCalls, 1);
  });

  testWidgets('FreshPermissionsStep stays silent when already granted and auto-skipped', (tester) async {
    var nextCalls = 0;
    final alreadyGranted = _FakePermissions({
      OnboardingPermission.notifications: OmiPermissionStatus.granted,
      OnboardingPermission.location: OmiPermissionStatus.granted,
    });
    await tester.pumpWidget(_wrapFresh(FreshPermissionsStep(goNext: () => nextCalls++, source: alreadyGranted)));
    await tester.pumpAndSettle();
    expect(nextCalls, 1);
    expect(haptics, isEmpty);
  });

  testWidgets('FreshPermissionsStep fires medium on Continue and success when granted', (tester) async {
    var nextCalls = 0;
    final askable = _FakePermissions({
      OnboardingPermission.notifications: OmiPermissionStatus.askable,
      OnboardingPermission.location: OmiPermissionStatus.askable,
    });
    await tester.pumpWidget(_wrapFresh(FreshPermissionsStep(goNext: () => nextCalls++, source: askable)));
    await tester.pumpAndSettle();
    expect(haptics, isEmpty);

    await tester.tap(find.byKey(const Key('onboarding_permissions_continue')));
    await tester.pump();
    await tester.pump();
    expect(haptics, ['medium', 'success']);
    expect(nextCalls, 1);
  });

  testWidgets('AccessoryPairingStep fires success once on connect', (tester) async {
    final device = BtDevice(id: 'dev-1', name: 'Omi', type: DeviceType.omi, rssi: -45);
    var connectedCalls = 0;
    await tester.pumpWidget(_wrapFresh(AccessoryPairingStep(
      onConnected: () => connectedCalls++,
      onSkip: () {},
      pick: () async => AccessoryPick(AccessoryPickOutcome.picked, device: device),
      connect: (_) async => true,
      release: (_) async {},
    )));
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 50));
    expect(haptics, ['success']);
    await tester.pump(const Duration(milliseconds: 1000));
    expect(connectedCalls, 1);
    expect(haptics, ['success']);
  });

  testWidgets('AccessoryPairingStep fires error once on connect failure', (tester) async {
    final device = BtDevice(id: 'dev-1', name: 'Omi', type: DeviceType.omi, rssi: -45);
    await tester.pumpWidget(_wrapFresh(AccessoryPairingStep(
      onConnected: () {},
      onSkip: () {},
      pick: () async => AccessoryPick(AccessoryPickOutcome.picked, device: device),
      connect: (_) async => false,
      release: (_) async {},
    )));
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 50));
    expect(haptics, ['error']);
  });
}
