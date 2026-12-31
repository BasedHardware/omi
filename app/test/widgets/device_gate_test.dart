// Onboarding's hard connect step: a new reader goes on only with an Omi connected. Without one there is
// the waiting room, kept across launches; the readers who may pass it (a customer on a new phone, one
// let in before, everyone once the tuning payload no longer asks for an Omi first) get "Not Now" instead.
import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:package_info_plus/package_info_plus.dart';
import 'package:provider/provider.dart';
import 'package:shared_preferences/shared_preferences.dart';
// The pinned url_launcher plugin provides its public testing interface.
// ignore: depend_on_referenced_packages
import 'package:url_launcher_platform_interface/link.dart';
// ignore: depend_on_referenced_packages
import 'package:url_launcher_platform_interface/url_launcher_platform_interface.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/l10n/app_localizations_en.dart';
import 'package:omi/pages/onboarding/device_gate/device_gate_menu.dart';
import 'package:omi/pages/onboarding/device_gate/device_gate_state.dart';
import 'package:omi/pages/onboarding/device_gate/device_gate_step.dart';
import 'package:omi/pages/onboarding/device_gate/device_waiting_room.dart';
import 'package:omi/pages/onboarding/variants/pocket/accessory_pairing_step.dart';
import 'package:omi/pages/onboarding/variants/pocket/pocket_wake_step.dart';
import 'package:omi/providers/device_provider.dart';
import 'package:omi/providers/onboarding_provider.dart';
import 'package:omi/services/devices/accessory_setup.dart';
import 'package:omi/services/devices/models.dart' show omiServiceUuid;
import 'package:omi/services/retention_tuning.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/analytics/analytics_manager.dart';

import '../support/recording_analytics.dart';

const _uid = 'gate-uid';
final _l10n = AppLocalizationsEn();

final _omi = BtDevice(id: 'omi-1', name: 'Omi', type: DeviceType.omi, rssi: -40);

/// The Omi chosen on Apple's sheet.
const _pickedId = 'A1B2C3D4-0000-4000-8000-000000000001';

/// The connection the step watches; [connect] is a pendant coming into reach.
class _Devices extends ChangeNotifier implements DeviceProvider {
  BtDevice? _device;

  void connect() {
    _device = _omi;
    notifyListeners();
  }

  @override
  bool get isConnected => _device != null;
  @override
  bool get isConnectedForAccount => isConnected;
  @override
  BtDevice? get connectedDevice => _device;
  @override
  BtDevice? get pairedDevice => _device;

  @override
  dynamic noSuchMethod(Invocation invocation) => null;
}

/// The tap-to-connect behind the step: none runs until an Omi is picked.
class _Pairing extends ChangeNotifier implements OnboardingProvider {
  @override
  bool isClicked = false;
  @override
  String? connectingToDeviceId;

  /// The device that is connected and in its last two seconds before it is saved.
  String? settling;
  final stopped = <String>[];
  Completer<bool>? _attempt;

  void settle(String deviceId) {
    isClicked = false;
    connectingToDeviceId = null;
    settling = deviceId;
    notifyListeners();
  }

  /// The attempt is over: the Omi was saved, or its connect was stopped.
  void end({required bool connected}) {
    isClicked = false;
    connectingToDeviceId = settling = null;
    notifyListeners();
    _attempt?.complete(connected);
    _attempt = null;
  }

  @override
  bool get isSettlingConnection => settling != null;
  @override
  bool isSaving(BtDevice device) => settling == device.id;
  @override
  Future<bool> connectAuthorizedDevice(BtDevice device) {
    isClicked = true;
    connectingToDeviceId = device.id;
    notifyListeners();
    return (_attempt = Completer<bool>()).future;
  }

  @override
  Future<void> cancelConnect(BtDevice device) async {
    stopped.add(device.id);
    end(connected: false);
  }

  @override
  dynamic noSuchMethod(Invocation invocation) => super.noSuchMethod(invocation);
}

