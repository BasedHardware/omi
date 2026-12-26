import 'dart:convert';
import 'dart:io';

import 'package:connectivity_plus_platform_interface/connectivity_plus_platform_interface.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:package_info_plus/package_info_plus.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/http/api/announcements.dart';
import 'package:omi/backend/http/api/users.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/env/env.dart';
import 'package:omi/providers/device_provider.dart';
import 'package:omi/services/services.dart';
import 'package:omi/utils/device.dart';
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

/// A read the server refused must not come back as the answer "there is none".
void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  final loopbackHttp = LoopbackHttpOverridesScope();
  late HttpServer server;
  late int status;
  late Object? body;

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
    server.listen((request) {
      request.response
        ..statusCode = status
        ..headers.contentType = ContentType.json
        ..write(jsonEncode(body))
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

  test('the primary language: a failure is not an account without one', () async {
    (status, body) = (500, {'detail': 'Internal Server Error'});
    await expectLater(getUserPrimaryLanguage(), throwsException);
    (status, body) = (200, {'language': null});
    expect(await getUserPrimaryLanguage(), isNull);
    (status, body) = (200, {'language': 'de'});
    expect(await getUserPrimaryLanguage(), 'de');
  });

  test("What's New: a failure is not an empty list", () async {
    (status, body) = (503, {'detail': 'Service Unavailable'});
    await expectLater(getAppChangelogs(), throwsException);
    (status, body) = (200, const []);
    expect(await getAppChangelogs(), isEmpty);
  });

  test('OpenGlass keeps "nothing newer" apart from a check that failed', () async {
    Future<Map<String, dynamic>> check() async {
      final provider = DeviceProvider();
      addTearDown(provider.dispose);
      final glass =
          BtDevice(id: 'glass', name: 'OMI Glass', type: DeviceType.openglass, rssi: -40, modelNumber: 'OMI Glass');
      await provider.setConnectedDevice(glass);
      provider.setIsConnected(true);
      provider.pairedDevice = provider.pairedDevice!.copyWith(firmwareRevision: '2.3.2');
      await provider.checkFirmwareUpdates();
      expect(provider.havingNewFirmware, isFalse);
      return provider.latestOmiGlassFirmwareDetails;
    }

    (status, body) = (404, {'detail': 'No suitable firmware update found for your device version.'});
    expect(DeviceUtils.isNoNewerFirmware(await check()), isTrue);
    (status, body) = (500, {'detail': 'Internal Server Error'});
    expect(await check(), isEmpty);
    (status, body) = (404, {'detail': 'No releases found for the repository'});
    expect(await check(), isEmpty);
  });
}
