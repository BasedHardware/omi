import 'package:flutter/foundation.dart';

import 'package:omi/gen/pigeon_communicator.g.dart';
import 'package:omi/utils/logger.dart';

/// Gives a paired Apple Watch the account that just signed in. The iPhone otherwise sends it only
/// at launch, so after a first sign-in the watch would refuse to record until the app is reopened.
/// Asking for the watch info sends the account first, and only when it changed.
Future<void> shareAccountWithWatch({WatchRecorderHostAPI? host}) async {
  if (defaultTargetPlatform != TargetPlatform.iOS) return;
  try {
    await (host ?? WatchRecorderHostAPI()).getWatchInfo();
  } catch (e) {
    Logger.debug('Sharing the account with the watch failed: ${e.runtimeType}');
  }
}
