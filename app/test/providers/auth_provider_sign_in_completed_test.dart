import 'package:firebase_auth/firebase_auth.dart';
import 'package:flutter/material.dart';
import 'package:flutter_localizations/flutter_localizations.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:package_info_plus/package_info_plus.dart';
import 'package:shared_preferences/shared_preferences.dart';
import 'package:sign_in_with_apple/sign_in_with_apple.dart';

import 'package:omi/app_globals.dart';
import 'package:omi/backend/http/api/account_deletion.dart';
import 'package:omi/backend/http/api_result.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/providers/auth_provider.dart';
import 'package:omi/utils/analytics/analytics_adapter.dart';
import 'package:omi/utils/analytics/analytics_manager.dart';

import '../support/crashlytics_recorder.dart';

/// `Sign In Completed` is the one success signal for a mobile sign-in: sent once, with the provider,
/// only after the Firebase user, the token and the app's own sign-in step are done. A cancel, a
/// failure, a missing token or an account that changed under the attempt sends none.
class _SignIn extends AuthenticationProvider {
  _SignIn({required this.credential, this.signedInUid = 'uid-1', this.token = 'token', this.uidAfterDeletionCheck})
      : super(initializeListeners: false);

  final Future<UserCredential?> Function() credential;
  String? signedInUid;
  final String? token;
  final String? uidAfterDeletionCheck;

  @override
  Future<UserCredential?> requestAppleCredential() => credential();

  @override
  Future<UserCredential?> requestGoogleCredential() => credential();

  @override
  bool get googleUsesNativeSheet => true;

  @override
  FirebaseAuth get firebaseAuth => _Auth(signedInUid == null ? null : _User(signedInUid!));

  @override
  Future<String?> requestIdToken() async => token;

  /// The server could not be reached: the sign-in still completes, without the token and timezone sync.
  @override
  Future<ApiResult<AccountDeletionStatus>> checkAccountDeletion({bool refresh = false}) async {
    if (uidAfterDeletionCheck != null) signedInUid = uidAfterDeletionCheck;
    return const ApiFailure(ApiProblem(ApiProblemKind.transport));
  }
}

class _Auth extends Fake implements FirebaseAuth {
  _Auth(this.currentUser);

  @override
  final User? currentUser;
}

class _User extends Fake implements User {
  _User(this.uid);

  @override
  final String uid;

  @override
  bool get isAnonymous => false;

  @override
  UserMetadata get metadata => _Metadata();
}

class _Metadata extends Fake implements UserMetadata {
  @override
  DateTime? get creationTime => null;
}

class _Credential extends Fake implements UserCredential {
  @override
  AdditionalUserInfo? get additionalUserInfo => null;
}

class _RecordingAdapter implements AnalyticsAdapter {
  final events = <(String, Map<String, Object>)>[];
  bool initialized = false;

  /// The sign-in events, in order. Identity and people calls are not events.
  List<(String, Map<String, Object>)> get signInEvents =>
      events.where((event) => event.$1.startsWith('Sign In')).toList();

  @override
  bool get isInitialized => initialized;

  @override
  Future<void> init() async => initialized = true;

  @override
  void track({required String eventName, Map<String, Object>? properties}) {
    events.add((eventName, Map<String, Object>.of(properties ?? const {})));
  }

  @override
  dynamic noSuchMethod(Invocation invocation) => null;
}

Widget _app() => MaterialApp(
      navigatorKey: globalNavigatorKey,
      localizationsDelegates: const [
        AppLocalizations.delegate,
        GlobalMaterialLocalizations.delegate,
        GlobalWidgetsLocalizations.delegate,
        GlobalCupertinoLocalizations.delegate,
      ],
      supportedLocales: AppLocalizations.supportedLocales,
      home: const Scaffold(body: SizedBox()),
    );

enum _Button { apple, google }