class _Launcher extends UrlLauncherPlatform {
  final launched = <String>[];
  bool opens = true;

  @override
  LinkDelegate? get linkDelegate => null;
  @override
  Future<bool> canLaunch(String url) async => opens;
  @override
  Future<bool> launchUrl(String url, LaunchOptions options) async {
    launched.add(url);
    return opens;
  }
}

class _Gate {
  final devices = _Devices();
  final pairing = _Pairing();
  final analytics = RecordingAnalytics();

  /// What leaving the step reported: connected or not.
  final done = <bool>[];
  int finishedBefore = 0;
  int otherAccount = 0;
  int standingReads = 0;
  int shopVisits = 0;
  int backs = 0;

  /// The account the server knows; the store's answer (an order was placed).
  Future<DeviceGateStanding> Function() standing = () async => DeviceGateStanding.newcomer;
  bool orders = false;

  /// What the phone says about a paired Apple Watch; null is no answer.
  Future<bool?> Function() watch = () async => false;
  int watchReads = 0;

  Future<void> open(WidgetTester tester, {bool mayLeave = false, bool canGoBack = false}) async {
    await tester.pumpWidget(MultiProvider(
      key: UniqueKey(), // a new launch: nothing in memory carries over
      providers: [
        ChangeNotifierProvider<DeviceProvider>.value(value: devices),
        ChangeNotifierProvider<OnboardingProvider>.value(value: pairing),
      ],
      child: MaterialApp(
        theme: buildOmiTheme(brightness: Brightness.light),
        localizationsDelegates: AppLocalizations.localizationsDelegates,
        supportedLocales: const [Locale('en')],
        home: DeviceGateStep(
          onDone: done.add,
          onUseDifferentAccount: () async => otherAccount++,
          onAlreadyFinished: () => finishedBefore++,
          onBack: canGoBack ? () => backs++ : null,
          mayLeave: mayLeave,
          readStanding: () {
            standingReads++;
            return standing();
          },
          readWatch: () {
            watchReads++;
            return watch();
          },
          refreshTuning: () async {},
          openShop: (_) async {
            shopVisits++;
            return orders;
          },
        ),
      ),
    ));
    await settle(tester);
  }

  static Future<void> settle(WidgetTester tester) async {
    for (var i = 0; i < 6; i++) {
      await tester.pump(const Duration(milliseconds: 100));
    }
  }

  Future<void> tap(WidgetTester tester, String key) async {
    await tester.ensureVisible(find.byKey(Key(key)));
    await tester.tap(find.byKey(Key(key)));
    await settle(tester);
  }

  Future<List<Object?>> waitingRoomActions(WidgetTester tester) async {
    for (var i = 0; i < 5 && AnalyticsManager.queuedEventCountForTesting > 0; i++) {
      await AnalyticsManager.flushPending(force: true);
      await tester.pump();
    }
    return [for (final p in analytics.propertiesOf('Onboarding Waiting Room')) p['action']];
  }
}

/// The share of accounts the tuning payload puts in connect-first onboarding.
void _connectFirst(int percent) => RetentionTuning.apply({'onboarding_connect_first': percent});

final _notNow = find.byKey(const Key('waiting_room_not_now'));

Finder _exit(String screen) => find.byKey(Key('${screen}_exit'));
String _label(WidgetTester tester, Finder button) => tester.widget<OmiButton>(button).label;

