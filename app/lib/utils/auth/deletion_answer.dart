/// The answer to a request to delete an account can be old by the time the phone hears it: the account may have been
/// restored elsewhere. So the server is asked about the account before anything is erased. Without a clear "it is being
/// deleted" the deletion is put off, not dropped: the sign-in check asks again, also after a restart.
library;

import 'dart:async';

import 'package:flutter/material.dart';
import 'package:http/http.dart' as http;

import 'package:omi/backend/http/api/account_deletion.dart';
import 'package:omi/backend/http/api_result.dart';
import 'package:omi/backend/http/http_pool_manager.dart';
import 'package:omi/backend/http/shared.dart';
import 'package:omi/services/auth/put_off_deletion.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/auth/finish_account_deletion.dart';
import 'package:omi/utils/platform/platform_manager.dart';

const _tries = 3;
const _pause = Duration(seconds: 2);
const _limit = Duration(seconds: 10); // For one question, and so the oldest an answer can be when it counts.
const putOffDeletionRepeat = Duration(minutes: 1);

@visibleForTesting
DateTime Function() deletionAnswerClock = DateTime.now;

/// Whether the server says that the account of [token] is being deleted by the request that was answered with [wipeAt].
/// [token] is from before that request, so this is about that account whoever is signed in by now. Everything else,
/// also a sign-in that no longer works, is no such word.
Future<bool> deletionStands(String token, DateTime? wipeAt) async {
  for (var tries = 1; tries <= _tries; tries++) {
    if (tries > 1) await Future<void>.delayed(_pause);
    final asked = deletionAnswerClock();
    final ApiResult<AccountDeletionStatus> result;
    try {
      result = await AccountDeletionApi(send: (request) => _sendAs(token, request)).status().timeout(_limit);
    } catch (_) {
      continue;
    }
    // The app can sleep with the question under way, and the limit with it. The account may be restored by then.
    if (deletionAnswerClock().difference(asked) > _limit) continue;
    if (result case ApiSuccess<AccountDeletionStatus>(:final data) when data.standing != AccountStanding.unknown) {
      return data.confirmsDeletion(wipeAt);
    }
  }
  return false;
}

Future<http.Response> _sendAs(String token, ApiRequest request) async {
  // The pool gives a second reader of the same address the answer to the first, which can be older or another account's.
  final url = '${request.url}?asked=${DateTime.now().microsecondsSinceEpoch}';
  final headers = await buildHeaders(
      requireAuthCheck: false, fromHeaders: {'Authorization': 'Bearer $token'}, url: url, method: request.method);
  return HttpPoolManager.instance.send(
    () => http.Request(request.method, Uri.parse(url))..headers.addAll(headers),
    timeout: _limit,
    retries: 0,
  );
}

/// Finishes a deletion that was put off, once the server has confirmed it. The answer that led here can be old by now,
/// for example when the app slept, so the server is asked once more right before anything is erased.
class FinishPutOffDeletion extends StatefulWidget {
  const FinishPutOffDeletion({super.key, required this.checkAgain, required this.onFinished});

  /// Checks the account again. Its answer decides what is shown.
  final Future<void> Function() checkAgain;
  final VoidCallback onFinished;

  @override
  State<FinishPutOffDeletion> createState() => _FinishPutOffDeletionState();
}

class _FinishPutOffDeletionState extends State<FinishPutOffDeletion> {
  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addPostFrameCallback((_) => unawaited(_finish()));
  }

  Future<void> _finish() async {
    for (var pause = _pause; mounted; pause = pause * 2 < putOffDeletionRepeat ? pause * 2 : putOffDeletionRepeat) {
      final token = await tokenToDelete(); // The saved one can have expired while the app slept.
      final asked = accountToDelete(); // Getting the token can be what makes this sign-in known.
      final stands = deletionPutOff && await deletionStands(token, putOffDeletionDate);
      if (!mounted) return;
      if (stands) {
        await clearFinishedDeletion(context, asked,
            confirmed: true, onConfirmed: PlatformManager.instance.analytics.deleteUser);
        if (mounted) widget.onFinished();
        return;
      }
      await widget.checkAgain();
      if (mounted) await Future<void>.delayed(pause);
    }
  }

  @override
  Widget build(BuildContext context) => Scaffold(backgroundColor: OmiColors.surface0, body: const OmiLoadingState());
}

/// Asks again by itself while a put-off deletion waits for the server, but not behind a locked screen.
class AskAboutPutOffDeletion extends StatefulWidget {
  const AskAboutPutOffDeletion({super.key, required this.ask, required this.child});
  final Future<void> Function() ask;
  final Widget child;

  @override
  State<AskAboutPutOffDeletion> createState() => _AskAboutPutOffDeletionState();
}

class _AskAboutPutOffDeletionState extends State<AskAboutPutOffDeletion> {
  Timer? _next;
  // Stays set: an answer that came while the page was in use changed nothing here, but can have ended the wait.
  bool _waits = false;
  late final AppLifecycleListener _lifecycle;

  @override
  void initState() {
    super.initState();
    _waits = deletionPutOff;
    _lifecycle = AppLifecycleListener(
      onHide: () {
        _next?.cancel();
        _next = null;
      },
      onShow: _start,
    );
    _start();
  }

  void _start() {
    _next ??= Timer.periodic(putOffDeletionRepeat, (_) {
      _waits = _waits || deletionPutOff;
      if (_waits) unawaited(widget.ask());
    });
  }

  @override
  void dispose() {
    _lifecycle.dispose();
    _next?.cancel();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) => widget.child;
}