void main() {
  late _RecordingAdapter adapter;

  setUpAll(installCrashlyticsRecorder);

  setUp(() async {
    AnalyticsManager.resetForTesting();
    SharedPreferences.setMockInitialValues({});
    PackageInfo.setMockInitialValues(
      appName: 'Omi Test',
      packageName: 'com.omi.test',
      version: '1.0.0',
      buildNumber: '1',
      buildSignature: '',
    );
    await SharedPreferencesUtil.init();
    adapter = _RecordingAdapter();
    AnalyticsManager.configure(adapter);
    await AnalyticsManager.init();
  });

  tearDown(AnalyticsManager.resetForTesting);

  /// Taps one button and returns how many times the app's own sign-in step ran.
  Future<int> signIn(WidgetTester tester, _Button button, _SignIn provider) async {
    await tester.pumpWidget(_app());
    addTearDown(provider.dispose);
    var signedIn = 0;
    await tester.runAsync(() async {
      if (button == _Button.apple) {
        await provider.onAppleSignIn(() => signedIn++);
      } else {
        await provider.onGoogleSignIn(() => signedIn++);
      }
      await AnalyticsManager.flushPending(force: true);
    });
    // Let any failure toast close before the test ends.
    await tester.pump(const Duration(seconds: 9));
    await tester.pumpAndSettle();
    expect(provider.loading, isFalse);
    return signedIn;
  }

  /// A provider whose sheet answers with a credential. `Sign In Started` is delivered before the
  /// answer, the way a real sheet leaves time for it, so the whole sequence can be read back.
  _SignIn withCredential({String? signedInUid = 'uid-1', String? token = 'token', String? uidAfterDeletionCheck}) =>
      _SignIn(
        credential: () async {
          await AnalyticsManager.flushPending(force: true);
          return _Credential();
        },
        signedInUid: signedInUid,
        token: token,
        uidAfterDeletionCheck: uidAfterDeletionCheck,
      );

  List<String> names() => adapter.signInEvents.map((event) => event.$1).toList();

  for (final button in _Button.values) {
    testWidgets('a successful ${button.name} sign-in sends Sign In Completed once, with the provider', (tester) async {
      final signedIn = await signIn(tester, button, withCredential());

      expect(signedIn, 1);
      expect(names(), ['Sign In Started', 'Sign In Completed']);
      expect(adapter.signInEvents.last.$2['provider'], button.name);
    });

    testWidgets('a ${button.name} sign-in without a token sends a failure and no completion', (tester) async {
      final signedIn = await signIn(tester, button, withCredential(token: null));

      expect(signedIn, 0);
      expect(names(), ['Sign In Started', 'Sign In Failed', 'Sign In Failure Detail']);
    });

    testWidgets('a ${button.name} credential without a Firebase user sends no completion', (tester) async {
      final signedIn = await signIn(tester, button, withCredential(signedInUid: null));

      expect(signedIn, 0);
      expect(names(), ['Sign In Started', 'Sign In Failed']);
    });

    testWidgets('a ${button.name} sign-in whose account changed under it sends no completion', (tester) async {
      final signedIn = await signIn(tester, button, withCredential(uidAfterDeletionCheck: 'uid-2'));

      expect(signedIn, 0);
      expect(names(), isNot(contains('Sign In Completed')));
    });
  }

  testWidgets('a cancelled Apple sign-in sends no completion', (tester) async {
    final signedIn = await signIn(
      tester,
      _Button.apple,
      _SignIn(
        credential: () async =>
            throw const SignInWithAppleAuthorizationException(code: AuthorizationErrorCode.canceled, message: ''),
      ),
    );

    expect(signedIn, 0);
    expect(names(), ['Sign In Started', 'Sign In Failed', 'Sign In Failure Detail']);
    expect(adapter.signInEvents[1].$2['error_class'], 'cancelled');
  });

  testWidgets('Apple error 1000 sends no completion', (tester) async {
    final signedIn = await signIn(
      tester,
      _Button.apple,
      _SignIn(
        credential: () async => throw const SignInWithAppleAuthorizationException(
            code: AuthorizationErrorCode.unknown, message: 'error 1000'),
      ),
    );

    expect(signedIn, 0);
    expect(names(), ['Sign In Started', 'Sign In Failed', 'Sign In Failure Detail']);
    expect(adapter.signInEvents[2].$2['error_code'], 'apple_unknown');
  });

  testWidgets('a closed Google sheet sends no completion', (tester) async {
    final signedIn = await signIn(tester, _Button.google, _SignIn(credential: () async => null));

    expect(signedIn, 0);
    expect(names(), ['Sign In Started', 'Sign In Failed']);
    expect(adapter.signInEvents.last.$2['error_class'], 'cancelled');
  });

  testWidgets('a failed Google sign-in sends no completion', (tester) async {
    final signedIn = await signIn(
      tester,
      _Button.google,
      _SignIn(credential: () async => throw FirebaseAuthException(code: 'network-request-failed')),
    );

    expect(signedIn, 0);
    expect(names(), ['Sign In Started', 'Sign In Failed', 'Sign In Failure Detail']);
    expect(adapter.signInEvents[1].$2['error_class'], 'network');
  });
}
