import 'dart:async';
import 'dart:io';
import 'dart:ui' as ui;

import 'package:flutter/foundation.dart';
import 'package:flutter/material.dart';
import 'package:flutter/rendering.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/env/env.dart';
import 'package:omi/gen/pigeon_communicator.g.dart';
import 'package:omi/l10n/app_localizations_en.dart';
import 'package:omi/pages/onboarding/device_gate/device_gate.dart';
import 'package:omi/pages/onboarding/find_device/pairing_failure_card.dart';
import 'package:omi/providers/onboarding_provider.dart';
import 'package:omi/services/bridges/ble_bridge.dart';
import 'package:omi/services/devices/bluetooth_readiness.dart';
import 'package:omi/services/devices/discovery/native_bluetooth_discoverer.dart';
import 'package:omi/services/devices/models.dart' show omiServiceUuid;
import 'package:omi/services/devices/pairing_failure.dart';
import 'package:omi/services/services.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/analytics/analytics_adapter.dart';
import 'package:omi/utils/analytics/analytics_manager.dart';
import 'package:omi/utils/analytics/registry/events.g.dart';
import 'package:omi/widgets/bluetooth_guidance_listener.dart';
import 'package:package_info_plus/package_info_plus.dart';
import 'package:permission_handler/permission_handler.dart';
import 'package:shared_preferences/shared_preferences.dart';

import '../../integration_test/visual_audit/fakes.dart' show AuditDeviceProvider;
import '../helpers/render_shells.dart';
import '../widgets/onboarding_polish_test.dart' as polish;

typedef Reason = DeviceConnectFailureShownFailureReason;

class DiscoveryDeviceProvider extends AuditDeviceProvider {
  DiscoveryDeviceProvider({super.device, super.connected, super.battery});

  bool? chargingNow;
  BtDevice? resolvedDevice;
  int? liveBattery;

  @override
  BtDevice? get capabilityNormalizedDevice => resolvedDevice ?? super.capabilityNormalizedDevice;

  @override
  int get batteryLevel => liveBattery ?? super.batteryLevel;

  @override
  bool get isCharging => chargingNow ?? false;

  @override
  bool? get observedChargingStatus => chargingNow;

  void updateCharging(bool value) {
    chargingNow = value;
    notifyListeners();
  }

  void resolveGlass(BtDevice discovered) {
    resolvedDevice = discovered.copyWith(type: DeviceType.openglass);
    notifyListeners();
  }

  void updateBattery(int level) {
    liveBattery = level;
    notifyListeners();
  }

  @override
  void stopDiscoveryScanning() {}
}

/// Searches the way the real discovery does: the shared readiness check comes first, and it raises
/// the global "Permissions Required" prompt while Bluetooth is not allowed.
class SearchingDeviceProvider extends DiscoveryDeviceProvider {
  final sources = <String>[];

  @override
  Future<void> initiateConnection(String source, {bool boundDeviceOnly = false}) async {
    sources.add(source);
    await BluetoothReadiness.instance.ensureReady(BluetoothUse.discovery);
  }
}

/// A location answer also reaches the analytics tools, which look up their keys here.
class _NoKeys implements EnvFields {
  @override
  dynamic noSuchMethod(Invocation invocation) => null;
}

class RecordingAdapter implements AnalyticsAdapter {
  final names = <String>[];
  final props = <String, Map<String, Object>>{};
  @override
  bool isInitialized = false;
  @override
  Future<void> init() async => isInitialized = true;
  @override
  void track({required String eventName, Map<String, Object>? properties}) {
    names.add(eventName);
    props[eventName] = properties ?? const {};
  }

  @override
  dynamic noSuchMethod(Invocation invocation) => null;
}

