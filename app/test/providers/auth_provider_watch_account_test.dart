import 'package:firebase_auth/firebase_auth.dart';
import 'package:flutter/foundation.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/http/api/account_deletion.dart';
import 'package:omi/backend/http/api_result.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/gen/pigeon_communicator.g.dart';
import 'package:omi/providers/auth_provider.dart';
import 'package:omi/services/auth/auth_token_result.dart';
import 'package:omi/services/auth_service.dart';

import '../support/crashlytics_recorder.dart';

/// Signing in gives a paired Apple Watch the account, through the message the iPhone side answers.
class _User extends Fake implements User {
  _User(this.uid);
  @override
  final String uid;
  @override
  UserMetadata get metadata => UserMetadata(0, 0);
}

class _Auth extends Fake implements FirebaseAuth {
  @override
  User? currentUser = _User('alice');
}

class _Credential extends Fake implements UserCredential {
  @override
  AdditionalUserInfo? get additionalUserInfo => null;
}

class _Gateway implements AuthTokenGateway {
  @override
  AuthUserSnapshot? get currentUser => const AuthUserSnapshot(uid: 'alice');
  @override
  Future<RefreshedAuthToken?> forceRefresh() async =>
      RefreshedAuthToken(token: 'token', expirationTime: DateTime.now().add(const Duration(hours: 1)));
  @override
  Future<void> signOut() async {}
}

class _Provider extends AuthenticationProvider {
  _Provider({this.duringDeletionCheck}) : super(initializeListeners: false);

  final void Function(_Auth auth)? duringDeletionCheck;
  final _Auth auth = _Auth();

  @override
  FirebaseAuth get firebaseAuth => auth;

  @override
  Future<ApiResult<AccountDeletionStatus>> checkAccountDeletion({bool refresh = false}) async {
    duringDeletionCheck?.call(auth);
    return const ApiFailure(ApiProblem(ApiProblemKind.transport));
  }
}

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  const channel = 'dev.flutter.pigeon.omi_pigeon.WatchRecorderHostAPI.getWatchInfo';
  final messenger = TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger;
  var asked = 0;

  setUpAll(() async => installCrashlyticsRecorder());

  setUp(() async {
    asked = 0;
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
    AuthService.installLocalHarnessTokenGateway(_Gateway());
    debugDefaultTargetPlatformOverride = TargetPlatform.iOS;
    messenger.setMockMessageHandler(channel, (_) async {
      asked++;
      return WatchRecorderHostAPI.pigeonChannelCodec.encodeMessage([<String, String>{}]);
    });
  });

  tearDown(() {
    debugDefaultTargetPlatformOverride = null;
    messenger.setMockMessageHandler(channel, null);
  });

  Future<int> signIn(_Provider provider) async {
    var signedIn = 0;
    addTearDown(provider.dispose);
    await provider.completeSignIn(() => signedIn++, credential: _Credential(), authProvider: 'google');
    await pumpEventQueue();
    return signedIn;
  }

  test('a finished sign-in gives the watch the account once', () async {
    expect(await signIn(_Provider()), 1);
    expect(asked, 1);
  });

  test('a sign-in replaced by another account does not', () async {
    expect(await signIn(_Provider(duringDeletionCheck: (auth) => auth.currentUser = _User('bob'))), 0);
    expect(asked, 0);
  });
}
