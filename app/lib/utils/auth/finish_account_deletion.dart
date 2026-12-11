import 'package:flutter/material.dart';
import 'package:provider/provider.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/providers/capture_provider.dart';
import 'package:omi/services/auth_service.dart';
import 'package:omi/services/devices/accessory_setup.dart';
import 'package:omi/services/devices/discovery/device_locator.dart';
import 'package:omi/services/services.dart';
import 'package:omi/services/wals/deleted_account_uids.dart';
import 'package:omi/services/wals/wal_interfaces.dart';
import 'package:omi/utils/auth/clear_deleted_account_session.dart';
import 'package:omi/utils/auth/clear_user_state.dart';
import 'package:omi/utils/wal_file_manager.dart';

/// How long the per-device forget phase may run before moving on to the native sweep.
const deletedAccountForgetDeviceTimeout = Duration(seconds: 2);

/// Account deletion's paired-device cleanup: forgets every saved device as Forget Device does (stops
/// reconnecting, drops its link, gives its AccessorySetupKit authorization back), then sweeps what no
/// saved entry names: every other AccessorySetupKit accessory, the native saved-reconnect targets and
/// the migration store. Each step is best effort. Sign Out never calls this: it keeps the devices.
///
/// [forgetTimeout] bounds the per-device phase so a hung transport cannot starve the native sweep,
/// while [isCancelled] fences destructive steps once the outer deletion timeout has expired so a late
/// continuation cannot sweep devices paired by a subsequent account.
Future<void> forgetPairedDevicesForDeletedAccount({
  required List<String> savedDeviceIds,
  required Future<void> Function(String deviceId) forgetDevice,
  required Future<int> Function() removeAllAccessories,
  bool Function()? isCancelled,
  Duration forgetTimeout = deletedAccountForgetDeviceTimeout,
}) async {
  bool cancelled() => isCancelled?.call() ?? false;
  if (cancelled()) return;
  if (savedDeviceIds.isNotEmpty) {
    try {
      await Future.wait([
        for (final id in savedDeviceIds)
          () async {
            if (cancelled()) return;
            try {
              await forgetDevice(id);
            } catch (_) {
              // Best effort: the sweep below still clears native state.
            }
          }(),
      ]).timeout(forgetTimeout, onTimeout: () => const []);
    } catch (_) {}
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

/// Shared with the normal deletion flow: erase local audio only after the server accepts deletion.
Future<void> clearFinishedDeletion(BuildContext context) async {
  final uid = SharedPreferencesUtil().uid;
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
        await phone.purgeAccountWals(uid);
      }
    },
    clearUserState: () async {
      if (context.mounted) await clearAllUserState(context, captureRetirement: retirement);
    },
    clearWal: WalFileManager.clearAll,
    clearPreferences: SharedPreferencesUtil().clear,
    rememberDeletedAccount: uid.isEmpty ? null : () => saveDeletedAccountUids(owners),
    forgetPairedDevices: (isCancelled) => forgetPairedDevicesForDeletedAccount(
      savedDeviceIds: savedDeviceIds,
      forgetDevice: ServiceManager.instance().device.forgetDevice,
      removeAllAccessories: AccessorySetup.instance.removeAll,
      isCancelled: isCancelled,
    ),
  );
}
