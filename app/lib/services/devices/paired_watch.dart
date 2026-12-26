import 'dart:async';

import 'package:flutter/foundation.dart';

import 'package:omi/gen/pigeon_communicator.g.dart';
import 'package:omi/utils/logger.dart';

/// Whether an Apple Watch is paired with this iPhone. Null when the phone did not say within two
/// seconds, or cannot (an iPad). Always false on Android, without asking.
Future<bool?> readPairedWatch() async {
  if (defaultTargetPlatform != TargetPlatform.iOS) return false;
  try {
    return await WatchRecorderHostAPI().isWatchPaired().timeout(const Duration(seconds: 2));
  } catch (error) {
    Logger.debug('Paired Apple Watch unknown: $error');
    return null;
  }
}
