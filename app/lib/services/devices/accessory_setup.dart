import 'dart:io';

import 'package:flutter/foundation.dart';
import 'package:flutter/services.dart';

import 'package:omi/services/devices/models.dart' show omiServiceUuid;
import 'package:omi/utils/logger.dart';

/// How Apple's accessory picker ended.
enum AccessoryPickOutcome {
  /// The person chose an Omi (or one was already set up for this app): [AccessoryPick.bluetoothId].
  picked,

  /// The person closed the picker.
  cancelled,

  /// Not iOS 18+, or the picker could not be shown: use the in-app scan list.
  unavailable,
}

@immutable
class AccessoryPick {
  const AccessoryPick(this.outcome, {this.bluetoothId});

  final AccessoryPickOutcome outcome;

  /// The CoreBluetooth identifier of the chosen Omi; the same id the app's own scan reports.
  final String? bluetoothId;
}

/// Apple's AccessorySetupKit picker ("Nearby Accessories → Set Up") for the Omi pendant, iOS 18+.
/// The native side is `ios/Runner/Ble/OmiAccessorySetupPlugin.swift`. Everywhere else
/// [isSupported] is false and pairing keeps the in-app scan list.
abstract final class AccessorySetup {
  static const _channel = MethodChannel('com.omi/accessory_setup');

  static Future<bool> isSupported() async {
    if (kIsWeb || !Platform.isIOS) return false;
    try {
      return await _channel.invokeMethod<bool>('isSupported') ?? false;
    } catch (e) {
      Logger.debug('AccessorySetup.isSupported failed: $e');
      return false;
    }
  }

  /// Shows the picker for an Omi. [displayName] is the product name on the sheet.
  static Future<AccessoryPick> pickOmi({required String displayName}) async {
    if (!await isSupported()) return const AccessoryPick(AccessoryPickOutcome.unavailable);
    try {
      final result = await _channel.invokeMapMethod<String, Object?>('pickOmi', {
        'serviceUuid': omiServiceUuid,
        'name': displayName,
      });
      final outcome = result?['outcome'];
      final id = result?['bluetoothId'];
      if (outcome == 'picked' && id is String && id.isNotEmpty) {
        return AccessoryPick(AccessoryPickOutcome.picked, bluetoothId: id);
      }
      if (outcome == 'cancelled') return const AccessoryPick(AccessoryPickOutcome.cancelled);
      return const AccessoryPick(AccessoryPickOutcome.unavailable);
    } catch (e) {
      Logger.debug('AccessorySetup.pickOmi failed: $e');
      return const AccessoryPick(AccessoryPickOutcome.unavailable);
    }
  }
}
