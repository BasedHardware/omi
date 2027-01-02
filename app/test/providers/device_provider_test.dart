import 'dart:async';
import 'dart:collection';
import 'dart:convert';

import 'package:connectivity_plus_platform_interface/connectivity_plus_platform_interface.dart';
import 'package:crypto/crypto.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/gen/pigeon_communicator.g.dart';
import 'package:omi/pages/settings/sign_out.dart';
import 'package:omi/providers/device_provider.dart';
import 'package:omi/services/services.dart';
import 'package:omi/services/devices.dart';
import 'package:omi/services/devices/connectors/device_connection.dart';
import 'package:omi/services/devices/discovery/device_locator.dart';
import 'package:omi/services/wals/wal.dart';
import 'package:omi/utils/firmware_update_battery.dart';
import 'package:omi/utils/analytics/analytics_adapter.dart';
import 'package:omi/utils/analytics/analytics_manager.dart';

class _TestConnectivityPlatform extends ConnectivityPlatform {
  @override
  Future<List<ConnectivityResult>> checkConnectivity() async {
    return [ConnectivityResult.none];
  }

  @override
  Stream<List<ConnectivityResult>> get onConnectivityChanged => const Stream.empty();
}

class _RetryInfoDevice extends BtDevice {
  _RetryInfoDevice() : super(id: 'retry-pendant', name: 'Omi', type: DeviceType.omi, rssi: -40);

  String resolvedFirmware = '';
  DeviceType resolvedType = DeviceType.omi;
  int reads = 0;

  @override
  Future<BtDevice> getDeviceInfo(DeviceConnection? conn) async {
    reads++;
    return copyWith(firmwareRevision: resolvedFirmware, type: resolvedType);
  }
}

/// Counts every look at its elements.
class _CountedList extends ListBase<String> {
  _CountedList(this._items);
  final List<String> _items;
  int reads = 0;
  @override
  int get length => _items.length;
  @override
  set length(int value) => throw UnsupportedError('read only');
  @override
  String operator [](int index) {
    reads++;
    return _items[index];
  }

  @override
  void operator []=(int index, String value) => throw UnsupportedError('read only');
}

