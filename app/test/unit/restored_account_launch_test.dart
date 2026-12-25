import 'package:firebase_auth/firebase_auth.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/providers/auth_provider.dart';

class _User implements User {
  _User(this.uid, {this.isAnonymous = false});
  @override
  final String uid;
  @override
  final bool isAnonymous;
  @override
  dynamic noSuchMethod(Invocation invocation) => super.noSuchMethod(invocation);
}

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  Future<bool> opens(User? user,
      {String uid = 'owner', bool onboarded = true, List<String> deleting = const []}) async {
    SharedPreferences.setMockInitialValues({
      'uid': uid,
      'onboardingCompleted': onboarded,
      'pendingDeletionOwnerUids': deleting,
    });
    await SharedPreferencesUtil.init();
    return AuthenticationProvider.canOpenRestoredAccount(user);
  }

  test('launch opens only the onboarded account this phone already had', () async {
    expect(await opens(_User('owner')), isTrue);
    expect(await opens(_User('owner'), deleting: ['someone-else']), isTrue);

    expect(await opens(null), isFalse, reason: 'signed out');
    expect(await opens(_User('owner', isAnonymous: true)), isFalse);
    expect(await opens(_User('owner'), uid: 'previous'), isFalse, reason: 'another account wrote this phone');
    expect(await opens(_User('owner'), uid: ''), isFalse, reason: 'nothing saved to show');
    expect(await opens(_User('owner'), onboarded: false), isFalse);
    expect(await opens(_User('owner'), deleting: ['owner']), isFalse, reason: 'the server said it is being deleted');
  });
}
