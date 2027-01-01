import 'dart:async';
import 'dart:convert';
import 'dart:io';

import 'package:connectivity_plus_platform_interface/connectivity_plus_platform_interface.dart';
import 'package:device_info_plus_platform_interface/device_info_plus_platform_interface.dart';
import 'package:flutter/cupertino.dart';
import 'package:flutter/material.dart';
import 'package:flutter/foundation.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:omi/backend/http/http_pool_manager.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/env/env.dart';
import 'package:omi/gen/pigeon_communicator.g.dart';
import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/pages/settings/device_diagnostics.dart';
import 'package:omi/providers/device_provider.dart';
import 'package:omi/services/services.dart';
import 'package:omi/services/auth/auth_token_result.dart';
import 'package:omi/services/auth_service.dart';
import 'package:omi/services/devices/connectors/apple_watch_connection.dart';
import 'package:omi/services/devices/connectors/device_connection.dart';
import 'package:omi/services/devices/connectors/omi_connection.dart';
import 'package:omi/services/devices/discovery/device_locator.dart';
import 'package:omi/services/devices/models.dart';
import 'package:omi/services/devices/transports/device_transport.dart';
import 'package:omi/ui/components/omi_icon_button.dart';
import 'package:omi/ui/omi_theme.dart';
import 'package:omi/utils/analytics/analytics_manager.dart';
import 'package:omi/utils/platform/platform_manager.dart';
import 'package:package_info_plus/package_info_plus.dart';
import 'package:path_provider_platform_interface/path_provider_platform_interface.dart';
import 'package:provider/provider.dart';
import 'package:shared_preferences/shared_preferences.dart';

import '../support/recording_analytics.dart';

const _diagnosticsId = 'AA:BB:CC:DD:EE:FF';

BtDevice _omiDevice(String id, String firmware) => BtDevice(
      id: id,
      name: 'Omi fixture',
      type: DeviceType.omi,
      rssi: -65,
      locator: DeviceLocator.bluetooth(deviceId: id),
      firmwareRevision: firmware,
    );

class _FirmwareTransport implements DeviceTransport {
  _FirmwareTransport(this.deviceId, this.loadFirmware);

  @override
  final String deviceId;
  final Future<List<int>> Function() loadFirmware;
  final states = StreamController<DeviceTransportState>.broadcast(sync: true);
  final reads = <(String, String)>[];

  @override
  Stream<DeviceTransportState> get connectionStateStream => states.stream;

  @override
  Future<List<int>> readCharacteristic(String serviceUuid, String characteristicUuid) {
    reads.add((serviceUuid, characteristicUuid));
    return loadFirmware();
  }

  @override
  dynamic noSuchMethod(Invocation invocation) => super.noSuchMethod(invocation);
}

class _OmiDiagnosticsConnection extends OmiDeviceConnection {
  _OmiDiagnosticsConnection(super.device, super.transport);

  // These fixtures start with an existing link. Do not start the unrelated
  // ring custody setup while scripting its physical connection states.
  @override
  void onPhysicalConnectionEstablished() {}

  @override
  void onPhysicalConnectionLost() {}
}

class _NoConnectivityPlatform extends ConnectivityPlatform {
  @override
  Future<List<ConnectivityResult>> checkConnectivity() async => [ConnectivityResult.none];

  @override
  Stream<List<ConnectivityResult>> get onConnectivityChanged => const Stream.empty();
}

/// Widget fake async cannot await real filesystem/worker-isolate operations.
/// Real-file inventory is covered separately; this fixture exercises absence.
class _UnavailableDocuments extends PathProviderPlatform {
  @override
  Future<String?> getApplicationDocumentsPath() async => throw UnsupportedError('fixture documents unavailable');
}

