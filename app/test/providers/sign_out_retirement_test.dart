import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:provider/provider.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/app_globals.dart';
import 'package:omi/backend/http/api/account_deletion.dart';
import 'package:omi/backend/http/api_result.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/pages/onboarding/ai_consent_widget.dart';
import 'package:omi/pages/onboarding/auth.dart';
import 'package:omi/pages/onboarding/wrapper.dart';
import 'package:omi/pages/settings/sign_out.dart';
import 'package:omi/providers/auth_provider.dart';
import 'package:omi/providers/home_provider.dart';
import 'package:omi/providers/message_provider.dart';
import 'package:omi/providers/usage_provider.dart';
import 'package:omi/providers/voice_recorder_provider.dart';
import 'package:omi/services/auth/auth_token_result.dart';
import 'package:omi/services/auth_service.dart';

import '../helpers/account_sign_in_fixture.dart';

/// Signs out for real, except that only the chat is cleared.
class _LeavingAuth extends AccountSignInFixture {
  int cleared = 0;
  Completer<void>? running;

  @override
  Future<void> clearUserState(BuildContext context, {required String ownerUid, Future<bool>? captureRetirement}) async {
    cleared++;
    context.read<MessageProvider>().clearUserData();
    await running?.future;
  }

  @override
  Future<ApiResult<AccountDeletionStatus>> checkAccountDeletion({bool refresh = false}) async =>
      const ApiSuccess(AccountDeletionStatus());
}

class _VoiceNotes extends VoiceRecorderProvider {
  int cleared = 0;

  @override
  Future<void> clearUserData() async => cleared++;
}

/// Firebase keeps the account signed in: the sign-out throws.
class _StuckGateway implements AuthTokenGateway {
  @override
  AuthUserSnapshot get currentUser => const AuthUserSnapshot(uid: AccountSignInFixture.uid);

  @override
  Future<RefreshedAuthToken?> forceRefresh() async => null;

  @override
  Future<void> signOut() async => throw StateError('not signed out');
}

class _OfflineHome extends HomeProvider {
  @override
  Future<void> setupHasSpeakerProfile() async {}
}

class _OfflineUsage extends UsageProvider {
  @override
  Future<void> fetchSubscription({bool fresh = false}) async {}
}

void main() {
  late _LeavingAuth auth;
  late MessageProvider chat;
  late _VoiceNotes notes;

  Future<BuildContext> mount(WidgetTester tester, {Widget home = const Text('Home')}) async {
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
    SharedPreferencesUtil().uid = AccountSignInFixture.uid;
    auth = _LeavingAuth();
    chat = MessageProvider();
    notes = _VoiceNotes();
    await tester.pumpWidget(MultiProvider(
      providers: [
        ChangeNotifierProvider<AuthenticationProvider>.value(value: auth),
        ChangeNotifierProvider<MessageProvider>.value(value: chat),
        ChangeNotifierProvider<VoiceRecorderProvider>.value(value: notes),
        ChangeNotifierProvider<HomeProvider>(create: (_) => _OfflineHome()),
        ChangeNotifierProvider<UsageProvider>(create: (_) => _OfflineUsage()),
      ],
      child: MaterialApp(
        navigatorKey: globalNavigatorKey,
        localizationsDelegates: AppLocalizations.localizationsDelegates,
        supportedLocales: AppLocalizations.supportedLocales,
        home: home,
      ),
    ));
    await tester.pumpAndSettle();
    addTearDown(auth.dispose);
    addTearDown(chat.dispose);
    addTearDown(notes.dispose);
    return globalNavigatorKey.currentContext!;
  }

  testWidgets('a sign-out ends chat work and a voice note that started while the account was leaving', (tester) async {
    final root = await mount(tester);
    await auth.retireUserState(root);
    final started = chat.accountEpoch;
    expect(notes.cleared, 0);
    auth.user = null;
    expect(chat.accountEpoch, isNot(started));
    expect(notes.cleared, 1);
    expect(auth.cleared, 1);
    await tester.pumpAndSettle();
  });

  testWidgets('a sign-out is shared while it runs, also by the account leaving', (tester) async {
    final root = await mount(tester);
    auth.running = Completer<void>();
    final leaving = Future.wait([auth.retireUserState(root), auth.retireUserState(root)]);
    auth.user = null;
    expect(auth.cleared, 1);
    auth.running!.complete();
    await leaving;
    await tester.pumpAndSettle();
  });

  // One test, and the only one that touches the sign-in service: its queue runs on the clock of the test that
  // uses it first.
  testWidgets('a sign-out that failed does not stand in for the next one, from Settings or during setup',
      (tester) async {
    AuthService.installLocalHarnessTokenGateway(_StuckGateway());
    final root = await mount(tester);
    final fromSettings = expectLater(confirmAndSignOut(root), throwsStateError);
    await tester.pumpAndSettle();
    await tester.tap(find.text('Sign Out'));
    await tester.pumpAndSettle();
    await fromSettings;
    expect(auth.cleared, 1);
    auth.updateUser('second-owner', ['apple.com']);
    expect(auth.cleared, 2, reason: 'Settings');
    await tester.pumpAndSettle();

    await mount(tester, home: const OnboardingWrapper(forceAuthPage: true));
    tester.widget<AuthComponent>(find.byType(AuthComponent)).onSignIn();
    await tester.pumpAndSettle();
    final consent = tester.widget<AiConsentWidget>(find.byType(AiConsentWidget));
    await expectLater(Future.sync(consent.onUseDifferentAccount), throwsStateError);
    expect(auth.cleared, 1);
    auth.updateUser('second-owner', ['apple.com']);
    expect(auth.cleared, 2, reason: 'setup');
    await tester.pumpAndSettle();
  });
}
