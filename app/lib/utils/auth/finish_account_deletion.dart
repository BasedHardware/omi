import 'dart:async';

import 'package:flutter/material.dart';
import 'package:provider/provider.dart';

import 'package:omi/backend/http/shared.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/services/account_deletion_data.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/providers/capture_provider.dart';
import 'package:omi/services/auth_service.dart';
import 'package:omi/services/auth/put_off_deletion.dart';
import 'package:omi/services/devices/accessory_setup.dart';
import 'package:omi/services/devices/discovery/device_locator.dart';
import 'package:omi/services/services.dart';
import 'package:omi/services/wals/deleted_account_uids.dart';
import 'package:omi/services/wals/legacy_pendant_cleanup.dart';
import 'package:omi/services/wals/wal_interfaces.dart';
import 'package:omi/utils/auth/clear_deleted_account_session.dart';
import 'package:omi/utils/auth/deletion_answer.dart';
import 'package:omi/providers/auth_provider.dart';
import 'package:omi/utils/wal_file_manager.dart';
import 'package:omi/utils/auth/settle_deleted_account.dart';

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

/// Clears the preferences store after a deletion, except the note about other accounts that came back.
Future<void> clearPreferencesForDeletion() => SharedPreferencesUtil().clear(keep: const {returnedAccountUidsKey});

/// The account a request to delete speaks for, and the sign-in that asked.
typedef AccountToDelete = ({String uid, int signIn});

/// Read it before the request: another account, or the same one again, can be signed in when the answer comes.
AccountToDelete accountToDelete() {
  final uid = AuthService.instance.signingUid ?? SharedPreferencesUtil().uid;
  return (uid: uid, signIn: AuthService.instance.signInsOf(uid));
}

bool _returned(AccountToDelete asked) => AuthService.instance.signInsOf(asked.uid) != asked.signIn;

/// Whether somebody else is signed in by now, or the account has signed in again or was restored.
bool accountToDeleteReplaced(AccountToDelete asked) =>
    _returned(asked) || accountReplaced(AuthService.instance, asked.uid);

/// The token to ask about the account with when the request to delete it is answered. Like that request it renews one that
/// is missing or about to expire.
Future<String> tokenToDelete() async {
  try {
    return (await getAuthHeader(expireTerminalSession: false)).substring('Bearer '.length);
  } catch (_) {
    return SharedPreferencesUtil().authToken;
  }
}

/// Whether this phone has recordings of the account that are nowhere else.
Future<bool> hasRecordingsNotUploaded() async {
  final phone = phoneForDeletionTesting ?? ServiceManager.instance().wal.getSyncs().phone as LocalWalSync;
  return countOnPhoneRecordings(await phone.getAllWals(), SharedPreferencesUtil().uid) > 0;
}

/// Shared with the normal deletion flow: erase local audio only after the server accepts deletion. [asked] is
/// [accountToDelete] from before the request. If the account has signed in again or was restored since, the answer is out
/// of date: the account check (`settleDeletedAccount`) decides, and nothing is erased here.
///
/// Erases only when the server says that the account of [token] (from before the request) is being deleted by the request
/// that was answered with [wipeAt], or when the caller has just heard that ([confirmed]). Otherwise the deletion is put
/// off (`deletion_answer.dart`).
Future<void> clearFinishedDeletion(BuildContext context, AccountToDelete asked,
    {String token = '',
    DateTime? wipeAt,
    bool confirmed = false,
    VoidCallback? onConfirmed,
    @visibleForTesting LocalWalSync? phone}) async {
  if (_returned(asked)) return;
  if (!confirmed) {
    // First, so an app closed while the server is asked asks again.
    if (!accountToDeleteReplaced(asked)) await putOffDeletion(asked.uid, token, wipeAt);
    final stands = await deletionStands(token, wipeAt);
    if (!stands || _returned(asked)) {
      if (context.mounted && !accountToDeleteReplaced(asked)) {
        unawaited(context.read<AuthenticationProvider>().checkAccountDeletion(refresh: true));
      }
      return;
    }
  }
  if (!accountToDeleteReplaced(asked)) onConfirmed?.call();
  await whileFinishingDeletion(asked.uid, () => _clearFinishedDeletion(context, asked, phone));
  // Back during the clean-up: what the account records from now on waits for the server's answer.
  if (_returned(asked)) {
    await endUnfinishedDeletion(asked.uid);
    await keepReturnedAccount(asked.uid);
  }
}

@visibleForTesting
LocalWalSync? phoneForDeletionTesting;

Future<void> _clearFinishedDeletion(BuildContext context, AccountToDelete asked, LocalWalSync? phoneOverride) async {
  final uid = asked.uid;
  final deleted = await readDeletedAccountUids();
  if (_returned(asked)) return;
  final owners = withDeletedAccountUid(deleted, uid);
  LocalWalSync audio() =>
      phoneOverride ?? phoneForDeletionTesting ?? ServiceManager.instance().wal.getSyncs().phone as LocalWalSync;
  if (!context.mounted || accountReplaced(AuthService.instance, uid)) {
    if (uid.isEmpty) return;
    try {
      await saveDeletedAccountUids(owners);
    } finally {
      // Leaving the account has already cleared the rest.
      if (!_returned(asked)) {
        try {
          await audio().purgeAccountWals(uid);
        } catch (_) {
          // The next load erases what is left of a listed account.
        }
        await eraseLegacyPendantRecordings(uid);
      }
    }
    return;
  }
  // Read before anything clears them; the preferences wipe removes the saved devices.
  final savedDeviceIds = savedBluetoothDeviceIds(SharedPreferencesUtil());
  final retirement = context.read<CaptureProvider>().clearUserData(accountDeleted: true);
  final phone = audio();
  await clearDeletedAccountSession(
    authService: AuthService.instance,
    isReplaced: () => accountToDeleteReplaced(asked),
    purgeAccountAudio: () async {
      // Remember accepted deletion before touching disk so a killed process retries on load.
      try {
        if (uid.isNotEmpty && !_returned(asked)) await saveDeletedAccountUids(owners);
      } finally {
        await retirement;
        if (!_returned(asked)) {
          await phone.purgeAccountWals(uid);
          await eraseLegacyPendantRecordings(uid);
        }
      }
    },
    clearUserState: () async {
      if (context.mounted) {
        await context.read<AuthenticationProvider>().retireUserState(context, captureRetirement: retirement);
      }
    },
    clearWal: WalFileManager.clearAll,
    clearPreferences: clearPreferencesForDeletion,
    rememberDeletedAccount: uid.isEmpty
        ? null
        : () async {
            if (!_returned(asked)) await saveDeletedAccountUids(owners);
          },
    forgetPairedDevices: (isCancelled) => forgetPairedDevicesForDeletedAccount(
      savedDeviceIds: savedDeviceIds,
      forgetDevice: (id, {isCancelled}) =>
          ServiceManager.instance().device.forgetDevice(id, removeAccessory: false, isCancelled: isCancelled),
      removeAllAccessories: AccessorySetup.instance.removeAll,
      isCancelled: isCancelled,
    ),
  );
}
