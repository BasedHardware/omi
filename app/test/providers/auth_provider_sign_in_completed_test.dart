import 'dart:async';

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
/// under the signed-in account, only after the account was accepted and the app's own sign-in step
/// finished. A cancel, a failure, a missing token, an account that cannot get in yet, an account
/// that changed under the attempt and a second tap on a running attempt send none.
const _accepted = ApiSuccess<AccountDeletionStatus>(AccountDeletionStatus());
const _pendingDeletion = ApiSuccess<AccountDeletionStatus>(AccountDeletionStatus(pendingDeletion: true));
const _unreachable = ApiFailure<AccountDeletionStatus>(ApiProblem(ApiProblemKind.transport));

class _SignIn extends AuthenticationProvider {
  _SignIn({
    required this.credential,
    this.signedInUid = 'uid-1',
    this.token = 'token',
    this.deletion = _accepted,
    this.uidAfterDeletionCheck,
    this.duringDeletionCheck,
  }) : super(initializeListeners: false);

  final Future<UserCredential?> Function() credential;
  String? signedInUid;
  final String? token;
  final ApiResult<AccountDeletionStatus> deletion;
  final String? uidAfterDeletionCheck;
  final void Function()? duringDeletionCheck;
  int credentialRequests = 0;

  @override
  Future<UserCredential?> requestAppleCredential() {
    credentialRequests++;
    return credential();
  }

  @override
  Future<UserCredential?> requestGoogleCredential() {
    credentialRequests++;
    return credential();
  }

  @override
  bool get googleUsesNativeSheet => true;

  @override
  FirebaseAuth get firebaseAuth => _Auth(signedInUid == null ? null : _User(signedInUid!));

  @override
  Future<String?> requestIdToken() async => token;

  @override
  Future<ApiResult<AccountDeletionStatus>> checkAccountDeletion({bool refresh = false}) async {
    duringDeletionCheck?.call();
    if (uidAfterDeletionCheck != null) signedInUid = uidAfterDeletionCheck;
    return deletion;
  }

  /// An accepted account registers for pushes. A test has no push service to reach.
  @override
  void saveNotificationToken() {}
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

/// What Firebase answered for this attempt: the account the credential signed in.
class _Credential extends Fake implements UserCredential {
  @override
  User? get user => _User('uid-1');

  @override
  AdditionalUserInfo? get additionalUserInfo => null;
}

/// Stands in for PostHog: it settles one identity at a time, and every event goes out under the
/// identity settled when it is delivered.
class _RecordingAdapter implements AnalyticsAdapter, AnalyticsIdentityAdapter {
  final events = <(String, Map<String, Object>, String)>[];
  bool initialized = false;
  String identity = '';

  /// While set, the next identity does not settle, so nothing is delivered.
  Completer<void>? settleGate;

  /// The sign-in events, in order. Identity and people calls are not events.
  List<(String, Map<String, Object>, String)> get signInEvents =>
      events.where((event) => event.$1.startsWith('Sign In')).toList();

  @override
  bool get isInitialized => initialized;

  @override
  Future<void> init() async => initialized = true;

  @override
  Future<String> settleIdentity(String? identity, {required bool reset}) async {
    await settleGate?.future;
    return this.identity = identity ?? _signedOut;
  }

  @override
  void track({required String eventName, Map<String, Object>? properties}) {
    events.add((eventName, Map<String, Object>.of(properties ?? const {}), identity));
  }

