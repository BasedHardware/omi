import 'package:clock/clock.dart';
import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:provider/provider.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/app_globals.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/backend/schema/geolocation.dart';
import 'package:omi/pages/settings/device/device_last_seen_card.dart';
import 'package:omi/pages/settings/device_settings.dart';
import 'package:omi/providers/device_provider.dart';
import 'package:omi/services/devices/device_last_seen_store.dart';
import 'package:omi/widgets/omi_map_preview.dart';

import '../../helpers/render_shells.dart';
import '../../support/typed_conversation_screen.dart';

const _geolocator = MethodChannel('flutter.baseflow.com/geolocator');
final _now = DateTime(2026, 12, 28, 12);
final _pendant = BtDevice(id: 'pendant-1', name: 'Omi', type: DeviceType.omi, rssi: -60);

class _Device extends ChangeNotifier implements DeviceProvider {
  _Device({required this.isConnected});

  @override
  final bool isConnected;
  @override
  BtDevice? get connectedDevice => isConnected ? _pendant : null;
  @override
  BtDevice? get pairedDevice => isConnected ? null : _pendant; // No feature discovery in a hermetic test.
  @override
  bool get hasRememberedDevice => true;
  @override
  bool get supportsInteractiveTutorial => false;
  @override
  bool get isSyncStalled => false;
  @override
  bool get isConnecting => false;
  @override
  int get batteryLevel => 80;
  @override
  int get displayBatteryLevel => 80;
  @override
  int get settingsBatteryLevel => 80;
  @override
  bool get batteryReadingStuck => false;
  @override
  bool get awaitingFirstBatteryReading => false;
  @override
  bool get isCharging => false;
  @override
  bool get havingNewFirmware => false;
  @override
  String get latestStableFirmwareVersion => '';
  @override
  bool get offersStableFirmwareRollback => false;
  @override
  Future<void> getDeviceInfo({bool forceRefresh = false}) async {}
  @override
  dynamic noSuchMethod(Invocation invocation) => super.noSuchMethod(invocation);
}

