// Switching straight to another account and back, without a sign-out in between.
import 'dart:async';

import 'package:firebase_auth/firebase_auth.dart';
// ignore: depend_on_referenced_packages
import 'package:firebase_auth_platform_interface/firebase_auth_platform_interface.dart';
import 'package:firebase_core/firebase_core.dart';
import 'package:firebase_core_platform_interface/test.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/env/env.dart';
import 'package:omi/providers/auth_provider.dart';
import 'package:omi/utils/platform/platform_manager.dart';

class _Auth extends FirebaseAuthPlatform {
  final _changes = StreamController<UserPlatform?>.broadcast(sync: true);
  UserPlatform? _user;

  @override
  FirebaseAuthPlatform delegateFor({required FirebaseApp app}) => this;
  @override
  FirebaseAuthPlatform setInitialValues({PigeonUserDetails? currentUser, String? languageCode}) => this;
  @override
  UserPlatform? get currentUser => _user;
  @override
  Stream<UserPlatform?> authStateChanges() => _changes.stream;
  @override
  Stream<UserPlatform?> idTokenChanges() => const Stream.empty();

  void signIn(String uid) => _changes.add(_user = _User(this, uid));
}

class _Factors extends MultiFactorPlatform {
  _Factors(super.auth);
}

class _User extends UserPlatform {
  _User(FirebaseAuthPlatform auth, String uid)
      : super(
          auth,
          _Factors(auth),
          PigeonUserDetails(
            userInfo: PigeonUserInfo(uid: uid, isAnonymous: false, isEmailVerified: true),
            providerData: [],
          ),
        );
}

void main() {
  test('an account that comes back is checked again, one that stays is not', () async {
    TestWidgetsFlutterBinding.ensureInitialized();
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
    PlatformManager.initializeForLocalHarness();
    Env.overrideApiBaseUrl('http://127.0.0.1:1/');
    addTearDown(Env.clearApiBaseUrlOverrideForTesting);
    setupFirebaseCoreMocks();
    await Firebase.initializeApp();
    final auth = _Auth();
    FirebaseAuthPlatform.instance = auth;
    auth.signIn('first');
    final provider = AuthenticationProvider();
    addTearDown(provider.dispose);
    await pumpEventQueue();
    expect(FirebaseAuth.instance.currentUser?.uid, 'first');

    final check = provider.checkAccountDeletion();
    // The listener reports the same account after its check has started.
    auth.signIn('first');
    await pumpEventQueue();
    expect(provider.checkAccountDeletion(), same(check));

    auth.signIn('second');
    auth.signIn('first');
    await pumpEventQueue();
    expect(provider.checkAccountDeletion(), isNot(same(check)));
  });
}
