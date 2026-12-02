import 'dart:io';

import 'package:flutter/services.dart';

import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/services/devices/accessory_setup.dart';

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