class _TestDeviceInfoPlatform extends DeviceInfoPlatform {
  @override
  Future<BaseDeviceInfo> deviceInfo() async => BaseDeviceInfo(const {
        'model': 'Pixel Test',
        'version': {'sdkInt': 34, 'release': '14', 'incremental': 'test', 'codename': 'REL'},
        'board': 'test',
        'bootloader': 'test',
        'brand': 'test',
        'device': 'test',
        'display': 'test',
        'fingerprint': 'test',
        'hardware': 'test',
        'host': 'test',
        'id': 'test',
        'manufacturer': 'test',
        'product': 'test',
        'tags': 'test',
        'type': 'test',
        'isPhysicalDevice': true,
        'isLowRamDevice': false,
        'freeDiskSize': 1,
        'totalDiskSize': 1,
        'physicalRamSize': 1,
        'availableRamSize': 1,
        'serialNumber': 'test',
      });
}

/// Scripted replies for the support-upload HTTP call. The canned client
/// completes entirely in microtasks, so it works inside the widget-test fake
/// async zone where real sockets cannot be awaited.
class _CannedUpload {
  static int status = 500;
  static String body = '{}';
  static int requests = 0;

  /// Simulates the network failing before any HTTP response exists.
  static bool failOpen = false;
}

class _CannedHttpOverrides extends HttpOverrides {
  @override
  HttpClient createHttpClient(SecurityContext? context) => _CannedHttpClient();
}

class _CannedHttpClient implements HttpClient {
  @override
  Future<HttpClientRequest> openUrl(String method, Uri url) async {
    if (_CannedUpload.failOpen) {
      throw const SocketException('canned network failure');
    }
    return _CannedRequest();
  }

  // Set by HttpPoolManager's constructor.
  @override
  int? maxConnectionsPerHost = 15;

  @override
  Duration idleTimeout = const Duration(seconds: 15);
  @override
  Duration? connectionTimeout;

  @override
  dynamic noSuchMethod(Invocation invocation) =>
      throw UnimplementedError('canned client does not implement ${invocation.memberName}');
}

class _CannedRequest implements HttpClientRequest {
  @override
  HttpHeaders get headers => _CannedHttpHeaders();

  @override
  bool followRedirects = false;

  @override
  int maxRedirects = 5;

  @override
  bool persistentConnection = true;

  @override
  int contentLength = -1;

  @override
  Future<void> addStream(Stream<List<int>> stream) async {
    await stream.drain<void>();
    _CannedUpload.requests++;
  }

  @override
  Future<HttpClientResponse> close() async => _CannedResponse(_CannedUpload.status, _CannedUpload.body);

  @override
  Future<HttpClientResponse> get done => close();

  @override
  void abort([Object? error, StackTrace? stackTrace]) {}

  @override
  dynamic noSuchMethod(Invocation invocation) =>
      throw UnimplementedError('canned request does not implement ${invocation.memberName}');
}

class _CannedResponse extends Stream<List<int>> implements HttpClientResponse {
  _CannedResponse(this.statusCode, this.body);

  @override
  final int statusCode;

  final String body;

  @override
  StreamSubscription<List<int>> listen(
    void Function(List<int> data)? onData, {
    Function? onError,
    void Function()? onDone,
    bool? cancelOnError,
  }) {
    return Stream<List<int>>.fromIterable([utf8.encode(body)])
        .listen(onData, onError: onError, onDone: onDone, cancelOnError: cancelOnError);
  }

  @override
  HttpHeaders get headers => _CannedHttpHeaders();

  @override
  String get reasonPhrase => '';

  @override
  bool get isRedirect => false;

  @override
  List<RedirectInfo> get redirects => const [];

  @override
  bool get persistentConnection => true;

  @override
  int get contentLength => utf8.encode(body).length;

  @override
  dynamic noSuchMethod(Invocation invocation) =>
      throw UnimplementedError('canned response does not implement ${invocation.memberName}');
}

class _CannedHttpHeaders implements HttpHeaders {
  @override
  dynamic noSuchMethod(Invocation invocation) => null;
}

/// Signed-in synthetic principal so authenticated uploads leave the app with a
/// bearer token instead of failing Firebase user lookup on the test host.
class _SyntheticGateway implements AuthTokenGateway {
  @override
  AuthUserSnapshot? get currentUser => const AuthUserSnapshot(uid: 'diag-test-user', email: 'diag@local.test');