void main() {
  final binding = TestWidgetsFlutterBinding.ensureInitialized();
  const bluetoothChannel = BasicMessageChannel<Object?>(
    'dev.flutter.pigeon.omi_pigeon.BleHostApi.getBluetoothState',
    BleHostApi.pigeonChannelCodec,
  );
  const connectivity = MethodChannel('dev.fluttercommunity.plus/connectivity');
  const connectivityEvents = MethodChannel('dev.fluttercommunity.plus/connectivity_status');
  late RecordingAdapter adapter;
  late OnboardingProvider provider;

  setUpAll(() async {
    Env.init(_NoKeys());
    // No internet probes: the production service singleton sees an offline
    // platform, while the device-provider seam below handles discovery inertly.
    binding.defaultBinaryMessenger.setMockMethodCallHandler(connectivity, (_) async => ['none']);
    binding.defaultBinaryMessenger.setMockMethodCallHandler(connectivityEvents, (_) async => null);
    await ServiceManager.init();
  });
  tearDownAll(() {
    binding.defaultBinaryMessenger.setMockMethodCallHandler(connectivity, null);
    binding.defaultBinaryMessenger.setMockMethodCallHandler(connectivityEvents, null);
  });
  setUp(() async {
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
    AnalyticsManager.resetForTesting();
    PackageInfo.setMockInitialValues(
        appName: 'Omi Test', packageName: 'com.omi.test', version: '1', buildNumber: '1', buildSignature: '');
    adapter = RecordingAdapter();
    AnalyticsManager.configure(adapter);
    await AnalyticsManager.init();
    binding.defaultBinaryMessenger.setMockDecodedMessageHandler<Object?>(bluetoothChannel, (_) async => ['on']);
    provider = OnboardingProvider()
      ..hasBluetoothPermission = true
      ..deviceProvider = DiscoveryDeviceProvider();
  });
  tearDown(() {
    provider.dispose();
    AnalyticsManager.resetForTesting();
    binding.defaultBinaryMessenger.setMockDecodedMessageHandler<Object?>(bluetoothChannel, null);
  });

  Future<void> pumpConnect(WidgetTester tester, {TargetPlatform platform = TargetPlatform.iOS, Key? boundary}) async {
    tester.view.physicalSize = const Size(1179, 2556);
    tester.view.devicePixelRatio = 3;
    addTearDown(tester.view.resetPhysicalSize);
    addTearDown(tester.view.resetDevicePixelRatio);
    final child = polish.host(polish.connect(provider), platform: platform);
    await tester.pumpWidget(boundary == null ? child : RepaintBoundary(key: boundary, child: child));
    // FindDevicesPage's post-frame callback invokes the real scanDevices.
    await tester.pump();
    await tester.pump();
  }

  Future<void> allow(WidgetTester tester) async {
    final button = find.byKey(const Key('omi_permission_allow'));
    await tester.ensureVisible(button);
    await tester.tap(button);
    await tester.pump();
    await tester.pump();
  }

  test('only a retry the person asked for clears a stale-bond block', () async {
    final service = ServiceManager.instance().device;
    addTearDown(service.clearStaleBondRecoveryRequirement);
    service.requireStaleBondRecovery();

    await provider.scanDevices(onShowDialog: () {});
    expect(service.staleBondRecoveryRequired, isTrue);

    await provider.scanDevices(onShowDialog: () {}, userRetry: true);
    expect(service.staleBondRecoveryRequired, isFalse);
    provider.cancelActiveScan();

    service.requireStaleBondRecovery();
    await provider.handleTap(
        device: BtDevice(id: 'AA:00:00:00:00:09', name: 'Omi', type: DeviceType.omi, rssi: -50),
        isFromOnboarding: false);
    expect(service.staleBondRecoveryRequired, isFalse);
  });

  test('a failed Android version read is read again', () async {
    const permissions = MethodChannel('flutter.baseflow.com/permissions/methods');
    binding.defaultBinaryMessenger.setMockMethodCallHandler(permissions, (_) async => 0);
    addTearDown(() => binding.defaultBinaryMessenger.setMockMethodCallHandler(permissions, null));
    var reads = 0;
    final retried = OnboardingProvider(debugReadAndroidSdk: () async {
      if (reads++ == 0) throw PlatformException(code: 'transient');
      return 30;
    });
    addTearDown(retried.dispose);
    await pumpEventQueue();

    await retried.scanDevices(onShowDialog: () {});
    expect(reads, 2);
    expect(retried.pairingPermissionPrompt, PairingPermission.location);
    retried.cancelActiveScan();
  });

  testWidgets('Connect and Scan Again discover a replacement without forgetting the saved pendant', (tester) async {
    final saved = BtDevice(id: 'AA:00:00:00:00:01', name: 'Omi', type: DeviceType.omi, rssi: -50);
    await SharedPreferencesUtil().btDeviceSet(saved);
    provider
      ..isConnected = true
      ..deviceId = saved.id
      ..deviceName = saved.name;
    final devices = ServiceManager.instance().device..start();
    const scan = BasicMessageChannel<Object?>(
      'dev.flutter.pigeon.omi_pigeon.BleHostApi.startScan',
      BleHostApi.pigeonChannelCodec,
    );
    const stop = BasicMessageChannel<Object?>(
      'dev.flutter.pigeon.omi_pigeon.BleHostApi.stopScan',
      BleHostApi.pigeonChannelCodec,
    );
    for (final method in ['isWatchSessionSupported', 'isWatchPaired', 'isWatchReachable']) {
      final channel = BasicMessageChannel<Object?>(
        'dev.flutter.pigeon.omi_pigeon.WatchRecorderHostAPI.$method',
        WatchRecorderHostAPI.pigeonChannelCodec,
      );
      binding.defaultBinaryMessenger.setMockDecodedMessageHandler<Object?>(channel, (_) async => [false]);
      addTearDown(() => binding.defaultBinaryMessenger.setMockDecodedMessageHandler<Object?>(channel, null));
    }
    var requests = 0;
    binding.defaultBinaryMessenger.setMockDecodedMessageHandler<Object?>(scan, (_) async {
      requests++;
      if (requests == 2) {
        for (final id in ['BB:00:00:00:00:02', 'CC:00:00:00:00:03']) {
          BleBridge.instance.onPeripheralDiscovered(
            BlePeripheral(uuid: id, name: 'Omi', rssi: -40, serviceUuids: [omiServiceUuid]),
          );
        }
      }
      return [null];
    });
    binding.defaultBinaryMessenger.setMockDecodedMessageHandler<Object?>(stop, (_) async => [null]);
    addTearDown(() {
      binding.defaultBinaryMessenger.setMockDecodedMessageHandler<Object?>(scan, null);
      binding.defaultBinaryMessenger.setMockDecodedMessageHandler<Object?>(stop, null);
    });
    addTearDown(devices.stop);
    await pumpConnect(tester, platform: TargetPlatform.android);
    await tester.pump(const Duration(seconds: 12));
    expect(requests, 1);
    await tester.ensureVisible(find.text('Scan Again'));
    await tester.pump(const Duration(milliseconds: 400));
    await tester.tap(find.text('Scan Again'));
    await tester.pump(const Duration(milliseconds: 200));
    await tester.pump();
    await tester.pump(const Duration(seconds: 6));
    await tester.pump();
    expect(requests, 2);
    expect(find.text('Omi (BB0000)'), findsOneWidget);
    expect(find.text('Omi (CC0000)'), findsOneWidget);
    expect(provider.visibleDeviceList.map((d) => d.id), unorderedEquals(['BB:00:00:00:00:02', 'CC:00:00:00:00:03']));
    expect(SharedPreferencesUtil().btDevice.id, saved.id);
    expect(devices.connections, isEmpty);
  });

  testWidgets('Omi pairing shows one live status and skips the stale percentage', (tester) async {
    final device = BtDevice(id: 'omi-first-charge', name: 'Omi', type: DeviceType.omi, rssi: -50);
    final live = DiscoveryDeviceProvider(device: device, connected: true, battery: 3);
    addTearDown(live.dispose);
    final render = Platform.environment['FIRST_CHARGE_RENDER'] == '1';
    if (render) await tester.runAsync(loadFonts);
    tester.view.physicalSize = const Size(1179, 2556);
    tester.view.devicePixelRatio = 3;
    addTearDown(tester.view.resetPhysicalSize);
    addTearDown(tester.view.resetDevicePixelRatio);
    const boundary = Key('first-charge-render');
    await tester.pumpWidget(RepaintBoundary(
      key: boundary,
      child: polish.host(polish.connect(provider, device: live)),
    ));
    await tester.pump();
    await tester.pump();
    provider
      ..isConnected = true
      ..deviceId = device.id
      ..deviceName = device.name
      ..deviceType = device.type
      ..batteryPercentage = 3
      ..setLoading(false);
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 500));
    final l10n = AppLocalizationsEn();
    Future<void> capture(String filename) async {
      if (!render) return;
      await tester.runAsync(() async {
        for (final element in find.byType(Image).evaluate()) {
          await precacheImage((element.widget as Image).image, element);
        }
      });
      await tester.pump();
      await tester.runAsync(() async {
        final target = tester.renderObject<RenderRepaintBoundary>(find.byKey(boundary));
        final image = await target.toImage(pixelRatio: 3);
        final png = await image.toByteData(format: ui.ImageByteFormat.png);
        image.dispose();
        File('../.agent-artifacts/ui-evidence/first-charge-mobile/$filename')
          ..createSync(recursive: true)
          ..writeAsBytesSync(png!.buffer.asUint8List());
      });
    }

    expect(find.text(l10n.connected), findsOneWidget);
    expect(find.text(l10n.deviceReadyToUse), findsNothing);
    live.updateCharging(true);
    await tester.pump();
    expect(find.text(l10n.charging), findsOneWidget);
    expect(find.text(l10n.pairingSuccessful), findsNothing);
    expect(find.text('3%'), findsNothing);
    await capture('001-mobile-ios-pairing-charging.png');
    live.updateCharging(false);
    await tester.pump();
    expect(find.text(l10n.deviceReadyToUse), findsOneWidget);
    expect(find.text(l10n.charging), findsNothing);
    expect(find.text('3%'), findsNothing);
    await capture('002-mobile-ios-pairing-ready.png');
    await tester.pumpWidget(const SizedBox());
  });

  testWidgets('OmiGlass advertised as Omi keeps its battery level after pairing', (tester) async {
    final device = BtDevice(id: 'glass-discovery', name: 'OmiGlass', type: DeviceType.omi, rssi: -50);
    final live = DiscoveryDeviceProvider(device: device, connected: true, battery: 72);
    addTearDown(live.dispose);
    await tester.pumpWidget(polish.host(polish.connect(provider, device: live)));
    await tester.pump();
    await tester.pump();
    provider
      ..isConnected = true
      ..deviceId = device.id
      ..deviceName = device.name
      ..deviceType = device.type
      ..batteryPercentage = live.batteryLevel
      ..setLoading(false);
    await tester.pump();
    final l10n = AppLocalizationsEn();
    expect(find.text(l10n.pairingSuccessful), findsOneWidget);
    expect(find.text('72%'), findsOneWidget);
    expect(find.text(l10n.deviceReadyToUse), findsNothing);
    await tester.pumpWidget(const SizedBox());
  });

  testWidgets('late Glass capability switches pairing to the live battery without changing the discovered type',
      (tester) async {
    final device = BtDevice(id: 'glass-capability', name: 'Omi', type: DeviceType.omi, rssi: -50);
    final live = DiscoveryDeviceProvider(device: device, connected: true);
    addTearDown(live.dispose);
    await tester.pumpWidget(polish.host(polish.connect(provider, device: live)));
    await tester.pump();
    provider
      ..isConnected = true
      ..deviceId = device.id
      ..deviceName = device.name
      ..deviceType = device.type
      ..batteryPercentage = 3
      ..setLoading(false);
    await tester.pump();
    final l10n = AppLocalizationsEn();
    expect(find.text(l10n.connected), findsOneWidget);
    expect(find.text('3%'), findsNothing);

    live.resolveGlass(device);
    await tester.pump();
    expect(find.text(l10n.pairingSuccessful), findsOneWidget);
    expect(find.text('3%'), findsNothing);
    live.updateBattery(72);
    await tester.pump();
    expect(find.text('72%'), findsOneWidget);
    expect(provider.deviceType, DeviceType.omi);
    await tester.pumpWidget(const SizedBox());
  });

  testWidgets('a skipped Android scan retries once and retains manual help without counting an empty scan',
      (tester) async {
    final discovery = SearchingDeviceProvider();
    provider.deviceProvider = discovery;
    await pumpConnect(tester);
    expect(provider.enableInstructions, isFalse);
    await tester.pump(const Duration(seconds: deviceScanEmptyAfterSeconds));
    await tester.pump();
    expect(provider.enableInstructions, isTrue);
    expect(provider.pairingFailureReason, isNull);
    final l10n = AppLocalizationsEn();
    expect(find.text(l10n.findDeviceNoneTitle), findsOneWidget);
    expect(find.text(l10n.findDeviceNoneMessage), findsOneWidget);
    expect(find.byKey(const Key('find_devices_contact_support')), findsOneWidget);
    expect(find.byKey(const Key('find_devices_scan_again')), findsOneWidget);
    expect(find.byType(PairingFailureCard), findsNothing);
    await AnalyticsManager.flushPending(force: true);
    expect(discovery.sources, ['Onboarding', 'Onboarding']);
    expect(adapter.names, isNot(contains('Device Scan Empty')));
    // No BLE scan started in the window, so the diagnosis must say so rather than reuse an old count.
    expect(adapter.props['Device Scan Empty Diagnosis'], containsPair('scan_outcome', 'not_started'));
    expect(adapter.props['Device Scan Empty Diagnosis'], containsPair('peripherals_seen', 0));
    expect(adapter.names, isNot(contains('Device Connect Failure Shown')));
    provider.onDevices([BtDevice(id: 'omi-appeared', name: 'Omi Appeared', type: DeviceType.omi, rssi: -50)]);
    await tester.pump();
    expect(find.text(l10n.findDeviceNoneTitle), findsNothing);
    expect(find.text('Omi Appeared'), findsOneWidget);
    await tester.pumpWidget(const SizedBox());
  });

  group('Android discovery', () {
    const scan = BasicMessageChannel<Object?>(
      'dev.flutter.pigeon.omi_pigeon.BleHostApi.startScan',
      BleHostApi.pigeonChannelCodec,
    );
    const stop = BasicMessageChannel<Object?>(
      'dev.flutter.pigeon.omi_pigeon.BleHostApi.stopScan',
      BleHostApi.pigeonChannelCodec,
    );
    setUp(() {
      binding.defaultBinaryMessenger.setMockDecodedMessageHandler<Object?>(stop, (_) async => [null]);
      binding.defaultBinaryMessenger.setMockDecodedMessageHandler<Object?>(scan, (_) async => [null]);
    });
    tearDown(() {
      binding.defaultBinaryMessenger.setMockDecodedMessageHandler<Object?>(stop, null);
      binding.defaultBinaryMessenger.setMockDecodedMessageHandler<Object?>(scan, null);
    });

    testWidgets('empty countdown starts on native acknowledgement and keeps the completed advertiser count',
        (tester) async {
      final accepted = Completer<List<Object?>>();
      binding.defaultBinaryMessenger.setMockDecodedMessageHandler<Object?>(scan, (_) => accepted.future);
      await provider.scanDevices(onShowDialog: () {});
      final result = NativeBluetoothDiscoverer().discover();
      await tester.pump(const Duration(seconds: 4));
      accepted.complete([null]);
      await tester.pump();
      BleBridge.instance.onPeripheralDiscovered(BlePeripheral(uuid: 'other', name: 'TV', rssi: -50, serviceUuids: []));
      await tester.pump(const Duration(seconds: 6));
      expect((await result).devices, isEmpty);
      expect(provider.enableInstructions, isFalse);
      final next = NativeBluetoothDiscoverer().discover();
      await tester.pump();
      await tester.pump(const Duration(seconds: 4));
      expect(provider.enableInstructions, isTrue);
      await AnalyticsManager.flushPending(force: true);
      expect(adapter.names.where((name) => name == 'Device Scan Empty'), hasLength(1));
      expect(adapter.props['Device Scan Empty Diagnosis'],
          allOf(containsPair('scan_outcome', 'completed'), containsPair('peripherals_seen', 1)));
      await tester.pump(const Duration(seconds: 1));
      await next;
    });

    testWidgets('onScanFailed immediately exposes manual help and never counts an empty scan', (tester) async {
      await provider.scanDevices(onShowDialog: () {});
      final failure = expectLater(NativeBluetoothDiscoverer().discover(), throwsA(isA<PlatformException>()));
      await tester.pump();
      BleBridge.instance.onScanFailed(2);
      await tester.pump();
      await failure;
      expect(provider.enableInstructions, isTrue);
      await tester.pump(const Duration(seconds: 12));
      await AnalyticsManager.flushPending(force: true);
      expect(adapter.names, isNot(contains('Device Scan Empty')));
      expect(adapter.names.where((name) => name == 'Device Scan Empty Diagnosis'), hasLength(1));
      expect(adapter.props['Device Scan Empty Diagnosis'], containsPair('scan_outcome', 'scan_failed'));
    });

    testWidgets('a deferred start gets a full scan window after its one foreground retry', (tester) async {
      final discovery = SearchingDeviceProvider();
      provider.deviceProvider = discovery;
      await provider.scanDevices(onShowDialog: () {});
      await tester.pump(const Duration(seconds: 2));
      expect(discovery.sources, ['Onboarding', 'Onboarding']);
      final result = NativeBluetoothDiscoverer().discover();
      await tester.pump();
      await tester.pump(const Duration(seconds: 8));
      expect((await result).devices, isEmpty);
      expect(provider.enableInstructions, isFalse);
      await tester.pump(const Duration(seconds: 2));
      await AnalyticsManager.flushPending(force: true);
      expect(provider.enableInstructions, isTrue);
      expect(adapter.props['Device Scan Empty Diagnosis'],
          allOf(containsPair('scan_outcome', 'completed'), containsPair('peripherals_seen', 0)));
      expect(discovery.sources, hasLength(2));
    });

    testWidgets('the retry never starts discovery in the background', (tester) async {
      final discovery = SearchingDeviceProvider();
      provider.deviceProvider = discovery;
      await provider.scanDevices(onShowDialog: () {});
      tester.binding.handleAppLifecycleStateChanged(AppLifecycleState.inactive);
      await tester.pump(const Duration(seconds: 3));
      tester.binding.handleAppLifecycleStateChanged(AppLifecycleState.resumed);
      expect(discovery.sources, ['Onboarding']);
      provider.cancelActiveScan();
    });

    testWidgets('leaving the picker cancels the deferred retry and help', (tester) async {
      final discovery = SearchingDeviceProvider();
      provider.deviceProvider = discovery;
      await provider.scanDevices(onShowDialog: () {});
      provider.cancelActiveScan();
      await tester.pump(const Duration(seconds: 12));
      expect(discovery.sources, ['Onboarding']);
      expect(provider.enableInstructions, isFalse);
    });
  });

  testWidgets('onDevices removes reachability card when a discovered device becomes visible', (tester) async {
    await pumpConnect(tester);
    provider.pairingFailureReason = Reason.notFoundOrDropped;
    provider.notifyListeners();
    await tester.pump();
    await AnalyticsManager.flushPending(force: true);
    expect(find.byType(PairingFailureCard), findsOneWidget);
    expect(adapter.names.where((name) => name == 'Device Connect Failure Shown'), hasLength(1));
    provider.onDevices([BtDevice(id: 'omi-late', name: 'Late Omi', type: DeviceType.omi, rssi: -50)]);
    await tester.pump();
    expect(provider.pairingFailureReason, isNull);
    expect(find.byType(PairingFailureCard), findsNothing);
    expect(find.text('Late Omi'), findsOneWidget);
    await tester.pump(const Duration(seconds: deviceScanEmptyAfterSeconds));
    await AnalyticsManager.flushPending(force: true);
    expect(adapter.names.where((name) => name == 'Device Connect Failure Shown'), hasLength(1));
    await tester.pumpWidget(const SizedBox());
  });

  // #17851: a blocked search returned before the delayed help was armed, so once the blocked card was
  // dismissed the page sat on "Searching for devices" with no scan running and no route to support.
  Future<void> expectDelayedHelpAfterBlockedScan(WidgetTester tester, Reason reason) async {
    await pumpConnect(tester);
    expect(provider.pairingFailureReason, reason);
    expect(find.byType(PairingFailureCard), findsOneWidget);
    await tester.pump(const Duration(seconds: deviceScanEmptyAfterSeconds));
    await tester.pump();
    expect(provider.enableInstructions, isTrue);
    await tester.ensureVisible(find.byKey(const Key('pairing_failure_dismiss')));
    await tester.tap(find.byKey(const Key('pairing_failure_dismiss')));
    await tester.pump();
    final l10n = AppLocalizationsEn();
    expect(find.text(l10n.searchingForDevices), findsNothing);
    expect(find.text(l10n.findDeviceNoneTitle), findsOneWidget);
    expect(find.byKey(const Key('find_devices_scan_again')), findsOneWidget);
    expect(find.byKey(const Key('find_devices_contact_support')), findsOneWidget);
    await AnalyticsManager.flushPending(force: true);
    expect(adapter.names, contains('Device Pairing Blocked'));
    // Discovery never ran, so the funnel must not also count it as an empty scan.
    expect(adapter.names, isNot(contains('Device Scan Empty')));
    await tester.pumpWidget(const SizedBox());
  }

  testWidgets('Bluetooth off still arms the delayed help', (tester) async {
    binding.defaultBinaryMessenger.setMockDecodedMessageHandler<Object?>(bluetoothChannel, (_) async => ['off']);
    await expectDelayedHelpAfterBlockedScan(tester, Reason.bluetoothOff);
  });

  testWidgets('denied Bluetooth permission still arms the delayed help', (tester) async {
    const permissions = MethodChannel('flutter.baseflow.com/permissions/methods');
    binding.defaultBinaryMessenger.setMockMethodCallHandler(permissions, (call) async {
      // 0 is PermissionStatus.denied.
      if (call.method == 'requestPermissions') return {for (final p in call.arguments as List) p as int: 0};
      if (call.method == 'shouldShowRequestPermissionRationale') return true;
      return 0;
    });
    addTearDown(() => binding.defaultBinaryMessenger.setMockMethodCallHandler(permissions, null));
    provider.hasBluetoothPermission = false;
    await expectDelayedHelpAfterBlockedScan(tester, Reason.bluetoothPermissionDenied);
  });

  group('Bluetooth permission blocked in Settings', () {
    const permissions = MethodChannel('flutter.baseflow.com/permissions/methods');
    // What both the status read and the request answer: 0 denied, 1 granted, 4 permanently denied.
    late int status;
    // Android's rationale: true while it would still show its dialog for a denied permission.
    late bool rationale;
    late List<String> calls;
    late List<List<int>> requests;
    int count(String method) => calls.where((call) => call == method).length;
    Future<void> backInApp(WidgetTester tester) async {
      tester.binding.handleAppLifecycleStateChanged(AppLifecycleState.inactive);
      tester.binding.handleAppLifecycleStateChanged(AppLifecycleState.resumed);
      await tester.pump();
      await tester.pump();
    }

    setUp(() {
      status = 4;
      rationale = true;
      calls = [];
      requests = [];
      binding.defaultBinaryMessenger.setMockMethodCallHandler(permissions, (call) async {
        calls.add(call.method);
        if (call.method == 'requestPermissions') {
          requests.add([for (final p in call.arguments as List) p as int]);
          return {for (final p in call.arguments as List) p as int: status};
        }
        if (call.method == 'shouldShowRequestPermissionRationale') return rationale;
        if (call.method == 'openAppSettings') return true;
        return status;
      });
      provider.hasBluetoothPermission = false;
    });
    tearDown(() => binding.defaultBinaryMessenger.setMockMethodCallHandler(permissions, null));

    testWidgets('leads with Open Settings, and coming back allowed searches again without a tap', (tester) async {
      await pumpConnect(tester);
      expect(provider.pairingFailureReason, Reason.bluetoothPermissionDenied);
      expect(provider.pairingBlockNeedsSettings, isTrue);
      final openSettings = find.byKey(const Key('pairing_failure_open_settings'));
      expect(tester.widget<OmiButton>(openSettings).variant, OmiButtonVariant.primary);
      expect(
          tester.widget<OmiButton>(find.byKey(const Key('pairing_failure_retry'))).variant, OmiButtonVariant.secondary);
      await tester.ensureVisible(openSettings);
      await tester.tap(openSettings);
      await tester.pump();
      expect(count('openAppSettings'), 1);
      await AnalyticsManager.flushPending(force: true);
      expect(adapter.names.where((name) => name == 'Device Pairing Settings Opened'), hasLength(1));

      // Allowed in Settings, then back in the app: re-read without a prompt, then search.
      status = 1;
      final requests = count('requestPermissions');
      await backInApp(tester);
      expect(count('requestPermissions'), requests);
      expect(provider.hasBluetoothPermission, isTrue);
      expect(provider.pairingFailureReason, isNull);
      expect(provider.pairingBlockNeedsSettings, isFalse);
      expect(find.byType(PairingFailureCard), findsNothing);
      expect(find.text(AppLocalizationsEn().searchingForDevices), findsOneWidget);
      await tester.pumpWidget(const SizedBox());
    });

    testWidgets('coming back still denied keeps the card and never prompts', (tester) async {
      await pumpConnect(tester);
      final requests = count('requestPermissions');
      await AnalyticsManager.flushPending(force: true);
      final blocked = adapter.names.where((name) => name == 'Device Pairing Blocked').length;
      await backInApp(tester);
      expect(count('requestPermissions'), requests);
      expect(count('checkPermissionStatus'), greaterThan(0));
      expect(provider.pairingFailureReason, Reason.bluetoothPermissionDenied);
      expect(find.byKey(const Key('pairing_failure_open_settings')), findsOneWidget);
      await AnalyticsManager.flushPending(force: true);
      expect(adapter.names.where((name) => name == 'Device Pairing Blocked'), hasLength(blocked));
      await tester.pumpWidget(const SizedBox());
    });

    testWidgets('a denial the OS can still ask about again keeps Try Again first', (tester) async {
      status = 0;
      await pumpConnect(tester);
      expect(provider.pairingFailureReason, Reason.bluetoothPermissionDenied);
      expect(provider.pairingBlockNeedsSettings, isFalse);
      expect(find.byKey(const Key('pairing_failure_open_settings')), findsNothing);
      expect(
          tester.widget<OmiButton>(find.byKey(const Key('pairing_failure_retry'))).variant, OmiButtonVariant.primary);
      await tester.pumpWidget(const SizedBox());
    });

    testWidgets('Android: a Nearby devices denial it will not ask about again leads with Open Settings',
        (tester) async {
      // What Android 12+ answers once "Don't allow" has locked Nearby devices: plain denied (permission_handler
      // reports permanently denied only after seeing the first denial itself) and no rationale.
      status = 0;
      rationale = false;
      provider.debugSetAndroidSdk(31);
      await pumpConnect(tester, platform: TargetPlatform.android);
      await allow(tester);
      await tester.pump();
      expect(provider.pairingFailureReason, Reason.nearbyDevicesDenied);
      expect(provider.pairingBlockNeedsSettings, isTrue);
      final openSettings = find.byKey(const Key('pairing_failure_open_settings'));
      expect(tester.widget<OmiButton>(openSettings).variant, OmiButtonVariant.primary);
      expect(
          tester.widget<OmiButton>(find.byKey(const Key('pairing_failure_retry'))).variant, OmiButtonVariant.secondary);
      await tester.ensureVisible(openSettings);
      await tester.tap(openSettings);
      await tester.pump();
      expect(count('openAppSettings'), 1);
      await AnalyticsManager.flushPending(force: true);
      expect(adapter.props['Device Pairing Settings Opened'],
          allOf(containsPair('failure_reason', 'nearby_devices_denied'), containsPair('platform', 'android')));
      await tester.pumpWidget(const SizedBox());
    });

    testWidgets('Nearby Devices: second denial leads to Settings, return grants one scan without prompting again',
        (tester) async {
      final device = SearchingDeviceProvider();
      provider
        ..debugSetAndroidSdk(31)
        ..deviceProvider = device;
      status = 0;
      await pumpConnect(tester, platform: TargetPlatform.android);
      await allow(tester);
      expect(requests, hasLength(1));
      rationale = false;
      final retry = find.byKey(const Key('pairing_failure_retry'));
      await tester.ensureVisible(retry);
      await tester.tap(retry);
      await settleRenderFrames(tester);
      expect(requests, hasLength(2));
      expect(find.text(AppLocalizationsEn().pairingNearbySettings), findsOneWidget);
      await backInApp(tester);
      expect(device.sources, isEmpty);
      status = 1;
      await backInApp(tester);
      expect(device.sources, ['Onboarding']);
      expect(requests, hasLength(2));
      expect(find.byType(PairingFailureCard), findsNothing);
      await tester.pumpWidget(const SizedBox());
    });

    testWidgets('Android: a denial it can still ask about keeps Try Again first, and Try Again asks again',
        (tester) async {
      status = 0;
      rationale = true;
      provider.debugSetAndroidSdk(31);
      await pumpConnect(tester, platform: TargetPlatform.android);
      expect(requests, isEmpty);
      expect(find.text(AppLocalizationsEn().pairingNearbyReason), findsOneWidget);
      expect(provider.pairingFailureReason, isNull);
      await allow(tester);
      expect(provider.pairingBlockNeedsSettings, isFalse);
      expect(find.byKey(const Key('pairing_failure_open_settings')), findsNothing);
      // Both Nearby devices permissions in one request, so Android shows one dialog, not two in a row.
      final both = unorderedEquals([Permission.bluetoothScan.value, Permission.bluetoothConnect.value]);
      expect(requests, [both]);
      final retry = find.byKey(const Key('pairing_failure_retry'));
      await tester.ensureVisible(retry);
      await tester.tap(retry);
      await tester.pump();
      await tester.pump();
      expect(requests, [both, both]);
      expect(find.byKey(const Key('pairing_failure_open_settings')), findsNothing);
      await tester.pumpWidget(const SizedBox());
    });
  });

  // A search started while Android's Nearby devices dialog was up raised the shared "Permissions
  // Required" prompt behind it: it stayed up after Allow and covered the card after "Don't allow".
  group('Android first visit to Connect', () {
    const permissions = MethodChannel('flutter.baseflow.com/permissions/methods');
    final l10n = AppLocalizationsEn();
    // What a no-prompt read answers (0 denied, 1 granted) and what Android's dialog will answer.
    late int status;
    late Completer<int> dialog;
    late String adapter;
    late SearchingDeviceProvider device;

    Future<void> pumpFirstVisit(WidgetTester tester) async {
      // Made in the test's own zone, so completing it runs under the test's fake clock.
      dialog = Completer<int>();
      tester.view.physicalSize = const Size(1179, 2556);
      tester.view.devicePixelRatio = 3;
      addTearDown(tester.view.resetPhysicalSize);
      addTearDown(tester.view.resetDevicePixelRatio);
      await tester.pumpWidget(polish.host(
          BluetoothGuidanceListener(isAndroid: true, child: polish.connect(provider, device: device)),
          platform: TargetPlatform.android));
      await tester.pump();
      await tester.pump();
    }

    // Enough frames for a published prompt to reach the screen.
    Future<void> settle(WidgetTester tester) async {
      for (var i = 0; i < 5; i++) {
        await tester.pump(const Duration(milliseconds: 100));
      }
    }

    setUp(() {
      status = 0;
      adapter = 'unauthorized';
      binding.defaultBinaryMessenger.setMockDecodedMessageHandler<Object?>(bluetoothChannel, (_) async => [adapter]);
      binding.defaultBinaryMessenger.setMockMethodCallHandler(permissions, (call) async {
        if (call.method == 'requestPermissions') {
          status = await dialog.future;
          return {for (final p in call.arguments as List) p as int: status};
        }
        if (call.method == 'shouldShowRequestPermissionRationale') return true;
        return status;
      });
      // A fresh launch: no prompt shown or dismissed yet.
      BluetoothReadiness.instance.onNativeStateChangedForTesting('on');
      device = SearchingDeviceProvider();
      provider
        ..hasBluetoothPermission = false
        ..deviceProvider = device;
    });
    tearDown(() {
      binding.defaultBinaryMessenger.setMockMethodCallHandler(permissions, null);
      BluetoothReadiness.instance.onNativeStateChangedForTesting('on');
    });

    testWidgets('Allow: no shared prompt, and the search starts once allowed', (tester) async {
      provider.debugSetAndroidSdk(31);
      await pumpFirstVisit(tester);
      await allow(tester);
      await settle(tester);
      // Android's dialog is up: nothing searches yet, so nothing raises the shared prompt behind it.
      expect(device.sources, isEmpty);
      expect(find.text(l10n.permissionsRequired), findsNothing);

      adapter = 'on';
      dialog.complete(1);
      await settle(tester);
      expect(device.sources, ['Onboarding']);
      expect(find.text(l10n.permissionsRequired), findsNothing);
      expect(find.byType(PairingFailureCard), findsNothing);
      expect(find.text(l10n.searchingForDevices), findsOneWidget);
      await tester.pumpWidget(const SizedBox());
    });

    testWidgets("Don't allow: the card shows with Try Again first, and no shared prompt covers it", (tester) async {
      provider.debugSetAndroidSdk(31);
      await pumpFirstVisit(tester);
      await allow(tester);
      dialog.complete(0);
      await settle(tester);
      expect(device.sources, isEmpty);
      expect(provider.pairingBlockNeedsSettings, isFalse);
      expect(find.byType(PairingFailureCard), findsOneWidget);
      expect(
          tester.widget<OmiButton>(find.byKey(const Key('pairing_failure_retry'))).variant, OmiButtonVariant.primary);
      expect(find.text(l10n.permissionsRequired), findsNothing);
      await tester.pumpWidget(const SizedBox());
    });

    testWidgets('Bluetooth off: decline, tap again, then adapter-on and resume search only once', (tester) async {
      const enable = BasicMessageChannel<Object?>(
        'dev.flutter.pigeon.omi_pigeon.BleHostApi.enableBluetooth',
        BleHostApi.pigeonChannelCodec,
      );
      var requests = 0;
      binding.defaultBinaryMessenger.setMockDecodedMessageHandler<Object?>(enable, (_) async {
        if (++requests == 2) adapter = 'resetting';
        return [requests == 2];
      });
      addTearDown(() => binding.defaultBinaryMessenger.setMockDecodedMessageHandler<Object?>(enable, null));
      provider.debugSetAndroidSdk(31);
      status = 1;
      adapter = 'off';
      await pumpFirstVisit(tester);
      await settle(tester);
      final turnOn = find.text(l10n.pairingTurnBluetoothOn);
      expect(find.text(l10n.enableBluetooth), findsNothing);
      expect(requests, 0);
      await tester.ensureVisible(turnOn);
      await tester.tap(turnOn);
      await settle(tester);
      expect(turnOn, findsOneWidget);
      expect(requests, 1);
      await tester.tap(turnOn);
      await settle(tester);
      expect(requests, 2);
      expect(turnOn, findsNothing);
      expect(find.text(l10n.pairingBluetoothWaiting), findsOneWidget);
      expect(device.sources, isEmpty);
      tester.binding.handleAppLifecycleStateChanged(AppLifecycleState.inactive);
      adapter = 'on';
      tester.binding.handleAppLifecycleStateChanged(AppLifecycleState.resumed);
      BleBridge.instance.onBluetoothStateChanged('on');
      await settle(tester);
      expect(device.sources, ['Onboarding']);
      expect(find.byType(PairingFailureCard), findsNothing);
      await tester.pumpWidget(const SizedBox());
    });

    testWidgets('unavailable is not off and recovers on resume without a broadcast', (tester) async {
      provider.debugSetAndroidSdk(31);
      status = 1;
      adapter = 'unavailable';
      await pumpFirstVisit(tester);
      await settle(tester);
      expect(find.text(l10n.pairingBluetoothUnavailable), findsOneWidget);
      expect(find.text(l10n.pairingTurnBluetoothOn), findsNothing);
      expect(device.sources, isEmpty);
      tester.binding.handleAppLifecycleStateChanged(AppLifecycleState.inactive);
      adapter = 'on';
      tester.binding.handleAppLifecycleStateChanged(AppLifecycleState.resumed);
      await settle(tester);
      expect(device.sources, ['Onboarding']);
      await tester.pumpWidget(const SizedBox());
    });

    testWidgets('native scanner refusal stops the empty timer and takes the inline recovery path', (tester) async {
      provider.debugSetAndroidSdk(31);
      status = 1;
      adapter = 'on';
      await pumpFirstVisit(tester);
      BleBridge.instance.onScanBlocked('scanner_unavailable');
      await tester.pump(const Duration(seconds: deviceScanEmptyAfterSeconds));
      expect(find.text(l10n.pairingBluetoothUnavailable), findsOneWidget);
      expect(find.text(l10n.pairingTurnBluetoothOn), findsNothing);
      expect(provider.foundNothing, isFalse);
      tester.binding.handleAppLifecycleStateChanged(AppLifecycleState.inactive);
      tester.binding.handleAppLifecycleStateChanged(AppLifecycleState.resumed);
      await settle(tester);
      expect(device.sources, ['Onboarding', 'Onboarding']);
      await tester.pumpWidget(const SizedBox());
    });

    testWidgets('Android adapter-on recovers discovery without leaving the app', (tester) async {
      provider.debugSetAndroidSdk(31);
      status = 1;
      adapter = 'turning_on';
      await pumpFirstVisit(tester);
      expect(find.text(l10n.pairingBluetoothWaiting), findsOneWidget);
      expect(device.sources, isEmpty);
      adapter = 'on';
      BleBridge.instance.onBluetoothStateChanged('on');
      await settle(tester);
      expect(device.sources, ['Onboarding']);
      await tester.pumpWidget(const SizedBox());
    });

    for (final scenario in [
      (sdk: 31, permission: 1, radio: 'off', name: 'off'),
      (sdk: 31, permission: 1, radio: 'resetting', name: 'waiting'),
      (sdk: 31, permission: 1, radio: 'unavailable', name: 'unavailable'),
      (sdk: 31, permission: 0, radio: 'unauthorized', name: 'nearby'),
      (sdk: 30, permission: 0, radio: 'unauthorized', name: 'location'),
      (sdk: 31, permission: 4, radio: 'unauthorized', name: 'nearby-settings'),
      (sdk: 30, permission: 4, radio: 'unauthorized', name: 'location-settings'),
    ]) {
      for (final fresh in [true, false]) {
        final name = 'android-bt-v2-${fresh ? '' : 'dark-'}${scenario.name}';
        testWidgets('render Connect recovery: $name', (tester) async {
          await tester.runAsync(loadFonts);
          provider.debugSetAndroidSdk(scenario.sdk);
          status = scenario.permission;
          adapter = scenario.radio;
          final gate = fresh ? DeviceGate(exitLabel: l10n.onboardingNoOmiYet, onExit: () {}) : null;
          await pumpRenderApp(tester, polish.connect(provider, device: device, gate: gate),
              includeDefaultProviders: false,
              platform: TargetPlatform.android,
              brightness: fresh ? Brightness.light : Brightness.dark,
              fresh: fresh);
          expect(device.sources, isEmpty);
          expect(find.byKey(const Key('omi_permission_allow')), status == 0 ? findsOneWidget : findsNothing);
          expect(find.byKey(const Key('pairing_failure_open_settings')), status == 4 ? findsOneWidget : findsNothing);
          expect(find.text(l10n.pairingTurnBluetoothOn), adapter == 'off' ? findsOneWidget : findsNothing);
          expect(find.byIcon(Icons.error_outline), findsNothing);
          expect(find.byKey(const Key('pairing_failure_dismiss')), findsNothing);
          final title = switch (adapter) {
            'off' => l10n.pairingBluetoothOffTitle,
            'resetting' => l10n.pairingBluetoothWaitingTitle,
            'unavailable' => l10n.pairingBluetoothUnavailableTitle,
            _ => scenario.sdk == 31 ? l10n.pairingNearbyDevices : l10n.permissionPrimingLocationCta,
          };
          final primary = find.byKey(Key(switch (status) {
            0 => 'omi_permission_allow',
            4 => 'pairing_failure_open_settings',
            _ => adapter == 'off' ? 'pairing_failure_enable_bluetooth' : 'pairing_failure_retry',
          }));
          expect(primary.hitTestable(), findsOneWidget);
          expect(tester.getSize(primary).width, greaterThanOrEqualTo(340));
          expect(tester.getRect(find.text(title)).bottom, lessThan(tester.getRect(primary).top));
          if (fresh) {
            expect(tester.getRect(find.byType(OmiFreshPendant)).bottom,
                lessThan(tester.getRect(find.byType(OmiFreshHead)).top));
            final exit = find.byKey(const Key('connect_exit'));
            expect(tester.getRect(primary).bottom, lessThan(tester.getRect(exit).top));
            expect(tester.getRect(exit).bottom, greaterThan(800));
            expect(find.byKey(const Key('pairing_failure_guide')), status == 1 ? findsOneWidget : findsNothing);
          } else {
            expect(find.byKey(const Key('connection_guide_button')), findsOneWidget);
          }
          await captureRenderFrame(tester, name, pixelRatio: 2);
          await tester.pumpWidget(const SizedBox());
        });
      }
    }

    for (final fresh in [true, false]) {
      testWidgets('small Connect keeps recovery reachable and resumes once (fresh: $fresh)', (tester) async {
        provider.debugSetAndroidSdk(31);
        status = 4;
        final gate = fresh ? DeviceGate(exitLabel: l10n.onboardingNoOmiYet, onExit: () {}) : null;
        await pumpRenderApp(tester, polish.connect(provider, device: device, gate: gate),
            viewport: const Size(320, 568),
            includeDefaultProviders: false,
            platform: TargetPlatform.android,
            brightness: fresh ? Brightness.light : Brightness.dark,
            fresh: fresh);
        final retry = find.byKey(const Key('pairing_failure_retry'));
        await tester.ensureVisible(retry);
        expect(retry.hitTestable(), findsOneWidget);
        tester.binding.handleAppLifecycleStateChanged(AppLifecycleState.inactive);
        status = 1;
        adapter = 'on';
        tester.binding.handleAppLifecycleStateChanged(AppLifecycleState.resumed);
        await settle(tester);
        expect(device.sources, ['Onboarding']);
        expect(retry, findsNothing);
        expect(find.text(l10n.searchingForDevices), findsOneWidget);
        await tester.pumpWidget(const SizedBox());
      });
    }

    testWidgets('iOS keeps the shared prompt for a Bluetooth denial', (tester) async {
      debugDefaultTargetPlatformOverride = TargetPlatform.iOS;
      addTearDown(() => debugDefaultTargetPlatformOverride = null);
      await pumpFirstVisit(tester);
      dialog.complete(0);
      await settle(tester);
      expect(find.text(l10n.permissionsRequired), findsOneWidget);
      await tester.pumpWidget(const SizedBox());
      debugDefaultTargetPlatformOverride = null;
    });
  });

  // Android 11 and older search for Bluetooth devices only with location, and onboarding connects before
  // its own location step.
  group('Android 11 and older', () {
    const permissions = MethodChannel('flutter.baseflow.com/permissions/methods');
    final location = Permission.locationWhenInUse.value;
    // Location as Android has it now, and what its dialog will answer (0 denied, 1 granted).
    late int status;
    late int answer;
    late bool rationale;
    late List<List<int>> requests;
    late int settingsOpened;
    late SearchingDeviceProvider device;

    setUp(() {
      status = 0;
      answer = 1;
      rationale = true;
      requests = [];
      settingsOpened = 0;
      binding.defaultBinaryMessenger.setMockMethodCallHandler(permissions, (call) async {
        switch (call.method) {
          case 'requestPermissions':
            final asked = [for (final p in call.arguments as List) p as int];
            requests.add(asked);
            if (asked.contains(location)) status = answer;
            return {for (final p in asked) p: p == location ? status : 1};
          case 'shouldShowRequestPermissionRationale':
            return rationale;
          case 'openAppSettings':
            settingsOpened++;
            return true;
          default:
            return call.arguments == location ? status : 1;
        }
      });
      device = SearchingDeviceProvider();
      // Bluetooth itself needs no permission there.
      provider
        ..debugSetAndroidSdk(30)
        ..hasBluetoothPermission = true
        ..deviceProvider = device;
    });
    tearDown(() => binding.defaultBinaryMessenger.setMockMethodCallHandler(permissions, null));

    testWidgets("Location switched off: the card says so and opens the phone's Location settings", (tester) async {
      const geolocator = MethodChannel('flutter.baseflow.com/geolocator');
      final calls = <String>[];
      var servicesOn = false;
      binding.defaultBinaryMessenger.setMockMethodCallHandler(geolocator, (call) async {
        calls.add(call.method);
        return true;
      });
      binding.defaultBinaryMessenger.setMockMethodCallHandler(permissions, (call) async {
        if (call.method == 'checkServiceStatus') return servicesOn ? 1 : 0;
        return 1;
      });
      addTearDown(() => binding.defaultBinaryMessenger.setMockMethodCallHandler(geolocator, null));
      tester.view.physicalSize = const Size(1179, 2556);
      tester.view.devicePixelRatio = 3;
      addTearDown(tester.view.reset);
      await tester.pumpWidget(polish.host(polish.connect(provider, device: device), platform: TargetPlatform.android));
      for (var i = 0; i < 6; i++) {
        await tester.pump(const Duration(milliseconds: 100));
      }
      expect(provider.locationServicesOff, isTrue);
      expect(find.text(AppLocalizationsEn().locationServiceDisabledDesc), findsOneWidget);
      expect(device.sources, isEmpty);
      final openSettings = find.byKey(const Key('pairing_failure_open_settings'));
      await tester.ensureVisible(openSettings);
      await tester.tap(openSettings);
      await tester.pump();
      expect(calls, ['openLocationSettings']);

      servicesOn = true;
      tester.binding.handleAppLifecycleStateChanged(AppLifecycleState.inactive);
      tester.binding.handleAppLifecycleStateChanged(AppLifecycleState.resumed);
      for (var i = 0; i < 6; i++) {
        await tester.pump(const Duration(milliseconds: 100));
      }
      expect(provider.locationServicesOff, isFalse);
      expect(device.sources, contains('Onboarding'));
      await tester.pumpWidget(const SizedBox());
    });

    Future<void> open(WidgetTester tester) async {
      tester.view.physicalSize = const Size(1179, 2556);
      tester.view.devicePixelRatio = 3;
      addTearDown(tester.view.reset);
      await tester.pumpWidget(polish.host(
          BluetoothGuidanceListener(isAndroid: true, child: polish.connect(provider, device: device)),
          platform: TargetPlatform.android));
      for (var i = 0; i < 6; i++) {
        await tester.pump(const Duration(milliseconds: 100));
      }
    }

    testWidgets('the search asks for location itself, and starts once allowed', (tester) async {
      await open(tester);
      expect(requests, isEmpty);
      expect(find.text(AppLocalizationsEn().pairingLocationReason), findsOneWidget);
      await allow(tester);
      expect(requests, [
        [location]
      ]);
      expect(device.sources, contains('Onboarding'));
      expect(find.byType(PairingFailureCard), findsNothing);
      await tester.pumpWidget(const SizedBox());
    });

    testWidgets("Don't allow: the card says so with Try Again, which asks again, and no prompt covers it",
        (tester) async {
      answer = 0;
      await open(tester);
      await allow(tester);
      expect(provider.pairingFailureReason, Reason.locationPermissionMissing);
      expect(provider.pairingBlockNeedsSettings, isFalse);
      expect(device.sources, isEmpty);
      expect(find.text(AppLocalizationsEn().permissionsRequired), findsNothing);

      answer = 1;
      final retry = find.byKey(const Key('pairing_failure_retry'));
      await tester.ensureVisible(retry);
      await tester.tap(retry);
      for (var i = 0; i < 6; i++) {
        await tester.pump(const Duration(milliseconds: 100));
      }
      expect(requests, hasLength(2));
      expect(device.sources, contains('Onboarding'));
      expect(find.byType(PairingFailureCard), findsNothing);
      await tester.pumpWidget(const SizedBox());
    });

    testWidgets('a denial it will not ask about again leads with Open Settings; allowed there, the search starts',
        (tester) async {
      answer = 0;
      rationale = false;
      await open(tester);
      await allow(tester);
      expect(provider.pairingBlockNeedsSettings, isTrue);
      final openSettings = find.byKey(const Key('pairing_failure_open_settings'));
      expect(tester.widget<OmiButton>(openSettings).variant, OmiButtonVariant.primary);
      await tester.ensureVisible(openSettings);
      await tester.tap(openSettings);
      await tester.pump();
      expect(settingsOpened, 1);
      await AnalyticsManager.flushPending(force: true);
      expect(adapter.props['Device Pairing Settings Opened'],
          containsPair('failure_reason', 'location_permission_missing'));

      expect(SharedPreferencesUtil().locationEnabled, isFalse);
      status = answer = 1;
      tester.binding.handleAppLifecycleStateChanged(AppLifecycleState.inactive);
      tester.binding.handleAppLifecycleStateChanged(AppLifecycleState.resumed);
      for (var i = 0; i < 6; i++) {
        await tester.pump(const Duration(milliseconds: 100));
      }
      expect(provider.hasLocationPermission, isTrue);
      expect(SharedPreferencesUtil().locationEnabled, isTrue);
      expect(device.sources, contains('Onboarding'));
      expect(find.byType(PairingFailureCard), findsNothing);
      await tester.pumpWidget(const SizedBox());
    });

    testWidgets('Android 12 and newer never ask for location to search', (tester) async {
      provider.debugSetAndroidSdk(31);
      await open(tester);
      expect(requests, isEmpty);
      expect(device.sources, contains('Onboarding'));
      await tester.pumpWidget(const SizedBox());
    });
  });

  test('advertising saved devices clear reachability, but stale-bond recovery is retained', () async {
    final saved = BtDevice(id: 'saved-omi', name: 'Saved Omi', type: DeviceType.omi, rssi: -50);
    await SharedPreferencesUtil().btDeviceSet(saved);
    provider.pairingFailureReason = Reason.notFoundOrDropped;
    provider.onDevices([]);
    expect(provider.visibleDeviceList, isEmpty);
    expect(provider.pairingFailureReason, Reason.notFoundOrDropped);
    provider.onDevices([saved]);
    expect(provider.visibleDeviceList, isNotEmpty);
    expect(provider.pairingFailureReason, isNull);
    provider.pairingFailureReason = Reason.staleBond;
    provider.onDevices([saved]);
    expect(provider.pairingFailureReason, Reason.staleBond);
  });

  testWidgets('render real empty-scan result on iOS and Android with real fonts', (tester) async {
    if (Platform.environment['ONB_POLISH_RENDER'] != '1') return;
    await tester.runAsync(loadFonts);
    const boundary = Key('provider-empty-render');
    for (final platform in [TargetPlatform.iOS, TargetPlatform.android]) {
      debugDefaultTargetPlatformOverride = platform;
      addTearDown(() => debugDefaultTargetPlatformOverride = null);
      await pumpConnect(tester, platform: platform, boundary: boundary);
      await tester.pump(const Duration(seconds: deviceScanEmptyAfterSeconds));
      await tester.pump();
      final scroll = tester.state<ScrollableState>(find.byType(Scrollable).first);
      scroll.position.jumpTo(scroll.position.maxScrollExtent);
      await tester.pump(const Duration(milliseconds: 500));
      expect(find.text(AppLocalizationsEn().findDeviceNoneTitle).hitTestable(), findsOneWidget);
      expect(find.byKey(const Key('find_devices_contact_support')).hitTestable(), findsOneWidget);
      expect(find.byType(PairingFailureCard), findsNothing);
      expect(tester.takeException(), isNull);
      await tester.runAsync(() async {
        final render = tester.element(find.byKey(boundary)).renderObject! as RenderRepaintBoundary;
        final png = await (await render.toImage(pixelRatio: 3)).toByteData(format: ui.ImageByteFormat.png);
        final tag = platform == TargetPlatform.iOS ? '022-mobile-ios' : '023-mobile-android';
        File('../.agent-artifacts/ui-evidence/onb-polish/$tag-connect-empty-scan.png')
            .writeAsBytesSync(png!.buffer.asUint8List());
      });
      await tester.pumpWidget(const SizedBox());
      provider.enableInstructions = false;
    }
    debugDefaultTargetPlatformOverride = null;
  });
}
