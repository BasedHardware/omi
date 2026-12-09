import 'package:flutter_secure_storage/flutter_secure_storage.dart';

import 'package:omi/services/devices/connectors/bee_protocol.dart';
import 'package:omi/utils/logger.dart';

/// Where the key store keeps its one value. Swappable so tests need no plugin.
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

/// Holds the Bee bracelet's audio key (or full Bee key token) in secure storage.
///
/// One slot: the stored value is used for whichever Bee connects. A Bee token is
/// bound to one bracelet, so a second bracelet needs its own key fetched or pasted.
class BeeKeyStore {
  static const String storageKey = 'bee_audio_key_material_v1';

  static BeeSecureBackend _backend = _FlutterSecureBackend();
  static bool _hasKeyCached = false;

  /// Sync view for UI gates (the firmware warning). Kept fresh by [warmUp],
  /// [load], [save] and [clear].
  static bool get hasKeyCached => _hasKeyCached;

  static set backendForTesting(BeeSecureBackend backend) {
    _backend = backend;
    _hasKeyCached = false;
  }

  static Future<void> warmUp() async {
    await load();
  }

  static Future<BeeKeyMaterial?> load() async {
    try {
      final hex = await _backend.read(storageKey);
      final material = hex == null ? null : BeeKeyMaterial.parse(hex);
      _hasKeyCached = material != null;
      return material;
    } catch (e) {
      Logger.debug('[Bee] could not read the stored key: $e');
      return null;
    }
  }

  static Future<void> save(BeeKeyMaterial material) async {
    await _backend.write(storageKey, material.hex);
    _hasKeyCached = true;
  }

  static Future<void> clear() async {
    await _backend.delete(storageKey);
    _hasKeyCached = false;
  }
}
