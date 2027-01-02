import 'dart:convert';
import 'dart:io';

import 'package:clock/clock.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/pages/settings/sign_out.dart';
import 'package:omi/services/experiments/pendant_absence.dart';
import 'package:omi/services/notifications/fcm_token_registration.dart' show fcmRegistrationOrderKey;
import 'package:omi/services/wals/custody_shadow.dart';
import 'package:omi/services/wals/deleted_account_uids.dart';
import 'package:omi/utils/firmware_update_hold.dart';
import 'package:omi/utils/wal_file_manager.dart';

/// Whose a value is. Everything not listed below is the account's and leaves with it.
enum _Owner { phone, pendant }

/// Every value Sign Out keeps, with the reason it is not the account's. A new one is declared here.
const _kept = <String, _Owner>{
  'btDevice': _Owner.pendant,
  'btDevices': _Owner.pendant,
  SharedPreferencesUtil.pairedDeviceReceiptsKey: _Owner.pendant,
  // Each request is filed under a digest of the pendant and the account that asked.
  SharedPreferencesUtil.pendantMuteRequestsKey: _Owner.pendant,
  'deviceName': _Owner.pendant,
  'deviceIsV2': _Owner.pendant,
  'deviceSupportsMultiFileSync': _Owner.pendant,
  'deviceOnboardingCompleted': _Owner.pendant,
  'lastKnownFirmwareVersion': _Owner.pendant,
  // Filed by pendant: the release that one refused to install.
  FirmwareUpdateHold.storageKey: _Owner.pendant,
  'singleTapAction': _Owner.pendant,
  'doubleTapAction': _Owner.pendant,
  'omiButtonActionsEnabled': _Owner.pendant,
  'companionAssociationPrompted': _Owner.phone,
  'autoSyncOfflineRecordings': _Owner.pendant,
  'unlimitedLocalStorageEnabled': _Owner.phone,
  'localAudioRetention': _Owner.phone,
  'autoRemoveSyncedCopies': _Owner.phone,
  'autoRemoveSyncedCopiesDays': _Owner.phone,
  'autoRemoveSyncedCopiesDefaultMigrated': _Owner.phone,
  'localAudioRetentionDefaultMigrated': _Owner.phone,
  'recordingsAtSignOut': _Owner.phone,
  'pendingRecordingBoundary': _Owner.phone,
  'localRecordingJobs': _Owner.phone,
  'localRecordingJobsCorrupt': _Owner.phone,
  fcmRegistrationOrderKey: _Owner.phone,
  CustodyShadow.lastDayKey: _Owner.phone,
  SharedPreferencesUtil.appearanceDefaultMigrationKey: _Owner.phone,
  SharedPreferencesUtil.appearanceModeKey: _Owner.phone,
  'showShortConversations': _Owner.phone,
  'showDiscardedMemories': _Owner.phone,
  'voiceResponseMode': _Owner.phone,
  'devLogsToFileEnabled': _Owner.phone,
  'lastKnownAppVersion': _Owner.phone,
  'lastAnnouncementCheckTime': _Owner.phone,
  PendantAbsence.lastSurfaceDayKey: _Owner.phone,
  PendantAbsence.questionReceiptsKey: _Owner.phone,
  deletedAccountUidsKey: _Owner.phone,
  // Beside the list above: which of those accounts signed in here again, so that their recordings stay.
  returnedAccountUidsKey: _Owner.phone,
  WalFileManager.ownerStampPendingKey: _Owner.phone,
};

/// Screens and services that handle the phone's saved device itself: connecting, managing and forgetting it,
/// reading its hardware. Anything else speaks to a person about their Omi, and reads `accountSavedDevice`.
const _handlesTheHardware = {
  'lib/backend/schema/bt_device/bt_device.dart',
  'lib/core/app_shell.dart',
  'lib/pages/capture/accessory_connect_panel.dart',
  // Asks only whether the Watch it lets go of is the saved device.
  'lib/pages/capture/apple_watch_connect.dart',
  'lib/pages/conversations/widgets/sync_details_sheet.dart',
  'lib/pages/home/widgets/battery_info_widget.dart',
  // Shows only while pendantOfflineSince is set, which only the account's own pendant sets.
  'lib/pages/home/widgets/pendant_reconnect_nudge_row.dart',
  'lib/pages/paywall/paywall_checkout.dart',
  'lib/pages/settings/device_settings.dart',
  'lib/providers/device_provider.dart',
  'lib/providers/native_link_reconciler.dart',
  'lib/providers/onboarding_provider.dart',
  // Asks the pendant itself to pause or resume.
  'lib/services/capture/capture_pendant_mute.dart',
  'lib/services/devices.dart',
  'lib/services/devices/battery_stuck_store.dart',
  'lib/services/devices/connectors/omi_connection.dart',
  'lib/services/devices/discovery/rayban_meta_discoverer.dart',
  'lib/services/telemetry/chunk_diagnostics.dart',
  'lib/utils/analytics/analytics_manager.dart',
  'lib/utils/auth/finish_account_deletion.dart',
  'lib/widgets/bluetooth_guidance_listener.dart',
  'lib/widgets/rayban_meta_input_picker_sheet.dart',
};

