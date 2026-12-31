import 'dart:io';

import 'package:flutter_test/flutter_test.dart';

import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/services/devices/accessory_setup.dart';
import 'package:omi/services/devices/discovery/device_locator.dart';
import 'package:omi/services/devices/models.dart';

/// `<key>name</key><array><string>…</string>…</array>` values from an Info plist.
List<String> plistArray(String plist, String key) {
  final match = RegExp('<key>$key</key>\\s*<array>(.*?)</array>', dotAll: true).firstMatch(plist);
  if (match == null) return const [];
  return RegExp('<string>(.*?)</string>').allMatches(match.group(1)!).map((m) => m.group(1)!.trim()).toList();
}

void main() {
  group('AccessoryCatalog', () {
    test('offers every device type the app pairs over its own BLE stack', () {
      final offered = AccessoryCatalog.entries.map((entry) => entry.deviceType).toSet();
      for (final type in DeviceType.values) {
        if (AccessoryCatalog.nonBleTypes.contains(type)) {
          expect(offered, isNot(contains(type)), reason: '$type pairs outside BLE');
        } else if (type == DeviceType.openglass) {
          // OmiGlass advertises the Omi service; DeviceProvider promotes it after connecting.
          expect(offered, contains(DeviceType.omi));
        } else {
          expect(offered, contains(type), reason: '$type has no picker descriptor');
        }
      }
    });

    test('every entry has a service UUID or a company id (AccessorySetupKit requires one)', () {
      for (final entry in AccessoryCatalog.entries) {
        expect(entry.serviceUuid != null || entry.companyId != null, isTrue, reason: entry.name);
      }
    });

    test('only the Limitless Pendant is also found by its name, beside its company id (omi#27313)', () {
      final named = AccessoryCatalog.entries.where((entry) => entry.bluetoothName != null).toList();
      expect(named.map((entry) => entry.deviceType), [DeviceType.limitless]);
      expect(named.single.bluetoothName, 'Pendant');
      expect(named.single.companyId, 0xFFFF);
      expect(named.single.kind, 'name');
      expect(AccessoryCatalog.entryKeys, hasLength(AccessoryCatalog.entries.length));
      expect(
        AccessoryCatalog.entryKeys,
        containsAll([
          'omi_service',
          'limitless_service',
          'limitless_name',
          'plaud_service',
          'plaud_company',
          'bee_service',
          'bee_service_short',
        ]),
      );
    });

    test('maps a picked descriptor back to its device type', () {
      expect(AccessoryCatalog.deviceTypeFor(serviceUuid: '19B10000-E8F2-537E-4F6C-D104768A1214'), DeviceType.omi);
      expect(AccessoryCatalog.deviceTypeFor(serviceUuid: limitlessServiceUuid.toUpperCase()), DeviceType.limitless);
      expect(AccessoryCatalog.deviceTypeFor(serviceUuid: beeServiceUuid), DeviceType.bee);
      // A factory-reset Bee advertises its 16-bit short service; it maps to the Bee too.
      expect(AccessoryCatalog.deviceTypeFor(serviceUuid: beeAdvertisedServiceUuid), DeviceType.bee);
      expect(AccessoryCatalog.deviceTypeFor(serviceUuid: fieldyServiceUuid), DeviceType.fieldy);
      expect(AccessoryCatalog.deviceTypeFor(serviceUuid: friendPendantServiceUuid), DeviceType.friendPendant);
      // CoreBluetooth reports Bluetooth-base UUIDs in their 16-bit form.
      expect(AccessoryCatalog.deviceTypeFor(serviceUuid: '1910'), DeviceType.plaud);
      expect(AccessoryCatalog.deviceTypeFor(companyId: 0x005D), DeviceType.plaud);
      expect(AccessoryCatalog.deviceTypeFor(serviceUuid: '180F'), isNull);
      expect(AccessoryCatalog.deviceTypeFor(companyId: 0x004C), isNull);
      expect(AccessoryCatalog.deviceTypeFor(), isNull);
      // A Limitless Pendant found by its name, also when the stored descriptor comes back without it.
      expect(AccessoryCatalog.deviceTypeFor(companyId: 0xFFFF, bluetoothName: 'Pendant'), DeviceType.limitless);
      expect(AccessoryCatalog.deviceTypeFor(companyId: 0xFFFF), DeviceType.limitless);
      expect(AccessoryCatalog.deviceTypeFor(companyId: 0xFFFF, bluetoothName: ''), DeviceType.limitless);
      expect(AccessoryCatalog.deviceTypeFor(companyId: 0xFFFF, bluetoothName: 'Omi'), isNull);
      expect(AccessoryCatalog.deviceTypeFor(companyId: 0x005D, bluetoothName: 'Pendant'), DeviceType.plaud);
    });

    test('both Info plists declare every descriptor and keep the iOS 17 Bluetooth prompt', () {
      for (final path in ['ios/Runner/Info.plist', 'ios/Runner/Info-Dev.plist']) {
        final plist = File(path).readAsStringSync();
        expect(plistArray(plist, 'NSAccessorySetupKitSupports'), contains('Bluetooth'), reason: path);
        final services =
            plistArray(plist, 'NSAccessorySetupBluetoothServices').map(AccessoryCatalog.normalizeUuid).toSet();
        final companies = plistArray(plist, 'NSAccessorySetupBluetoothCompanyIdentifiers')
            .map((id) => int.parse(id, radix: 16))
            .toSet();
        final names = plistArray(plist, 'NSAccessorySetupBluetoothNames').toSet();
        for (final entry in AccessoryCatalog.entries) {
          if (entry.serviceUuid != null) {
            expect(services, contains(AccessoryCatalog.normalizeUuid(entry.serviceUuid!)),
                reason: '$path ${entry.name}');
          }
          if (entry.companyId != null) expect(companies, contains(entry.companyId), reason: '$path ${entry.name}');
          if (entry.bluetoothName != null) expect(names, contains(entry.bluetoothName), reason: '$path ${entry.name}');
        }
        expect(names, AccessoryCatalog.entries.map((entry) => entry.bluetoothName).nonNulls.toSet(), reason: path);
        // iOS 17 and older ignore AccessorySetupKit and still ask for Bluetooth.
        expect(plist, contains('<key>NSBluetoothAlwaysUsageDescription</key>'), reason: path);
      }
    });

    test('the native catalog offers the same descriptors', () {
      final swift = File('ios/Runner/Ble/OmiAccessorySetupPlugin.swift').readAsStringSync();
      final nativeServices = RegExp(r'serviceUuid: "([0-9A-Fa-f-]+)"')
          .allMatches(swift)
          .map((m) => AccessoryCatalog.normalizeUuid(m.group(1)!))
          .toSet();
      final nativeCompanies = RegExp(r'companyId: 0x([0-9A-Fa-f]+)')
          .allMatches(swift)
          .map((m) => int.parse(m.group(1)!, radix: 16))
          .toSet();
      final dartServices = AccessoryCatalog.entries
          .where((e) => e.serviceUuid != null)
          .map((e) => AccessoryCatalog.normalizeUuid(e.serviceUuid!))
          .toSet();
      final dartCompanies = AccessoryCatalog.entries.where((e) => e.companyId != null).map((e) => e.companyId!).toSet();
      final nativeNames = RegExp(r'bluetoothName: "([^"]+)"').allMatches(swift).map((m) => m.group(1)!).toSet();
      final dartNames = AccessoryCatalog.entries.map((e) => e.bluetoothName).nonNulls.toSet();
      expect(nativeServices, dartServices);
      expect(nativeCompanies, dartCompanies);
      expect(nativeNames, dartNames);
      // Migration descriptors are keyed by the Dart DeviceType names.
      for (final entry in AccessoryCatalog.entries) {
        expect(swift, contains('deviceType: "${entry.deviceType.name}"'));
      }
    });
  });

  group('AccessoryPick.fromNative', () {
    test('a picked accessory becomes a Bluetooth device keyed by its identifier', () {
      final pick = AccessoryPick.fromNative({
        'outcome': 'picked',
        'bluetoothId': 'a1b2c3d4-0000-4000-8000-000000000001',
        'name': 'Omi CV1',
        'serviceUuid': '19B10000-E8F2-537E-4F6C-D104768A1214',
      });
      expect(pick.outcome, AccessoryPickOutcome.picked);
      expect(pick.known, isFalse);
      final device = pick.device!;
      expect(device.id, 'A1B2C3D4-0000-4000-8000-000000000001');
      expect(device.type, DeviceType.omi);
      expect(device.name, 'Omi CV1');
      expect(device.locator?.kind, TransportKind.bluetooth);
    });

    test('a known accessory keeps its flag and a missing name falls back to the product name', () {
      final pick = AccessoryPick.fromNative({
        'outcome': 'picked',
        'known': true,
        'bluetoothId': 'A1B2C3D4-0000-4000-8000-000000000002',
        'companyId': 93,
      });
      expect(pick.known, isTrue);
      expect(pick.device!.type, DeviceType.plaud);
      expect(pick.device!.name, isNotEmpty);
    });

    test('a Limitless Pendant picked by its name connects as a Limitless Pendant (omi#27313)', () {
      final pick = AccessoryPick.fromNative({
        'outcome': 'picked',
        'bluetoothId': 'a1b2c3d4-0000-4000-8000-000000000004',
        'name': 'Pendant',
        'companyId': 0xFFFF,
        'bluetoothName': 'Pendant',
      });
      expect(pick.outcome, AccessoryPickOutcome.picked);
      expect(pick.device!.type, DeviceType.limitless);
      expect(pick.device!.name, 'Pendant');
      expect(pick.device!.locator?.kind, TransportKind.bluetooth);
      final unnamed = AccessoryPick.fromNative({
        'outcome': 'picked',
        'known': true,
        'bluetoothId': 'A1B2C3D4-0000-4000-8000-000000000004',
        'companyId': 0xFFFF,
        'bluetoothName': 'Pendant',
      });
      expect(unnamed.device!.type, DeviceType.limitless);
      expect(unnamed.device!.name, 'Limitless Pendant');
    });

    test('a descriptor the catalog does not know is a failure, never a guessed type', () {
      final pick = AccessoryPick.fromNative({
        'outcome': 'picked',
        'bluetoothId': 'A1B2C3D4-0000-4000-8000-000000000003',
        'serviceUuid': '180F',
      });
      expect(pick.outcome, AccessoryPickOutcome.failed);
      expect(pick.device, isNull);
    });

    test('picker analytics retain only bounded reasons including cancelled requests', () {
      for (final (outcome, reason) in [
        ('unavailable', 'busy_migrating'),
        ('unavailable', 'session_inactive'),
        ('cancelled', 'stale'),
        ('cancelled', 'superseded'),
        ('failed', 'ASErrorDomain:150'),
      ]) {
        final pick = AccessoryPick.fromNative({'outcome': outcome, 'error': reason, 'name': 'private'});
        expect(pick.analyticsProperties, {'outcome': outcome, 'known': false, 'error': reason});
      }
      expect(AccessoryPick.fromNative({'outcome': 'cancelled'}).analyticsProperties.containsKey('error'), isFalse);
      expect(AccessoryPick.fromNative({'error': 'free form details'}).analyticsProperties['error'], 'unknown_error');
    });

    test('a sheet iOS refuses (550) keeps its stage, app state, launch, retry and native error, bounded', () {
      final pick = AccessoryPick.fromNative({
        'outcome': 'unavailable',
        'error': 'ASErrorDomain:550',
        'stage': 'show_picker',
        'invalidated': false,
        'appState': 'active',
        'sessionLaunch': 'background_launch',
        'retry': 'failed',
        'nativeDomain': 'ASErrorDomain',
        'nativeCode': 550,
        'name': 'private',
      });
      expect(pick.outcome, AccessoryPickOutcome.unavailable);
      expect(pick.analyticsProperties, {
        'outcome': 'unavailable',
        'known': false,
        'error': 'ASErrorDomain:550',
        'stage': 'show_picker',
        'invalidated': false,
        'native_domain': 'ASErrorDomain',
        'native_code': 550,
        'picker_app_state': 'active',
        'session_launch': 'background_launch',
        'picker_retry': 'failed',
      });
      final odd = AccessoryPick.fromNative({
        'outcome': 'failed',
        'error': 'native_error',
        'stage': 'some new stage',
        'invalidated': 'yes',
        'appState': 'foregroundish',
        'sessionLaunch': 'woken_by_bluetooth',
        'retry': 'maybe',
        'nativeDomain': 'com.example.private',
        'nativeCode': 7.0,
      });
      expect(odd.analyticsProperties, {
        'outcome': 'failed',
        'known': false,
        'error': 'native_error',
        'stage': 'unknown_stage',
        'native_domain': 'other',
        'native_code': 7,
        'picker_app_state': 'unknown',
        'session_launch': 'unknown',
        'picker_retry': 'unknown',
      });
    });

    test('picked and cancelled outcomes carry how the app launched, to compare with refused picks', () {
      final picked = AccessoryPick.fromNative({
        'outcome': 'picked',
        'bluetoothId': 'aa-bb',
        'serviceUuid': '19B10000-E8F2-537E-4F6C-D104768A1214',
        'sessionLaunch': 'user_launch',
      });
      expect(picked.analyticsProperties['session_launch'], 'user_launch');
      final cancelled = AccessoryPick.fromNative(
          {'outcome': 'cancelled', 'error': 'ASErrorDomain:700', 'sessionLaunch': 'background_launch'});
      expect(cancelled.analyticsProperties, {
        'outcome': 'cancelled',
        'known': false,
        'error': 'ASErrorDomain:700',
        'session_launch': 'background_launch',
      });
    });

    test('a pick the 550 retry recovered says so on picked and cancelled outcomes', () {
      final picked = AccessoryPick.fromNative({
        'outcome': 'picked',
        'bluetoothId': 'aa-bb',
        'serviceUuid': '19B10000-E8F2-537E-4F6C-D104768A1214',
        'retry': 'shown',
      });
      expect(picked.outcome, AccessoryPickOutcome.picked);
      expect(picked.analyticsProperties['picker_retry'], 'shown');
      expect(
        AccessoryPick.fromNative({'outcome': 'cancelled', 'retry': 'shown'}).analyticsProperties['picker_retry'],
        'shown',
      );
      expect(
          AccessoryPick.fromNative({'outcome': 'cancelled'}).analyticsProperties.containsKey('picker_retry'), isFalse);
    });

    test('a pick says which 550 refused it, the Bluetooth permission it met and what its central did', () {
      final refused = AccessoryPick.fromNative({
        'outcome': 'unavailable',
        'error': 'ASErrorDomain:550',
        'stage': 'show_picker',
        'nativeDomain': 'ASErrorDomain',
        'nativeCode': 550,
        'central': 'busy',
        'bluetooth': 'allowed',
        'refusal': 'central_alive',
      });
      expect(refused.analyticsProperties['picker_refusal'], 'central_alive');
      expect(refused.analyticsProperties['picker_central'], 'busy');
      expect(refused.analyticsProperties['bluetooth_permission'], 'allowed');

      final picked = AccessoryPick.fromNative({
        'outcome': 'picked',
        'bluetoothId': 'aa-bb',
        'serviceUuid': '19B10000-E8F2-537E-4F6C-D104768A1214',
        'central': 'released',
        'bluetooth': 'denied',
      });
      expect(picked.outcome, AccessoryPickOutcome.picked);
      expect(picked.analyticsProperties['picker_central'], 'released');
      expect(picked.analyticsProperties['bluetooth_permission'], 'denied');
      expect(picked.analyticsProperties.containsKey('picker_refusal'), isFalse);

      final cancelled =
          AccessoryPick.fromNative({'outcome': 'cancelled', 'central': 'kept', 'bluetooth': 'not_determined'});
      expect(cancelled.analyticsProperties['picker_central'], 'kept');
      expect(cancelled.analyticsProperties['bluetooth_permission'], 'not_determined');

      // Only known values reach analytics.
      final odd = AccessoryPick.fromNative({
        'outcome': 'unavailable',
        'central': 'AA-BB-private',
        'bluetooth': 'some new state',
        'refusal': 'CBManagers active with global permissions',
      });
      expect(odd.analyticsProperties['picker_central'], 'unknown');
      expect(odd.analyticsProperties['bluetooth_permission'], 'unknown');
      expect(odd.analyticsProperties['picker_refusal'], 'other');
      final plain = AccessoryPick.fromNative({'outcome': 'unavailable', 'error': 'session_inactive'});
      for (final key in ['picker_central', 'bluetooth_permission', 'picker_refusal']) {
        expect(plain.analyticsProperties.containsKey(key), isFalse);
      }
    });

    test('a sheet reports what its discovery found, as bounded counts with no identifier or name', () {
      final empty = AccessoryPick.fromNative({
        'outcome': 'cancelled',
        'discovery': {'filtered': true, 'found': 0, 'rows': 0, 'byEntry': {}, 'byKind': {}},
      });
      expect(empty.analyticsProperties, {
        'outcome': 'cancelled',
        'known': false,
        'discovery_filtered': true,
        'found_count': 0,
        'rows_shown': 0,
        'picker_empty': true,
      });

      // Two pendants: one found by its name, whose advertisement lacks the Limitless service (picked),
      // and one by its service.
      final byName = AccessoryPick.fromNative({
        'outcome': 'picked',
        'bluetoothId': 'aa-bb',
        'companyId': 0xFFFF,
        'bluetoothName': 'Pendant',
        'discovery': {
          'filtered': true,
          'found': 2,
          'rows': 2,
          'byEntry': {'limitless_name': 1, 'limitless_service': 1, 'AA-BB private': 3},
          'byKind': {'name': 1, 'service': 1, 'Pendant': 1},
          'limitlessAdService': 1,
          'limitlessAdNoService': 1,
        },
      });
      expect(byName.device!.type, DeviceType.limitless);
      final props = byName.analyticsProperties;
      expect(props, containsPair('discovery_filtered', true));
      expect(props, containsPair('found_count', 2));
      expect(props, containsPair('rows_shown', 2));
      expect(props, containsPair('found_limitless_name', 1));
      expect(props, containsPair('found_limitless_service', 1));
      expect(props, containsPair('found_kind_name', 1));
      expect(props, containsPair('found_kind_service', 1));
      expect(props, containsPair('limitless_ad_service', 1));
      expect(props, containsPair('limitless_ad_no_service', 1));
      expect(props.containsKey('picker_empty'), isFalse, reason: 'only a closed sheet can be empty');
      expect(props.toString(), isNot(contains('AA-BB')));
      expect(props.keys.where((key) => key.contains('Pendant')), isEmpty);

      // Counts are clamped; below iOS 26.1 nothing was observed, and that is all it says.
      final clamped = AccessoryDiscovery.fromNative({'filtered': true, 'found': 9999, 'rows': -4})!;
      expect(clamped.found, AccessoryDiscovery.cap);
      expect(clamped.rows, 0);
      expect(
        AccessoryPick.fromNative({
          'outcome': 'cancelled',
          'discovery': {'filtered': false, 'found': 0},
        }).analyticsProperties,
        {'outcome': 'cancelled', 'known': false, 'discovery_filtered': false},
      );
      expect(AccessoryDiscovery.fromNative({'found': 3}), isNull);
      expect(AccessoryDiscovery.fromNative('discovery'), isNull);
      // A refused sheet carries no discovery: nothing is added.
      expect(
        AccessoryPick.fromNative({'outcome': 'unavailable', 'error': 'session_inactive'}).analyticsProperties.keys,
        isNot(contains('discovery_filtered')),
      );
    });

    test('other outcomes', () {
      expect(AccessoryPick.fromNative({'outcome': 'cancelled'}).outcome, AccessoryPickOutcome.cancelled);
      expect(AccessoryPick.fromNative({'outcome': 'failed', 'error': 'ASErrorDomain:150'}).error, 'ASErrorDomain:150');
      expect(AccessoryPick.fromNative({'outcome': 'unavailable'}).outcome, AccessoryPickOutcome.unavailable);
      expect(AccessoryPick.fromNative(null).outcome, AccessoryPickOutcome.unavailable);
      expect(AccessoryPick.fromNative({'outcome': 'picked'}).outcome, AccessoryPickOutcome.failed);
    });
  });

  group('AccessorySetup', () {
    test('Android and other platforms never reach the native session', () async {
      final calls = <String>[];
      final setup = AccessorySetup(isIOS: false, invoke: (method, [args]) async => calls.add(method));
      expect(await setup.isActive(), isFalse);
      expect(setup.isActiveSync, isFalse);
      expect((await setup.pick()).outcome, AccessoryPickOutcome.unavailable);
      expect(await setup.remove('A1B2C3D4-0000-4000-8000-000000000001'), isFalse);
      expect(await setup.accessoryIds(), isEmpty);
      expect(calls, isEmpty);
    });

    test('iOS 17 and older (no AccessorySetupKit) stay on the scan path', () async {
      final calls = <String>[];
      final setup = AccessorySetup(
        isIOS: true,
        invoke: (method, [args]) async {
          calls.add(method);
          return method == 'isSupported' ? false : null;
        },
      );
      expect(await setup.isActive(), isFalse);
      expect((await setup.pick()).outcome, AccessoryPickOutcome.unavailable);
      expect(calls, ['isSupported']);
    });

    test('iOS 18+: resolves once, then picks, lists and removes through the session', () async {
      final calls = <(String, Object?)>[];
      final setup = AccessorySetup(
        isIOS: true,
        invoke: (method, [args]) async {
          calls.add((method, args));
          return switch (method) {
            'isSupported' => true,
            'pick' => {
                'outcome': 'picked',
                'bluetoothId': 'A1B2C3D4-0000-4000-8000-000000000001',
                'serviceUuid': limitlessServiceUuid,
              },
            'status' => {
                'accessories': [
                  {'bluetoothId': 'a1b2c3d4-0000-4000-8000-000000000001', 'state': 'authorized'},
                  {'name': 'no id yet'},
                ],
              },
            'remove' => {'removed': true, 'found': true},
            _ => null,
          };
        },
      );
      expect(setup.isActiveSync, isNull);
      expect(await setup.isActive(), isTrue);
      expect(await setup.isActive(), isTrue);
      expect(setup.isActiveSync, isTrue);
      final pick = await setup.pick(preferKnownExcluding: ['X']);
      expect(pick.device!.type, DeviceType.limitless);
      expect(await setup.accessoryIds(), ['A1B2C3D4-0000-4000-8000-000000000001']);
      expect(await setup.remove('A1B2C3D4-0000-4000-8000-000000000001'), isTrue);
      expect(calls.where((c) => c.$1 == 'isSupported'), hasLength(1));
      expect(calls.firstWhere((c) => c.$1 == 'pick').$2, {
        'preferKnownExcluding': ['X'],
      });
    });

    test('a channel failure reads as unavailable, not as a crash', () async {
      final setup = AccessorySetup(
        isIOS: true,
        invoke: (method, [args]) async {
          if (method == 'isSupported') return true;
          throw StateError('channel down');
        },
      );
      expect((await setup.pick()).outcome, AccessoryPickOutcome.unavailable);
      expect(await setup.remove('A'), isFalse);
      expect(await setup.removeAll(), 0);
    });

    test('debug-log breadcrumbs carry counts and codes, never an identifier or a device name', () async {
      const id = 'A1B2C3D4-0000-4000-8000-000000000001';
      final logged = <Map<String, Object?>>[];
      final setup = AccessorySetup(
        isIOS: true,
        debugLog: logged.add,
        invoke: (method, [args]) async => switch (method) {
          'isSupported' => true,
          'status' => {
              'active': true,
              'accessories': [
                {'bluetoothId': id, 'state': 'authorized', 'name': 'Alex’s Omi', 'serviceUuid': omiServiceUuid},
                {'bluetoothId': 'B1B2C3D4-0000-4000-8000-000000000002', 'state': 'awaitingAuthorization'},
              ],
            },
          'pick' => {
              'outcome': 'unavailable',
              'error': 'ASErrorDomain:550',
              'stage': 'show_picker',
              'refusal': 'central_alive',
              'central': 'released',
              'bluetooth': 'allowed',
              'retry': 'failed',
            },
          'remove' => {'removed': false, 'found': true, 'error': 'ASErrorDomain:$id'},
          'removeAll' => {'found': 2, 'removed': 1, 'failed': 1, 'reconnectTargets': 3},
          _ => null,
        },
      );
      expect(await setup.authorizedDevices(savedBluetoothId: id), hasLength(1));
      await setup.pick();
      await setup.pick(preferKnownExcluding: [id]);
      await setup.remove(id);
      expect(await setup.removeAll(), 1);

      expect(logged[0], {
        'action': 'status',
        'active': true,
        'accessories': 2,
        'authorized_count': 1,
        'saved_authorized': true,
      });
      expect(logged[1], containsPair('action', 'pick'));
      expect(logged[1], containsPair('has_exclude', false));
      expect(logged[1], containsPair('outcome', 'unavailable'));
      expect(logged[1], containsPair('known', false));
      expect(logged[1], containsPair('error', 'ASErrorDomain:550'));
      expect(logged[1], containsPair('stage', 'show_picker'));
      expect(logged[1], containsPair('picker_refusal', 'central_alive'));
      expect(logged[1], containsPair('picker_central', 'released'));
      expect(logged[1], containsPair('bluetooth_permission', 'allowed'));
      expect(logged[1], containsPair('picker_retry', 'failed'));
      expect(logged[2], containsPair('has_exclude', true));
      expect(logged[3], {'action': 'remove', 'removed': false, 'found': true, 'error': 'native_error'});
      expect(logged[4], {'action': 'remove_all', 'found': 2, 'removed': 1, 'failed': 1, 'reconnect_targets': 3});
      final text = logged.toString();
      expect(text, isNot(contains('A1B2C3D4')));
      expect(text, isNot(contains('B1B2C3D4')));
      expect(text, isNot(contains('Alex')));
    });

    test('removeAll reaches native on every iOS version, never off iOS', () async {
      final calls = <String>[];
      final ios17 = AccessorySetup(
        isIOS: true,
        debugLog: (_) {},
        invoke: (method, [args]) async {
          calls.add(method);
          return switch (method) {
            'isSupported' => false,
            'removeAll' => {'found': 0, 'removed': 0, 'failed': 0, 'reconnectTargets': 1},
            _ => null,
          };
        },
      );
      expect(await ios17.removeAll(), 0);
      expect(calls, ['removeAll'], reason: 'saved-reconnect targets exist before iOS 18 too');
      final android =
          AccessorySetup(isIOS: false, debugLog: (_) {}, invoke: (method, [args]) async => calls.add(method));
      expect(await android.removeAll(), 0);
      expect(calls, ['removeAll']);
    });
  });

  test('a device built from a pick connects like a scanned Bluetooth device', () {
    final device = AccessoryPick.fromNative({
      'outcome': 'picked',
      'bluetoothId': 'A1B2C3D4-0000-4000-8000-000000000009',
      'serviceUuid': fieldyServiceUuid,
      'name': 'Fieldy',
    }).device!;
    expect(device.locator?.kind, TransportKind.bluetooth);
    expect(device.locator?.bluetoothId, device.id);
  });

  group('a saved pendant from before AccessorySetupKit (SCA-6563)', () {
    const savedId = 'A1B2C3D4-0000-4000-8000-000000000001';
    BtDevice saved({String id = savedId, DeviceLocator? locator}) => BtDevice(
          name: 'Omi',
          id: id,
          type: DeviceType.omi,
          rssi: 0,
          locator: locator ?? DeviceLocator.bluetooth(deviceId: id),
        );
    AccessorySetup session(List<String> held, List<String> calls,
            {bool supported = true, String state = 'authorized'}) =>
        AccessorySetup(
          isIOS: true,
          invoke: (method, [args]) async {
            calls.add(method);
            return switch (method) {
              'isSupported' => supported,
              'status' => {
                  'accessories': [
                    for (final id in held) {'bluetoothId': id.toLowerCase(), 'state': state},
                  ],
                },
              'pick' => {'outcome': 'picked', 'bluetoothId': savedId, 'serviceUuid': omiServiceUuid},
              _ => null,
            };
          },
        );

    test('one the session does not hold needs the picker; one it holds does not', () async {
      final calls = <String>[];
      expect(await session(const [], calls).needsAuthorization(savedId), isTrue);
      expect(await session(const [savedId], calls).needsAuthorization(savedId), isFalse, reason: 'case-insensitive');
      expect(await session(const [savedId], calls, supported: false).needsAuthorization(savedId), isFalse);
      expect(await session(const [], calls).needsAuthorization(''), isFalse);
      expect(await session(const [savedId], calls, state: 'unauthorized').needsAuthorization(savedId), isTrue,
          reason: 'an entry iOS reports unauthorized is still unreachable');
      expect(
          await session(const [savedId], calls, state: 'awaitingAuthorization').needsAuthorization(savedId), isFalse);
    });

    test('a status the channel cannot answer never opens the picker', () async {
      final setup = AccessorySetup(
        isIOS: true,
        invoke: (method, [args]) async => method == 'isSupported' ? true : throw StateError('channel'),
      );
      expect(await setup.needsAuthorization(savedId), isFalse);
    });

    test('Connect on an unheld saved pendant opens the picker; a held one reconnects directly', () async {
      final calls = <String>[];
      final pick = await session(const [], calls).authorizeSaved(saved());
      expect(pick?.outcome, AccessoryPickOutcome.picked);
      expect(pick?.bluetoothId, savedId);
      expect(calls, ['isSupported', 'status', 'pick']);

      calls.clear();
      expect(await session(const [savedId], calls).authorizeSaved(saved()), isNull);
      expect(calls, isNot(contains('pick')));
    });

    test('devices outside the BLE stack are never offered to the picker', () async {
      final calls = <String>[];
      final watch = saved(locator: DeviceLocator.watchConnectivity());
      expect(await session(const [], calls).authorizeSaved(watch), isNull);
      expect(calls, isEmpty);
    });
  });

  group('set-up devices for the Connect list', () {
    test('authorizedDevices lists authorized, known device types once each', () async {
      final setup = AccessorySetup(
        isIOS: true,
        invoke: (method, [args]) async => switch (method) {
          'isSupported' => true,
          'status' => {
              'accessories': [
                {
                  'bluetoothId': 'aaaa-1',
                  'name': 'Omi',
                  'state': 'authorized',
                  'serviceUuid': '19B10000-E8F2-537E-4F6C-D104768A1214'
                },
                {
                  'bluetoothId': 'AAAA-1',
                  'name': 'Omi',
                  'state': 'authorized',
                  'serviceUuid': '19B10000-E8F2-537E-4F6C-D104768A1214'
                },
                {
                  'bluetoothId': 'bbbb-2',
                  'name': 'Omi',
                  'state': 'awaitingAuthorization',
                  'serviceUuid': '19B10000-E8F2-537E-4F6C-D104768A1214'
                },
                {'bluetoothId': 'cccc-3', 'name': 'Thing', 'state': 'authorized', 'serviceUuid': '180F'},
              ],
            },
          _ => null,
        },
      );
      final devices = await setup.authorizedDevices();
      expect(devices.map((d) => d.id.toUpperCase()), ['AAAA-1']);
      expect(devices.single.type, DeviceType.omi);
    });

    test('nearby passes the ids and window through and upper-cases the answer', () async {
      Object? sent;
      final setup = AccessorySetup(
        isIOS: true,
        invoke: (method, [args]) async {
          if (method == 'isSupported') return true;
          if (method == 'nearby') {
            sent = args;
            return {'aaaa-1': -61, 'bbbb-2': 0, 'junk': 'x'};
          }
          return null;
        },
      );
      final seen = await setup.nearby(['AAAA-1', 'BBBB-2'], seconds: 2);
      expect(sent, {
        'ids': ['AAAA-1', 'BBBB-2'],
        'seconds': 2
      });
      expect(seen, {'AAAA-1': -61, 'BBBB-2': 0});
      expect(await setup.nearby(const []), isEmpty);
    });
  });

  test('session counts ordinary closes separately and bounds observed picker time and empty attempts', () {
    final session = AccessoryPickerSession();
    const closed = AccessoryPick(AccessoryPickOutcome.cancelled);
    const empty = AccessoryPick(AccessoryPickOutcome.cancelled, discovery: AccessoryDiscovery(filtered: true));
    expect(session.record(closed, Duration.zero), {
      'outcome': 'cancelled',
      'known': false,
      'closed_count': 1,
      'empty_attempt_count': 0,
    });
    expect(session.record(const AccessoryPick(AccessoryPickOutcome.unavailable), Duration.zero),
        isNot(contains('closed_count')));
    final first = session.record(empty, const Duration(milliseconds: 1234));
    expect(first['duration_ms'], 1234);
    expect(first['closed_count'], 2);
    expect(first['empty_attempt_count'], 1);
    expect(session.record(empty, const Duration(hours: 1))['duration_ms'], 300000);
    for (var i = 0; i < 55; i++) {
      session.record(empty, Duration.zero);
    }
    expect(session.emptyAttempts, 50);
  });
}
