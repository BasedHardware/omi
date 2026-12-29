import 'dart:async';

import 'package:connectivity_plus_platform_interface/connectivity_plus_platform_interface.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/backend/schema/geolocation.dart';
import 'package:omi/providers/device_provider.dart';
import 'package:omi/services/capture/conversation_location_capture.dart';
import 'package:omi/services/devices.dart';
import 'package:omi/services/devices/battery_display_policy.dart';
import 'package:omi/services/devices/device_last_seen_store.dart';
import 'package:omi/services/services.dart';

class _NoConnectivityPlatform extends ConnectivityPlatform {
  @override
  Future<List<ConnectivityResult>> checkConnectivity() async => [ConnectivityResult.none];

  @override
  Stream<List<ConnectivityResult>> get onConnectivityChanged => const Stream.empty();
}

class _Location implements ConversationLocationCapture {
  final prompts = <bool>[];
  final answer = Completer<Geolocation?>();

  @override
  Future<Geolocation?> capture({bool promptIfDenied = true}) {
    prompts.add(promptIfDenied);
    return answer.future;
  }

  @override
  dynamic noSuchMethod(Invocation invocation) => super.noSuchMethod(invocation);
}

final _pendant = BtDevice(id: 'last-seen-pendant', name: 'Omi', type: DeviceType.omi, rssi: -50);

class _Provider extends DeviceProvider {
  _Provider({required ConversationLocationCapture location, required DateTime Function() clock})
      : super(
          lastSeenLocation: location,
          clock: clock,
          bleDiagnosticsLoader: (_) async => throw StateError('no diagnostics'),
        );

  BatteryHideReason? hidden;

  @override
  BatteryHideReason? get batteryHideReason => hidden;
}

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  final store = DeviceLastSeenStore();
  late _Location location;
  late DateTime now;
  late _Provider provider;

  setUpAll(() async {
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
    ConnectivityPlatform.instance = _NoConnectivityPlatform();
    try {
      await ServiceManager.init();
    } catch (_) {
      // Ignore if already initialized by another test.
    }
  });

  setUp(() async {
    SharedPreferences.setMockInitialValues({'uid': 'owner'});
    await SharedPreferencesUtil.init();
    await SharedPreferencesUtil().btDeviceSet(_pendant);
    location = _Location();
    now = DateTime.utc(2026, 12, 28, 12);
    provider = _Provider(location: location, clock: () => now);
  });

  tearDown(() => provider.dispose());

  void connect(int battery) {
    provider.connectedDevice = _pendant;
    provider.pairedDevice = _pendant;
    provider.setIsConnected(true);
    provider.batteryLevel = battery;
  }

  test('the link event saves id, time and battery before it clears the battery, without waiting or prompting', () {
    connect(72);
    now = now.add(const Duration(hours: 1));
    provider.onDeviceConnectionStateChanged(_pendant.id, DeviceConnectionState.disconnected);

    expect(provider.batteryLevel, -1, reason: 'the event clears it, long before onDeviceDisconnected');
    final record = store.read(_pendant.id)!;
    expect(record.disconnectedAt, now);
    expect(record.batteryLevel, 72);
    expect(location.answer.isCompleted, isFalse);
    expect(location.prompts, [false]);
  });

  test('onDeviceDisconnected saves the battery itself, and tears down while the location is pending', () {
    connect(64);
    runZonedGuarded(() => provider.onDeviceDisconnected(), (_, __) {}); // Crashlytics is not set up here.
    expect(provider.isConnected, isFalse);
    expect(provider.connectedDevice, isNull);
    expect(provider.batteryLevel, -1);
    expect(store.read(_pendant.id)!.batteryLevel, 64);
    expect(location.prompts, [false]);
    expect(location.answer.isCompleted, isFalse);
  });

  test('a withheld battery is saved as unknown', () {
    connect(4);
    provider.hidden = BatteryHideReason.flat;
    provider.onDeviceConnectionStateChanged(_pendant.id, DeviceConnectionState.disconnected);
    expect(store.read(_pendant.id)!.disconnectedAt, now);
    expect(store.read(_pendant.id)!.batteryLevel, isNull);
  });

  test('a second disconnect replaces the first, and the location that follows rebuilds the page', () async {
    connect(72);
    provider.setIsConnected(false);
    now = now.add(const Duration(hours: 1));
    connect(50);
    expect(store.read(_pendant.id)!.disconnectedAt, isNull);
    provider.setIsConnected(false);
    expect(store.read(_pendant.id)!.disconnectedAt, now);
    expect(store.read(_pendant.id)!.batteryLevel, 50);

    var notified = 0;
    provider.addListener(() => notified++);
    location.answer.complete(Geolocation(latitude: 1, longitude: 2, time: now));
    await pumpEventQueue();
    expect(store.read(_pendant.id)!.latitude, 1);
    expect(notified, 1);
  });

  test('Forget Device clears it, and the drop it causes does not write it back', () async {
    connect(72);
    await SharedPreferencesUtil().btDeviceForget(_pendant.id);
    provider.setIsConnected(false);
    await provider.setConnectedDevice(null);
    expect(store.read(_pendant.id), isNull);
    expect(location.prompts, isEmpty);
  });

  test('a link that outlives Sign Out records nothing', () {
    connect(72);
    provider.clearUserData();
    provider.batteryLevel = 72;
    provider.setIsConnected(false);
    expect(store.read(_pendant.id)!.disconnectedAt, isNull);
  });

  test('leaving the app does not ask for a location without a link', () {
    provider.onAppHidden();
    expect(location.prompts, isEmpty);
  });

  test('leaving the app during the disconnect debounce does not overwrite the recorded drop time or battery', () {
    connect(72);
    now = now.add(const Duration(hours: 1));
    provider.onDeviceConnectionStateChanged(_pendant.id, DeviceConnectionState.disconnected);
    final dropAt = now;

    // App backgrounds during the 500ms disconnect debounce while isConnected is still true.
    now = now.add(const Duration(milliseconds: 200));
    provider.onAppHidden();

    final record = store.read(_pendant.id)!;
    expect(record.disconnectedAt, dropAt);
    expect(record.batteryLevel, 72);
    expect(location.prompts, [false]);
  });
}