  @override
  dynamic noSuchMethod(Invocation invocation) => null;
}

const _signedOut = 'signed-out';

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
    // The app starts signed out (main.dart binds the signed-out identity). No auth listener runs in
    // these tests, so the provider is on its own to move analytics to the signed-in account.
    AnalyticsManager().bindIdentity(null);
    await _delivered();
  });

  tearDown(AnalyticsManager.resetForTesting);

  Future<void> tap(_SignIn provider, _Button button, Function() onSignIn) =>
      button == _Button.apple ? provider.onAppleSignIn(onSignIn) : provider.onGoogleSignIn(onSignIn);

  /// Runs [attempt] against a mounted app, then lets any failure toast close. A future the attempt
  /// waits on has to be made inside it: one made on the test's fake clock never answers here.
  Future<void> run(WidgetTester tester, _SignIn provider, Future<void> Function() attempt) async {
    await tester.pumpWidget(_app());
    addTearDown(provider.dispose);
    await tester.runAsync(() async {
      await attempt();
      await _delivered();
    });
    await tester.pump(const Duration(seconds: 9));
    await tester.pumpAndSettle();
    expect(provider.loading, isFalse);
  }

  /// Taps one button and returns how many times the app's own sign-in step ran.
  Future<int> signIn(WidgetTester tester, _Button button, _SignIn provider) async {
    var signedIn = 0;
    await run(tester, provider, () => tap(provider, button, () => signedIn++));
    return signedIn;
  }

  /// A provider whose sheet answers with a credential. `Sign In Started` is delivered before the
  /// answer, the way a real sheet leaves time for it, so the whole sequence can be read back.
  _SignIn withCredential({
    String? signedInUid = 'uid-1',
    String? token = 'token',
    ApiResult<AccountDeletionStatus> deletion = _accepted,
    String? uidAfterDeletionCheck,
    void Function()? duringDeletionCheck,
  }) =>
      _SignIn(
        credential: () async {
          await _delivered();
          return _Credential();
        },
        signedInUid: signedInUid,
        token: token,
        deletion: deletion,
        uidAfterDeletionCheck: uidAfterDeletionCheck,
        duringDeletionCheck: duringDeletionCheck,
      );

  List<String> names() => adapter.signInEvents.map((event) => event.$1).toList();

  for (final button in _Button.values) {
    testWidgets('a successful ${button.name} sign-in sends Sign In Completed once, under the new account',
        (tester) async {
      final signedIn = await signIn(tester, button, withCredential());

      expect(signedIn, 1);
      expect(names(), ['Sign In Started', 'Sign In Completed']);
      expect(adapter.signInEvents.last.$2['provider'], button.name);
      expect(adapter.signInEvents.first.$3, _signedOut);
      expect(adapter.signInEvents.last.$3, 'uid-1');
    });

    testWidgets('a ${button.name} sign-in waits for the app\'s own step before it sends the completion',
        (tester) async {
      final provider = withCredential();

      await run(tester, provider, () async {
        final step = Completer<void>();
        await tap(provider, button, () => step.future);
        await _delivered();
        expect(names(), ['Sign In Started']);

        step.complete();
      });

      expect(names(), ['Sign In Started', 'Sign In Completed']);
    });

    testWidgets('a ${button.name} sign-in whose account check failed sends no completion', (tester) async {
      final signedIn = await signIn(tester, button, withCredential(deletion: _unreachable));

      // The app's step still runs: it is what sends the reader back to Retry.
      expect(signedIn, 1);
      expect(names(), ['Sign In Started']);
    });

    testWidgets('a ${button.name} sign-in to an account pending deletion sends no completion', (tester) async {
      final signedIn = await signIn(tester, button, withCredential(deletion: _pendingDeletion));

      // The app's step still runs: it is what sends the reader to Restore Account.
      expect(signedIn, 1);
      expect(names(), ['Sign In Started']);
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

    testWidgets('a ${button.name} sign-in whose account changed during the app\'s step sends no completion',
        (tester) async {
      final provider = withCredential();

      await run(tester, provider, () async {
        final step = Completer<void>();
        await tap(provider, button, () => step.future);
        provider.signedInUid = 'uid-2';
        step.complete();
      });

      expect(names(), ['Sign In Started']);
    });
  }

  testWidgets('a second tap on a running sign-in is ignored', (tester) async {
    late Completer<UserCredential?> sheet;
    final provider = _SignIn(credential: () => sheet.future);
    var signedIn = 0;

    await run(tester, provider, () async {
      sheet = Completer<UserCredential?>();
      final taps = [tap(provider, _Button.apple, () => signedIn++)];
      await _delivered();
      taps.add(tap(provider, _Button.apple, () => signedIn++));
      taps.add(tap(provider, _Button.google, () => signedIn++));

      sheet.complete(_Credential());
      await Future.wait(taps);
    });

    expect(provider.credentialRequests, 1);
    expect(signedIn, 1);
    expect(names(), ['Sign In Started', 'Sign In Completed']);
  });

  testWidgets('a retry after a finished sign-in runs again and can complete', (tester) async {
    var sheet = 0;
    final provider = _SignIn(
      credential: () async {
        await _delivered();
        return switch (sheet++) {
          0 => throw const SignInWithAppleAuthorizationException(code: AuthorizationErrorCode.canceled, message: ''),
          1 => null,
          _ => _Credential(),
        };
      },
    );
    var signedIn = 0;

    await run(tester, provider, () async {
      await tap(provider, _Button.apple, () => signedIn++);
      await tap(provider, _Button.google, () => signedIn++);
      await tap(provider, _Button.google, () => signedIn++);
      await tap(provider, _Button.apple, () => signedIn++);
    });

    expect(provider.credentialRequests, 4);
    expect(signedIn, 2);
    expect(names(), [
      'Sign In Started',
      'Sign In Failed',
      'Sign In Failure Detail',
      'Sign In Started',
      'Sign In Failed',
      'Sign In Started',
      'Sign In Completed',
      'Sign In Started',
      'Sign In Completed',
    ]);
  });

  testWidgets('a late auth listener keeps the completion, under the new account', (tester) async {
    final provider = withCredential();

    await run(tester, provider, () async {
      // Nothing is delivered while the new identity settles.
      adapter.settleGate = Completer<void>();
      await tap(provider, _Button.apple, () {});
      await _delivered();
      expect(names(), ['Sign In Started']);

      // The Firebase listener catches up after the completion was queued.
      AnalyticsManager().bindIdentity('uid-1');
      adapter.settleGate!.complete();
    });

    expect(names(), ['Sign In Started', 'Sign In Completed']);
    expect(adapter.signInEvents.last.$3, 'uid-1');
  });

  testWidgets('an early auth listener leaves one completion, under the new account', (tester) async {
    final provider = withCredential(duringDeletionCheck: () => AnalyticsManager().bindIdentity('uid-1'));

    await signIn(tester, _Button.google, provider);

    expect(names(), ['Sign In Started', 'Sign In Completed']);
    expect(adapter.signInEvents.last.$3, 'uid-1');
  });

  testWidgets('an error in the app\'s own step is not a sign-in failure and sends no completion', (tester) async {
    final provider = withCredential();
    final errors = <Object>[];

    await run(tester, provider, () async {
      await runZonedGuarded(
        () => tap(provider, _Button.apple, () async => throw StateError('step')),
        (error, _) => errors.add(error),
      );
    });

    expect(errors, [isStateError]);
    expect(names(), ['Sign In Started']);
  });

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

/// Lets a settling identity and the queued events go out.
Future<void> _delivered() async {
  await Future<void>.delayed(Duration.zero);
  await AnalyticsManager.flushPending(force: true);
}
