import 'package:flutter/material.dart';
import 'package:provider/provider.dart';

import 'package:omi/app_globals.dart';
import 'package:omi/backend/http/api/account_deletion.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/providers/capture_provider.dart';
import 'package:omi/services/auth_service.dart';
import 'package:omi/services/devices/accessory_setup.dart';
import 'package:omi/services/devices/discovery/device_locator.dart';
import 'package:omi/services/services.dart';
import 'package:omi/services/pendant_journal/runtime.dart';
import 'package:omi/services/wals/deleted_account_uids.dart';
import 'package:omi/services/wals/wal_interfaces.dart';
import 'package:omi/utils/auth/clear_deleted_account_session.dart';
import 'package:omi/providers/auth_provider.dart';
import 'package:omi/utils/logger.dart';
import 'package:omi/utils/wal_file_manager.dart';

/// How long the per-device forget phase may run before moving on to the native sweep.
const deletedAccountForgetDeviceTimeout = Duration(seconds: 2);

/// Account deletion's paired-device cleanup: forgets every saved device's active link/reconnect
/// (without invoking per-device accessory removal), then sweeps every AccessorySetupKit accessory,
/// native saved-reconnect target, and migration store once via [removeAllAccessories]. Each step is
/// best effort. Sign Out never calls this: it keeps the devices.
///
/// [forgetTimeout] bounds the per-device phase so a hung transport cannot starve the native sweep,
/// and flips the per-device cancellation fence when it fires so abandoned forget calls cannot resume
/// and touch devices paired later. [isCancelled] fences every step once the outer deletion timeout
/// has expired.
Future<void> forgetPairedDevicesForDeletedAccount({
  required List<String> savedDeviceIds,
  required Future<void> Function(String deviceId, {bool Function()? isCancelled}) forgetDevice,
  required Future<int> Function() removeAllAccessories,
  bool Function()? isCancelled,
  Duration forgetTimeout = deletedAccountForgetDeviceTimeout,
}) async {
  bool cancelled() => isCancelled?.call() ?? false;
  if (cancelled()) return;
  if (savedDeviceIds.isNotEmpty) {
    var forgetPhaseTimedOut = false;
    bool forgetCancelled() => cancelled() || forgetPhaseTimedOut;
    try {
      await Future.wait([
        for (final id in savedDeviceIds)
          () async {
            if (forgetCancelled()) return;
            try {
              await forgetDevice(id, isCancelled: forgetCancelled);
            } catch (_) {
              // Best effort: the sweep below still clears native state.
            }
          }(),
      ]).timeout(
        forgetTimeout,
        onTimeout: () {
          forgetPhaseTimedOut = true;
          return const [];
        },
      );
    } catch (_) {
      forgetPhaseTimedOut = true;
    }
  }
  if (cancelled()) return;
  try {
    await removeAllAccessories();
  } catch (_) {}
}

/// Ids of every Bluetooth device saved on this phone (current and previous). Apple Watch and Ray-Ban
/// Meta pair outside the app's BLE stack and are left alone.
List<String> savedBluetoothDeviceIds(SharedPreferencesUtil prefs) {
  bool ble(BtDevice device) =>
      device.id.isNotEmpty &&
      !AccessoryCatalog.nonBleTypes.contains(device.type) &&
      (device.locator == null || device.locator!.kind == TransportKind.bluetooth);
  try {
    return {
      if (ble(prefs.btDevice)) prefs.btDevice.id,
      ...prefs.btDevices.where(ble).map((device) => device.id),
    }.toList();
  } catch (_) {
    return const [];
  }
}

/// Every recording [uid] left on this phone: listed, unlisted and in the pendant's journal.
Future<void> _purgeAccountAudio(LocalWalSync phone, String uid) async {
  await phone.purgeAccountWals(uid);
  if (uid.isEmpty) return;
  await PendantJournal.instance.erase(uid, pendingOnly: false, authorized: () => SharedPreferencesUtil().uid == uid);
}

/// The account whose accepted deletion runs on this phone right now. A status asked for before it is out of date.
@visibleForTesting
String? finishingDeletionUid;

/// Settles an old deletion on this phone by the server's word on the signed-in account. An active account was
/// restored, here or elsewhere: nothing erases or refuses its recordings any more. A deletion that still stands
/// is finished, as it is at launch for an account that is not signed in. Any other answer changes nothing.
Future<void> settleDeletedAccount(String uid, AccountStanding standing, {LocalWalSync? phone}) async {
  if (standing == AccountStanding.unknown || uid == finishingDeletionUid) return;
  try {
    phone ??= ServiceManager.instance().wal.getSyncs().phone as LocalWalSync;
    if (standing == AccountStanding.active) {
      await forgetDeletedAccountUid(uid);
      phone.accountRestored(uid);
      final root = globalNavigatorKey.currentContext;
      if (root != null && root.mounted) root.read<CaptureProvider>().accountRestored(uid);
    } else if ((await readDeletedAccountUids()).contains(uid)) {
      await _purgeAccountAudio(phone, uid);
    }
  } catch (error) {
    // The list on disk still names the account, so the next answer settles it.
    Logger.debug('Deleted account not settled: ${error.runtimeType}');
  }
}

/// Shared with the normal deletion flow: erase local audio only after the server accepts deletion.
Future<void> clearFinishedDeletion(BuildContext context) async {
  final uid = finishingDeletionUid = SharedPreferencesUtil().uid;
  try {
    await _clearFinishedDeletion(context, uid);
  } finally {
    finishingDeletionUid = null;
  }
}

Future<void> _clearFinishedDeletion(BuildContext context, String uid) async {
  final deleted = await readDeletedAccountUids();
  final owners = withDeletedAccountUid(deleted, uid);
  if (!context.mounted || SharedPreferencesUtil().uid != uid) {
    if (uid.isNotEmpty) await saveDeletedAccountUids(owners);
    return;
  }
  // Read before anything clears them; the preferences wipe removes the saved devices.
  final savedDeviceIds = savedBluetoothDeviceIds(SharedPreferencesUtil());
  final retirement = context.read<CaptureProvider>().clearUserData(accountDeleted: true);
  final phone = ServiceManager.instance().wal.getSyncs().phone as LocalWalSync;
  await clearDeletedAccountSession(
    authService: AuthService.instance,
    purgeAccountAudio: () async {
      // Remember accepted deletion before touching disk so a killed process retries on load.
      try {
        if (uid.isNotEmpty) await saveDeletedAccountUids(owners);
      } finally {
        await retirement;
        await _purgeAccountAudio(phone, uid);
      }
    },
    clearUserState: () async {
      if (context.mounted) {
        await context.read<AuthenticationProvider>().retireUserState(context, captureRetirement: retirement);
      }
    },
    clearWal: WalFileManager.clearAll,
    clearPreferences: SharedPreferencesUtil().clear,
    rememberDeletedAccount: uid.isEmpty ? null : () => saveDeletedAccountUids(owners),
    forgetPairedDevices: (isCancelled) => forgetPairedDevicesForDeletedAccount(
      savedDeviceIds: savedDeviceIds,
      forgetDevice: (id, {isCancelled}) =>
          ServiceManager.instance().device.forgetDevice(id, removeAccessory: false, isCancelled: isCancelled),
      removeAllAccessories: AccessorySetup.instance.removeAll,
      isCancelled: isCancelled,
    ),
  );
}
