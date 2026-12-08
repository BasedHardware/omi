// Dart side of the AccessorySetupKit bridge: the catalog of device descriptors offered to Apple's
// picker and the calls that show it, migrate already-paired peripherals, and map picks back to devices.
import 'dart:async';
import 'dart:io';

import 'package:flutter/foundation.dart';
import 'package:flutter/services.dart';

import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/services/devices/discovery/device_locator.dart';
import 'package:omi/services/devices/models.dart';
import 'package:omi/utils/analytics/registry/events.g.dart';
import 'package:omi/utils/logger.dart';

/// One discovery descriptor Apple's accessory picker offers, and the device type it maps back to.
@immutable
class AccessoryCatalogEntry {
  const AccessoryCatalogEntry({required this.deviceType, required this.name, this.serviceUuid, this.companyId});

  final DeviceType deviceType;

  /// The product name on the sheet (a brand name, not localized).
  final String name;
  final String? serviceUuid;
  final int? companyId;
}

/// Every BLE device type the app pairs, as AccessorySetupKit descriptors.
///
/// Mirrors `OmiAccessoryCatalog` in `ios/Runner/Ble/OmiAccessorySetupPlugin.swift`; each service UUID
/// and company id is declared in both Info plists (`test/services/devices/accessory_setup_test.dart`
/// holds the three in step). Apple Watch (WatchConnectivity) and Ray-Ban Meta (Meta's SDK) do not
/// pair over the app's BLE stack and keep their own paths. OmiGlass advertises the Omi service and
/// is told apart after connecting, as with a scanned device.
abstract final class AccessoryCatalog {
  static const entries = <AccessoryCatalogEntry>[
    AccessoryCatalogEntry(deviceType: DeviceType.omi, name: 'Omi', serviceUuid: omiServiceUuid),
    AccessoryCatalogEntry(
      deviceType: DeviceType.limitless,
      name: 'Limitless Pendant',
      serviceUuid: limitlessServiceUuid,
    ),
    AccessoryCatalogEntry(deviceType: DeviceType.plaud, name: 'PLAUD', serviceUuid: plaudServiceUuid),
    AccessoryCatalogEntry(deviceType: DeviceType.plaud, name: 'PLAUD NotePin', companyId: plaudCompanyId),
    AccessoryCatalogEntry(deviceType: DeviceType.bee, name: 'Bee', serviceUuid: beeServiceUuid),
    AccessoryCatalogEntry(deviceType: DeviceType.fieldy, name: 'Fieldy', serviceUuid: fieldyServiceUuid),
    AccessoryCatalogEntry(deviceType: DeviceType.friendPendant, name: 'Friend', serviceUuid: friendPendantServiceUuid),
  ];

  /// PLAUD's Bluetooth company id (NotePin S advertises only its manufacturer data).
  static const plaudCompanyId = 0x005D;

  /// Paired outside the app's BLE stack, so never offered by the picker.
  static const nonBleTypes = {DeviceType.appleWatch, DeviceType.raybanMeta};

  /// The device type for an accessory the picker authorized, from the descriptor it matched.
  static DeviceType? deviceTypeFor({String? serviceUuid, int? companyId}) {
    final service = serviceUuid == null ? null : normalizeUuid(serviceUuid);
    for (final entry in entries) {
      if (service != null && entry.serviceUuid != null && normalizeUuid(entry.serviceUuid!) == service) {
        return entry.deviceType;
      }
    }
    for (final entry in entries) {
      if (companyId != null && entry.companyId == companyId) return entry.deviceType;
    }
    return null;
  }

  /// CoreBluetooth shortens Bluetooth-base UUIDs to 16 bits ("1910"); compare the full lowercase form.
  static String normalizeUuid(String uuid) {
    final value = uuid.trim().toLowerCase();
    if (value.length == 4) return '0000$value-0000-1000-8000-00805f9b34fb';
    if (value.length == 8) return '$value-0000-1000-8000-00805f9b34fb';
    return value;
  }
}

/// How a pick from Apple's accessory picker ended.
enum AccessoryPickOutcome {
  /// A device was chosen (or one already set up for this app was handed back): [AccessoryPick.device].
  picked,

  /// The person closed the picker.
  cancelled,

  /// The picker showed but setting up the chosen device failed.
  failed,

