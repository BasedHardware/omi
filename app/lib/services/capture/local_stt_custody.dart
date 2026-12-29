import 'package:flutter/foundation.dart';

/// Selected capture route, not an entitlement decision. Local speech is an
/// asynchronous consumer: enqueueing to it is never an audio-delivery receipt.
/// CaptureController supplies its resolved route; no preference/service lookup.
abstract final class LocalSttCustody {
  static final _local = ValueNotifier(false);
  static ValueListenable<bool> get route => _local;
  static bool get selectedLocalRoute => _local.value;
  static set selectedLocalRoute(bool value) => _local.value = value;
  static bool get keepsPhoneAudio => selectedLocalRoute;

  // A connection from a previous sign-in can outlive the account settings.
  static int _generation = 0;
  static int get generation => _generation;
  static final _changes = ValueNotifier(0);
  static ValueListenable<int> get changes => _changes;
  static int _clears = 0;
  static bool get clearing => _clears > 0;

  /// Retires what the previous sign-in could show. Its audio route stays: packets still arriving are
  /// that account's, and the next recording selects its own route.
  static void accountChanged() {
    _generation++;
    _changes.value++;
  }

  static Future<bool> clearAccount(Future<bool> Function() clear) async {
    _clears++;
    accountChanged();
    try {
      return await clear();
    } finally {
      _clears--;
      accountChanged();
    }
  }

  static void preferenceChanged(String key) {
    // A managed configuration keeps the same socket ID even when sharing changes.
    if (key == 'customSttConfig') _generation++;
    if (key == 'batchModeEnabled' ||
        key == 'autoSyncOfflineRecordings' ||
        key == 'customSttConfig' ||
        key == 'onDeviceOverflowActive' ||
        key == 'onDeviceTranscription.keepEverythingOnDevice' ||
        key == 'onDeviceTranscription.saveLiveHours') {
      _changes.value++;
    }
  }
}