String _omi(String id) => jsonEncode({
      'id': id,
      'name': 'Omi',
      'type': 0,
      'modelNumber': 'Omi CV 1',
      'locator': {'kind': 0, 'bluetoothId': id, 'extras': {}},
    });

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  test('every value Sign Out keeps has a declared owner that is not the account', () {
    // recordingChoicesToKeep always adds the pause requests.
    final kept = {...kPreferencesKeptOnSignOut, SharedPreferencesUtil.pendantMuteRequestsKey};
    expect(kept.difference(_kept.keys.toSet()), isEmpty,
        reason: 'declare whether the phone or the pendant owns it; an account value must not be kept');
    expect(_kept.keys.toSet().difference(kept), isEmpty);
  });

  test('only code that handles the hardware reads the saved device without asking whose it is', () {
    final raw = RegExp(r'(SharedPreferencesUtil\(\)|[pP]refs|[pP]references)\s*\.btDevices?\b');
    final readers = {
      for (final file in Directory('lib').listSync(recursive: true).whereType<File>())
        if (file.path.endsWith('.dart') && raw.hasMatch(file.readAsStringSync())) file.path.replaceAll(r'\', '/'),
    };
    expect(readers.difference(_handlesTheHardware), isEmpty, reason: 'read accountSavedDevice instead');
    expect(_handlesTheHardware.difference(readers), isEmpty, reason: 'no longer reads it: take it off the list');
  });

  test('the next account gets nothing of the first, who finds their own Omi again', () async {
    final keptValues = <String, Object>{
      for (final key in _kept.keys) key: 'phone',
      'unlimitedLocalStorageEnabled': false,
      'localAudioRetention': 'recent',
      'autoRemoveSyncedCopies': false,
      'autoRemoveSyncedCopiesDays': 21,
      'autoRemoveSyncedCopiesDefaultMigrated': true,
      'localAudioRetentionDefaultMigrated': true,
      'recordingsAtSignOut': 1,
      'pendingRecordingBoundary': 1,
      'btDevice': _omi('AA:BB'),
      'btDevices': [_omi('AA:BB'), _omi('CC:DD')],
      'deviceOnboardingCompleted': true,
    }..remove(SharedPreferencesUtil.pairedDeviceReceiptsKey);
    for (final typed in const [
      PendantAbsence.questionReceiptsKey,
      PendantAbsence.lastSurfaceDayKey,
      deletedAccountUidsKey,
      returnedAccountUidsKey,
      fcmRegistrationOrderKey,
    ]) {
      keptValues.remove(typed);
    }
    SharedPreferences.setMockInitialValues({
      ...keptValues,
      'uid': 'first',
      'batchAudioDir': '/Documents/.capture-first',
      originalBatchDirectoryKey: '/Documents',
      'pairedDeviceIds:first': ['AA:BB', 'CC:DD'],
    });
    await SharedPreferencesUtil.init();
    final prefs = SharedPreferencesUtil();
    final day = DateTime(2026, 12, 1);
    final absence = PendantAbsence.instance;
    expect(PendantAbsence.isPendant(prefs.accountSavedDevice), isTrue);

    // What the first account leaves in the store by using the app, named and not.
    prefs
      ..givenName = 'Ada'
      ..chatMessageDraft = 'draft'
      ..onboardingCompleted = true;
    await prefs.saveString('a key nobody declared', 'first');

    await clearPreferencesForSignOut();
    final store = await SharedPreferences.getInstance();
    expect(store.containsKey('batchAudioDir'), isFalse);
    expect(store.containsKey(originalBatchDirectoryKey), isFalse);
    expect(store.getKeys().difference(_kept.keys.toSet()), isEmpty, reason: 'undeclared values leave with the account');
    expect(prefs.accountSavedDevice.id, isEmpty, reason: 'nobody is signed in');
    expect(prefs.accountSavedDevices, isEmpty);

    prefs.uid = 'second';
    expect(prefs.btDevice.id, 'AA:BB', reason: 'the phone still knows it, to connect it');
    expect(prefs.accountSavedDevice.id, isEmpty);
    expect(prefs.accountSavedDevices, isEmpty);
    expect(prefs.givenName, isEmpty);
    expect(prefs.chatMessageDraft, isEmpty);
    expect(prefs.onboardingCompleted, isFalse);
    withClock(Clock.fixed(day.add(const Duration(days: 30))), () {
      expect(PendantAbsence.isPendant(prefs.accountSavedDevice), isFalse);
      expect(absence.lastConnectedAt('second'), isNull);
    });

    // The second account connects one of the two Omis: that one is theirs too, the other is not.
    await prefs.saveStringList('pairedDeviceIds:second', ['CC:DD']);
    expect(prefs.accountSavedDevices.map((device) => device.id), ['CC:DD']);

    await clearPreferencesForSignOut();
    prefs.uid = 'first';
    expect(prefs.accountSavedDevice.id, 'AA:BB');
    expect(prefs.accountSavedDevices.map((device) => device.id), ['AA:BB', 'CC:DD']);
  });

  test('a pairing from an older install that names nobody stays with whoever is signed in', () async {
    SharedPreferences.setMockInitialValues({
      'uid': 'first',
      'btDevice': _omi('AA:BB'),
      'btDevices': [_omi('AA:BB')],
    });
    await SharedPreferencesUtil.init();
    expect(SharedPreferencesUtil().accountSavedDevice.id, 'AA:BB');
    expect(SharedPreferencesUtil().accountSavedDevices, hasLength(1));
  });
}