  /// The picker could not be shown (not iOS 18+, the session inactive, another sheet up).
  unavailable,
}

@immutable
class AccessoryPick {
  const AccessoryPick(this.outcome, {this.device, this.known = false, this.error});

  final AccessoryPickOutcome outcome;

  /// The device to connect, keyed by its CoreBluetooth identifier (the same id a scan reports).
  final BtDevice? device;

  /// Handed back without showing the picker: already set up for this app.
  final bool known;
  final String? error;

  // Keep channel exception descriptions and any future free-form reasons out of analytics.
  static final _askError = RegExp(r'^ASErrorDomain:-?[0-9]{1,10}$');
  static const _reasons = {
    'busy_migrating',
    'session_inactive',
    'stale',
    'superseded',
    'no_id',
    'unknown_descriptor',
    'unsupported',
    'channel_error',
    'native_error',
  };

  Map<String, Object> get analyticsProperties {
    final reason = error;
    return {
      'outcome': outcome.name,
      if (device != null) 'device_type': device!.type.name,
      'known': known,
      if (reason != null) 'error': _reasons.contains(reason) || _askError.hasMatch(reason) ? reason : 'unknown_error',
    };
  }

  String? get bluetoothId => device?.id;

  /// Parses the native `pick` result. A picked accessory whose descriptor maps to no device type
  /// (a catalog drift) is reported as failed rather than connected under a guessed type.
  static AccessoryPick fromNative(Map<Object?, Object?>? result) {
    final outcome = result?['outcome'];
    final error = result?['error'] as String?;
    switch (outcome) {
      case 'picked':
        final id = result?['bluetoothId'];
        if (id is! String || id.isEmpty) return AccessoryPick(AccessoryPickOutcome.failed, error: error ?? 'no_id');
        final type = AccessoryCatalog.deviceTypeFor(
          serviceUuid: result?['serviceUuid'] as String?,
          companyId: (result?['companyId'] as num?)?.toInt(),
        );
        if (type == null) return const AccessoryPick(AccessoryPickOutcome.failed, error: 'unknown_descriptor');
        final name = (result?['name'] as String?)?.trim();
        return AccessoryPick(
          AccessoryPickOutcome.picked,
          known: result?['known'] == true,
          device: BtDevice(
            name: name == null || name.isEmpty ? _defaultName(type) : name,
            id: id.toUpperCase(),
            type: type,
            rssi: 0,
            locator: DeviceLocator.bluetooth(deviceId: id.toUpperCase()),
          ),
        );
      case 'cancelled':
        return AccessoryPick(AccessoryPickOutcome.cancelled, error: error);
      case 'failed':
        return AccessoryPick(AccessoryPickOutcome.failed, error: error);
      default:
        return AccessoryPick(AccessoryPickOutcome.unavailable, error: error);
    }
  }

  static String _defaultName(DeviceType type) => AccessoryCatalog.entries
      .firstWhere((e) => e.deviceType == type, orElse: () => AccessoryCatalog.entries.first)
      .name;
}

/// An event the native session reports on its own (`onEvent`).
@immutable
class AccessoryEvent {
  const AccessoryEvent(this.name, this.payload);

  /// `accessoryAdded`, `accessoryChanged`, `accessoryRemoved`, `migrationFinished` or `migrationTelemetry`.
  final String name;
  final Map<Object?, Object?> payload;

  List<String> ids(String key) => (payload[key] as List?)?.whereType<String>().toList() ?? const [];

  AccessorySetupMigration? get migrationTelemetry {
    if (name != 'migrationTelemetry') return null;
    int? boundedInt(String key, int low, int high) {
      final value = payload[key];
      return value is int && value >= low && value <= high ? value : null;
    }

    return AccessorySetupMigration(
      reason: AccessorySetupMigrationReason.values.firstWhere(
        (reason) => reason.wireName == payload['reason'],
        orElse: () => AccessorySetupMigrationReason.unknown,
      ),
      migratedCount: boundedInt('migrated_count', 0, 100) ?? 0,
      remainingCount: boundedInt('remaining_count', 0, 100) ?? 0,
      attempts: boundedInt('attempts', 0, 3) ?? 0,
      pickerStarted: payload['picker_started'] == true,
      error: boundedInt('error', -9999, 9999),
      bluetoothPermission: AccessorySetupMigrationBluetoothPermission.values.firstWhere(
        (permission) => permission.wireName == payload['bluetooth_permission'],
        orElse: () => AccessorySetupMigrationBluetoothPermission.unknown,
      ),
      authorizedCount: boundedInt('authorized_count', 0, 100),
    );
  }
}

