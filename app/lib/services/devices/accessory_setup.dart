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
import 'package:omi/utils/debug_log_manager.dart';
import 'package:omi/utils/logger.dart';

/// One discovery descriptor Apple's accessory picker offers, and the device type it maps back to.
@immutable
class AccessoryCatalogEntry {
  const AccessoryCatalogEntry({
    required this.deviceType,
    required this.name,
    this.serviceUuid,
    this.companyId,
    this.bluetoothName,
    this.keySuffix,
  });

  final DeviceType deviceType;

  /// The product name on the sheet (a brand name, not localized).
  final String name;
  final String? serviceUuid;
  final int? companyId;

  /// An over-the-air name substring. Apple requires a company id or service UUID beside it and matches
  /// them together.
  final String? bluetoothName;

  /// Disambiguates two descriptors of one device type and kind so each keeps a unique telemetry key.
  /// The Bee has two `service` descriptors (its 16-bit advertised service and its full 128-bit GATT
  /// service), so the short one carries `keySuffix: 'short'` (native `Entry.keySuffix`).
  final String? keySuffix;

  /// How the descriptor finds the device: `service`, `name` (with a company id) or `company`.
  String get kind => bluetoothName != null
      ? 'name'
      : serviceUuid != null
          ? 'service'
          : 'company';

  /// The entry in pick telemetry, e.g. `limitless_name` (native `Entry.key`).
  String get key => '${deviceType.name}_$kind${keySuffix == null ? '' : '_$keySuffix'}';
}

