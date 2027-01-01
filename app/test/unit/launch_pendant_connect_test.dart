import 'dart:async';
import 'dart:io';

import 'package:fake_async/fake_async.dart';
import 'package:flutter/foundation.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/http/api/account_deletion.dart';
import 'package:omi/backend/http/api_result.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/core/launch_pendant_connect.dart';
import 'package:omi/services/auth/put_off_deletion.dart';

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
      deletion: ({bool refresh = false}) async => deletion,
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

  // No clear "this account works", but no `pendingDeletion` either.
  for (final standing in [AccountStanding.deleting, AccountStanding.onHold, AccountStanding.unknown]) {
    test('${standing.name} while a deletion waits here: the saved pendant is not started', () async {
      SharedPreferences.setMockInitialValues({'uid': 'owner'});
      await SharedPreferencesUtil.init();
      await putOffDeletion('owner', '', null);
      final connects = <String>[];
      final status = ApiSuccess(AccountDeletionStatus(standing: standing));
      expect(await launch(deletion: status, connects: connects), isFalse);
      await dropPutOffDeletion('owner');
      expect(connects, isEmpty);
      expect(await launch(deletion: status, connects: connects), isTrue, reason: 'as before without one');
    });
  }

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

  test('everything that starts for an account asks opensAccount, not only whether the deletion can be undone', () {
    const answer = {'lib/backend/http/api/account_deletion.dart', 'lib/services/auth/put_off_deletion.dart'};
    final readers = [
      for (final file in Directory('lib').listSync(recursive: true).whereType<File>())
        if (file.path.endsWith('.dart') &&
            !answer.contains(file.path) &&
            file.readAsStringSync().contains(RegExp(r'\b(data|status|deletion)\.pendingDeletion\b')))
          file.path,
    ];
    expect(readers, isEmpty);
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
      await launch(deletion: const ApiFailure(ApiProblem(ApiProblemKind.authTerminal)), connects: connects),
      isFalse,
    );
    expect(await launch(opensHome: false, connects: connects), isFalse);
    expect(await launch(active: () => false, connects: connects), isFalse);
    expect(connects, isEmpty);
  });

  // A one-shot check left the pendant unmanaged for the life of a background process.
  test('a failed deletion read is asked again until it answers or the shell goes away', () {
    for (final disposes in [false, true]) {
      fakeAsync((async) {
        final connects = <String>[];
        final asks = <bool>[];
        final disposed = Completer<void>();
        final gate = ValueNotifier(true);
        bool? result;
        connectSavedPendantAtLaunch(
          signedIn: true,
          owner: () => 'owner',
          deletion: ({bool refresh = false}) async {
            asks.add(refresh);
            return asks.length < 9 ? const ApiFailure(ApiProblem(ApiProblemKind.server, statusCode: 503)) : allowed;
          },
          cutover: gate,
          cutoverAllows: () => gate.value,
          opensHome: () => true,
          active: () => !disposed.isCompleted,
          disposed: disposed.future,
          connect: () async => connects.add('connect'),
        ).then((value) => result = value);
        async.elapse(const Duration(seconds: 1));
        expect(asks, [false]);
        async.elapse(const Duration(seconds: 1));
        expect(asks, [false, true], reason: 'a retry must bypass the cached failure');
        if (disposes) {
          disposed.complete();
          async.elapse(const Duration(minutes: 10));
          expect((result, asks.length, connects.length), (false, 2, 0));
        } else {
          // 4 + 8 + 16 + 32 + 60 + 60 + 60 more seconds.
          async.elapse(const Duration(seconds: 239));
          expect(connects, isEmpty);
          async.elapse(const Duration(seconds: 1));
          expect((result, asks.length, connects.length), (true, 9, 1));
        }
      });
    }
  });

  // The user has the app open on a network that carries nothing. Once it does, the pendant must not wait a minute.
  test('a read nothing answered is asked again within seconds, however long it takes', () {
    for (final kind in [ApiProblemKind.transport, ApiProblemKind.authTransient]) {
      fakeAsync((async) {
        var online = false;
        var asks = 0;
        final connects = <String>[];
        connectSavedPendantAtLaunch(
          signedIn: true,
          owner: () => 'owner',
          deletion: ({bool refresh = false}) async {
            asks++;
            return online ? allowed : ApiFailure(ApiProblem(kind));
          },
          cutover: ValueNotifier(true),
          cutoverAllows: () => true,
          opensHome: () => true,
          active: () => true,
          disposed: Completer<void>().future,
          connect: () async => connects.add('connect'),
        );
        async.elapse(const Duration(minutes: 10));
        expect(connects, isEmpty);
        expect(asks, inInclusiveRange(100, 125), reason: 'at most one try every 5 s');
        online = true;
        async.elapse(const Duration(seconds: 5));
        expect(connects, ['connect']);
      });
    }
  });

  test('an account change during the launch checks cancels the connection', () async {
    final connects = <String>[];
    var owner = 'first';
    final deletion = Completer<ApiResult<AccountDeletionStatus>>();
    final gate = ValueNotifier(true);
    final done = connectSavedPendantAtLaunch(
      signedIn: true,
      owner: () => owner,
      deletion: ({bool refresh = false}) => deletion.future,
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
