import 'package:flutter_test/flutter_test.dart';

import 'package:omi/providers/auth_provider.dart';

/// Cold start and Sign in with Apple often give a Firebase user with no display name (Apple shares
/// it once) or email. That must not erase what the same account saved, and must never carry one
/// account's values over to another.
void main() {
  ({String email, String givenName}) resolve({
    String previousUid = 'uid-a',
    String uid = 'uid-a',
    String? firebaseEmail,
    String? firebaseDisplayName,
  }) =>
      AuthenticationProvider.resolveCachedProfile(
        previousUid: previousUid,
        uid: uid,
        savedEmail: 'saved@example.test',
        savedGivenName: 'Saved',
        firebaseEmail: firebaseEmail,
        firebaseDisplayName: firebaseDisplayName,
      );

  test('same account with no Firebase display name or email keeps the saved values', () {
    expect(resolve(), (email: 'saved@example.test', givenName: 'Saved'));
    expect(resolve(firebaseEmail: '', firebaseDisplayName: '  '), (email: 'saved@example.test', givenName: 'Saved'));
  });

  test('a different account with no Firebase values clears the previous account', () {
    expect(resolve(uid: 'uid-b'), (email: '', givenName: ''));
  });

  test('an unknown previous account clears rather than trusting stale values', () {
    expect(resolve(previousUid: ''), (email: '', givenName: ''));
  });

  test('non-empty Firebase values always win', () {
    expect(resolve(firebaseEmail: 'new@example.test', firebaseDisplayName: 'Newname Family'), (
      email: 'new@example.test',
      givenName: 'Newname',
    ));
    expect(resolve(uid: 'uid-b', firebaseEmail: 'b@example.test', firebaseDisplayName: 'Bee'), (
      email: 'b@example.test',
      givenName: 'Bee',
    ));
  });
}