/// Every BLE device type the app pairs, as AccessorySetupKit descriptors.
///
/// Mirrors `OmiAccessoryCatalog` in `ios/Runner/Ble/OmiAccessorySetupPlugin.swift`; each service UUID,
/// company id and name is declared in both Info plists (`test/services/devices/accessory_setup_test.dart`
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
    // The same pendant by its over-the-air name, for pendants the service descriptor never finds
    // (omi#27313). Native offers it only on iOS 26.1+, where the app lists finds itself.
    AccessoryCatalogEntry(
      deviceType: DeviceType.limitless,
      name: 'Limitless Pendant',
      companyId: limitlessCompanyId,
      bluetoothName: limitlessBluetoothName,
    ),
    AccessoryCatalogEntry(deviceType: DeviceType.plaud, name: 'PLAUD', serviceUuid: plaudServiceUuid),
    AccessoryCatalogEntry(deviceType: DeviceType.plaud, name: 'PLAUD NotePin', companyId: plaudCompanyId),
    AccessoryCatalogEntry(deviceType: DeviceType.bee, name: 'Bee', serviceUuid: beeServiceUuid),
    // A factory-reset Bee advertises its 16-bit short service, not the full one above, so the picker
    // needs a descriptor for each (on iOS 18+ there is no scan behind the sheet). Mirrors the second
    // Bee entry in OmiAccessoryCatalog (native).
    AccessoryCatalogEntry(
        deviceType: DeviceType.bee, name: 'Bee', serviceUuid: beeAdvertisedServiceUuid, keySuffix: 'short'),
    AccessoryCatalogEntry(deviceType: DeviceType.fieldy, name: 'Fieldy', serviceUuid: fieldyServiceUuid),
    AccessoryCatalogEntry(deviceType: DeviceType.friendPendant, name: 'Friend', serviceUuid: friendPendantServiceUuid),
  ];

  /// PLAUD's Bluetooth company id (NotePin S advertises only its manufacturer data).
  static const plaudCompanyId = 0x005D;

  /// A Limitless Pendant advertises the name "Pendant" and manufacturer data under company id 0xFFFF.
  static const limitlessCompanyId = 0xFFFF;
  static const limitlessBluetoothName = 'Pendant';

  /// Telemetry keys of the entries ([AccessoryCatalogEntry.key]).
  static final entryKeys = {for (final entry in entries) entry.key};

  /// Paired outside the app's BLE stack, so never offered by the picker.
  static const nonBleTypes = {DeviceType.appleWatch, DeviceType.raybanMeta};

  /// The device type for an accessory the picker authorized, from the descriptor it matched: by service
  /// UUID, else by company id and the name beside it. A descriptor that comes back without its name
  /// still maps by company id alone.
  static DeviceType? deviceTypeFor({String? serviceUuid, int? companyId, String? bluetoothName}) {
    final service = serviceUuid == null ? null : normalizeUuid(serviceUuid);
    for (final entry in entries) {
      if (service != null && entry.serviceUuid != null && normalizeUuid(entry.serviceUuid!) == service) {
        return entry.deviceType;
      }
    }
    final name = bluetoothName == null || bluetoothName.isEmpty ? null : bluetoothName;
    for (final entry in entries) {
      if (companyId == null || entry.companyId != companyId) continue;
      if (entry.bluetoothName == null || name == null || entry.bluetoothName == name) return entry.deviceType;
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

/// What one pick's discovery found, as bounded, id-free counts (native `OmiAccessoryDiscoverySummary`).
/// On iOS 26.1+ the app lists the picker's finds itself ([filtered]); below that the sheet does and
/// none of this is observed.
@immutable
class AccessoryDiscovery {
  const AccessoryDiscovery({
    required this.filtered,
    this.found = 0,
    this.rows = 0,
    this.byEntry = const {},
    this.byKind = const {},
    this.limitlessAdService = 0,
    this.limitlessAdNoService = 0,
  });

  static const cap = 50;
  static const kinds = {'service', 'name', 'company', 'unmatched'};

  final bool filtered;

  /// Discovery events the pick received.
  final int found;

  /// Rows on the sheet after its last update. iOS reports each accessory once, so each find is a row.
  final int rows;

  /// Finds per catalog entry ([AccessoryCatalogEntry.key]) and per descriptor kind ([kinds]).
  final Map<String, int> byEntry;
  final Map<String, int> byKind;

  /// Limitless finds whose advertisement, as iOS hands it to the app, lists the Limitless service, and
  /// those whose advertisement does not.
  final int limitlessAdService;
  final int limitlessAdNoService;

  /// Null when [raw] is not a native discovery summary. Unknown keys and out-of-range counts are dropped.
  static AccessoryDiscovery? fromNative(Object? raw) {
    if (raw is! Map || raw['filtered'] is! bool) return null;
    int count(Object? value) => value is num ? value.toInt().clamp(0, cap) : 0;
    Map<String, int> counts(Object? value, Set<String> allowed) => {
          if (value is Map)
            for (final entry in value.entries)
              if (entry.key is String && allowed.contains(entry.key) && count(entry.value) > 0)
                entry.key as String: count(entry.value),
        };
    return AccessoryDiscovery(
      filtered: raw['filtered'] as bool,
      found: count(raw['found']),
      rows: count(raw['rows']),
      byEntry: counts(raw['byEntry'], AccessoryCatalog.entryKeys),
      byKind: counts(raw['byKind'], kinds),
      limitlessAdService: count(raw['limitlessAdService']),
      limitlessAdNoService: count(raw['limitlessAdNoService']),
    );
  }

  /// `picker_empty`: a closed sheet that never listed a row (the picker's own "not found" timeout, or
  /// closed before anything showed).
  Map<String, Object> analyticsProperties(AccessoryPickOutcome outcome) => {
        'discovery_filtered': filtered,
        if (filtered) ...{
          'found_count': found,
          'rows_shown': rows,
          for (final entry in byKind.entries) 'found_kind_${entry.key}': entry.value,
          for (final entry in byEntry.entries) 'found_${entry.key}': entry.value,
          if (limitlessAdService > 0) 'limitless_ad_service': limitlessAdService,
          if (limitlessAdNoService > 0) 'limitless_ad_no_service': limitlessAdNoService,
          if (outcome == AccessoryPickOutcome.cancelled) 'picker_empty': rows == 0,
        },
      };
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
  const AccessoryPick(
    this.outcome, {
    this.device,
    this.known = false,
    this.error,
    this.stage,
    this.invalidated,
    this.nativeDomain,
    this.nativeCode,
    this.appState,
    this.sessionLaunch,
    this.retry,
    this.central,
    this.bluetooth,
    this.refusal,
    this.discovery,
  });

  final AccessoryPickOutcome outcome;

  /// Older sheets do not report their rows. An unobserved dismissal is not an empty result.
  bool get empty => outcome == AccessoryPickOutcome.cancelled && discovery?.filtered == true && discovery?.rows == 0;

  /// The device to connect, keyed by its CoreBluetooth identifier (the same id a scan reports).
  final BtDevice? device;

  /// Handed back without showing the picker: already set up for this app.
  final bool known;
  final String? error;

  /// Where a pick that showed no picker stopped: `show_picker` when iOS refused the sheet (550, see
  /// [refusal]), `pick_inactive` when the session was not active.
  final String? stage;

  /// Whether iOS had invalidated the accessory session when the pick failed.
  final bool? invalidated;

  /// The native error behind the failure, when iOS supplied one (domain and code only).
  final String? nativeDomain;
  final int? nativeCode;

  /// iOS's `UIApplication` state when the pick asked for the sheet (`active`, `inactive`, `background`).
  final String? appState;

  /// How the process started: `user_launch` (active within 10 s of starting), `background_launch`
  /// (iOS started it and it became active later, or not yet) or `unknown`.
  final String? sessionLaunch;

  /// The second request after iOS refused the sheet with 550: `asked`, `shown` or `failed`.
  final String? retry;

  /// What the pick did with the app's Bluetooth central: `released` for the sheet (iOS refuses the
  /// sheet over a live one while the old app-wide Bluetooth permission is answered), `kept` (never
  /// answered, nothing to do), `busy` (a device uses it, so it stayed) or `none`.
  final String? central;

  /// The app-wide Bluetooth permission from before the picker, at the pick: `not_determined`,
  /// `allowed`, `denied` or `restricted`.
  final String? bluetooth;

  /// Which 550 iOS answered: `central_alive` (a live central with that permission answered) or
  /// `not_active` (the app was not active).
  final String? refusal;

  /// What the sheet's discovery found; null when no sheet showed.
  final AccessoryDiscovery? discovery;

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
  static const _stages = {'pick_inactive', 'migrating', 'show_picker', 'picker_invalidated', 'setup'};
  static const _appStates = {'active', 'inactive', 'background', 'unknown'};
  static const _launches = {'user_launch', 'background_launch', 'unknown'};
  static const _retries = {'asked', 'shown', 'failed'};
  static const _centrals = {'released', 'kept', 'busy', 'none'};
  static const _bluetooth = {'not_determined', 'allowed', 'denied', 'restricted', 'unknown'};
  static const _refusals = {'central_alive', 'not_active', 'other'};
  static const _nativeDomains = {'ASErrorDomain', 'NSCocoaErrorDomain', 'NSOSStatusErrorDomain', 'CBErrorDomain'};

  Map<String, Object> get analyticsProperties {
    final reason = error;
    return {
      'outcome': outcome.name,
      if (device != null) 'device_type': device!.type.name,
      'known': known,
      if (reason != null) 'error': _reasons.contains(reason) || _askError.hasMatch(reason) ? reason : 'unknown_error',
      if (stage != null) 'stage': _stages.contains(stage) ? stage! : 'unknown_stage',
      if (invalidated != null) 'invalidated': invalidated!,
      if (nativeDomain != null) 'native_domain': _nativeDomains.contains(nativeDomain) ? nativeDomain! : 'other',
      if (nativeCode != null) 'native_code': nativeCode!,
      if (appState != null) 'picker_app_state': _appStates.contains(appState) ? appState! : 'unknown',
      if (sessionLaunch != null) 'session_launch': _launches.contains(sessionLaunch) ? sessionLaunch! : 'unknown',
      if (retry != null) 'picker_retry': _retries.contains(retry) ? retry! : 'unknown',
      if (central != null) 'picker_central': _centrals.contains(central) ? central! : 'unknown',
      if (bluetooth != null) 'bluetooth_permission': _bluetooth.contains(bluetooth) ? bluetooth! : 'unknown',
      if (refusal != null) 'picker_refusal': _refusals.contains(refusal) ? refusal! : 'other',
      ...?discovery?.analyticsProperties(outcome),
    };
  }

  String? get bluetoothId => device?.id;

  /// Parses the native `pick` result. A picked accessory whose descriptor maps to no device type
  /// (a catalog drift) is reported as failed rather than connected under a guessed type.
  static AccessoryPick fromNative(Map<Object?, Object?>? result) {
    final outcome = result?['outcome'];
    final error = result?['error'] as String?;
    final stage = result?['stage'];
    final invalidated = result?['invalidated'];
    final domain = result?['nativeDomain'];
    final code = result?['nativeCode'];
    final appState = result?['appState'];
    final sessionLaunch = result?['sessionLaunch'] is String ? result!['sessionLaunch'] as String : null;
    final retry = result?['retry'] is String ? result!['retry'] as String : null;
    final central = result?['central'] is String ? result!['central'] as String : null;
    final bluetooth = result?['bluetooth'] is String ? result!['bluetooth'] as String : null;
    final refusal = result?['refusal'];
    final discovery = AccessoryDiscovery.fromNative(result?['discovery']);
    AccessoryPick failure(AccessoryPickOutcome outcome) => AccessoryPick(
          outcome,
          error: error,
          stage: stage is String ? stage : null,
          invalidated: invalidated is bool ? invalidated : null,
          nativeDomain: domain is String ? domain : null,
          nativeCode: code is num ? code.toInt() : null,
          appState: appState is String ? appState : null,
          sessionLaunch: sessionLaunch,
          retry: retry,
          central: central,
          bluetooth: bluetooth,
          refusal: refusal is String ? refusal : null,
          discovery: discovery,
        );
    switch (outcome) {
      case 'picked':
        final id = result?['bluetoothId'];
        if (id is! String || id.isEmpty) {
          return AccessoryPick(AccessoryPickOutcome.failed, error: error ?? 'no_id', discovery: discovery);
        }
        final bluetoothName = result?['bluetoothName'];
        final type = AccessoryCatalog.deviceTypeFor(
          serviceUuid: result?['serviceUuid'] as String?,
          companyId: (result?['companyId'] as num?)?.toInt(),
          bluetoothName: bluetoothName is String ? bluetoothName : null,
        );
        if (type == null) {
          return AccessoryPick(AccessoryPickOutcome.failed, error: 'unknown_descriptor', discovery: discovery);
        }
        final name = (result?['name'] as String?)?.trim();
        return AccessoryPick(
          AccessoryPickOutcome.picked,
          known: result?['known'] == true,
          sessionLaunch: sessionLaunch,
          retry: retry,
          central: central,
          bluetooth: bluetooth,
          discovery: discovery,
          device: BtDevice(
            name: name == null || name.isEmpty ? _defaultName(type) : name,
            id: id.toUpperCase(),
            type: type,
            rssi: 0,
            locator: DeviceLocator.bluetooth(deviceId: id.toUpperCase()),
          ),
        );
      case 'cancelled':
        return AccessoryPick(
          AccessoryPickOutcome.cancelled,
          error: error,
          sessionLaunch: sessionLaunch,
          retry: retry,
          central: central,
          bluetooth: bluetooth,
          discovery: discovery,
        );
      case 'failed':
        return failure(AccessoryPickOutcome.failed);
      default:
        return failure(AccessoryPickOutcome.unavailable);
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

/// Receives one `accessory_setup` breadcrumb for the debug log (`omi_debug_YYYYMMDD.log`).
typedef AccessoryDebugLog = void Function(Map<String, Object?> fields);

void _writeAccessoryDebugLog(Map<String, Object?> fields) {
  try {
    unawaited(DebugLogManager.logEvent('accessory_setup', fields).catchError((Object _) {}));
  } catch (_) {
    // Diagnostics never affect pairing.
  }
}

/// Apple's AccessorySetupKit for every BLE device the app pairs, iOS 18+ (native:
/// `ios/Runner/Ble/OmiAccessorySetupPlugin.swift`).
///
/// On iOS 18+ builds that declare it, the picker is the only way to authorize a device: the app has
/// no Bluetooth permission to ask for, and the system shows the app's devices under Settings → the
/// app → Accessories. [isActive] is then true and pairing connects the picked device by its
/// identifier instead of scanning. Android and iOS 17 and older report false and keep the scan list.
class AccessorySetup {
  AccessorySetup({bool? isIOS, AccessoryInvoke? invoke, MethodChannel? channel, AccessoryDebugLog? debugLog})
      : _isIOS = isIOS ?? (!kIsWeb && Platform.isIOS),
        _channel = channel ?? (invoke == null ? const MethodChannel('com.omi/accessory_setup') : null),
        _invokeOverride = invoke,
        _debugLog = debugLog ?? _writeAccessoryDebugLog;

  static AccessorySetup _instance = AccessorySetup();
  static AccessorySetup get instance => _instance;

  @visibleForTesting
  static set instance(AccessorySetup value) => _instance = value;

  final bool _isIOS;
  final MethodChannel? _channel;
  final AccessoryInvoke? _invokeOverride;
  final AccessoryDebugLog _debugLog;
  final StreamController<AccessoryEvent> _events = StreamController<AccessoryEvent>.broadcast();
  bool? _active;
  Future<bool>? _activeFuture;
  bool _listening = false;

  Stream<AccessoryEvent> get events => _events.stream;

  /// The cached answer of [isActive], or null before it resolved.
  bool? get isActiveSync => _isIOS ? _active : false;

  /// Mirrors a session breadcrumb into the debug log. Only counts, booleans and the bounded codes of
  /// [AccessoryPick.analyticsProperties] go in: never an identifier or a device name.
  void _breadcrumb(Map<String, Object?> fields) {
    try {
      _debugLog(fields);
    } catch (_) {
      // Diagnostics never affect pairing.
    }
  }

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

  /// Whether the app may not reach [bluetoothId] until the person adds it with Apple's picker: under
  /// AccessorySetupKit, a pendant saved before the app adopted it and never migrated (the migration
  /// sheet was declined or refused) is invisible to the app's central, so reconnecting it can only
  /// ever end "not nearby" (SCA-6563). False off iOS 18+, and when the session cannot be read.
  Future<bool> needsAuthorization(String bluetoothId) async {
    if (bluetoothId.isEmpty || !await isActive()) return false;
    try {
      final status = await _invoke('status');
      final accessories = status is Map ? status['accessories'] : null;
      if (accessories is! List) return false;
      final id = bluetoothId.toUpperCase();
      // An entry iOS reports as unauthorized is still unreachable; one awaiting authorization is
      // already on its way and the picker would not list it.
      return !accessories.any(
        (a) =>
            a is Map &&
            (a['bluetoothId'] as Object?)?.toString().toUpperCase() == id &&
            (a['state'] == 'authorized' || a['state'] == 'awaitingAuthorization'),
      );
    } catch (e) {
      Logger.debug('AccessorySetup.status failed: $e');
      return false;
    }
  }

  /// Opens Apple's picker when [saved] is a Bluetooth device the session does not hold for this app
  /// ([needsAuthorization]). Returns that pick, or null when none was needed. Picking the same
  /// pendant authorizes its saved identifier, so the saved-device reconnect can reach it again.
  Future<AccessoryPick?> authorizeSaved(BtDevice saved) async {
    if (saved.locator?.kind != TransportKind.bluetooth || !await needsAuthorization(saved.id)) return null;
    final result = await pick();
    Logger.debug(
      'AccessorySetup: saved device was not authorized; picker ${result.outcome.name}, '
      'same device: ${result.bluetoothId == saved.id.toUpperCase()}',
    );
    return result;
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
      if (accessories is! List) {
        _breadcrumb({'action': 'status', 'active': status is Map && status['active'] == true, 'accessories': 0});
        return const [];
      }
      final active = status is Map && status['active'] == true;
      bool? savedAuthorized;
      // An inactive session or a failed status call cannot establish a mismatch.
      if (active && savedBluetoothId != null && savedBluetoothId.isNotEmpty) {
        final savedId = savedBluetoothId.toUpperCase();
        savedAuthorized = accessories.any(
          (accessory) =>
              accessory is Map &&
              accessory['state'] == 'authorized' &&
              (accessory['bluetoothId'] is String && (accessory['bluetoothId'] as String).toUpperCase() == savedId),
        );
        onSavedAuthorization?.call(savedAuthorized);
      }
      final devices = <BtDevice>[];
      final seen = <String>{};
      for (final accessory in accessories) {
        if (accessory is! Map || accessory['state'] != 'authorized') continue;
        final pick = AccessoryPick.fromNative({...accessory, 'outcome': 'picked', 'known': true});
        final device = pick.device;
        if (device != null && seen.add(device.id)) devices.add(device);
      }
      _breadcrumb({
        'action': 'status',
        'active': active,
        'accessories': accessories.length,
        'authorized_count': devices.length,
        if (savedAuthorized != null) 'saved_authorized': savedAuthorized,
      });
      return devices;
    } catch (e) {
      Logger.debug('AccessorySetup.status failed: $e');
      _breadcrumb({'action': 'status', 'error': 'channel_error'});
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
    AccessoryPick result;
    try {
      final native = await _invoke('pick', {
        if (preferKnownExcluding != null) 'preferKnownExcluding': preferKnownExcluding,
      });
      result = AccessoryPick.fromNative(native is Map ? native : null);
    } catch (e) {
      Logger.debug('AccessorySetup.pick failed: $e');
      result = const AccessoryPick(AccessoryPickOutcome.unavailable, error: 'channel_error');
    }
    // A plain pick (no exclude list) never hands back a device already set up for this app: iOS hides
    // those from the sheet, so `has_exclude: false` with set-up devices around reads as that trap.
    _breadcrumb({'action': 'pick', 'has_exclude': preferKnownExcluding != null, ...result.analyticsProperties});
    return result;
  }

  /// Removes a device from the app's accessories (Forget Device). False when it was not one, or on
  /// iOS 17 and older and Android, where there is nothing to remove.
  Future<bool> remove(String bluetoothId) async {
    if (bluetoothId.isEmpty || !await isActive()) return false;
    try {
      final result = await _invoke('remove', {'bluetoothId': bluetoothId});
      final removed = result is Map && result['removed'] == true;
      _breadcrumb({
        'action': 'remove',
        'removed': removed,
        'found': result is Map && result['found'] == true,
        if (result is Map && result['error'] is String) 'error': _boundedNativeError(result['error'] as String),
      });
      return removed;
    } catch (e) {
      Logger.debug('AccessorySetup.remove failed: $e');
      _breadcrumb({'action': 'remove', 'removed': false, 'error': 'channel_error'});
      return false;
    }
  }

  /// Account deletion only (never Sign Out, which keeps the phone's devices): gives every device set
  /// up for this app back to the system and clears the native pairing memory a new account on this
  /// phone must not inherit: the saved-reconnect targets and manual-disconnect blocks
  /// (`OmiSavedReconnectIntent`) and the migration store (`omi_ask_known_peripherals`,
  /// `omi_ask_migration_declines`). Without it Apple's picker hides the deleted account's devices
  /// from the next account and never lists them.
  ///
  /// Best effort: the native stores are cleared on every iOS version, the accessories only on iOS 18+.
  /// Returns how many accessories were removed; 0 off iOS or when the call failed.
  Future<int> removeAll() async {
    if (!_isIOS) return 0;
    try {
      final result = await _invoke('removeAll');
      final map = result is Map ? result : const {};
      int count(String key) => map[key] is num ? (map[key] as num).toInt() : 0;
      _breadcrumb({
        'action': 'remove_all',
        'found': count('found'),
        'removed': count('removed'),
        'failed': count('failed'),
        'reconnect_targets': count('reconnectTargets'),
      });
      return count('removed');
    } catch (e) {
      Logger.debug('AccessorySetup.removeAll failed: ${e.runtimeType}');
      _breadcrumb({'action': 'remove_all', 'error': 'channel_error'});
      return 0;
    }
  }

  static final _nativeError = RegExp(r'^[A-Za-z]{1,40}Domain:-?[0-9]{1,10}$');
  static String _boundedNativeError(String error) => _nativeError.hasMatch(error) ? error : 'native_error';
}

/// Shared by onboarding and Connect for the lifetime of the app, including when a page is reopened.
class AccessoryPickerSession {
  static final current = AccessoryPickerSession();

  int _closed = 0;
  int _emptyAttempts = 0;
  int get emptyAttempts => _emptyAttempts;

  Map<String, Object> record(AccessoryPick pick, Duration elapsed) {
    if (pick.empty && _emptyAttempts < AccessoryDiscovery.cap) _emptyAttempts++;
    return {
      ...pick.analyticsProperties,
      if (pick.outcome == AccessoryPickOutcome.cancelled) 'closed_count': ++_closed,
      'empty_attempt_count': _emptyAttempts,
      // Time awaiting the picker, excluding the list refresh and subsequent Bluetooth connection.
      if (pick.discovery != null) 'duration_ms': elapsed.inMilliseconds.clamp(0, 300000),
    };
  }

  @visibleForTesting
  void reset() {
    _closed = 0;
    _emptyAttempts = 0;
  }
}