typedef AccessoryInvoke = Future<Object?> Function(String method, [Object? arguments]);

/// Apple's AccessorySetupKit for every BLE device the app pairs, iOS 18+ (native:
/// `ios/Runner/Ble/OmiAccessorySetupPlugin.swift`).
///
/// On iOS 18+ builds that declare it, the picker is the only way to authorize a device: the app has
/// no Bluetooth permission to ask for, and the system shows the app's devices under Settings → the
/// app → Accessories. [isActive] is then true and pairing connects the picked device by its
/// identifier instead of scanning. Android and iOS 17 and older report false and keep the scan list.
class AccessorySetup {
  AccessorySetup({bool? isIOS, AccessoryInvoke? invoke, MethodChannel? channel})
      : _isIOS = isIOS ?? (!kIsWeb && Platform.isIOS),
        _channel = channel ?? (invoke == null ? const MethodChannel('com.omi/accessory_setup') : null),
        _invokeOverride = invoke;

  static AccessorySetup _instance = AccessorySetup();
  static AccessorySetup get instance => _instance;

  @visibleForTesting
  static set instance(AccessorySetup value) => _instance = value;

  final bool _isIOS;
  final MethodChannel? _channel;
  final AccessoryInvoke? _invokeOverride;
  final StreamController<AccessoryEvent> _events = StreamController<AccessoryEvent>.broadcast();
  bool? _active;
  Future<bool>? _activeFuture;
  bool _listening = false;

  Stream<AccessoryEvent> get events => _events.stream;

  /// The cached answer of [isActive], or null before it resolved.
  bool? get isActiveSync => _isIOS ? _active : false;

  Future<Object?> _invoke(String method, [Object? arguments]) {
    final override = _invokeOverride;
    if (override != null) return override(method, arguments);
    return _channel!.invokeMethod<Object?>(method, arguments);
  }

  /// Registers for native events once (migration finished, a device removed in Settings).
  void listen() {
    final channel = _channel;
    if (!_isIOS || _listening || channel == null) return;
    _listening = true;
    channel.setMethodCallHandler((call) async {
      if (call.method != 'onEvent') return null;
      final payload = call.arguments is Map ? call.arguments as Map<Object?, Object?> : const <Object?, Object?>{};
      final name = payload['event'];
      if (name is String) _events.add(AccessoryEvent(name, payload));
      return null;
    });
    // The native session can settle before this Dart handler exists.
    unawaited(_listenForMigrationTelemetry());
  }

  Future<void> _listenForMigrationTelemetry() async {
    try {
      await _invoke('listenForMigrationTelemetry');
    } catch (e) {
      Logger.debug('AccessorySetup telemetry listener unavailable: ${e.runtimeType}');
    }
  }

  @visibleForTesting
  void emitForTesting(AccessoryEvent event) => _events.add(event);

  /// True on iOS 18+ builds that declare AccessorySetupKit for Bluetooth.
  Future<bool> isActive() {
    if (!_isIOS) return SynchronousFuture(false);
    final cached = _active;
    if (cached != null) return SynchronousFuture(cached);
    return _activeFuture ??= () async {
      try {
        final supported = await _invoke('isSupported') == true;
        _active = supported;
        return supported;
      } catch (e) {
        Logger.debug('AccessorySetup.isSupported failed: $e');
        _activeFuture = null;
        return false;
      }
    }();
  }

  /// Ids of the devices the session holds for this app, authorized or still being authorized.
  Future<List<String>> accessoryIds() async {
    if (!await isActive()) return const [];
    try {
      final status = await _invoke('status');
      final accessories = status is Map ? status['accessories'] : null;
      if (accessories is! List) return const [];
      return [
        for (final accessory in accessories)
          if (accessory is Map && accessory['bluetoothId'] is String)
            (accessory['bluetoothId'] as String).toUpperCase(),
      ];
    } catch (e) {
      Logger.debug('AccessorySetup.status failed: $e');
      return const [];
    }
  }

