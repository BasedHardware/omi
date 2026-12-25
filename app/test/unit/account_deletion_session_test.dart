// The first account check after signing in, when sign-in finishes writing its session under it.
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
}
