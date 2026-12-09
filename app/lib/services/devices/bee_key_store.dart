import 'package:flutter_secure_storage/flutter_secure_storage.dart';

import 'package:omi/services/devices/connectors/bee_protocol.dart';
import 'package:omi/utils/logger.dart';

/// Stores key material in a separate secure-storage slot for each bracelet.
/// The warning cache records only the secure IDs with matching stored keys.
class BeeKeyStore {
  // Readable by background BLE while locked. The key never syncs off this device.
  static const _storage = FlutterSecureStorage(
    aOptions: AndroidOptions(encryptedSharedPreferences: true),
    iOptions: IOSOptions(accessibility: KeychainAccessibility.first_unlock_this_device),
  );
  static final _cachedIds = <String>{};

  static String _storageKey(String secureId) => 'bee_audio_key_material_v2_$secureId';

  static bool hasKeyCached(String? secureId) => _cachedIds.contains(secureId);

  static Future<BeeKeyMaterial?> load(String secureId) async {
    _cachedIds.remove(secureId);
    try {
      final hex = await _storage.read(key: _storageKey(secureId));
      final material = hex == null ? null : BeeKeyMaterial.parse(hex);
      if (material == null || !_matches(secureId, material)) return null;
      _cachedIds.add(secureId);
      return material;
    } catch (e) {
      Logger.debug('[Bee] could not read the stored key: $e');
      return null;
    }
  }

  static Future<void> save(String secureId, BeeKeyMaterial material) async {
    if (!_matches(secureId, material)) throw ArgumentError('Key token belongs to another Bee bracelet.');
    await _storage.write(key: _storageKey(secureId), value: material.hex);
    _cachedIds.add(secureId);
  }

  static bool _matches(String secureId, BeeKeyMaterial material) =>
      !material.isInstallable || material.tokenDeviceIdHex == secureId;
}
