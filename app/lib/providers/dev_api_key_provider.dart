import 'package:flutter/material.dart';

import 'package:omi/backend/http/api/dev_api.dart';
import 'package:omi/backend/schema/dev_api_key.dart';
import 'package:omi/utils/logger.dart';

class DevApiKeyProvider with ChangeNotifier {
  List<DevApiKey> _keys = [];
  List<DevApiKey> get keys => _keys;

  bool _isLoading = false;
  bool get isLoading => _isLoading;

  String? _error;
  String? get error => _error;

  Future<void> fetchKeys({bool force = false}) async {
    // Don't refetch if we already have keys and force is false
    if (!force && _keys.isNotEmpty && !_isLoading) {
      return;
    }

    _isLoading = true;
    _error = null;
    notifyListeners();

    try {
      _keys = await DevApi.getDevApiKeys();
    } catch (e) {
      Logger.warning('Developer API keys failed to load: $e');
      _error = e.toString();
    } finally {
      _isLoading = false;
      notifyListeners();
    }
  }

  Future<DevApiKeyCreated?> createKey(String name, {List<String>? scopes}) async {
    // The dialog handles its own loading state. We don't set _isLoading here
    // to avoid a loading indicator on the main list view while creating.
    _error = null;

    DevApiKeyCreated? newKey;
    try {
      newKey = await DevApi.createDevApiKey(name, scopes: scopes);
      // Add the new key to the top of the list, as the API returns keys sorted by creation date.
      // DevApiKeyCreated and DevApiKey are now sibling wire types (no inheritance),
      // so convert explicitly. The round-trip drops the one-off plaintext `key`.
      _keys.insert(0, DevApiKey.fromJson(newKey.toJson()));
    } catch (e) {
      _error = e.toString();
    } finally {
      // Notify listeners to rebuild the UI with the new key or to reflect an error state.
      notifyListeners();
    }
    return newKey;
  }

  /// Returns false when the server did not revoke the key: it is back in the list and still works.
  Future<bool> deleteKey(String keyId) async {
    // Optimistically remove the key from the UI
    final keyIndex = _keys.indexWhere((key) => key.id == keyId);
    if (keyIndex == -1) return true;

    final keyToRemove = _keys[keyIndex];
    _keys.removeAt(keyIndex);
    notifyListeners();

    try {
      await DevApi.deleteDevApiKey(keyId);
    } catch (e) {
      // If deletion fails, add the key back; the caller says so
      _keys.insert(keyIndex, keyToRemove);
      Logger.warning('API key was not revoked: $e');
      notifyListeners();
      return false;
    }
    return true;
  }
}