void main() {
  setUpAll(() async {
    TestWidgetsFlutterBinding.ensureInitialized();
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
    ConnectivityPlatform.instance = _TestConnectivityPlatform();
    try {
      await ServiceManager.init();
    } catch (_) {
      // Ignore if already initialized by another test.
    }
  });

  tearDown(AnalyticsManager.resetForTesting);

  test('storage checks coalesce and a retired result cannot overwrite a same-device reconnect', () async {
    final retired = Completer<OfflineStorageCapability>();
    final current = Completer<OfflineStorageCapability>();
    final responses = [retired.future, current.future];
    var reads = 0;
    final provider = DeviceProvider(
      deviceInfoConnectionLoader: (_) async => _StorageProbeConnection(responses[reads++]),
    );
    addTearDown(provider.dispose);
    provider.connectedDevice = BtDevice(id: 'storage-pendant', name: 'Omi', type: DeviceType.omi, rssi: -40);
    provider.setIsConnected(true);

    final first = provider.refreshOfflineStorageCapability();
    expect(provider.refreshOfflineStorageCapability(), same(first));
    expect(reads, 1);

    provider.onDeviceConnectionStateChanged('storage-pendant', DeviceConnectionState.disconnected);
    expect(provider.offlineStorageCapability, OfflineStorageCapability.unverified);
    // The same link can return before the debounced disconnect clears the UI.
    provider.setIsConnected(true);
    final afterReconnect = provider.refreshOfflineStorageCapability();
    expect(reads, 2);

    current.complete(OfflineStorageCapability.supported);
    await afterReconnect;
    retired.complete(OfflineStorageCapability.unsupported);
    await first;

    expect(provider.offlineStorageCapability, OfflineStorageCapability.supported);
  });

  test('a failed storage check can be retried on the same connection', () async {
    var reads = 0;
    final provider = DeviceProvider(deviceInfoConnectionLoader: (_) async {
      if (++reads == 1) throw StateError('synthetic GATT check failure');
      return _StorageProbeConnection(Future.value(OfflineStorageCapability.supported));
    });
    addTearDown(provider.dispose);
    provider.connectedDevice = BtDevice(id: 'storage-pendant', name: 'Omi', type: DeviceType.omi, rssi: -40);
    provider.setIsConnected(true);

    await provider.refreshOfflineStorageCapability();
    expect(provider.offlineStorageCapability, OfflineStorageCapability.unverified);
    await provider.refreshOfflineStorageCapability();
    expect(provider.offlineStorageCapability, OfflineStorageCapability.supported);
  });

  for (final firmware in ['1.0.2', '3.0.16', '3.0.21']) {
    test('empty firmware retries device info and updates WAL routing when $firmware resolves', () async {
      final provider = DeviceProvider();
      addTearDown(provider.dispose);
      final device = _RetryInfoDevice();
      provider.connectedDevice = device;
      provider.pairedDevice = device.copyWith(firmwareRevision: '');
      final syncs = ServiceManager.instance().wal.getSyncs();
      addTearDown(() => syncs.setDevice(null));
      syncs.setDevice(device, firmwareVersion: '');

      await provider.getDeviceInfo();
      expect(device.reads, 1, reason: 'an empty read must not be cached as known');
      expect(provider.pairedDevice?.firmwareRevision, isEmpty);
      device.resolvedFirmware = firmware;
      await provider.getDeviceInfo();
      expect(device.reads, 2);
      expect(provider.pairedDevice?.firmwareRevision, firmware);
      await provider.getDeviceInfo();
      expect(device.reads, 2, reason: 'a successful read keeps the existing cache behavior');

      final phantom = Wal(
          timerStart: 1704067200,
          codec: BleAudioCodec.opus,
          seconds: 60,
          status: WalStatus.miss,
          storage: WalStorage.sdcard,
          device: device.id,
          fileNum: 1);
      syncs.sdcard.testWals = [phantom];
      expect(await syncs.getMissingWals(), firmware == '3.0.21' ? isNot(contains(phantom)) : contains(phantom));
    });
  }

  test('a connected pendant is this account\'s saved one on the next launch, as Device Settings reads it', () async {
    SharedPreferences.setMockInitialValues({'uid': 'cold-user'});
    await SharedPreferencesUtil.init();
    addTearDown(() async {
      SharedPreferences.setMockInitialValues({});
      await SharedPreferencesUtil.init();
    });
    final session = DeviceProvider(deviceInfoConnectionLoader: (_) async => null);
    addTearDown(session.dispose);
    await session.setConnectedDevice(BtDevice(
        id: 'cold-pendant',
        name: 'Omi',
        type: DeviceType.omi,
        rssi: -40,
        locator: DeviceLocator.bluetooth(deviceId: 'cold-pendant')));

    final relaunched = DeviceProvider();
    addTearDown(relaunched.dispose);
    expect(relaunched.pairedDevice, isNull);
    final saved = SharedPreferencesUtil().accountBtDevice?.device;
    expect(saved?.id, 'cold-pendant');
    await relaunched.getDeviceInfo();
    expect(relaunched.pairedDevice?.toJson(), saved?.toJson());

    await SharedPreferencesUtil().btDeviceForget('cold-pendant');
    await relaunched.getDeviceInfo();
    expect(relaunched.pairedDevice?.id, isEmpty);
    expect(SharedPreferencesUtil().accountBtDevice, isNull);
  });

  group('the paired device Home may offer', () {
    final pendant = BtDevice(
        id: 'switch-pendant',
        name: 'Omi',
        type: DeviceType.omi,
        rssi: -40,
        locator: DeviceLocator.bluetooth(deviceId: 'switch-pendant'));
    final prefs = SharedPreferencesUtil();

    Future<DeviceProvider> start(Map<String, Object> stored) async {
      SharedPreferences.setMockInitialValues(stored);
      await SharedPreferencesUtil.init();
      addTearDown(() async {
        SharedPreferences.setMockInitialValues({});
        await SharedPreferencesUtil.init();
      });
      final provider = DeviceProvider(deviceInfoConnectionLoader: (_) async => null);
      addTearDown(provider.dispose);
      return provider;
    }

    Future<void> signOut(DeviceProvider provider) async {
      provider.clearUserData();
      await clearPreferencesForSignOut();
    }

    for (final settings in [false, true]) {
      test('the next account is not offered it${settings ? ', Device Settings opened by both' : ''}', () async {
        final provider = await start({'uid': 'a'});
        await provider.setConnectedDevice(pendant);
        await provider.setConnectedDevice(null);
        if (settings) await provider.getDeviceInfo();
        expect(provider.accountPairedDevice?.id, pendant.id);

        await signOut(provider);
        expect(provider.accountPairedDevice, isNull, reason: 'signed out');
        await prefs.saveString('uid', 'b');
        if (settings) await provider.getDeviceInfo();
        expect(provider.accountPairedDevice, isNull);
        expect(prefs.accountBtDevice, isNull, reason: 'the same answer a relaunch gives');
        expect(provider.pairedDevice?.id, pendant.id, reason: 'the hardware selection itself stays');
        expect(prefs.btDevice.id, pendant.id);
        expect(prefs.btDevices.single.id, pendant.id);

        await provider.setConnectedDevice(pendant);
        await provider.setConnectedDevice(null);
        expect(provider.accountPairedDevice?.id, pendant.id, reason: 'b connected it');
      });
    }

    test('a link that outlives the switch stays connected, and is not the next account\'s when it drops', () async {
      final provider = await start({'uid': 'a'});
      await provider.setConnectedDevice(pendant);
      await signOut(provider);
      await prefs.saveString('uid', 'b');
      expect(provider.connectedDevice?.id, pendant.id);
      await provider.setConnectedDevice(null);
      expect(provider.pairedDevice?.id, pendant.id);
      expect(provider.accountPairedDevice, isNull);
    });

    test('the same account keeps it when it signs back in', () async {
      final provider = await start({'uid': 'a'});
      await provider.setConnectedDevice(pendant);
      await provider.setConnectedDevice(null);
      await signOut(provider);
      await prefs.saveString('uid', 'a');
      expect(provider.accountPairedDevice?.id, pendant.id);
    });

    test('an account with its own history keeps it whoever loaded it', () async {
      final provider = await start({
        'uid': 'a',
        'btDevice': jsonEncode(pendant.toJson()),
        'pairedDeviceIds:b': ['SWITCH-PENDANT'],
      });
      await provider.getDeviceInfo();
      await prefs.saveString('uid', 'b');
      expect(provider.accountPairedDevice?.id, pendant.id);
    });

    // As a running app finds an earlier run's pairing: on disk, with nothing in the provider.
    final pairedByA = {
      'uid': 'a',
      'btDevice': jsonEncode(pendant.toJson()),
      'btDevices': [jsonEncode(pendant.toJson())],
      'pairedDeviceIds:a': ['SWITCH-PENDANT'],
    };

    for (final relaunched in [false, true]) {
      test('a cold owner signs out and ${relaunched ? 'a relaunched ' : ''}b is first to open Device Settings',
          () async {
        var provider = await start(pairedByA);
        expect(provider.pairedDevice, isNull);
        await signOut(provider);
        await prefs.saveString('uid', 'b');
        if (relaunched) {
          await SharedPreferencesUtil.init();
          provider = DeviceProvider(deviceInfoConnectionLoader: (_) async => null);
          addTearDown(provider.dispose);
        }
        await provider.getDeviceInfo();
        expect(provider.accountPairedDevice, isNull);
        expect(provider.pairedDevice?.id, pendant.id, reason: 'Device Settings still shows the saved hardware');
        expect(prefs.btDevice.id, pendant.id);

        await signOut(provider);
        await prefs.saveString('uid', 'a');
        await provider.getDeviceInfo();
        expect(provider.accountPairedDevice?.id, pendant.id, reason: 'its owner is back');

        await signOut(provider);
        await prefs.saveString('uid', 'b');
        await provider.getDeviceInfo();
        expect(provider.accountPairedDevice, isNull, reason: 'still not for b after a second visit');
      });
    }

    test('a returning owner gets one answer before Device Settings, in the same run and relaunched', () async {
      var provider = await start({'uid': 'a'});
      await provider.setConnectedDevice(pendant);
      await provider.setConnectedDevice(null);
      await signOut(provider);
      await prefs.saveString('uid', 'b');
      await provider.getDeviceInfo();
      expect(provider.accountPairedDevice, isNull);
      expect(prefs.accountBtDevice, isNull);
      await signOut(provider);
      await prefs.saveString('uid', 'a');
      expect(provider.accountPairedDevice?.id, pendant.id);
      expect(prefs.accountBtDevice?.device.id, pendant.id);

      provider = DeviceProvider(deviceInfoConnectionLoader: (_) async => null);
      addTearDown(provider.dispose);
      expect(provider.pairedDevice, isNull);
      expect(prefs.accountBtDevice?.device.id, pendant.id);
    });

    test('asking again reads no pairing record until one changes', () async {
      final others = _CountedList(['another-pendant']);
      final receipts = _CountedList(['not-a-receipt']);
      final provider = await start({
        'uid': 'a',
        'btDevice': jsonEncode(pendant.toJson()),
        'pairedDeviceIds:b': others,
        SharedPreferencesUtil.pairedDeviceReceiptsKey: receipts,
      });
      await provider.getDeviceInfo();
      expect(provider.accountPairedDevice?.id, pendant.id);
      expect(others.reads, isPositive);
      expect(receipts.reads, isPositive);
      others.reads = receipts.reads = 0;
      for (var i = 0; i < 50; i++) {
        expect(provider.accountPairedDevice?.id, pendant.id);
        expect(prefs.accountBtDevice, isNull);
      }
      expect((others.reads, receipts.reads), (0, 0));
      await prefs.saveStringList('pairedDeviceIds:c', [pendant.id]);
      expect(provider.accountPairedDevice, isNull, reason: 'someone else is now known to have connected it');
    });

    test('two accounts that both connected it each keep it', () async {
      final provider = await start({
        ...pairedByA,
        'pairedDeviceIds:b': [pendant.id]
      });
      await signOut(provider);
      for (final (uid, offered) in [('a', isNotNull), ('b', isNotNull), ('c', isNull)]) {
        await prefs.saveString('uid', uid);
        await provider.getDeviceInfo();
        expect(provider.accountPairedDevice, offered, reason: uid);
      }
    });

    test('an expired session leaves the owner on disk, and the next account is not offered it', () async {
      final provider = await start(pairedByA);
      prefs.clearUserDisplayCache();
      await prefs.saveString('uid', 'b');
      await provider.getDeviceInfo();
      expect(provider.accountPairedDevice, isNull);
    });

    test('what Sign Out keeps about an owner names neither the account nor the device', () async {
      final provider = await start({...pairedByA, 'accountOnly': 'remove'});
      final stored = SharedPreferencesUtil.rawPreferences!;
      final before = stored.getKeys();
      final earliest = DateTime.now().millisecondsSinceEpoch ~/ 1000;
      await signOut(provider);
      const boundaries = {'recordingsAtSignOut', 'pendingRecordingBoundary'};
      const receipts = 'paired_device_receipts';
      expect(stored.getKeys().difference(before), unorderedEquals({...boundaries, receipts}));
      const phoneKeys = {'btDevice', 'btDevices', 'appearanceDefaultMigration', 'appearanceMode'};
      expect(stored.getKeys(), unorderedEquals({...before.intersection(phoneKeys), ...boundaries, receipts}));
      final boundary = stored.getInt('recordingsAtSignOut')!;
      expect(boundary, inInclusiveRange(earliest, DateTime.now().millisecondsSinceEpoch ~/ 1000));
      expect(stored.getInt('pendingRecordingBoundary'), boundary);
      String digest(String value) => sha256.convert(utf8.encode('paired-device:$value')).toString();
      expect(stored.getStringList(receipts), ['${digest('SWITCH-PENDANT')}:${digest('SWITCH-PENDANT:a')}']);

      await prefs.clear();
      expect(stored.getKeys(), unorderedEquals(boundaries), reason: 'a reset drops the pairing receipt');
      expect(stored.getInt('recordingsAtSignOut'), greaterThanOrEqualTo(boundary));
      expect(stored.getInt('pendingRecordingBoundary'), stored.getInt('recordingsAtSignOut'));
    });

    test('a returning owner with no pairing history keeps it though another account opened Device Settings', () async {
      final provider = await start({'uid': 'a', 'btDevice': jsonEncode(pendant.toJson())});
      await signOut(provider);
      await prefs.saveString('uid', 'b');
      await provider.getDeviceInfo();
      await signOut(provider);
      await prefs.saveString('uid', 'a');
      await provider.getDeviceInfo();
      expect(provider.accountPairedDevice?.id, pendant.id);
    });

    test('it is offered only while it is still the saved device', () async {
      final provider = await start(pairedByA);
      await provider.getDeviceInfo();
      expect(provider.accountPairedDevice?.id, pendant.id);
      final other = pendant.copyWith(id: 'other', locator: DeviceLocator.bluetooth(deviceId: 'other'));
      await prefs.btDeviceSet(other);
      expect(provider.accountPairedDevice, isNull, reason: 'replaced');
      await prefs.btDeviceSet(pendant);
      expect(provider.accountPairedDevice?.id, pendant.id, reason: 'selected again');
      await prefs.btDeviceForget(pendant.id);
      expect(provider.accountPairedDevice, isNull, reason: 'forgotten');
      expect(provider.pairedDevice?.id, pendant.id);
    });

    test('an owner with no pairing history still gets it once Device Settings loads it', () async {
      final provider = await start({'uid': 'a', 'btDevice': jsonEncode(pendant.toJson())});
      await provider.getDeviceInfo();
      expect(prefs.accountBtDevice, isNull);
      expect(provider.accountPairedDevice?.id, pendant.id);
    });
  });

  test('missing transport cannot publish persisted metadata as a fresh DIS observation', () async {
    final provider = DeviceProvider(deviceInfoConnectionLoader: (_) async => null);
    addTearDown(provider.dispose);
    final device = _RetryInfoDevice()..firmwareRevision = '3.1.0';
    provider.connectedDevice = device;
    provider.pairedDevice = device;
    final observations = <String>[];
    final subscription = provider.firmwareRevisions.listen((reading) => observations.add(reading.version));
    addTearDown(subscription.cancel);
    await provider.getDeviceInfo(forceRefresh: true);
    expect(device.reads, 0);
    expect(provider.pairedDevice!.firmwareRevision, 'Unknown');
    expect(observations, isEmpty);
  });

  test('Glass capability clears a first-charge check for a device advertised as Omi', () async {
    final provider = DeviceProvider(deviceInfoConnectionLoader: (_) async => _InfoConnection());
    addTearDown(provider.dispose);
    final device = _RetryInfoDevice();
    provider.connectedDevice = device;
    provider.batteryLevel = 72;
    addTearDown(provider.prepareFirstChargeCheck(device.id));
    expect(provider.settingsBatteryLevel, -1);

    expect(provider.supportsInteractiveTutorial, isTrue);
    device.resolvedType = DeviceType.openglass;
    await provider.getDeviceInfo(forceRefresh: true);
    expect(provider.capabilityNormalizedDevice?.type, DeviceType.openglass);
    expect(provider.supportsInteractiveTutorial, isFalse);
    expect(provider.settingsBatteryLevel, 72);
  });

  test('reconnect bypasses cached pairing revision and publishes a fresh same-device DIS read', () async {
    final provider = DeviceProvider(deviceInfoConnectionLoader: (_) async => _InfoConnection());
    addTearDown(provider.dispose);
    final device = _RetryInfoDevice()..resolvedFirmware = '3.1.0';
    await provider.setConnectedDevice(device);
    expect(device.reads, 1);
    final observations = <String>[];
    final subscription = provider.firmwareRevisions.listen((reading) => observations.add(reading.version));
    addTearDown(subscription.cancel);
    await provider.setConnectedDevice(null);
    device.firmwareRevision = '3.1.0'; // discovery/persistence still reports the old version
    device.resolvedFirmware = '3.2.0';
    await provider.setConnectedDevice(device);
    expect(device.reads, 2);
    expect(provider.pairedDevice!.firmwareRevision, '3.2.0');
    expect(observations, ['3.2.0']);
  });

  test('onboarding connection emits Device Connected exactly once', () async {
    final analytics = _TestAnalyticsAdapter();
    AnalyticsManager.configure(analytics);
    await AnalyticsManager.init();
    SharedPreferencesUtil().uid = 'test-user';
    AnalyticsManager().identify();
    final provider = DeviceProvider();
    addTearDown(provider.dispose);
    final device = BtDevice(
      id: 'AA:AA:AA:AA:AA:01',
      name: 'User-renamed device',
      type: DeviceType.fieldy,
      rssi: -50,
      firmwareRevision: '3.0.20',
      serialNumber: 'OMI-SERIAL-001',
    );

    await provider.setConnectedDevice(device);
    await provider.setConnectedDevice(device);
    await AnalyticsManager.flushPending(force: true);

    expect(analytics.events.where((event) => event == 'Device Connected'), hasLength(1));
    final connectedProperties = analytics.eventProperties[analytics.events.indexOf('Device Connected')];
    expect(connectedProperties.containsKey('id'), isFalse);
    expect(connectedProperties.containsKey('name'), isFalse);
    expect(connectedProperties.containsKey('serialNumber'), isFalse);
    expect(connectedProperties['type'], 'fieldy');
    expect(connectedProperties['device_vendor'], 'fieldlabs');
    expect(connectedProperties['hardware_family'], 'fieldy');
    expect(
      connectedProperties['transport_device_id'],
      sha256.convert(utf8.encode(device.id)).toString().substring(0, 16),
    );
    expect(connectedProperties['transport_id_stability'], 'platform_dependent');
    expect(
      connectedProperties['hardware_id'],
      sha256.convert(utf8.encode('OMI-SERIAL-001')).toString().substring(0, 16),
    );
    expect(connectedProperties['hardware_id_kind'], 'manufacturer_serial');
    expect(connectedProperties['hardware_id_stable'], isTrue);
    expect(analytics.personProperties.any((properties) => properties['device_vendor'] == 'fieldlabs'), isTrue);
    expect(analytics.personProperties.any((properties) => properties['hardware_family'] == 'fieldy'), isTrue);
  });

  test('find device coalesces overlapping provider requests', () async {
    final completion = Completer<bool>();
    var runnerCalls = 0;
    final provider = DeviceProvider(
      findDeviceRunner: (_) {
        runnerCalls++;
        return completion.future;
      },
    );
    addTearDown(provider.dispose);
    provider.connectedDevice = BtDevice(id: 'omi-1', name: 'Omi', type: DeviceType.omi, rssi: -40);
    provider.isConnected = true;

    final first = provider.findDevice();
    final second = provider.findDevice();

    expect(identical(first, second), isTrue);
    expect(runnerCalls, 1);

    completion.complete(true);
    expect(await first, isTrue);
    expect(await second, isTrue);

    expect(await provider.findDevice(), isTrue);
    expect(runnerCalls, 2);
  });

  test('find device rejects OmiGlass devices before invoking the runner', () async {
    var runnerCalls = 0;
    final provider = DeviceProvider(
      findDeviceRunner: (_) async {
        runnerCalls++;
        return true;
      },
    );
    addTearDown(provider.dispose);
    provider.connectedDevice = BtDevice(id: 'glass-1', name: 'OmiGlass', type: DeviceType.omi, rssi: -40);
    provider.isConnected = true;

    expect(await provider.findDevice(), isFalse);
    expect(runnerCalls, 0);
  });

  test('Device Paired is deduped by user and device while connections recur', () async {
    SharedPreferences.setMockInitialValues({'uid': 'user-a'});
    await SharedPreferencesUtil.init();
    final analytics = _TestAnalyticsAdapter();
    AnalyticsManager.configure(analytics);
    await AnalyticsManager.init();
    AnalyticsManager().identify();
    final provider = DeviceProvider();
    addTearDown(provider.dispose);
    final device = BtDevice(
      id: 'AA:AA:AA:AA:AA:02',
      name: 'Omi',
      type: DeviceType.omi,
      rssi: -50,
      firmwareRevision: '3.0.20',
    );

    await provider.setConnectedDevice(device);
    await provider.setConnectedDevice(device);
    await provider.setConnectedDevice(null);
    await provider.setConnectedDevice(device);
    await AnalyticsManager.flushPending(force: true);
    SharedPreferencesUtil().uid = 'user-b';
    AnalyticsManager().bindIdentity('user-b');
    AnalyticsManager().identify();
    await provider.setConnectedDevice(null);
    await provider.setConnectedDevice(device);
    await AnalyticsManager.flushPending(force: true);

    expect(analytics.events.where((event) => event == 'Device Paired'), hasLength(2));
    expect(analytics.events.where((event) => event == 'Device Connected'), hasLength(3));
    final pairedProperties = [
      for (var i = 0; i < analytics.events.length; i++)
        if (analytics.events[i] == 'Device Paired') analytics.eventProperties[i],
    ];
    expect(pairedProperties.first, containsPair('hardware_id_kind', 'unavailable'));
    expect(pairedProperties.first, containsPair('hardware_id_stable', false));
    for (final uid in ['user-a', 'user-b']) {
      expect(analytics.personPropertiesByUser[uid]?['has_paired_device'], isTrue);
      expect(DateTime.tryParse(analytics.personPropertiesByUser[uid]?['first_paired_at'] as String), isNotNull);
    }
  });

  test('non-null to null transition emits one truthful Device Session Ended', () async {
    SharedPreferences.setMockInitialValues({'uid': 'session-user'});
    await SharedPreferencesUtil.init();
    final analytics = _TestAnalyticsAdapter();
    AnalyticsManager.configure(analytics);
    await AnalyticsManager.init();
    final provider = DeviceProvider(
      deviceInfoConnectionLoader: (_) async => _InfoConnection(),
      bleDiagnosticsLoader: (_) async => BleDeviceDiagnostics(
        disconnectHistory: [
          BleDisconnectEvent(
            timestamp: DateTime.now().millisecondsSinceEpoch,
            reason: 'connection_timeout',
            reasonCode: 8,
            isManual: false,
            eventType: 'disconnect',
            lastRssi: -82,
            connectionDurationMs: 1250,
            appState: 'foreground',
            timeToReconnectMs: 0,
            rssiTrend: 'falling',
          ),
        ],
        nativeBackgroundBytesConsumed: 0,
        nativeBackgroundPacketsConsumed: 0,
        reconnectionCount: 0,
        connectedAt: 0,
        failToConnectCount: 0,
      ),
    );
    addTearDown(provider.dispose);
    final device = _RetryInfoDevice()
      ..modelNumber = 'Omi DevKit 2'
      ..resolvedFirmware = '3.0.20';

    await provider.setConnectedDevice(device);
    await provider.setConnectedDevice(null);
    await provider.setConnectedDevice(null);
    await AnalyticsManager.flushPending(force: true);

    final sessionEvents = [
      for (var i = 0; i < analytics.events.length; i++)
        if (analytics.events[i] == 'Device Session Ended') analytics.eventProperties[i],
    ];
    expect(sessionEvents, hasLength(1));
    expect(sessionEvents.single, containsPair('duration_seconds', 1.25));
    expect(sessionEvents.single, containsPair('reason', 'connection_timeout'));
    expect(sessionEvents.single, containsPair('hci_reason_code', 8));
    expect(sessionEvents.single, containsPair('device_vendor', 'omi'));
    expect(sessionEvents.single, containsPair('hardware_family', 'omi_devkit'));
    expect(sessionEvents.single, containsPair('model', 'Omi DevKit 2'));
    expect(sessionEvents.single, containsPair('firmware_revision', '3.0.20'));
    expect(sessionEvents.single, isNot(contains('reconnect_attempt_count')));
  });

  group('battery throttling', () {
    late DeviceProvider provider;
    late int notifyCount;

    setUp(() {
      provider = DeviceProvider();
      addTearDown(provider.dispose);
      notifyCount = 0;
      provider.addListener(() => notifyCount++);
    });

    test('notifies on first battery reading', () {
      final result = provider.updateBatteryLevelForTesting(50);

      expect(result, true);
      expect(notifyCount, 1);
      expect(provider.batteryLevel, 50);
    });

    test('disconnect clears cached battery and charging before the debounce runs', () {
      final device = BtDevice(id: 'battery-pendant', name: 'Omi', type: DeviceType.omi, rssi: -50);
      provider.connectedDevice = device;
      provider.pairedDevice = device;
      provider.setIsConnected(true);
      provider.updateBatteryLevelForTesting(80);
      provider.isCharging = true;

      provider.onDeviceConnectionStateChanged(device.id, DeviceConnectionState.disconnected);

      expect(provider.batteryLevel, -1);
      expect(provider.isCharging, isFalse);
      expect(canStartFirmwareUpdate(batteryLevel: provider.batteryLevel, isCharging: provider.isCharging), isFalse);
      provider.setIsConnected(true);
      expect(provider.batteryLevel, -1, reason: 'Reconnect cannot revive the previous link reading');
      expect(provider.updateBatteryLevelForTesting(80), isTrue, reason: 'A fresh same-level sample must publish');
    });

    test('disconnect of another device leaves the current battery reading intact', () {
      provider.connectedDevice = BtDevice(id: 'battery-pendant', name: 'Omi', type: DeviceType.omi, rssi: -50);
      provider.updateBatteryLevelForTesting(80);
      provider.onDeviceConnectionStateChanged('other-pendant', DeviceConnectionState.disconnected);
      expect(provider.batteryLevel, 80);
    });

    for (final (from, to) in [(29, 30), (30, 29)]) {
      test('notifies on a one-point firmware threshold crossing $from to $to', () {
        final now = DateTime(2026, 11, 3);
        provider.updateBatteryLevelForTesting(from, now: now);
        expect(provider.updateBatteryLevelForTesting(to, now: now.add(const Duration(seconds: 1))), isTrue);
        expect(notifyCount, 2);
      });
    }

    test('zero to unknown publishes a warning-state change despite a one-point delta', () {
      final now = DateTime(2026, 11, 3);
      provider.updateBatteryLevelForTesting(0, now: now);
      expect(provider.updateBatteryLevelForTesting(-1, now: now.add(const Duration(seconds: 1))), isTrue);
      expect(notifyCount, 2);
    });

    test('does not notify for small changes (<5%) within 15 minutes', () {
      final now = DateTime.now();

      // First reading - should notify
      provider.updateBatteryLevelForTesting(50, now: now);
      expect(notifyCount, 1);

      // Small change (2%) within 15 minutes - should NOT notify
      final result = provider.updateBatteryLevelForTesting(52, now: now.add(const Duration(minutes: 5)));

      expect(result, false);
      expect(notifyCount, 1); // No additional notification
      expect(provider.batteryLevel, 52); // Level is still updated
    });

    test('notifies when delta >= 5%', () {
      final now = DateTime.now();

      // First reading
      provider.updateBatteryLevelForTesting(50, now: now);
      expect(notifyCount, 1);

      // 5% change - should notify
      final result = provider.updateBatteryLevelForTesting(45, now: now.add(const Duration(minutes: 1)));

      expect(result, true);
      expect(notifyCount, 2);
    });

    test('notifies after 15 minutes even if delta < 5%', () {
      final now = DateTime.now();

      // First reading
      provider.updateBatteryLevelForTesting(50, now: now);
      expect(notifyCount, 1);

      // Small change but 15 minutes elapsed - should notify
      final result = provider.updateBatteryLevelForTesting(51, now: now.add(const Duration(minutes: 15)));

      expect(result, true);
      expect(notifyCount, 2);
    });

    test('notifies when crossing 20% threshold downward', () {
      final now = DateTime.now();

      // Start above 20%
      provider.updateBatteryLevelForTesting(25, now: now);
      expect(notifyCount, 1);

      // Cross below 20% (only 6% change, but crosses threshold)
      final result = provider.updateBatteryLevelForTesting(19, now: now.add(const Duration(minutes: 1)));

      expect(result, true);
      expect(notifyCount, 2);
    });

    test('notifies when crossing 20% threshold upward', () {
      final now = DateTime.now();

      // Start below 20%
      provider.updateBatteryLevelForTesting(15, now: now);
      expect(notifyCount, 1);

      // Cross above 20% (only 6% change, but crosses threshold)
      final result = provider.updateBatteryLevelForTesting(21, now: now.add(const Duration(minutes: 1)));

      expect(result, true);
      expect(notifyCount, 2);
    });

    test('does not notify for small changes that do not cross 20% threshold', () {
      final now = DateTime.now();

      // Start at 25%
      provider.updateBatteryLevelForTesting(25, now: now);
      expect(notifyCount, 1);

      // Small change staying above 20% - should NOT notify
      final result = provider.updateBatteryLevelForTesting(23, now: now.add(const Duration(minutes: 1)));

      expect(result, false);
      expect(notifyCount, 1);
    });

    test('resetBatteryThrottlingForTesting resets state', () {
      final now = DateTime.now();

      // First reading
      provider.updateBatteryLevelForTesting(50, now: now);
      expect(notifyCount, 1);

      // Reset
      provider.resetBatteryThrottlingForTesting();

      // Now same value should trigger notification again (as if first reading)
      final result = provider.updateBatteryLevelForTesting(50, now: now.add(const Duration(minutes: 1)));

      expect(result, true);
      expect(notifyCount, 2);
    });
  });

  group('low battery alert flag — state machine (#5697)', () {
    // Tests the exact if/else from DeviceProvider.onBatteryLevelChange (lines 163-172)
    // as a pure state machine, without touching production code.
    //
    // Production logic:
    //   if (batteryLevel < 20 && !_hasLowBatteryAlerted) {
    //     _hasLowBatteryAlerted = true;   // fire notification
    //   } else if (batteryLevel > 20) {
    //     _hasLowBatteryAlerted = false;   // THE FIX (was: true)
    //   }

    /// Mirror of production logic. Returns (alertFired, newFlag).
    (bool, bool) evalAlert(int level, bool hasAlerted) {
      if (level < 20 && !hasAlerted) {
        return (true, true);
      } else if (level > 20) {
        return (false, false); // fix: reset flag on recovery
      }
      return (false, hasAlerted);
    }

    /// Simulate a sequence of battery readings, return list of alert events.
    List<bool> runSequence(List<int> levels) {
      var flag = false;
      return levels.map((level) {
        final (fired, newFlag) = evalAlert(level, flag);
        flag = newFlag;
        return fired;
      }).toList();
    }

    test('alert fires when battery drops below 20%', () {
      final (fired, flag) = evalAlert(15, false);
      expect(fired, true);
      expect(flag, true);
    });

    test('no duplicate alert while battery stays low', () {
      final (fired, flag) = evalAlert(10, true);
      expect(fired, false);
      expect(flag, true);
    });

    test('flag resets when battery recovers above 20%', () {
      final (fired, flag) = evalAlert(25, true);
      expect(fired, false);
      expect(flag, false, reason: 'BUG was here: production had true instead of false');
    });

    test('alert fires again after recovery — the core bug scenario', () {
      // 50% → 15% (alert) → 25% (recover) → 10% (should alert AGAIN)
      final alerts = runSequence([50, 15, 25, 10]);
      expect(
          alerts,
          [
            false,
            true,
            false,
            true,
          ],
          reason: 'Before fix: [false, true, false, false] — second alert never fires');
    });

    test('full lifecycle: multiple charge cycles', () {
      final alerts = runSequence([100, 80, 60, 40, 18, 25, 50, 85, 60, 30, 12, 90, 5]);
      // Alert at index 4 (18%), 10 (12%), 12 (5%)
      expect(alerts, [false, false, false, false, true, false, false, false, false, false, true, false, true]);
    });

    test('boundary: exactly 20% neither triggers alert nor resets flag', () {
      // 20 is not < 20 and not > 20
      final (fired1, flag1) = evalAlert(20, false);
      expect(fired1, false);
      expect(flag1, false);

      final (fired2, flag2) = evalAlert(20, true);
      expect(fired2, false);
      expect(flag2, true, reason: 'Exactly 20% should not reset flag (needs > 20)');
    });
  });

  test('renameDevice persists an alias and updates state', () async {
    SharedPreferences.setMockInitialValues({'uid': 'rename-user'});
    await SharedPreferencesUtil.init();

    final provider = DeviceProvider();
    addTearDown(provider.dispose);
    final device = BtDevice(
      id: 'AA:AA:AA:AA:AA:99',
      name: 'Omi',
      type: DeviceType.omi,
      rssi: -50,
      firmwareRevision: '3.0.20',
    );

    provider.connectedDevice = device;
    provider.pairedDevice = device;

    expect(await provider.renameDevice('Kitchen Omi'), isTrue);
    expect(provider.connectedDevice?.name, 'Kitchen Omi');
    expect(provider.pairedDevice?.name, 'Kitchen Omi');
    expect(SharedPreferencesUtil().deviceAlias(device.id), 'Kitchen Omi');
    expect(SharedPreferencesUtil().btDevice.name, 'Kitchen Omi');
  });

  test('saveDeviceAlias rejects aliases longer than 40 characters', () async {
    SharedPreferences.setMockInitialValues({'uid': 'rename-user'});
    await SharedPreferencesUtil.init();

    const deviceId = 'AA:AA:AA:AA:AA:97';
    final tooLong = 'A' * 41;

    expect(
      await SharedPreferencesUtil().saveDeviceAlias(deviceId, tooLong),
      isFalse,
    );
    expect(SharedPreferencesUtil().deviceAlias(deviceId), isEmpty);
  });

  test('setConnectedDevice reapplies a persisted alias on reconnect', () async {
    SharedPreferences.setMockInitialValues({'uid': 'rename-user'});
    await SharedPreferencesUtil.init();
    await SharedPreferencesUtil().saveDeviceAlias(
      'AA:AA:AA:AA:AA:98',
      'Desk Omi',
    );

    final provider = DeviceProvider();
    addTearDown(provider.dispose);
    final rediscovered = BtDevice(
      id: 'AA:AA:AA:AA:AA:98',
      name: 'Omi',
      type: DeviceType.omi,
      rssi: -50,
      firmwareRevision: '3.0.20',
    );

    await provider.setConnectedDevice(rediscovered);
    expect(provider.connectedDevice?.name, 'Desk Omi');
    expect(provider.pairedDevice?.name, 'Desk Omi');
  });

  test('renameDevice with explicit deviceId targets specific device', () async {
    SharedPreferences.setMockInitialValues({'uid': 'rename-user'});
    await SharedPreferencesUtil.init();

    final provider = DeviceProvider();
    addTearDown(provider.dispose);
    final target = BtDevice(
      id: 'AA:AA:AA:AA:AA:96',
      name: 'Omi',
      type: DeviceType.omi,
      rssi: -50,
      firmwareRevision: '3.0.20',
    );
    provider.pairedDevice = target;

    expect(await provider.renameDevice('Bedroom Omi', deviceId: 'AA:AA:AA:AA:AA:96'), isTrue);
    expect(provider.pairedDevice?.name, 'Bedroom Omi');
    expect(SharedPreferencesUtil().deviceAlias('AA:AA:AA:AA:AA:96'), 'Bedroom Omi');
  });

  test('removeDeviceAlias removes stored alias', () async {
    SharedPreferences.setMockInitialValues({'uid': 'rename-user'});
    await SharedPreferencesUtil.init();

    const deviceId = 'AA:AA:AA:AA:AA:95';
    await SharedPreferencesUtil().saveDeviceAlias(deviceId, 'Temp Omi');
    expect(SharedPreferencesUtil().deviceAlias(deviceId), 'Temp Omi');

    expect(await SharedPreferencesUtil().removeDeviceAlias(deviceId), isTrue);
    expect(SharedPreferencesUtil().deviceAlias(deviceId), isEmpty);
  });

  test('getDeviceInfo preserves persisted alias from stored device', () async {
    SharedPreferences.setMockInitialValues({'uid': 'rename-user'});
    await SharedPreferencesUtil.init();

    final stored = BtDevice(
      id: 'AA:AA:AA:AA:AA:94',
      name: 'Omi Hardware',
      type: DeviceType.omi,
      rssi: -50,
      firmwareRevision: '3.0.20',
    );
    SharedPreferencesUtil().btDevice = stored;
    await SharedPreferencesUtil().saveDeviceAlias('AA:AA:AA:AA:AA:94', 'Office Omi');

    final provider = DeviceProvider();
    addTearDown(provider.dispose);

    await provider.getDeviceInfo();
    expect(provider.pairedDevice?.name, 'Office Omi');
  });
}

