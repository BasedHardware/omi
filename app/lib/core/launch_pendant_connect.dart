import 'dart:async';

import 'package:flutter/foundation.dart';

import 'package:omi/backend/http/api/account_deletion.dart';
import 'package:omi/backend/http/api_result.dart';
import 'package:omi/services/auth/put_off_deletion.dart';

/// Starts the saved pendant once launch has passed every gate in front of Home.
///
/// Home also starts it from its first frame. When iOS relaunches the app in the
/// background no frame is drawn, Home is never built, and without this the
/// pendant stays unmanaged (and unrecorded) until the user opens the app.
/// Returns whether [connect] ran.
Future<bool> connectSavedPendantAtLaunch({
  required bool signedIn,
  required String Function() owner,
  required Future<ApiResult<AccountDeletionStatus>> Function() deletion,
  required Listenable cutover,
  required bool Function() cutoverAllows,
  required bool Function() opensHome,
  required bool Function() active,
  required Future<void> disposed,
  required Future<void> Function() connect,
}) async {
  if (!signedIn) return false;
  final launchOwner = owner();
  bool current() => active() && owner() == launchOwner;
  final status = await deletion();
  if (!current()) return false;
  if (status is! ApiSuccess<AccountDeletionStatus> || !opensAccount(status.data)) return false;
  // A cold start fences product traffic until the owner's cutover control arrives.
  if (!cutoverAllows()) {
    final allowed = Completer<void>();
    void check() {
      if (!allowed.isCompleted && (cutoverAllows() || !current())) allowed.complete();
    }

    cutover.addListener(check);
    try {
      // The caller going away ends the wait even if the fence never changes again.
      await Future.any([allowed.future, disposed]);
    } finally {
      cutover.removeListener(check);
    }
  }
  if (!current() || !opensHome()) return false;
  await connect();
  return true;
}
