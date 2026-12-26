import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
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

class _ActiveAccountProvider extends AuthenticationProvider {
  _ActiveAccountProvider() : super(initializeListeners: false);

  @override
  Future<ApiResult<AccountDeletionStatus>> checkAccountDeletion({bool refresh = false}) async =>
      const ApiSuccess(AccountDeletionStatus());
}

class _OfflineHomeProvider extends HomeProvider {
  @override
  Future<void> setupHasSpeakerProfile() async {}
}

class _OfflineUsageProvider extends UsageProvider {
  @override
  Future<void> fetchSubscription({bool fresh = false}) async {}
}

void main() {
  testWidgets('sign-in reaches consent while the native Intercom lookup is pending and after it fails', (tester) async {
    Env.init(_TestEnv());
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
    SharedPreferencesUtil()
      ..uid = _uid
      ..onboardingCompleted = true; // A returning account on a fresh install still needs consent.
    AuthService.installLocalHarnessTokenGateway(_SignedInGateway());
    AuthService.instance.markAuthenticatedUser(_uid);

    final lookup = Completer<bool>();
    final nativeCalls = <String>[];
    const channel = MethodChannel('maido.io/intercom');
    final messenger = TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger;
    addTearDown(() => messenger.setMockMethodCallHandler(channel, null));
    messenger.setMockMethodCallHandler(channel, (call) {
      nativeCalls.add(call.method);
      return lookup.future;
    });

    await tester.pumpWidget(
      MultiProvider(
        providers: [
          ChangeNotifierProvider<AuthenticationProvider>(create: (_) => _ActiveAccountProvider()),
          ChangeNotifierProvider<HomeProvider>(create: (_) => _OfflineHomeProvider()),
          ChangeNotifierProvider<UsageProvider>(create: (_) => _OfflineUsageProvider()),
        ],
        child: const MaterialApp(
          localizationsDelegates: AppLocalizations.localizationsDelegates,
          supportedLocales: AppLocalizations.supportedLocales,
          home: OnboardingWrapper(forceAuthPage: true),
        ),
      ),
    );

    // Run the wrapper's real post-auth callback with the authenticated session above.
    tester.widget<AuthComponent>(find.byType(AuthComponent)).onSignIn();
    await tester.pumpAndSettle();
    expect(nativeCalls, ['isUserLoggedIn']);
    expect(find.byType(AiConsentWidget), findsOneWidget);

    lookup.completeError(PlatformException(code: 'identity_lookup_failed'));
    await tester.pumpAndSettle();
    expect(tester.takeException(), isNull);
    expect(find.byType(AiConsentWidget), findsOneWidget);
  });
}
