import 'dart:async';
import 'dart:io';

import 'package:flutter/foundation.dart';
import 'package:flutter_test/flutter_test.dart';

import 'package:omi/backend/http/api/account_deletion.dart';
import 'package:omi/backend/http/api_result.dart';
import 'package:omi/core/launch_pendant_connect.dart';

void main() {
  const allowed = ApiSuccess(AccountDeletionStatus());

  Future<bool> launch({
    bool signedIn = true,
    ApiResult<AccountDeletionStatus> deletion = allowed,
    String Function()? owner,
    ValueNotifier<bool>? cutover,
    bool opensHome = true,
    bool Function()? active,
    Future<void>? disposed,
    required List<String> connects,
  }) {
    final gate = cutover ?? ValueNotifier(true);
    return connectSavedPendantAtLaunch(
      signedIn: signedIn,
      owner: owner ?? () => 'owner',
      deletion: () async => deletion,
      cutover: gate,
      cutoverAllows: () => gate.value,
      opensHome: () => opensHome,
      active: active ?? () => true,
      disposed: disposed ?? Completer<void>().future,
      connect: () async => connects.add('connect'),
    );
  }

  // iOS relaunches the app in the background after ending it. No frame is drawn
  // there, so nothing here may wait for one: the test never pumps a frame.
  testWidgets('a launch that draws no frame still starts the saved pendant', (tester) async {
    final connects = <String>[];
    expect(await launch(connects: connects), isTrue);
    expect(connects, ['connect']);
    expect(tester.binding.hasScheduledFrame, isFalse);
  });

  test('the cold-start cutover fence delays the pendant instead of dropping it', () async {
    final connects = <String>[];
    final cutover = ValueNotifier(false);
    final done = launch(cutover: cutover, connects: connects);
    await pumpEventQueue();
    expect(connects, isEmpty);
    cutover.value = true;
    expect(await done, isTrue);
    expect(connects, ['connect']);
    // The listener is gone: a later change cannot start a second connection.
    cutover.value = false;
    cutover.value = true;
    await pumpEventQueue();
    expect(connects, ['connect']);
  });

  test('a disposed shell stops waiting on a fence that never lifts', () async {
    final connects = <String>[];
    final cutover = ValueNotifier(false);
    final disposed = Completer<void>();
    var mounted = true;
    final done = launch(cutover: cutover, active: () => mounted, disposed: disposed.future, connects: connects);
    await pumpEventQueue();
    mounted = false;
    disposed.complete();
    expect(await done, isFalse);
    // Nothing is left listening: lifting the fence later connects nothing.
    cutover.value = true;
    await pumpEventQueue();
    expect(connects, isEmpty);
  });

  test('launch connects only where Home would have', () async {
    final connects = <String>[];
    expect(await launch(signedIn: false, connects: connects), isFalse);
    expect(
      await launch(deletion: const ApiSuccess(AccountDeletionStatus(pendingDeletion: true)), connects: connects),
      isFalse,
    );
    expect(
      await launch(deletion: const ApiFailure(ApiProblem(ApiProblemKind.transport)), connects: connects),
      isFalse,
    );
    expect(await launch(opensHome: false, connects: connects), isFalse);
    expect(await launch(active: () => false, connects: connects), isFalse);
    expect(connects, isEmpty);
  });

  test('an account change during the launch checks cancels the connection', () async {
    final connects = <String>[];
    var owner = 'first';
    final deletion = Completer<ApiResult<AccountDeletionStatus>>();
    final gate = ValueNotifier(true);
    final done = connectSavedPendantAtLaunch(
      signedIn: true,
      owner: () => owner,
      deletion: () => deletion.future,
      cutover: gate,
      cutoverAllows: () => gate.value,
      opensHome: () => true,
      active: () => true,
      disposed: Completer<void>().future,
      connect: () async => connects.add('connect'),
    );
    owner = 'second';
    deletion.complete(allowed);
    expect(await done, isFalse);
    expect(connects, isEmpty);
  });

  // Static tripwire: the shell must start the pendant from initState itself. A
  // frame callback never runs on a background relaunch.
  test('the app shell starts the pendant outside any frame callback', () {
    final source = File('lib/core/app_shell.dart').readAsStringSync();
    final initState = RegExp(r'void initState\(\) \{(.*?)\n  \}', dotAll: true).firstMatch(source)!.group(1)!;
    final trigger = initState.indexOf('unawaited(_connectSavedPendantAtLaunch());');
    expect(trigger, greaterThan(0));
    expect(trigger, lessThan(initState.indexOf('addPostFrameCallback')));
  });
}
