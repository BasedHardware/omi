// The first account check after signing in, when sign-in finishes writing its session under it.
import 'dart:async';

import 'package:flutter_test/flutter_test.dart';

import 'package:omi/backend/http/api/account_deletion.dart';
import 'package:omi/backend/http/api_result.dart';
import 'package:omi/services/account_deletion_data.dart';
import 'package:omi/services/auth/auth_token_result.dart';

void main() {
  const refused = ApiFailure<AccountDeletionStatus>(ApiProblem(ApiProblemKind.authTerminal));
  const active = ApiSuccess(AccountDeletionStatus());

  Future<(ApiResult<AccountDeletionStatus>, int)> run(
    ApiResult<AccountDeletionStatus> Function(int read) answer, {
    required int Function(int read) generationAfter,
    bool signsOut = false,
  }) async {
    var generation = 0;
    var reads = 0;
    var signedIn = true;
    final result = await readForSettledSession(
      read: () async {
        reads++;
        generation = generationAfter(reads);
        if (signsOut) signedIn = false;
        return answer(reads);
      },
      session: () => signedIn ? AuthSessionSnapshot(ownerUid: 'a', generation: generation) : null,
      isCurrent: (snapshot) => signedIn && snapshot.generation == generation,
    );
    return (result, reads);
  }

  test('asks again when sign-in finished under the check', () async {
    final (result, reads) = await run((read) => read == 1 ? refused : active, generationAfter: (_) => 1);
    expect(result, isA<ApiSuccess<AccountDeletionStatus>>());
    expect(reads, 2);
  });

  test('a failure in a session that stood still is the answer', () async {
    final (result, reads) = await run((_) => refused, generationAfter: (_) => 0);
    expect(result, same(refused));
    expect(reads, 1);
  });

  test('an answer is kept even when the session moved', () async {
    final (_, reads) = await run((_) => active, generationAfter: (read) => read);
    expect(reads, 1);
  });

  test('stops after three reads, and at once when signed out', () async {
    expect((await run((_) => refused, generationAfter: (read) => read)).$2, 3);
    expect((await run((_) => refused, generationAfter: (read) => read, signsOut: true)).$2, 1);
  });

  group('checks that overlap', () {
    const deleting = ApiSuccess(AccountDeletionStatus(pendingDeletion: true));
    const offline = ApiFailure<AccountDeletionStatus>(ApiProblem(ApiProblemKind.transport));

    late AccountDeletionChecks checks;
    late List<bool> saved;
    late List<Completer<({ApiResult<AccountDeletionStatus> result, bool answered})>> reads;
    var current = true;

    setUp(() {
      current = true;
      saved = [];
      reads = [];
      checks = AccountDeletionChecks(
        'a',
        isCurrent: (_) => current,
        onAnswer: (answer, {required repeated}) async => saved.add(answer.pendingDeletion),
      );
    });

    Future<ApiResult<AccountDeletionStatus>> check({bool refresh = false}) => checks.latest(() {
          reads.add(Completer());
          return reads.last.future;
        }, refresh: refresh);

    void answer(int read, ApiResult<AccountDeletionStatus> result, {bool answered = true}) =>
        reads[read].complete((result: result, answered: answered && result is ApiSuccess<AccountDeletionStatus>));

    for (final (earlier, later) in [(active, deleting), (deleting, active)]) {
      final pending = later.data.pendingDeletion;

      test('an earlier check that answers last changes nothing, pending=$pending', () async {
        final first = check();
        final second = check(refresh: true);
        answer(1, later);
        expect(await second, same(later));
        answer(0, earlier);
        expect(await first, same(later));
        expect(saved, [pending]);
        expect(await check(), same(later));
      });

      test('answers in order end on the later one, pending=$pending', () async {
        final first = check();
        final second = check(refresh: true);
        answer(0, earlier);
        expect(await first, same(earlier));
        answer(1, later);
        expect(await second, same(later));
        expect(saved, [!pending, pending]);
      });
    }

    test('an earlier answer counts when the later check got none', () async {
      final first = check();
      final second = check(refresh: true);
      answer(1, offline);
      expect(await second, same(offline));
      answer(0, deleting);
      expect(await first, same(deleting));
      expect(await check(), same(deleting));
      expect(saved, [true]);
    });

    test('an account assumed active without a connection never replaces an answer', () async {
      final first = check();
      final second = check(refresh: true);
      answer(1, active, answered: false);
      expect(await second, same(active));
      expect(saved, isEmpty);
      answer(0, deleting);
      expect(await first, same(deleting));
      expect(await check(), same(deleting));

      final third = check(refresh: true);
      answer(2, active, answered: false);
      expect(await third, same(deleting));
      expect(saved, [true]);
    });

    test('a later answer waits until the phone has acted on the earlier one, and so does whoever asked', () async {
      final log = <String>[];
      final settling = <Completer<void>>[];
      checks = AccountDeletionChecks('a',
          isCurrent: (_) => current,
          onAnswer: (answer, {required repeated}) async {
            log.add('start ${answer.pendingDeletion ? 'deleting' : 'active'}');
            settling.add(Completer());
            await settling.last.future;
            log.add('end ${answer.pendingDeletion ? 'deleting' : 'active'}');
          });
      final first = check();
      final second = check(refresh: true);
      final third = check(refresh: true);
      unawaited(third.then((_) => log.add('told')));
      answer(1, deleting);
      await pumpEventQueue();
      answer(2, active);
      answer(0, deleting); // Out of date, and told only once the phone has acted on the latest.
      unawaited(first.then((_) => log.add('told')));
      await pumpEventQueue();
      expect(log, ['start deleting']);
      settling.first.complete();
      await pumpEventQueue();
      expect(log, ['start deleting', 'end deleting', 'start active']);
      settling.last.complete();
      expect(await Future.wait([first, second, third]), everyElement(same(active)));
      expect(log, ['start deleting', 'end deleting', 'start active', 'end active', 'told', 'told']);
    });

    test('an answer for an account that left is dropped', () async {
      final first = check();
      current = false;
      answer(0, deleting);
      expect(await first, isA<ApiFailure<AccountDeletionStatus>>());
      expect(saved, isEmpty);
    });
  });
}