void main() {
  late _Gate gate;

  setUp(() async {
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
    SharedPreferencesUtil().uid = _uid;
    RetentionTuning.resetForTesting();
    _connectFirst(100);
    AnalyticsManager.resetForTesting();
    PackageInfo.setMockInitialValues(
        appName: 'Test', packageName: 'test', version: '1', buildNumber: '1', buildSignature: '');
    gate = _Gate();
    AnalyticsManager.configure(gate.analytics.adapter);
  });
  tearDown(() {
    RetentionTuning.resetForTesting();
    AnalyticsManager.resetForTesting();
  });

  void phone(WidgetTester tester) {
    tester.view.physicalSize = const Size(393 * 3, 852 * 3);
    tester.view.devicePixelRatio = 3;
    addTearDown(tester.view.reset);
  }

  /// iOS 18+: Apple's sheet, on which the reader picks [_pickedId]. Returns the devices given back to iOS.
  List<Object?> appleSheet() {
    final givenBack = <Object?>[];
    final previous = AccessorySetup.instance;
    AccessorySetup.instance = AccessorySetup(
      isIOS: true,
      debugLog: (_) {},
      invoke: (method, [arguments]) async {
        if (method == 'remove') givenBack.add((arguments as Map)['bluetoothId']);
        return switch (method) {
          'isSupported' => true,
          'status' => {'active': true, 'accessories': const <Object>[]},
          'pick' => {'outcome': 'picked', 'bluetoothId': _pickedId, 'name': 'Omi', 'serviceUuid': omiServiceUuid},
          'remove' => {'removed': true, 'found': true},
          _ => null,
        };
      },
    );
    addTearDown(() => AccessorySetup.instance = previous);
    return givenBack;
  }

  group('a new reader', () {
    testWidgets('has no way past Connect without an Omi: the only exit is the waiting room, which has none',
        (tester) async {
      phone(tester);
      await gate.open(tester);
      expect(find.byType(PocketWakeStep), findsOneWidget);
      expect(_label(tester, _exit('pairing_wake')), _l10n.onboardingNoOmiYet);
      expect(find.text(_l10n.notNow), findsNothing);

      await gate.tap(tester, 'pairing_wake_exit');
      expect(find.byType(DeviceWaitingRoom), findsOneWidget);
      expect(find.text(_l10n.waitingRoomTitle), findsOneWidget);
      expect(_notNow, findsNothing);
      expect(find.text(_l10n.notNow), findsNothing);
      expect(gate.done, isEmpty);
    });

    testWidgets('system Back leads from the waiting room to Turn on Omi and never out of the step', (tester) async {
      phone(tester);
      await gate.open(tester);
      await gate.tap(tester, 'pairing_wake_exit');
      await tester.binding.handlePopRoute();
      await _Gate.settle(tester);
      expect(find.byType(PocketWakeStep), findsOneWidget);
      await tester.binding.handlePopRoute();
      await _Gate.settle(tester);
      expect(find.byType(PocketWakeStep), findsOneWidget);
      expect(gate.done, isEmpty);
      expect(find.byKey(const Key('onboarding_back')), findsNothing, reason: 'nothing to go back to');
    });

    testWidgets('Back on Turn on Omi goes to the step before, on the button and on system Back', (tester) async {
      phone(tester);
      await gate.open(tester, canGoBack: true);
      await gate.tap(tester, 'onboarding_back');
      expect(gate.backs, 1);
      await gate.tap(tester, 'pairing_wake_exit');
      await gate.tap(tester, 'onboarding_back');
      expect(find.byType(PocketWakeStep), findsOneWidget);
      expect(gate.backs, 1, reason: 'from the waiting room it only leads to Turn on Omi');
      await tester.binding.handlePopRoute();
      await _Gate.settle(tester);
      expect(gate.backs, 2);
      expect(gate.done, isEmpty);
    });

    testWidgets('goes on the moment the Omi connects', (tester) async {
      phone(tester);
      await gate.open(tester);
      gate.devices.connect();
      await _Gate.settle(tester);
      expect(gate.done, [true]);
      expect(await gate.waitingRoomActions(tester), isEmpty);
    });

    testWidgets('an Omi that connects while the reader is in the help waits for them to come back', (tester) async {
      phone(tester);
      await gate.open(tester);
      await gate.tap(tester, 'device_gate_menu');
      expect(find.byType(PairingChecks), findsOneWidget);
      gate.devices.connect();
      await _Gate.settle(tester);
      expect(find.byType(PairingChecks), findsOneWidget);
      expect(gate.done, isEmpty);

      await tester.binding.handlePopRoute();
      await _Gate.settle(tester);
      expect(gate.done, [true]);
    });

    testWidgets('help opened while the picked Omi connects closes before the next step', (tester) async {
      phone(tester);
      final previous = AccessorySetup.instance;
      AccessorySetup.instance =
          AccessorySetup(isIOS: true, invoke: (method, [_]) async => method == 'isSupported' ? true : null);
      addTearDown(() => AccessorySetup.instance = previous);
      await gate.open(tester);
      await gate.tap(tester, 'pairing_wake_next');
      final step = tester.widget<AccessoryPairingStep>(find.byType(AccessoryPairingStep));
      await gate.tap(tester, 'device_gate_menu');
      expect(find.byType(PairingChecks), findsOneWidget);

      step.onConnected();
      await _Gate.settle(tester);
      expect(find.byType(PairingChecks), findsNothing);
      expect(gate.done, [true]);
    });

    testWidgets('is held while the account is being read, and is asked about again only on coming back',
        (tester) async {
      phone(tester);
      final answer = Completer<DeviceGateStanding>();
      gate.standing = () => answer.future;
      await gate.open(tester);
      expect(find.text(_l10n.notNow), findsNothing);
      answer.complete(DeviceGateStanding.newcomer);
      await _Gate.settle(tester);
      expect(find.text(_l10n.notNow), findsNothing);

      gate.standing = () async => DeviceGateStanding.newcomer;
      await tester.pump(const Duration(minutes: 30));
      expect(gate.standingReads, 1);
      tester.binding.handleAppLifecycleStateChanged(AppLifecycleState.resumed);
      await tester.pump(const Duration(minutes: 30));
      expect(gate.standingReads, 2);
      expect(find.text(_l10n.notNow), findsNothing);
    });

    testWidgets('goes on after the last two seconds of a connect, not in the middle of them', (tester) async {
      phone(tester);
      await gate.open(tester);
      gate.pairing.settle(_omi.id);
      gate.devices.connect();
      await _Gate.settle(tester);
      expect(gate.done, isEmpty);

      gate.pairing.end(connected: true);
      await _Gate.settle(tester);
      expect(gate.done, [true]);
    });

    testWidgets('Back while the picked Omi is still connecting gives it back', (tester) async {
      phone(tester);
      final givenBack = appleSheet();
      await gate.open(tester);
      await gate.tap(tester, 'pairing_wake_next');
      expect(find.text(_l10n.pairingConnecting), findsOneWidget);
      await gate.tap(tester, 'onboarding_back');
      expect(find.byType(PocketWakeStep), findsOneWidget);
      expect(gate.pairing.stopped, [_pickedId], reason: 'or the next pick would fail while this one still runs');
      expect(givenBack, [_pickedId]);
      expect(gate.done, isEmpty);
    });

    testWidgets('Back once the picked Omi connected keeps it, and the step goes on', (tester) async {
      phone(tester);
      final givenBack = appleSheet();
      await gate.open(tester);
      await gate.tap(tester, 'pairing_wake_next');
      gate.pairing.settle(_pickedId);
      gate.devices.connect();
      await _Gate.settle(tester);
      await gate.tap(tester, 'onboarding_back');
      expect(givenBack, isEmpty, reason: 'the app would keep an Omi that iOS no longer lets it reach');
      expect(gate.pairing.stopped, isEmpty);

      gate.pairing.end(connected: true);
      await _Gate.settle(tester);
      expect(gate.done, [true]);
    });

    testWidgets('once connected, nothing on the step answers while the next screen loads', (tester) async {
      phone(tester);
      await gate.open(tester);
      gate.devices.connect();
      await _Gate.settle(tester);
      expect(gate.done, [true]);

      await tester.tap(_exit('pairing_wake'), warnIfMissed: false);
      await _Gate.settle(tester);
      expect(find.byType(PocketWakeStep), findsOneWidget);
      expect(DeviceWait.of(_uid), DeviceWait.none);
      expect(gate.done, [true]);
    });
  });

  group('the waiting room', () {
    testWidgets('leaving the store without an order stays on the offer', (tester) async {
      phone(tester);
      await gate.open(tester);
      await gate.tap(tester, 'pairing_wake_exit');
      await gate.tap(tester, 'waiting_room_get_omi');
      expect(gate.shopVisits, 1);
      expect(find.text(_l10n.waitingRoomTitle), findsOneWidget);
      expect(DeviceWait.of(_uid), DeviceWait.browsing);
      expect(await gate.waitingRoomActions(tester), ['shown', 'get_omi']);
    });

    testWidgets('an order placed in the store shows it on its way, and a relaunch comes back to it', (tester) async {
      phone(tester);
      gate.orders = true;
      await gate.open(tester);
      await gate.tap(tester, 'pairing_wake_exit');
      await gate.tap(tester, 'waiting_room_get_omi');
      expect(find.text(_l10n.waitingRoomOrderedTitle), findsOneWidget);
      expect(find.byKey(const Key('waiting_room_track_order')), findsOneWidget);
      expect(find.byKey(const Key('waiting_room_get_omi')), findsNothing);
      expect(DeviceWait.of(_uid), DeviceWait.ordered);

      await gate.open(tester);
      expect(find.text(_l10n.waitingRoomOrderedTitle), findsOneWidget);
      expect(_notNow, findsNothing);
      expect(gate.done, isEmpty);
      expect(await gate.waitingRoomActions(tester), ['shown', 'get_omi', 'ordered', 'shown']);
    });

    testWidgets('an order made elsewhere is one tap, and one tap undoes it', (tester) async {
      phone(tester);
      await gate.open(tester);
      await gate.tap(tester, 'pairing_wake_exit');
      await gate.tap(tester, 'waiting_room_ordered');
      expect(find.text(_l10n.waitingRoomOrderedTitle), findsOneWidget);
      await gate.tap(tester, 'waiting_room_not_ordered');
      expect(find.text(_l10n.waitingRoomTitle), findsOneWidget);
      expect(DeviceWait.of(_uid), DeviceWait.browsing);
      expect(await gate.waitingRoomActions(tester), ['shown', 'ordered', 'not_ordered']);
    });

    testWidgets('My Omi Arrived opens Turn on Omi; the order stays on file until the Omi connects', (tester) async {
      phone(tester);
      await DeviceWait.ordered.save(_uid);
      await gate.open(tester);
      await gate.tap(tester, 'waiting_room_arrived');
      expect(find.byType(PocketWakeStep), findsOneWidget);
      expect(DeviceWait.of(_uid), DeviceWait.ordered);

      gate.devices.connect();
      await _Gate.settle(tester);
      expect(gate.done, [true]);
      expect(DeviceWait.of(_uid), DeviceWait.none);
      expect(await gate.waitingRoomActions(tester), ['shown', 'have_omi', 'connected']);
    });

    testWidgets('I Have an Omi leaves the offer behind: the next launch opens Turn on Omi', (tester) async {
      phone(tester);
      await gate.open(tester);
      await gate.tap(tester, 'pairing_wake_exit');
      await gate.open(tester);
      expect(find.byType(DeviceWaitingRoom), findsOneWidget, reason: 'still waiting');
      await gate.tap(tester, 'waiting_room_have_omi');
      expect(find.byType(PocketWakeStep), findsOneWidget);
      await gate.open(tester);
      expect(find.byType(PocketWakeStep), findsOneWidget);
    });

    testWidgets('a pendant that connects while the reader waits lets them in', (tester) async {
      phone(tester);
      await DeviceWait.ordered.save(_uid);
      await gate.open(tester);
      gate.devices.connect();
      await _Gate.settle(tester);
      expect(gate.done, [true]);
      expect(DeviceWait.of(_uid), DeviceWait.none);
    });

    testWidgets('Track Order opens the orders page, and says so when it cannot', (tester) async {
      phone(tester);
      final launcher = _Launcher();
      final previous = UrlLauncherPlatform.instance;
      UrlLauncherPlatform.instance = launcher;
      addTearDown(() => UrlLauncherPlatform.instance = previous);
      await DeviceWait.ordered.save(_uid);
      await gate.open(tester);
      await gate.tap(tester, 'waiting_room_track_order');
      expect(launcher.launched, ['https://www.omi.me/account']);
      expect(find.text(_l10n.couldNotLoadPage), findsNothing);

      launcher.opens = false;
      await gate.tap(tester, 'waiting_room_track_order');
      expect(find.text(_l10n.couldNotLoadPage), findsOneWidget);
      await tester.pump(OmiFeedbackTiming.error);
      await tester.pump(const Duration(seconds: 1));
    });

    testWidgets('waits for one account only', (tester) async {
      phone(tester);
      await DeviceWait.ordered.save('someone-else');
      await gate.open(tester);
      expect(find.byType(PocketWakeStep), findsOneWidget);
    });
  });

  group('a reader who may pass without an Omi', () {
    testWidgets('a customer on a new phone: Not Now, on every screen of the step', (tester) async {
      phone(tester);
      gate.standing = () async => DeviceGateStanding.customer;
      await gate.open(tester);
      expect(_label(tester, _exit('pairing_wake')), _l10n.notNow);
      await gate.tap(tester, 'pairing_wake_exit');
      expect(gate.done, [false]);
    });

    testWidgets('a customer found out while in the waiting room gets Not Now there too', (tester) async {
      phone(tester);
      final answer = Completer<DeviceGateStanding>();
      gate.standing = () => answer.future;
      await DeviceWait.browsing.save(_uid);
      await gate.open(tester);
      expect(_notNow, findsNothing);
      answer.complete(DeviceGateStanding.customer);
      await _Gate.settle(tester);
      expect(_label(tester, _notNow), _l10n.notNow);
      await gate.tap(tester, 'waiting_room_not_now');
      expect(gate.done, [false]);
      expect(DeviceWait.of(_uid), DeviceWait.none);
    });

    testWidgets('a customer the server did not answer about is asked about again until it does', (tester) async {
      phone(tester);
      gate.standing = () async => DeviceGateStanding.unknown;
      await gate.open(tester);
      expect(gate.standingReads, 1);
      expect(find.text(_l10n.notNow), findsNothing);
      await tester.pump(const Duration(seconds: 5));
      expect(gate.standingReads, 2);
      await tester.pump(const Duration(seconds: 5));
      expect(gate.standingReads, 2, reason: 'a server in trouble is asked less and less often');
      await tester.pump(const Duration(seconds: 5));
      expect(gate.standingReads, 3);

      gate.standing = () async => DeviceGateStanding.customer;
      await tester.pump(const Duration(seconds: 20));
      await _Gate.settle(tester);
      expect(gate.standingReads, 4);
      expect(_label(tester, _exit('pairing_wake')), _l10n.notNow);
    });

    testWidgets('without an answer the reader sees it and can ask again, also in the waiting room, with Help beside it',
        (tester) async {
      phone(tester);
      final again = find.byKey(const Key('device_gate_ask_again'));
      gate.standing = () async => DeviceGateStanding.unknown;
      await gate.open(tester);
      for (final next in ['pairing_wake_exit', null]) {
        expect(again, findsOneWidget);
        expect(_label(tester, again), _l10n.checkConnectionTryAgain);
        expect(find.byKey(const Key('device_gate_menu')), findsOneWidget);
        if (next != null) await gate.tap(tester, next);
      }
      final reads = gate.standingReads;
      final answer = Completer<DeviceGateStanding>();
      gate.standing = () => answer.future;
      await gate.tap(tester, 'device_gate_ask_again');
      expect(gate.standingReads, reads + 1);
      expect(tester.widget<OmiButton>(again).isLoading, isTrue);
      answer.complete(DeviceGateStanding.finished);
      await _Gate.settle(tester);
      expect(again, findsNothing);
      expect(gate.finishedBefore, 1);
    });

    testWidgets('coming back to the app asks at once, and never twice at the same time', (tester) async {
      phone(tester);
      gate.standing = () async => DeviceGateStanding.unknown;
      await gate.open(tester);
      final answer = Completer<DeviceGateStanding>();
      gate.standing = () => answer.future;
      tester.binding.handleAppLifecycleStateChanged(AppLifecycleState.resumed);
      tester.binding.handleAppLifecycleStateChanged(AppLifecycleState.resumed);
      await tester.pump(const Duration(minutes: 1));
      expect(gate.standingReads, 2);
      answer.complete(DeviceGateStanding.customer);
      await _Gate.settle(tester);
      expect(_label(tester, _exit('pairing_wake')), _l10n.notNow);
    });

    testWidgets('a newcomer who began with Omi for Mac meanwhile, once back in the app', (tester) async {
      phone(tester);
      await gate.open(tester);
      expect(_label(tester, _exit('pairing_wake')), _l10n.onboardingNoOmiYet);
      gate.standing = () async => DeviceGateStanding.customer;
      tester.binding.handleAppLifecycleStateChanged(AppLifecycleState.resumed);
      await _Gate.settle(tester);
      expect(_label(tester, _exit('pairing_wake')), _l10n.notNow);
    });

    testWidgets('an account that finished onboarding before goes Home, once, without a choice', (tester) async {
      phone(tester);
      final answer = Completer<DeviceGateStanding>();
      gate.standing = () => answer.future;
      await gate.open(tester);
      await gate.tap(tester, 'device_gate_menu');
      answer.complete(DeviceGateStanding.finished);
      await _Gate.settle(tester);
      expect(find.byType(PairingChecks), findsNothing);
      expect(gate.finishedBefore, 1);
      gate.devices.connect();
      await _Gate.settle(tester);
      expect(gate.done, isEmpty);
      expect(gate.finishedBefore, 1);
    });

    testWidgets('one who connected an Omi here before may go on, whatever the account says', (tester) async {
      phone(tester);
      gate.standing = () => Completer<DeviceGateStanding>().future;
      await gate.open(tester, mayLeave: true);
      expect(_label(tester, _exit('pairing_wake')), _l10n.notNow);
    });

    testWidgets('everyone, once the tuning payload no longer asks for an Omi first', (tester) async {
      phone(tester);
      await gate.open(tester);
      expect(_label(tester, _exit('pairing_wake')), _l10n.onboardingNoOmiYet);
      _connectFirst(0);
      await _Gate.settle(tester);
      expect(_label(tester, _exit('pairing_wake')), _l10n.notNow);
      await gate.tap(tester, 'pairing_wake_exit');
      expect(gate.done, [false]);
    });

    testWidgets('and a reader already in the waiting room by then', (tester) async {
      phone(tester);
      await gate.open(tester);
      await gate.tap(tester, 'pairing_wake_exit');
      expect(_notNow, findsNothing);
      _connectFirst(0);
      await _Gate.settle(tester);
      expect(_label(tester, _notNow), _l10n.notNow);
      await gate.tap(tester, 'waiting_room_not_now');
      expect(gate.done, [false]);
    });
  });

  group('a reader with an Apple Watch paired', () {
    testWidgets('gets Not Now in the waiting room, and only there', (tester) async {
      phone(tester);
      gate.watch = () async => true;
      await gate.open(tester);
      expect(_label(tester, _exit('pairing_wake')), _l10n.onboardingNoOmiYet);
      expect(gate.watchReads, 0, reason: 'not asked before the reader says they have no Omi');

      await gate.tap(tester, 'pairing_wake_exit');
      expect(_label(tester, _notNow), _l10n.notNow);
      await gate.tap(tester, 'waiting_room_have_omi');
      expect(_label(tester, _exit('pairing_wake')), _l10n.onboardingNoOmiYet);

      await gate.tap(tester, 'pairing_wake_exit');
      await gate.tap(tester, 'waiting_room_not_now');
      expect(gate.done, [false]);
    });

    testWidgets('gets it after a relaunch into the waiting room, also with an order on its way', (tester) async {
      phone(tester);
      await gate.open(tester);
      await gate.tap(tester, 'pairing_wake_exit');
      await gate.tap(tester, 'waiting_room_ordered');
      expect(_notNow, findsNothing);
      gate.watch = () async => true;
      await gate.open(tester);
      expect(find.text(_l10n.waitingRoomOrderedTitle), findsOneWidget);
      expect(_notNow, findsOneWidget);
    });

    testWidgets('is asked about again on coming back to the app', (tester) async {
      phone(tester);
      await gate.open(tester);
      await gate.tap(tester, 'pairing_wake_exit');
      expect(_notNow, findsNothing);
      gate.watch = () async => true;
      tester.binding.handleAppLifecycleStateChanged(AppLifecycleState.resumed);
      await _Gate.settle(tester);
      expect(_notNow, findsOneWidget);
      gate.watch = () async => false;
      tester.binding.handleAppLifecycleStateChanged(AppLifecycleState.resumed);
      await _Gate.settle(tester);
      expect(_notNow, findsNothing);
    });

    testWidgets('no answer, or a late one, holds nothing up and gives no way out by itself', (tester) async {
      phone(tester);
      final answer = Completer<bool?>();
      gate.watch = () => answer.future;
      await gate.open(tester);
      await gate.tap(tester, 'pairing_wake_exit');
      expect(find.byType(DeviceWaitingRoom), findsOneWidget);
      expect(_notNow, findsNothing);
      answer.complete(null);
      await _Gate.settle(tester);
      expect(_notNow, findsNothing);
      expect(gate.done, isEmpty);
    });

    testWidgets('an answer after the Omi connected changes nothing', (tester) async {
      phone(tester);
      final answer = Completer<bool?>();
      gate.watch = () => answer.future;
      await gate.open(tester);
      await gate.tap(tester, 'pairing_wake_exit');
      gate.devices.connect();
      await _Gate.settle(tester);
      answer.complete(true);
      await _Gate.settle(tester);
      expect(gate.done, [true]);
      expect(_notNow, findsNothing);
    });
  });

  testWidgets('Help is on every screen, with the account in it; a different account asks before it signs out',
      (tester) async {
    phone(tester);
    await gate.open(tester);
    expect(find.byKey(const Key('device_gate_menu')), findsOneWidget);
    await gate.tap(tester, 'pairing_wake_exit');
    await gate.tap(tester, 'device_gate_menu');
    for (final row in ['other_device', 'support', 'plan', 'account', 'delete']) {
      expect(find.byKey(Key('device_gate_menu_$row')), findsOneWidget, reason: row);
    }
    Future<void> answer(String button) async {
      expect(find.text(_l10n.useDifferentAccountMessage), findsOneWidget);
      expect(gate.otherAccount, 0);
      await tester.tap(find.text(button).last);
      await _Gate.settle(tester);
    }

    await gate.tap(tester, 'device_gate_menu_account');
    await answer(_l10n.cancel);
    expect(gate.otherAccount, 0);
    await gate.tap(tester, 'device_gate_menu');
    await gate.tap(tester, 'device_gate_menu_account');
    await answer(_l10n.signOut);
    expect(gate.otherAccount, 1);
  });
}