  /// Every device the session holds for this app and has finished authorizing, as connectable
  /// devices (the same mapping a pick uses). An accessory whose descriptor maps to no device type is
  /// left out rather than guessed.
  Future<List<BtDevice>> authorizedDevices({
    String? savedBluetoothId,
    void Function(bool authorized)? onSavedAuthorization,
  }) async {
    if (!await isActive()) return const [];
    try {
      final status = await _invoke('status');
      final accessories = status is Map ? status['accessories'] : null;
      if (accessories is! List) return const [];
      // An inactive session or a failed status call cannot establish a mismatch.
      if (status is Map && status['active'] == true && savedBluetoothId != null && savedBluetoothId.isNotEmpty) {
        final savedId = savedBluetoothId.toUpperCase();
        onSavedAuthorization?.call(
          accessories.any(
            (accessory) =>
                accessory is Map &&
                accessory['state'] == 'authorized' &&
                (accessory['bluetoothId'] is String && (accessory['bluetoothId'] as String).toUpperCase() == savedId),
          ),
        );
      }
      final devices = <BtDevice>[];
      final seen = <String>{};
      for (final accessory in accessories) {
        if (accessory is! Map || accessory['state'] != 'authorized') continue;
        final pick = AccessoryPick.fromNative({...accessory, 'outcome': 'picked', 'known': true});
        final device = pick.device;
        if (device != null && seen.add(device.id)) devices.add(device);
      }
      return devices;
    } catch (e) {
      Logger.debug('AccessorySetup.status failed: $e');
      return const [];
    }
  }

  /// Which of [ids] are near the phone, with their signal strength (0 when the phone already holds a
  /// link to it, which stops it advertising). Takes about [seconds]; empty when Bluetooth is off.
  Future<Map<String, int>> nearby(List<String> ids, {double seconds = 3}) async {
    if (ids.isEmpty || !await isActive()) return const {};
    try {
      final result = await _invoke('nearby', {'ids': ids, 'seconds': seconds});
      if (result is! Map) return const {};
      return {
        for (final entry in result.entries)
          if (entry.key is String && entry.value is num)
            (entry.key as String).toUpperCase(): (entry.value as num).toInt(),
      };
    } catch (e) {
      Logger.debug('AccessorySetup.nearby failed: $e');
      return const {};
    }
  }

  /// Shows Apple's picker with every device type in [AccessoryCatalog].
  ///
  /// With [preferKnownExcluding], an authorized device already set up for this app and not in that
  /// list is handed back without the picker (the picker would hide it).
  ///
  /// Every matching device in normal Bluetooth range is offered, not only the one touching the phone.
  Future<AccessoryPick> pick({List<String>? preferKnownExcluding}) async {
    if (!await isActive()) return const AccessoryPick(AccessoryPickOutcome.unavailable, error: 'unsupported');
    try {
      final result = await _invoke('pick', {
        if (preferKnownExcluding != null) 'preferKnownExcluding': preferKnownExcluding,
      });
      return AccessoryPick.fromNative(result is Map ? result : null);
    } catch (e) {
      Logger.debug('AccessorySetup.pick failed: $e');
      return const AccessoryPick(AccessoryPickOutcome.unavailable, error: 'channel_error');
    }
  }

  /// Removes a device from the app's accessories (Forget Device). False when it was not one, or on
  /// iOS 17 and older and Android, where there is nothing to remove.
  Future<bool> remove(String bluetoothId) async {
    if (bluetoothId.isEmpty || !await isActive()) return false;
    try {
      final result = await _invoke('remove', {'bluetoothId': bluetoothId});
      return result is Map && result['removed'] == true;
    } catch (e) {
      Logger.debug('AccessorySetup.remove failed: $e');
      return false;
    }
  }
}

int _pickerClosedThisSession = 0;

/// A pick's analytics properties; a closed picker also counts how many times it was closed since the
/// app started (`closed_count`), so repeated closes read apart from one.
Map<String, Object> accessoryPickAnalytics(AccessoryPick pick) {
  if (pick.outcome != AccessoryPickOutcome.cancelled) return pick.analyticsProperties;
  return {...pick.analyticsProperties, 'closed_count': ++_pickerClosedThisSession};
}

@visibleForTesting
void resetAccessoryPickerClosedCount() => _pickerClosedThisSession = 0;
