import 'dart:convert';
import 'dart:io';

import 'package:connectivity_plus_platform_interface/connectivity_plus_platform_interface.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:package_info_plus/package_info_plus.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/env/env.dart';
import 'package:omi/providers/device_provider.dart';
import 'package:omi/services/services.dart';
import 'package:omi/utils/firmware_update_hold.dart';
import 'package:omi/utils/platform/platform_manager.dart';

import '../test_helpers/loopback_http_overrides_scope.dart';

class _EnvFields implements EnvFields {
  const _EnvFields();
  @override
  dynamic noSuchMethod(Invocation invocation) => null;
}

class _NoConnectivity extends ConnectivityPlatform {
  @override
  Future<List<ConnectivityResult>> checkConnectivity() async => [ConnectivityResult.none];
  @override
  Stream<List<ConnectivityResult>> get onConnectivityChanged => const Stream.empty();
}

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  final loopbackHttp = LoopbackHttpOverridesScope();
  late HttpServer server;
  Map<String, Object?> stable = const {};

  setUpAll(() async {
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
    ConnectivityPlatform.instance = _NoConnectivity();
    try {
      await ServiceManager.init();
    } catch (_) {
      // Already initialized by another test in this isolate.
    }
    PackageInfo.setMockInitialValues(
        appName: 'Omi', packageName: 'com.friend.ios.dev', version: '9.0.0', buildNumber: '9999', buildSignature: '');
    loopbackHttp.enable();
    server = await HttpServer.bind('127.0.0.1', 0);
    // Both lookups answer from this loopback server: /v2/firmware/stable with [stable], latest with nothing newer.
    server.listen((request) {
      final isStable = request.uri.path == '/v2/firmware/stable';
      request.response
        ..statusCode = isStable ? 200 : 404
        ..headers.contentType = ContentType.json
        ..write(
            isStable ? jsonEncode(stable) : '{"detail": "No suitable firmware update found for your device version."}')
        ..close();
    });
    Env.init(const _EnvFields());
    PlatformManager.initializeForLocalHarness();
    Env.overrideApiBaseUrl('http://127.0.0.1:${server.port}/');
  });

  tearDownAll(() async {
    Env.clearApiBaseUrlOverrideForTesting();
    await server.close(force: true);
    loopbackHttp.restore();
  });

  /// Runs the provider's firmware check for a CV1 on [firmware] against a stable release and returns whether
  /// Device Settings would offer the rollback.
  Future<bool> offersRollback(String firmware, {String version = '3.0.26', Object? minVersion = '3.0.22'}) async {
    stable = {'version': version, 'min_version': minVersion, 'draft': false};
    final provider = DeviceProvider();
    addTearDown(provider.dispose);
    await provider.setConnectedDevice(BtDevice(
        id: 'cv1', name: 'Omi', type: DeviceType.omi, rssi: -40, modelNumber: 'Omi CV 1', firmwareRevision: firmware));
    provider.setIsConnected(true);
    // Without a BLE link the connect path records the failed-read sentinel; set the revision under test.
    provider.pairedDevice = provider.pairedDevice!.copyWith(firmwareRevision: firmware);
    await provider.checkFirmwareUpdates();
    expect(provider.latestStableFirmwareVersion, version.trim().replaceFirst(RegExp('^[vV]'), ''));
    return provider.offersStableFirmwareRollback;
  }

  test('3.0.21 gets no rollback to stable 3.0.26 that needs 3.0.22', () async {
    expect(await offersRollback('3.0.21'), isFalse);
  });

  test('custom firmware at or above the minimum keeps the rollback', () async {
    for (final firmware in ['3.0.22', '3.0.27', '3.1.0', ' 3.0.27 ']) {
      expect(await offersRollback(firmware), isTrue, reason: firmware);
    }
  });

  test('the minimum is read like the backend reads it: v prefix and whitespace', () async {
    expect(await offersRollback('3.0.21', minVersion: ' v3.0.22 '), isFalse);
    expect(await offersRollback('3.0.22', minVersion: 'V3.0.22'), isTrue);
    expect(await offersRollback('3.0.21', version: ' v3.0.26 '), isFalse);
  });

  test('a revision the pendant failed to report gets no rollback when the release has a minimum', () async {
    for (final firmware in ['', 'Unknown']) {
      expect(await offersRollback(firmware), isFalse, reason: firmware);
    }
    // A custom non-semver build may still roll back.
    expect(await offersRollback('not-a-version'), isTrue);
  });

  test('an unreadable minimum refuses the rollback; no declared minimum refuses nothing', () async {
    expect(await offersRollback('3.0.27', minVersion: 'not-a-version'), isFalse);
    expect(await offersRollback('3.0.21', minVersion: null), isTrue);
  });

  test('no rollback on the stable release itself', () async {
    expect(await offersRollback('3.0.26'), isFalse);
  });

  test('a pendant that refused an update gets no rollback; others keep it', () async {
    final holds = await FirmwareUpdateHold.load();
    addTearDown(() => holds.clear('cv1'));
    expect(await offersRollback('3.0.21', minVersion: '3.0.21'), isTrue, reason: 'nothing refused yet');

    await holds.hold(deviceId: 'another', version: '3.0.26');
    addTearDown(() => holds.clear('another'));
    expect(await offersRollback('3.0.21', minVersion: '3.0.21'), isTrue, reason: 'another pendant refused');

    await holds.hold(deviceId: 'cv1', version: '3.0.26');
    expect(await offersRollback('3.0.21', minVersion: '3.0.21'), isFalse);
    expect(await offersRollback('3.0.21', version: '3.0.27', minVersion: '3.0.21'), isFalse,
        reason: 'a stock 3.0.21 pendant refuses every release');
    expect(await offersRollback('3.0.24', version: '3.0.27', minVersion: '3.0.21'), isTrue,
        reason: 'only the refused release is withheld on other firmware');
  });
}
