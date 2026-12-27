import 'package:flutter_secure_storage/flutter_secure_storage.dart';

import 'package:omi/services/devices/connectors/bee_protocol.dart';
import 'package:omi/utils/logger.dart';

// Owns persistence of each bracelet's Bee audio key in platform secure storage.
// Invariant: one slot per bracelet ID, deleted on forget even when the cache is cold.

/// Where the key store keeps its values. Swappable so tests need no plugin.
abstract class BeeSecureBackend {
  Future<String?> read(String key);
  Future<void> write(String key, String value);
  Future<void> delete(String key);
}

class _FlutterSecureBackend implements BeeSecureBackend {
  // first_unlock_this_device (AfterFirstUnlockThisDeviceOnly): readable by a
  // background BLE session while the phone is locked, never synced off the device.
  static const _storage = FlutterSecureStorage(
    aOptions: AndroidOptions(encryptedSharedPreferences: true),
    iOptions: IOSOptions(accessibility: KeychainAccessibility.first_unlock_this_device),
  );

  @override
  Future<String?> read(String key) => _storage.read(key: key);

  @override
  Future<void> write(String key, String value) => _storage.write(key: key, value: value);

  @override
  Future<void> delete(String key) => _storage.delete(key: key);
}

class InMemoryBeeSecureBackend implements BeeSecureBackend {
  final Map<String, String> values = {};

  @override
  Future<String?> read(String key) async => values[key];

  @override
  Future<void> write(String key, String value) async {
    values[key] = value;
  }

  @override
  Future<void> delete(String key) async {
    values.remove(key);
  }
}

/// Holds each Bee bracelet's audio key (or full Bee key token) in secure
/// storage, one slot per bracelet, keyed by the bracelet's Omi device id.
///
/// A Bee token is bound to one bracelet, so keys are never shared between
/// bracelets: each one gets its own key fetched or pasted on its own key page.
class BeeKeyStore {
  static const String storageKeyPrefix = 'bee_audio_key_material_v2:';

  static BeeSecureBackend _backend = _FlutterSecureBackend();
  static final Map<String, bool> _hasKeyCached = {};

  // Forget invalidates pending fetches even if the same bracelet is paired again.
  static final _generations = <String, int>{};
  static int generation(String deviceId) => _generations[deviceId] ?? 0;

  static String storageKeyFor(String deviceId) => '$storageKeyPrefix$deviceId';

  /// Sync view for UI gates (the firmware warning), per bracelet. Kept fresh by
  /// [warmUp], [load], [save] and [clear].
  static bool hasKeyCached(String deviceId) => _hasKeyCached[deviceId] ?? false;

  static set backendForTesting(BeeSecureBackend backend) {
    _backend = backend;
    _hasKeyCached.clear();
  }

  static Future<void> warmUp(String deviceId) async {
    await load(deviceId);
  }

  static Future<BeeKeyMaterial?> load(String deviceId) async {
    try {
      final hex = await _backend.read(storageKeyFor(deviceId));
      final material = hex == null ? null : BeeKeyMaterial.parse(hex);
      _hasKeyCached[deviceId] = material != null;
      return material;
    } catch (e) {
      Logger.debug('[Bee] could not read the stored key: $e');
      return null;
    }
  }

  static Future<void> save(String deviceId, BeeKeyMaterial material) async {
    final start = generation(deviceId);
    await _backend.write(storageKeyFor(deviceId), material.hex);
    if (generation(deviceId) == start) _hasKeyCached[deviceId] = true;
  }

  static Future<void> clear(String deviceId) async {
    _generations[deviceId] = generation(deviceId) + 1;
    await _backend.delete(storageKeyFor(deviceId));
    _hasKeyCached[deviceId] = false;
  }
}
