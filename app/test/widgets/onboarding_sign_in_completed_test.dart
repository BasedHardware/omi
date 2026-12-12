import 'dart:async';

import 'package:firebase_auth/firebase_auth.dart';
import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:package_info_plus/package_info_plus.dart';
import 'package:provider/provider.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/http/api/account_deletion.dart';
import 'package:omi/backend/http/api_result.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/env/env.dart';
import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/pages/onboarding/ai_consent_widget.dart';
import 'package:omi/pages/onboarding/auth.dart';
import 'package:omi/pages/onboarding/wrapper.dart';
import 'package:omi/providers/auth_provider.dart';
import 'package:omi/providers/home_provider.dart';
import 'package:omi/providers/usage_provider.dart';
import 'package:omi/services/auth/auth_token_result.dart';
import 'package:omi/services/auth_service.dart';
import 'package:omi/utils/analytics/analytics_adapter.dart';
import 'package:omi/utils/analytics/analytics_manager.dart';

/// The onboarding screen's own sign-in step decides whether a sign-in counts: `Sign In Completed`
/// goes out when the step accepted the account and recorded its Auth step, and not when the screen
/// was gone by the time the credential came back.
const _uid = 'onboarding-reader';

class _TestEnv implements EnvFields {
  @override
  String? get posthogApiKey => null;
  @override
  String? get apiBaseUrl => null;
  @override
  String? get intercomAppId => 'test-intercom-app';
  @override
  String? get intercomIOSApiKey => 'test-intercom-key';
  @override
  String? get intercomAndroidApiKey => 'test-intercom-key';
  @override
  String? get googleClientId => null;
  @override
  String? get googleClientSecret => null;
  @override
  bool? get useWebAuth => false;
  @override
  bool? get useAuthCustomToken => false;
}

class _SignedInGateway implements AuthTokenGateway {
  @override
  AuthUserSnapshot get currentUser => const AuthUserSnapshot(uid: _uid);

  @override
  Future<RefreshedAuthToken?> forceRefresh() async => null;

  @override
  Future<void> signOut() async {}
}

/// Google's sheet is open until the test answers it. The account is accepted.
class _GoogleSignIn extends AuthenticationProvider {
  _GoogleSignIn() : super(initializeListeners: false);

  late Completer<UserCredential?> sheet;

  @override
  Future<UserCredential?> requestGoogleCredential() => (sheet = Completer<UserCredential?>()).future;

  @override
  bool get googleUsesNativeSheet => true;

  @override
  FirebaseAuth get firebaseAuth => _Auth();

  @override
  Future<String?> requestIdToken() async => 'token';

  @override
  Future<ApiResult<AccountDeletionStatus>> checkAccountDeletion({bool refresh = false}) async =>
      const ApiSuccess(AccountDeletionStatus());

  @override
  void saveNotificationToken() {}
}

class _Auth extends Fake implements FirebaseAuth {
  @override
  User? get currentUser => _User();
}

class _User extends Fake implements User {
  @override
  String get uid => _uid;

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
  User? get user => _User();

  @override
  AdditionalUserInfo? get additionalUserInfo => null;
}

class _OfflineHomeProvider extends HomeProvider {
  @override
  Future<void> setupHasSpeakerProfile() async {}
}

class _OfflineUsageProvider extends UsageProvider {
  @override
  Future<void> fetchSubscription({bool fresh = false}) async {}
}

class _RecordingAdapter implements AnalyticsAdapter {
  final names = <String>[];

  @override
  bool get isInitialized => true;

  @override
  Future<void> init() async {}

  @override
  void track({required String eventName, Map<String, Object>? properties}) => names.add(eventName);

  @override
  dynamic noSuchMethod(Invocation invocation) => null;
}

void main() {
  late _RecordingAdapter adapter;
  late _GoogleSignIn provider;

  setUpAll(() => Env.init(_TestEnv()));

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
    AuthService.installLocalHarnessTokenGateway(_SignedInGateway());
    AuthService.instance.markAuthenticatedUser(_uid);
    adapter = _RecordingAdapter();
    AnalyticsManager.configure(adapter);
    await AnalyticsManager.init();
    AnalyticsManager().bindIdentity(null);
    provider = _GoogleSignIn();

    const intercom = MethodChannel('maido.io/intercom');
    final messenger = TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger;
    messenger.setMockMethodCallHandler(intercom, (_) async => false);
    addTearDown(() => messenger.setMockMethodCallHandler(intercom, null));
  });

  tearDown(AnalyticsManager.resetForTesting);

  Widget app({required bool onboarding}) => MultiProvider(
        providers: [
          ChangeNotifierProvider<AuthenticationProvider>.value(value: provider),
          ChangeNotifierProvider<HomeProvider>(create: (_) => _OfflineHomeProvider()),
          ChangeNotifierProvider<UsageProvider>(create: (_) => _OfflineUsageProvider()),
        ],
        child: MaterialApp(
          localizationsDelegates: AppLocalizations.localizationsDelegates,
          supportedLocales: AppLocalizations.supportedLocales,
          home: onboarding ? const OnboardingWrapper(forceAuthPage: true) : const Scaffold(body: SizedBox()),
        ),
      );

  /// What the Google button does (auth.dart): it hands the wrapper's real step to the provider.
  /// The Firebase listener moves analytics to the account as the credential comes back.
  Future<void> signInWithGoogle(WidgetTester tester, {required bool leaveOnboardingFirst}) async {
    await tester.pumpWidget(app(onboarding: true));
    final step = tester.widget<AuthComponent>(find.byType(AuthComponent)).onSignIn;
    late Future<void> signIn;
    await tester.runAsync(() async {
      signIn = provider.onGoogleSignIn(step);
      await Future<void>.delayed(Duration.zero);
    });
    if (leaveOnboardingFirst) {
      await tester.pumpWidget(app(onboarding: false));
      expect(find.byType(OnboardingWrapper), findsNothing);
    }
    await tester.runAsync(() async {
      AnalyticsManager().bindIdentity(_uid);
      provider.sheet.complete(_Credential());
      await signIn;
      await Future<void>.delayed(Duration.zero);
      await AnalyticsManager.flushPending(force: true);
    });
    await tester.pumpAndSettle();
    expect(tester.takeException(), isNull);
  }

  testWidgets('the onboarding screen accepts the sign-in: its Auth step and the completion go out', (tester) async {
    await signInWithGoogle(tester, leaveOnboardingFirst: false);

    expect(find.byType(AiConsentWidget), findsOneWidget);
    expect(
        adapter.names, containsAllInOrder(['Sign In Started', 'Onboarding Step Auth Completed', 'Sign In Completed']));
    expect(adapter.names.where((name) => name == 'Sign In Completed'), hasLength(1));
  });

  testWidgets('the onboarding screen is gone when the credential comes back: no Auth step, no completion',
      (tester) async {
    await signInWithGoogle(tester, leaveOnboardingFirst: true);

    expect(adapter.names, contains('Sign In Started'));
    expect(adapter.names, isNot(contains('Onboarding Step Auth Completed')));
    expect(adapter.names, isNot(contains('Sign In Completed')));
  });
}