class _TestAnalyticsAdapter implements AnalyticsAdapter {
  final List<String> events = [];
  final List<Map<String, Object>> eventProperties = [];
  final List<Map<String, Object>> personProperties = [];
  final Map<String, Map<String, Object>> personPropertiesByUser = {};

  @override
  bool get isInitialized => true;

  @override
  Future<void> init() async {}

  @override
  void track({required String eventName, Map<String, Object>? properties}) {
    events.add(eventName);
    eventProperties.add(properties ?? {});
  }

  @override
  void alias({required String newUserId}) {}

  @override
  void identify({required String userId, Map<String, Object>? userProperties}) {
    if (userProperties != null) {
      personProperties.add(userProperties);
      personPropertiesByUser.putIfAbsent(userId, () => {}).addAll(userProperties);
    }
  }

  @override
  void setInteractionContext({String? screenName, required String target}) {}

  @override
  void registerSuperProperties(Map<String, Object> properties) {}

  @override
  void enable() {}

  @override
  void disable() {}

  @override
  void reset() {}
}

class _InfoConnection implements DeviceConnection {
  @override
  dynamic noSuchMethod(Invocation invocation) => super.noSuchMethod(invocation);
}

class _StorageProbeConnection extends _InfoConnection {
  _StorageProbeConnection(this.result);

  final Future<OfflineStorageCapability> result;

  @override
  Future<OfflineStorageCapability> probeOfflineStorageCapability() => result;
}
