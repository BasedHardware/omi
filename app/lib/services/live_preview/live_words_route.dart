// Decides whether the current recording may feed a display-only connection.
// An unresolved route or an unreadable local choice keeps its audio out of the buffer.
import 'dart:convert';

import 'package:flutter/foundation.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/models/custom_stt_config.dart';
import 'package:omi/services/capture/local_stt_custody.dart';
import 'package:omi/services/capture/stt_mode_resolver.dart';
import 'package:omi/services/on_device/on_device_settings.dart';
import 'package:omi/services/on_device/on_device_transcription_controller.dart';

/// Only the current capture attempt can admit the separate display stream.
class LiveWordsRoute extends ChangeNotifier {
  int _attempt = 0;
  int? _generation;
  int? _revision;
  bool _managed = false;

  int begin() {
    _generation = LocalSttCustody.generation;
    _revision = SharedPreferencesUtil().sttRevision;
    _managed = false;
    final attempt = ++_attempt;
    notifyListeners();
    return attempt;
  }

  void resolved(int attempt, SttResolvedPath path) {
    if (attempt != _attempt) return;
    _managed = path == SttResolvedPath.managed;
    notifyListeners();
  }

  static const _local = [
    OnDeviceSettingsStore.keepOnDeviceKey,
    OnDeviceSettingsStore.saveLiveHoursKey,
    'onDeviceOverflowActive',
    'batchModeEnabled',
  ];
  static const _keys = [..._local, 'uid', 'customSttConfig', 'autoSyncOfflineRecordings'];

  bool allowsDisplay({required bool customSocket}) {
    final saved = SharedPreferencesUtil.rawPreferences;
    final prefs = SharedPreferencesUtil();
    final phone = OnDeviceTranscriptionController.instance;
    if (!_managed ||
        customSocket ||
        saved == null ||
        LocalSttCustody.clearing ||
        _generation != LocalSttCustody.generation ||
        _revision != prefs.sttRevision ||
        prefs.sttWritePending ||
        LocalSttCustody.keepsPhoneAudio ||
        phone.settings.keepEverythingOnDevice ||
        phone.settings.saveLiveHours ||
        phone.shouldKeepAudioLocal) {
      return false;
    }

    // Inspect without repairing. A malformed or quarantined choice must never
    // be interpreted as the default managed route, even before settings load.
    final uid = saved.get('uid');
    if (uid is! String || uid.trim().isEmpty) return false;
    if (saved
        .getKeys()
        .any((key) => key.contains('.corrupt-') && _keys.any((name) => key.startsWith('$name.corrupt-')))) {
      return false;
    }
    if (_local.any((key) => (saved.get(key) ?? false) != false)) return false;
    if ((saved.get('autoSyncOfflineRecordings') ?? true) != true) return false;
    final raw = saved.get('customSttConfig');
    if (raw == null) return true;
    if (raw is! String) return false;
    try {
      final json = jsonDecode(raw);
      if (json is! Map<String, dynamic> ||
          json['provider'] != 'omi' ||
          (json['send_raw_audio_to_omi'] ?? true) != true) {
        return false;
      }
      return !CustomSttConfig.fromJson(json).isEnabled;
    } catch (_) {
      return false;
    }
  }
}
