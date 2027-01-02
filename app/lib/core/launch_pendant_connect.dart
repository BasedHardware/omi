import 'dart:async';

import 'package:flutter/foundation.dart';

import 'package:omi/backend/http/api/account_deletion.dart';
import 'package:omi/backend/http/api_result.dart';
import 'package:omi/services/auth/put_off_deletion.dart';

const _retryLimit = Duration(minutes: 1);

/// The longest pause after a try nothing answered: the user may be looking at the app when the network returns.
/// A server that did answer keeps the longer [_retryLimit].
const _unansweredRetryLimit = Duration(seconds: 5);

/// Starts the saved pendant once launch has passed every gate in front of Home.
///
/// Home also starts it from its first frame. When iOS relaunches the app in the
/// background no frame is drawn, Home is never built, and without this the
/// pendant stays unmanaged (and unrecorded) until the user opens the app.
///
/// A failed [deletion] read is asked again with `refresh`: native code wakes the
/// app for a pendant this missed, which only helps if the launch is still trying.
/// Returns whether [connect] ran.
Future<bool> connectSavedPendantAtLaunch({
  required bool signedIn,
  required String Function() owner,
  required Future<ApiResult<AccountDeletionStatus>> Function({bool refresh}) deletion,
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
  var status = await deletion();
  var delay = const Duration(seconds: 2);
  while (current() && status is ApiFailure<AccountDeletionStatus> && status.problem.retryable) {
    final unanswered = switch (status.problem.kind) {
      ApiProblemKind.transport || ApiProblemKind.authTransient => status.problem.statusCode == null,
      _ => false,
    };
    final pause = unanswered && delay > _unansweredRetryLimit ? _unansweredRetryLimit : delay;
    await Future.any([Future<void>.delayed(pause), disposed]);
    if (!current()) return false;
    if (delay < _retryLimit) delay *= 2;
    if (delay > _retryLimit) delay = _retryLimit;
    status = await deletion(refresh: true);
  }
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
