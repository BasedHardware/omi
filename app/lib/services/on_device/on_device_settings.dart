import 'package:flutter/foundation.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/services/on_device/asr_model_catalog.dart';
import 'package:omi/services/on_device/keep_on_phone.dart';

/// When recordings waiting on the phone get transcribed.
enum OnDeviceSchedule {
  /// Only on a charger: almost no battery. The default.
  whileCharging('while_charging'),

  /// In short bursts every few hours on battery.
  everyFewHours('every_few_hours'),

  /// Continuously, as the conversation happens. Costs the most battery.
  asYouTalk('as_you_talk');

  const OnDeviceSchedule(this.storageId);

  /// Persisted value; stable across renames of the Dart identifier.
  final String storageId;

  static OnDeviceSchedule fromStorage(String? raw) {
    for (final schedule in values) {
      if (schedule.storageId == raw) return schedule;
    }
    return OnDeviceSchedule.whileCharging;
  }
}

/// The reader's on-device transcription choices.
@immutable
class OnDeviceSettings {
  const OnDeviceSettings({
    this.enabled = false,
    this.saveLiveHours = false,
    this.schedule = OnDeviceSchedule.whileCharging,
    this.wifiOnlyDownload = true,
    this.keepEverythingOnDevice = false,
    this.chargingOnlyDownload = true,
    this.asrModel = asrModelAuto,
  });

  /// Transcribe on this phone once live hours run out.
  final bool enabled;

  /// Transcribe on this phone even while live hours remain, to save them (paid plans).
  final bool saveLiveHours;

  final OnDeviceSchedule schedule;

  /// Download the speech model only on Wi-Fi.
  final bool wifiOnlyDownload;

  /// Transcripts only: nothing, not even transcript text, is sent to Omi Cloud for a summary.
  final bool keepEverythingOnDevice;

  /// Android: download the speech model only while the phone charges.
  final bool chargingOnlyDownload;

  /// Android: [asrModelAuto] (chosen from the transcription language) or an [AsrModelId] name.
  final String asrModel;

  OnDeviceSettings copyWith({
    bool? enabled,
    bool? saveLiveHours,
    OnDeviceSchedule? schedule,
    bool? wifiOnlyDownload,
    bool? keepEverythingOnDevice,
    bool? chargingOnlyDownload,
    String? asrModel,
  }) {
    return OnDeviceSettings(
      enabled: enabled ?? this.enabled,
      saveLiveHours: saveLiveHours ?? this.saveLiveHours,
      schedule: schedule ?? this.schedule,
      wifiOnlyDownload: wifiOnlyDownload ?? this.wifiOnlyDownload,
      keepEverythingOnDevice: keepEverythingOnDevice ?? this.keepEverythingOnDevice,
      chargingOnlyDownload: chargingOnlyDownload ?? this.chargingOnlyDownload,
      asrModel: asrModel ?? this.asrModel,
    );
  }

  @override
  bool operator ==(Object other) =>
      other is OnDeviceSettings &&
      other.enabled == enabled &&
      other.saveLiveHours == saveLiveHours &&
      other.schedule == schedule &&
      other.wifiOnlyDownload == wifiOnlyDownload &&
      other.keepEverythingOnDevice == keepEverythingOnDevice &&
      other.chargingOnlyDownload == chargingOnlyDownload &&
      other.asrModel == asrModel;

  @override
  int get hashCode => Object.hash(
      enabled, saveLiveHours, schedule, wifiOnlyDownload, keepEverythingOnDevice, chargingOnlyDownload, asrModel);
}

/// Reads and writes [OnDeviceSettings] through [SharedPreferencesUtil].
class OnDeviceSettingsStore {
  OnDeviceSettingsStore({SharedPreferencesUtil? prefs}) : _prefs = prefs ?? SharedPreferencesUtil();

  final SharedPreferencesUtil _prefs;

  static const enabledKey = 'onDeviceTranscription.enabled';
  static const saveLiveHoursKey = 'onDeviceTranscription.saveLiveHours';
  static const scheduleKey = 'onDeviceTranscription.schedule';
  static const wifiOnlyKey = 'onDeviceTranscription.wifiOnlyDownload';
  static const keepOnDeviceKey = 'onDeviceTranscription.keepEverythingOnDevice';
  static const chargingOnlyKey = 'onDeviceTranscription.chargingOnlyDownload';
  static const asrModelKey = 'onDeviceTranscription.asrModel';

  static const _defaults = OnDeviceSettings();

  OnDeviceSettings load() {
    return OnDeviceSettings(
      enabled: _prefs.getBool(enabledKey, defaultValue: _defaults.enabled),
      saveLiveHours: _prefs.getBool(saveLiveHoursKey, defaultValue: _defaults.saveLiveHours),
      schedule: OnDeviceSchedule.fromStorage(_prefs.getString(scheduleKey)),
      wifiOnlyDownload: _prefs.getBool(wifiOnlyKey, defaultValue: _defaults.wifiOnlyDownload),
      keepEverythingOnDevice: KeepOnPhone.on,
      chargingOnlyDownload: _prefs.getBool(chargingOnlyKey, defaultValue: _defaults.chargingOnlyDownload),
      asrModel: _prefs.getString(asrModelKey, defaultValue: _defaults.asrModel),
    );
  }

  Future<void> save(OnDeviceSettings settings) async {
    await Future.wait([
      _prefs.saveBool(enabledKey, settings.enabled),
      _prefs.saveBool(saveLiveHoursKey, settings.saveLiveHours),
      _prefs.saveString(scheduleKey, settings.schedule.storageId),
      _prefs.saveBool(wifiOnlyKey, settings.wifiOnlyDownload),
      _prefs.saveBool(keepOnDeviceKey, settings.keepEverythingOnDevice || KeepOnPhone.onForAnyone),
      _prefs.saveBool(chargingOnlyKey, settings.chargingOnlyDownload),
      _prefs.saveString(asrModelKey, settings.asrModel),
    ]);
  }
}
