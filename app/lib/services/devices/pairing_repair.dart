import 'dart:io';

import 'package:flutter/services.dart';

import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/services/devices/accessory_setup.dart';

/// After Unpair: drops this phone's copy of the pendant's key, so the phone can
/// pair with it again later. False when the phone keeps it (iOS without
/// AccessorySetupKit); the user then forgets Omi in Bluetooth settings.
Future<bool> forgetPendantBond(String deviceId) async {
  if (Platform.isIOS) {
    final setup = AccessorySetup.instance;
    if (!await setup.isActive()) return false;
    if (!(await setup.accessoryIds()).contains(deviceId.toUpperCase())) return false;
    return setup.remove(deviceId);
  }
  if (Platform.isAndroid) {
    const channel = MethodChannel('com.omi/pendant_pairing');
    try {
      return await channel.invokeMethod<bool>('removeBond', deviceId) == true;
    } on PlatformException {
      return false;
    }
  }
  return false;
}

/// Called only after a stale-key result and an explicit user recovery action.
Future<BtDevice?> repairPendantPairing(BtDevice device) async {
  if (Platform.isIOS) {
    final setup = AccessorySetup.instance;
    if (!await setup.isActive()) return null;
    if ((await setup.accessoryIds()).contains(device.id.toUpperCase()) && !await setup.remove(device.id)) return null;
    final pick = await setup.pick();
    return pick.outcome == AccessoryPickOutcome.picked ? pick.device : null;
  }
  if (Platform.isAndroid) {
    const channel = MethodChannel('com.omi/pendant_pairing');
    try {
      final removed = await channel.invokeMethod<bool>('removeBond', device.id);
      return removed == true ? device : null;
    } on PlatformException {
      return null;
    }
  }
  return null;
}
