import 'dart:convert';

import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/services/wals/wal.dart';
import 'package:omi/utils/sync/auto_upload_gate.dart';

Future<void> _prefs(Map<String, Object> values) async {
  SharedPreferences.setMockInitialValues(values);
  await SharedPreferencesUtil.init();
}

Map<String, Object> _stt(String provider, {String? apiKey}) => {
      'customSttConfig': jsonEncode({'provider': provider, if (apiKey != null) 'api_key': apiKey})
    };

Wal _wal({WalStorage storage = WalStorage.disk, WalStatus status = WalStatus.miss}) =>
    Wal(timerStart: 1790730000, codec: BleAudioCodec.opus, seconds: 60, status: status, storage: storage, device: 'x');

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  test('the gate is the rule the transfer coordinator had: Omi transcription and Auto-Sync on', () async {
    for (final provider in ['omi', 'deepgramLive', 'onDeviceWhisper']) {
      for (final autoSync in [true, false]) {
        await _prefs({..._stt(provider), 'autoSyncOfflineRecordings': autoSync});
        final prefs = SharedPreferencesUtil();
        expect(autoUploadOff() == null, !prefs.useCustomStt && prefs.autoSyncOfflineRecordings,
            reason: '$provider autoSync=$autoSync');
      }
    }
  });

  test('the reason names the provider choice before the switch', () async {
    await _prefs(const {});
    expect(autoUploadOff(), isNull);
    await _prefs(_stt('deepgramLive'));
    expect(autoUploadOff(), AutoUploadOff.customStt);
    await _prefs({..._stt('deepgramLive'), 'autoSyncOfflineRecordings': false});
    expect(autoUploadOff(), AutoUploadOff.customStt);
    await _prefs(const {'autoSyncOfflineRecordings': false});
    expect(autoUploadOff(), AutoUploadOff.autoSyncOff);
  });

  test('while a Sync runs no surface says automatic upload is off', () async {
    await _prefs(_stt('deepgramLive'));
    expect(autoUploadOffShown(syncing: false), AutoUploadOff.customStt);
    expect(autoUploadOffShown(syncing: true), isNull);
    expect(autoUploadOff(), AutoUploadOff.customStt, reason: 'the upload gate itself does not move');
    await _prefs(const {});
    expect(autoUploadOffShown(syncing: false), isNull);
  });

  test('a recording on the phone, bound for the cloud, waits for a manual Sync', () {
    expect(walWaitsForManualSync(_wal()), isTrue);
    expect(walWaitsForManualSync(_wal(storage: WalStorage.sdcard)), isFalse, reason: 'still on the device');
    expect(walWaitsForManualSync(_wal(status: WalStatus.uploaded)), isFalse);
    expect(walWaitsForManualSync(_wal()..onDeviceOnly = true), isFalse, reason: 'transcribed on the phone');
    expect(walWaitsForManualSync(_wal()..holdForUser = true), isFalse, reason: 'held for the user');
    expect(walWaitsForManualSync(_wal()..conversationId = 'c1'), isFalse, reason: 'backup copy');
  });

  test('so does one a Sync already tried: no automatic retry comes for it', () {
    for (var tries = 1; tries < walMaxAutoRetries; tries++) {
      expect(walWaitsForManualSync(_wal()..retryCount = tries), isTrue, reason: '$tries tries');
    }
    expect(walWaitsForManualSync(_wal()..retryCount = walMaxAutoRetries), isFalse, reason: 'failed for good');
    expect(walWaitsForManualSync(_wal(status: WalStatus.uploadRejected)..retryCount = 1), isFalse, reason: 'refused');
    expect(
        walWaitsForManualSync(_wal()
          ..retryCount = 1
          ..onDeviceOnly = true),
        isFalse,
        reason: 'transcribed on the phone');
    expect(
        walWaitsForManualSync(_wal()
          ..retryCount = 1
          ..holdForUser = true),
        isFalse,
        reason: 'held for the user');
    expect(
        walWaitsForManualSync(_wal()
          ..retryCount = 1
          ..conversationId = 'c1'),
        isFalse,
        reason: 'backup copy');
    expect(walWaitsForManualSync(_wal(storage: WalStorage.sdcard)..retryCount = 1), isFalse,
        reason: 'still on the device');
  });

  group('diagnostics export', () {
    test('Omi transcription: uploads start by themselves', () async {
      await _prefs(const {});
      expect(autoUploadDiagnosticsFields(), {
        'transcription_mode': 'omi',
        'automatic_upload': {'enabled': true, 'off_reason': null},
      });
    });

    test('custom provider: off with the reason, and no provider name or key', () async {
      await _prefs(_stt('deepgramLive', apiKey: 'secret-key-value'));
      final fields = autoUploadDiagnosticsFields();
      expect(fields, {
        'transcription_mode': 'custom_provider',
        'automatic_upload': {'enabled': false, 'off_reason': 'custom_transcription_provider'},
      });
      final text = jsonEncode(fields).toLowerCase();
      expect(text.contains('deepgram'), isFalse);
      expect(text.contains('secret-key-value'), isFalse);
    });

    test('on-device transcription and the Auto-Sync switch are told apart', () async {
      await _prefs(_stt('onDeviceWhisper'));
      expect(autoUploadDiagnosticsFields()['transcription_mode'], 'on_device');
      await _prefs(const {'autoSyncOfflineRecordings': false});
      expect(autoUploadDiagnosticsFields(), {
        'transcription_mode': 'omi',
        'automatic_upload': {'enabled': false, 'off_reason': 'auto_sync_off'},
      });
    });
  });
}