  @override
  Future<RefreshedAuthToken?> forceRefresh() async => RefreshedAuthToken(
        token: 'synthetic-bearer',
        expirationTime: DateTime.now().toUtc().add(const Duration(hours: 1)),
      );

  @override
  Future<void> signOut() async {}
}

BleDeviceDiagnostics _diagnostics(int reconnectionCount) {
  final now = DateTime.now().millisecondsSinceEpoch;
  return BleDeviceDiagnostics(
    disconnectHistory: [
      BleDisconnectEvent(
        timestamp: now - 1000,
        reason: 'connection_timeout',
        reasonCode: 8,
        isManual: false,
        eventType: 'disconnect',
        lastRssi: -80,
        connectionDurationMs: 60000,
        appState: 'background',
        timeToReconnectMs: 5000,
        rssiTrend: 'sudden',
      ),
    ],
    reconnectionCount: reconnectionCount,
    connectedAt: now - 60000,
    failToConnectCount: 0,
    nativeBackgroundBytesConsumed: 0,
    nativeBackgroundPacketsConsumed: 0,
  );
}

String _extendedDiagnostics() {
  final now = DateTime.now().millisecondsSinceEpoch;
  return jsonEncode({
    'counters_since': now - 86400 * 1000,
    'disconnect_history_v2': [
      {
        'timestamp': now - 1000,
        'reason': 'connection_timeout',
        'reasonCode': 8,
        'isManual': false,
        'eventType': 'disconnect',
        'lastRssi': -80,
        'lastRssiAgeMs': 400,
        'connectionDurationMs': 60000,
        'appState': 'background',
        'timeToReconnectMs': 5000,
        'rssiTrend': 'sudden',
      },
    ],
  });
}

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  final mockedChannels = <String>{};
  late RecordingAnalytics analytics;
  late PathProviderPlatform previousPaths;

  void mockBleHostApi(String method, Object? reply) {
    final channel = 'dev.flutter.pigeon.omi_pigeon.BleHostApi.$method';
    mockedChannels.add(channel);
    TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger.setMockMessageHandler(
      channel,
      (ByteData? message) async => BleHostApi.pigeonChannelCodec.encodeMessage(<Object?>[reply]),
    );
  }

  void mockBleHostApiError(String method) {
    final channel = 'dev.flutter.pigeon.omi_pigeon.BleHostApi.$method';
    mockedChannels.add(channel);
    TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger.setMockMessageHandler(
      channel,
      (ByteData? message) async => BleHostApi.pigeonChannelCodec.encodeMessage(<Object?>['native_error', 'boom', null]),
    );
  }

  setUpAll(() async {
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
    ConnectivityPlatform.instance = _NoConnectivityPlatform();
    DeviceInfoPlatform.instance = _TestDeviceInfoPlatform();
    PackageInfo.setMockInitialValues(
        appName: 'Omi Test', packageName: 'com.omi.test', version: '1.0.543', buildNumber: '992', buildSignature: '');
    try {
      await ServiceManager.init();
    } catch (_) {
      // Ignore if already initialized by another test.
    }
  });

  setUp(() async {
    previousPaths = PathProviderPlatform.instance;
    PathProviderPlatform.instance = _UnavailableDocuments();
    SharedPreferences.setMockInitialValues({
      'authToken': 'synthetic-bearer',
      'tokenExpirationTime': DateTime.now().add(const Duration(hours: 1)).millisecondsSinceEpoch,
    });
    await SharedPreferencesUtil.init();
    mockBleHostApi('getDeviceDiagnostics', _diagnostics(3));
    mockBleHostApi('getExtendedDeviceDiagnostics', _extendedDiagnostics());
    mockBleHostApi('getBatteryHistory', <Object?>[]);
    mockBleHostApi('startRssiStreaming', null);
    mockBleHostApi('stopRssiStreaming', null);
    _CannedUpload.status = 500;
    _CannedUpload.body = '{}';
    _CannedUpload.requests = 0;
    _CannedUpload.failOpen = false;
    // The upload URL is never dialed: the canned client answers every request.
    Env.overrideApiBaseUrl('http://diagnostics-support.test/');
    // Construct the pooled client under the canned overrides so its IOClient
    // answers from [_CannedUpload] instead of a real socket.
    HttpOverrides.runWithHttpOverrides(() => HttpPoolManager.instance, _CannedHttpOverrides());
    PlatformManager.initializeForLocalHarness();
    AuthService.installLocalHarnessTokenGateway(_SyntheticGateway());
    analytics = RecordingAnalytics();
    AnalyticsManager.configure(analytics.adapter);
    await AnalyticsManager.init();
  });

  tearDown(() async {
    PathProviderPlatform.instance = previousPaths;
    Env.clearApiBaseUrlOverrideForTesting();
    for (final channel in mockedChannels) {
      TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger.setMockMessageHandler(channel, null);
    }
    mockedChannels.clear();
    AnalyticsManager.resetForTesting();
  });

  Future<void> pumpPage(
    WidgetTester tester, {
    BtDevice? paired,
    BtDevice? connected,
    DeviceConnection? Function(String)? lookupConnection,
  }) async {
    final provider = DeviceProvider(diagnosticsConnectionLookup: lookupConnection)
      ..pairedDevice = paired
      ..connectedDevice = connected
      ..isConnected = connected != null;
    addTearDown(provider.dispose);
    await tester.pumpWidget(
      ChangeNotifierProvider.value(
        value: provider,
        child: MaterialApp(
          theme: buildOmiTheme(),
          localizationsDelegates: AppLocalizations.localizationsDelegates,
          supportedLocales: const [Locale('en')],
          home: const DeviceDiagnostics(deviceId: _diagnosticsId),
        ),
      ),
    );
    await tester.pumpAndSettle();
  }

  Future<void> openSupportDialog(WidgetTester tester) async {
    await tester.tap(find.byTooltip('Send to support'));
    await tester.pumpAndSettle();
  }

  Map<String, dynamic> previewBundle(WidgetTester tester) =>
      jsonDecode(tester.widget<SelectableText>(find.byType(SelectableText)).data!) as Map<String, dynamic>;

  testWidgets('report measures the connected target firmware once when requested', (tester) async {
    final target = _omiDevice(_diagnosticsId, '3.0.21');
    final oldPair = _omiDevice('11:22:33:44:55:66', '3.0.19');
    final transport = _FirmwareTransport(target.id, () async => ' 3.0.24\u0000 '.codeUnits);
    addTearDown(transport.states.close);
    final connection = _OmiDiagnosticsConnection(target, transport);
    transport.states.add(DeviceTransportState.connected);

    await pumpPage(tester, paired: oldPair, connected: target, lookupConnection: (_) => connection);
    expect(transport.reads, isEmpty, reason: 'viewing diagnostics does not read firmware');
    await openSupportDialog(tester);

    final bundle = previewBundle(tester);
    expect(bundle['device_id'], target.id);
    expect(bundle['firmware'], '3.0.24');
    expect(bundle['firmware_source'], 'fresh');
    expect(bundle['ring_custody']['device']['firmware'], '3.0.24');
    expect(transport.reads, [(deviceInformationServiceUuid, firmwareRevisionCharacteristicUuid)]);
    expect(target.firmwareRevision, '3.0.21');
    expect(_CannedUpload.requests, 0);
  });

  testWidgets('firmware read timeout falls back to matching cached firmware', (tester) async {
    final target = _omiDevice(_diagnosticsId, ' 3.0.21\u0000 ');
    final paired = _omiDevice(_diagnosticsId, '3.0.19');
    final pending = Completer<List<int>>();
    final transport = _FirmwareTransport(target.id, () => pending.future);
    addTearDown(transport.states.close);
    final connection = _OmiDiagnosticsConnection(target, transport);
    transport.states.add(DeviceTransportState.connected);
    await pumpPage(tester, paired: paired, connected: target, lookupConnection: (_) => connection);

    await tester.tap(find.byTooltip('Send to support'));
    await tester.pump();
    await tester.pump(const Duration(seconds: 2));
    expect(transport.reads, hasLength(1));
    expect(find.byType(SelectableText), findsNothing);
    await tester.pump(const Duration(seconds: 1));
    await tester.pumpAndSettle();

    expect(previewBundle(tester)['firmware'], '3.0.21');
    expect(previewBundle(tester)['firmware_source'], 'cached');
    expect(transport.reads, hasLength(1));
    pending.complete('3.0.24'.codeUnits);
    await tester.pump();
    expect(previewBundle(tester)['firmware'], '3.0.21');
  });

  testWidgets('firmware reply from an earlier connection epoch is discarded', (tester) async {
    final target = _omiDevice(_diagnosticsId, '3.0.21');
    final pending = Completer<List<int>>();
    final transport = _FirmwareTransport(target.id, () => pending.future);
    addTearDown(transport.states.close);
    final connection = _OmiDiagnosticsConnection(target, transport);
    transport.states.add(DeviceTransportState.connected);
    await pumpPage(tester, paired: target, connected: target, lookupConnection: (_) => connection);

    await tester.tap(find.byTooltip('Send to support'));
    await tester.pump();
    expect(transport.reads, hasLength(1));
    transport.states.add(DeviceTransportState.disconnected);
    transport.states.add(DeviceTransportState.connected);
    pending.complete('3.0.24'.codeUnits);
    await tester.pumpAndSettle();

    expect(previewBundle(tester)['firmware'], '3.0.21');
    expect(previewBundle(tester)['firmware_source'], 'cached');
  });

  testWidgets('report never borrows firmware from another connected or paired device', (tester) async {
    final other = _omiDevice('11:22:33:44:55:66', '3.0.24');
    final transport = _FirmwareTransport(other.id, () async => '3.0.24'.codeUnits);
    addTearDown(transport.states.close);
    final connection = _OmiDiagnosticsConnection(other, transport);
    transport.states.add(DeviceTransportState.connected);
    await pumpPage(tester, paired: other, connected: other, lookupConnection: (_) => connection);
    await openSupportDialog(tester);

    final bundle = previewBundle(tester);
    expect(bundle['firmware'], isNull);
    expect(bundle['firmware_source'], 'unavailable');
    expect(transport.reads, isEmpty);
  });

  testWidgets('report leaves an invalid cached or read Omi revision unavailable', (tester) async {
    final target = _omiDevice(_diagnosticsId, 'Unknown');
    final transport = _FirmwareTransport(target.id, () async => '3.0.24.99'.codeUnits);
    addTearDown(transport.states.close);
    final connection = _OmiDiagnosticsConnection(target, transport);
    transport.states.add(DeviceTransportState.connected);
    await pumpPage(tester, paired: target, connected: target, lookupConnection: (_) => connection);
    await openSupportDialog(tester);

    expect(previewBundle(tester)['firmware'], isNull);
    expect(previewBundle(tester)['firmware_source'], 'unavailable');
    expect(transport.reads, hasLength(1));
  });

  testWidgets('other connected devices retain their existing firmware metadata', (tester) async {
    final watch = BtDevice(
      id: _diagnosticsId,
      name: 'Apple Watch fixture',
      type: DeviceType.appleWatch,
      rssi: 0,
      locator: DeviceLocator.watchConnectivity(),
      firmwareRevision: '11.4',
    );
    final transport = _FirmwareTransport(watch.id, () async => []);
    addTearDown(transport.states.close);
    final connection = AppleWatchDeviceConnection(watch, transport);
    transport.states.add(DeviceTransportState.connected);
    await pumpPage(tester, paired: watch, connected: watch, lookupConnection: (_) => connection);
    await openSupportDialog(tester);

    expect(previewBundle(tester)['firmware'], '11.4');
    expect(previewBundle(tester)['firmware_source'], 'cached');
    expect(transport.reads, isEmpty);
  });

  testWidgets('support bundle recent counters exclude expired retained events', (tester) async {
    final now = DateTime.now().millisecondsSinceEpoch;
    const dayMs = 24 * 3600 * 1000;
    final since = now - 14 * dayMs;
    mockBleHostApi(
      'getExtendedDeviceDiagnostics',
      jsonEncode({
        'counters_since': since,
        'disconnect_history_v2': [
          for (final daysAgo in [8, 1]) ...[
            {'timestamp': now - daysAgo * dayMs, 'eventType': 'disconnect', 'timeToReconnectMs': 5000},
            {'timestamp': now - daysAgo * dayMs, 'eventType': 'fail_to_connect', 'timeToReconnectMs': 0},
          ],
        ],
      }),
    );
    await pumpPage(tester);
    await openSupportDialog(tester);

    final json = tester.widget<SelectableText>(find.byType(SelectableText)).data!;
    final bundle = jsonDecode(json) as Map<String, dynamic>;
    expect(bundle['ring_custody']['local_recording_inventory']['read_result'], 'unavailable');
    expect(bundle['reconnection_count_window'], 1);
    expect(bundle['fail_to_connect_count_window'], 1);
    expect(bundle['reconnection_count'], 3);
    expect(bundle['counters_since'], {'reconnection_count': since, 'fail_to_connect_count': since});
    final retainedHistory = (bundle['disconnect_history'] as List).cast<Map<String, dynamic>>();
    expect(retainedHistory, hasLength(4));
    expect(retainedHistory.map((event) => event['ts']), [now - 8 * dayMs, now - 8 * dayMs, now - dayMs, now - dayMs]);
    expect(retainedHistory.map((event) => event['event_type']),
        ['disconnect', 'fail_to_connect', 'disconnect', 'fail_to_connect']);
    expect(_CannedUpload.requests, 0);
    await tester.tap(find.text('Cancel'));
    await tester.pumpAndSettle();
  });

  testWidgets('support bundle says the transcription mode and why automatic upload is off', (tester) async {
    Future<Map<String, dynamic>> bundleWith(Map<String, Object> prefs) async {
      SharedPreferences.setMockInitialValues({
        'authToken': 'synthetic-bearer',
        'tokenExpirationTime': DateTime.now().add(const Duration(hours: 1)).millisecondsSinceEpoch,
        ...prefs,
      });
      await SharedPreferencesUtil.init();
      await pumpPage(tester);
      await openSupportDialog(tester);
      final json = tester.widget<SelectableText>(find.byType(SelectableText)).data!;
      await tester.tap(find.text('Cancel'));
      await tester.pumpAndSettle();
      await tester.pumpWidget(const SizedBox.shrink());
      expect(json, isNot(contains('deepgram')), reason: 'no provider name');
      expect(json, isNot(contains('synthetic-key')), reason: 'no key');
      return jsonDecode(json) as Map<String, dynamic>;
    }

    final omi = await bundleWith(const {});
    expect(omi['transcription_mode'], 'omi');
    expect(omi['automatic_upload'], {'enabled': true, 'off_reason': null});

    final custom = await bundleWith({
      'customSttConfig': jsonEncode({'provider': 'deepgramLive', 'api_key': 'synthetic-key'}),
    });
    expect(custom['transcription_mode'], 'custom_provider');
    expect(custom['automatic_upload'], {'enabled': false, 'off_reason': 'custom_transcription_provider'});

    final switchedOff = await bundleWith(const {'autoSyncOfflineRecordings': false});
    expect(switchedOff['transcription_mode'], 'omi');
    expect(switchedOff['automatic_upload'], {'enabled': false, 'off_reason': 'auto_sync_off'});
    expect(_CannedUpload.requests, 0);
  });

  testWidgets('support bundle preserves an unknown anchor while counting unrecovered drops', (tester) async {
    final now = DateTime.now().millisecondsSinceEpoch;
    mockBleHostApi(
      'getExtendedDeviceDiagnostics',
      jsonEncode({
        'disconnect_history_v2': [
          {'timestamp': now - 1000, 'eventType': 'disconnect', 'timeToReconnectMs': 0},
        ],
      }),
    );
    await pumpPage(tester);
    await openSupportDialog(tester);

    final bundle = jsonDecode(tester.widget<SelectableText>(find.byType(SelectableText)).data!) as Map<String, dynamic>;
    expect(bundle['counters_since'], {'reconnection_count': null, 'fail_to_connect_count': null});
    expect(bundle['reconnection_count_window'], 1);
    expect(bundle['reconnection_count'], 3);
    expect(_CannedUpload.requests, 0);
    await tester.tap(find.text('Cancel'));
    await tester.pumpAndSettle();
  });

  testWidgets('cancelling the review dialog tracks dialog_cancelled', (tester) async {
    await pumpPage(tester);
    await openSupportDialog(tester);
    expect(find.textContaining('"schema_version"'), findsOneWidget);

    await tester.tap(find.text('Cancel'));
    await tester.pumpAndSettle();
    await AnalyticsManager.flushPending(force: true);

    analytics.expectSingle('Diagnostics Send Failed', {
      'failure_stage': 'dialog_cancelled',
      'status_code': 0,
      'schema_version': 3,
      'disconnect_count': 1,
    });
    expect(analytics.propertiesOf('Diagnostics Send Failed').single['bundle_bytes'] as int, greaterThan(0));
    expect(analytics.names, isNot(contains('Diagnostics Sent')));
    expect(_CannedUpload.requests, 0);
  });

  testWidgets('a non-201 upload response tracks upload with the status code', (tester) async {
    _CannedUpload.status = 503;
    await pumpPage(tester);
    await openSupportDialog(tester);

    await tester.tap(find.text('Send'));
    await tester.pumpAndSettle();
    await AnalyticsManager.flushPending(force: true);

    // The pooled client retries server errors once; both attempts hit the wire.
    expect(_CannedUpload.requests, greaterThan(0));
    analytics.expectSingle('Diagnostics Send Failed', {
      'failure_stage': 'upload',
      'status_code': 503,
      'schema_version': 3,
      'disconnect_count': 1,
    });
    expect(analytics.propertiesOf('Diagnostics Send Failed').single['bundle_bytes'] as int, greaterThan(0));
  });

  testWidgets('a 201 response with an unparseable body tracks ticket_parse', (tester) async {
    _CannedUpload.status = 201;
    _CannedUpload.body = '{"unexpected": true}';
    await pumpPage(tester);
    await openSupportDialog(tester);

    await tester.tap(find.text('Send'));
    await tester.pumpAndSettle();
    await AnalyticsManager.flushPending(force: true);

    // The HTTP call itself succeeded with 201; ticket parsing is not an HTTP
    // failure, so the event carries the non-HTTP sentinel instead of 201.
    analytics.expectSingle('Diagnostics Send Failed', {
      'failure_stage': 'ticket_parse',
      'status_code': 0,
      'schema_version': 3,
      'disconnect_count': 1,
    });
  });

  testWidgets('a network exception during the upload tracks upload with status code 0 exactly once', (tester) async {
    _CannedUpload.failOpen = true;
    await pumpPage(tester);
    await openSupportDialog(tester);

    await tester.tap(find.text('Send'));
    await tester.pumpAndSettle();
    await AnalyticsManager.flushPending(force: true);

    // The transport throws before any HTTP response exists; the send reports
    // the non-HTTP sentinel through the single failure choke point.
    expect(_CannedUpload.requests, 0);
    analytics.expectSingle('Diagnostics Send Failed', {
      'failure_stage': 'upload',
      'status_code': 0,
      'schema_version': 3,
      'disconnect_count': 1,
    });
    expect(analytics.propertiesOf('Diagnostics Send Failed').single['bundle_bytes'] as int, greaterThan(0));
    expect(analytics.names, isNot(contains('Diagnostics Sent')));
  });

  testWidgets('a successful send tracks Diagnostics Sent and shows the ticket', (tester) async {
    _CannedUpload.status = 201;
    _CannedUpload.body = '{"ticket": "OMI-TKT-42"}';
    await pumpPage(tester);
    await openSupportDialog(tester);

    await tester.tap(find.text('Send'));
    await tester.pumpAndSettle();
    await AnalyticsManager.flushPending(force: true);

    expect(find.text('OMI-TKT-42'), findsOneWidget);
    analytics.expectSingle('Diagnostics Sent', {
      'schema_version': 3,
      'disconnect_count': 1,
    });
    expect(analytics.propertiesOf('Diagnostics Sent').single['bundle_bytes'] as int, greaterThan(0));
    expect(analytics.names, isNot(contains('Diagnostics Send Failed')));
  });

  testWidgets('Send to support is busy from the tap and a silent device read times out into the failure path',
      (tester) async {
    await pumpPage(tester);
    var reads = 0;
    const channel = 'dev.flutter.pigeon.omi_pigeon.BleHostApi.getDeviceDiagnostics';
    mockedChannels.add(channel);
    TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger.setMockMessageHandler(channel, (_) {
      reads++;
      return Completer<ByteData?>().future; // the BLE stack never answers
    });
    OmiIconButton sendButton() => tester.widget<OmiIconButton>(
        find.ancestor(of: find.byIcon(Icons.support_agent), matching: find.byType(OmiIconButton)));

    await tester.tap(find.byTooltip('Send to support'));
    await tester.pump();
    expect(sendButton().onPressed, isNull, reason: 'disabled while the bundle is built');
    await tester.tap(find.byTooltip('Send to support'), warnIfMissed: false);
    await tester.pump(const Duration(seconds: 5));
    expect(reads, 1, reason: 'a second tap does not start a second build');
    expect(find.textContaining('"schema_version"'), findsNothing);

    await tester.pump(const Duration(seconds: 6));
    await tester.pumpAndSettle();
    await AnalyticsManager.flushPending(force: true);
    analytics.expectSingle('Diagnostics Send Failed', {'failure_stage': 'build_bundle', 'status_code': 0});
    expect(sendButton().onPressed, isNotNull, reason: 'usable again after the failure');
    expect(_CannedUpload.requests, 0);
  });

  testWidgets('the review dialog lays out in the iOS alert', (tester) async {
    debugDefaultTargetPlatformOverride = TargetPlatform.iOS;
    try {
      await pumpPage(tester);
      await openSupportDialog(tester);
      expect(tester.takeException(), isNull);
      expect(find.byType(CupertinoAlertDialog), findsOneWidget);
      expect(find.textContaining('"schema_version"'), findsOneWidget);
      expect(tester.getSize(find.byType(SelectableText)).width, lessThanOrEqualTo(270));
      await tester.tap(find.text('Cancel'));
      await tester.pumpAndSettle();
    } finally {
      debugDefaultTargetPlatformOverride = null;
    }
  });

  testWidgets('a bundle build failure tracks build_bundle without bundle metrics', (tester) async {
    await pumpPage(tester);
    mockBleHostApiError('getDeviceDiagnostics');
    await openSupportDialog(tester);

    // The review dialog never opens when the bundle cannot be built.
    expect(find.textContaining('"schema_version"'), findsNothing);
    await tester.pumpAndSettle();
    await AnalyticsManager.flushPending(force: true);

    analytics.expectSingle('Diagnostics Send Failed', {
      'failure_stage': 'build_bundle',
      'status_code': 0,
      'bundle_bytes': 0,
      'disconnect_count': 0,
    });
    // No bundle exists. The invalid emitter version is omitted on this
    // track-only adapter path; wire delivery supplies schema 1.
    expect(analytics.propertiesOf('Diagnostics Send Failed').single, isNot(contains('schema_version')));
    expect(_CannedUpload.requests, 0);
  });
}