void main() {
  final store = DeviceLastSeenStore();
  // What geolocator answers: 0 denied, 1 denied forever, 2 while in use.
  late int permission;
  late bool serviceEnabled;
  late List<String> calls;
  late List<(double, double)> opened;

  setUpAll(loadFonts);

  setUp(() async {
    SharedPreferences.setMockInitialValues({'uid': 'owner'});
    await SharedPreferencesUtil.init();
    await SharedPreferencesUtil().btDeviceSet(_pendant);
    permission = 2;
    serviceEnabled = true;
    calls = [];
    opened = [];
    TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger.setMockMethodCallHandler(_geolocator,
        (call) async {
      calls.add(call.method);
      return switch (call.method) {
        'checkPermission' => permission,
        'requestPermission' => permission = 2,
        'isLocationServiceEnabled' => serviceEnabled,
        _ => true,
      };
    });
  });

  tearDown(() =>
      TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger.setMockMethodCallHandler(_geolocator, null));

  void save({Duration ago = const Duration(minutes: 18), int battery = 72, Duration? fixAge, double accuracy = 12}) {
    final at = _now.subtract(ago);
    store.recordDisconnected(_pendant.id, at, batteryLevel: battery);
    if (fixAge == null) return;
    store.attachLocation(
      _pendant.id,
      Geolocation(latitude: 37.7764, longitude: -122.4231, accuracy: accuracy, time: at.subtract(fixAge)),
      seenAt: at,
    );
  }

  Future<void> pump(WidgetTester tester, {bool connected = false, Brightness brightness = Brightness.dark}) async {
    final device = _Device(isConnected: connected);
    final pending = inertPendingWorkStore();
    addTearDown(device.dispose);
    addTearDown(pending.dispose);
    await withClock(
      Clock.fixed(_now),
      () => pumpRenderApp(
        tester,
        DeviceSettings(pendingWork: pending, openMap: (latitude, longitude) => opened.add((latitude, longitude))),
        brightness: brightness,
        providers: [ChangeNotifierProvider<DeviceProvider>.value(value: device)],
      ),
    );
  }

  final map = find.byType(OmiMapPreview);
  final allow = find.byKey(const Key('device_last_seen_allow_location'));

  for (final brightness in Brightness.values) {
    testWidgets('a saved place shows the map, time and battery, and opens in Maps (${brightness.name})',
        (tester) async {
      save(fixAge: Duration.zero);
      await pump(tester, brightness: brightness);

      final pin = tester.widget<OmiMapPreview>(map).pins.single;
      expect((pin.latitude, pin.longitude), (37.7764, -122.4231));
      expect(find.text('Last known location'), findsOneWidget);
      expect(find.text('Last seen 18m ago · Battery 72%'), findsOneWidget);
      expect(find.textContaining('Location saved'), findsNothing);
      expect(allow, findsNothing);
      await captureRenderFrame(tester, 'device-last-seen-${brightness.name}');

      await tester.tap(map);
      final open = find.byKey(const Key('device_last_seen_open_maps'));
      await tester.ensureVisible(open);
      await tester.tap(open);
      await tester.pump();
      expect(opened, [(37.7764, -122.4231), (37.7764, -122.4231)]);
    });
  }

  testWidgets('Connect Device still opens Connect below the saved place', (tester) async {
    save(fixAge: Duration.zero);
    await pump(tester);
    final connect = find.byKey(const Key('connect_device_button'));
    await tester.ensureVisible(connect);
    await tester.pump();
    expect(tester.getTopLeft(connect).dy, greaterThan(tester.getBottomLeft(map).dy));
    await tester.tap(connect);
    // The Connect page scans for devices, so it is pushed here but never built.
    expect(globalNavigatorKey.currentState!.canPop(), isTrue);
    await tester.pumpWidget(const SizedBox());
  });

  testWidgets('an unknown battery is left out', (tester) async {
    save(battery: -1, fixAge: Duration.zero);
    await pump(tester);
    expect(find.text('Last seen 18m ago'), findsOneWidget);
    expect(find.textContaining('Battery'), findsNothing);
  });

  testWidgets('an old or rough location says so, and an old disconnect shows its date', (tester) async {
    save(ago: const Duration(days: 2), fixAge: const Duration(hours: 3), accuracy: 3000);
    await pump(tester);
    expect(find.text('Approximate last location'), findsOneWidget);
    expect(find.textContaining('Last seen Dec 26, 2026'), findsOneWidget);
    expect(find.textContaining('Location saved Dec 26, 2026'), findsOneWidget);
  });

  testWidgets('no saved place keeps the calm message, and asks for location only when tapped', (tester) async {
    permission = 0;
    save();
    await pump(tester);
    expect(map, findsNothing);
    expect(find.text('Device Not Connected'), findsOneWidget);
    expect(find.text('Last seen 18m ago · Battery 72%'), findsOneWidget);
    expect(calls, isNot(contains('requestPermission')));
    await captureRenderFrame(tester, 'device-last-seen-no-location');

    await tester.ensureVisible(allow);
    await tester.tap(allow);
    await tester.pumpAndSettle();
    expect(calls.where((call) => call == 'requestPermission'), hasLength(1));
    expect(allow, findsNothing);
  });

  testWidgets('refused location opens Settings instead of asking', (tester) async {
    permission = 1;
    await pump(tester);
    await tester.ensureVisible(allow);
    await tester.tap(allow);
    await tester.pump();
    expect(calls, contains('openAppSettings'));
    expect(calls, isNot(contains('requestPermission')));
  });

  testWidgets('location services off keeps the row visible and opens location settings', (tester) async {
    permission = 2;
    serviceEnabled = false;
    save();
    await pump(tester);
    await tester.ensureVisible(allow);
    await tester.tap(allow);
    await tester.pump();
    expect(calls, contains('openLocationSettings'));
    expect(calls, isNot(contains('requestPermission')));
  });

  testWidgets('a device never recorded here shows the plain message', (tester) async {
    await pump(tester);
    expect(find.textContaining('Connect your Omi device'), findsOneWidget);
    expect(find.textContaining('Last seen'), findsNothing);
    expect(allow, findsNothing);
  });

  testWidgets('connected, the page shows none of it', (tester) async {
    save(fixAge: Duration.zero);
    permission = 0;
    await pump(tester, connected: true);
    expect(find.byType(DeviceLastSeenCard, skipOffstage: false), findsNothing);
    expect(map, findsNothing);
    expect(find.textContaining('Last seen', skipOffstage: false), findsNothing);
    expect(allow, findsNothing);
    expect(calls, isEmpty);
    final findDevice = find.byKey(const Key('find_device_button'));
    await tester.scrollUntilVisible(findDevice, 200, scrollable: find.byType(Scrollable).first);
    expect(findDevice, findsOneWidget);
  });
}
