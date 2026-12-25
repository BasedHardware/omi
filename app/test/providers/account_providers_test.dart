import 'dart:async';
import 'dart:io';

import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:provider/provider.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/app_globals.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/main.dart' show AccountProviders, appProviders;
import 'package:omi/pages/apps/providers/add_app_provider.dart';
import 'package:omi/pages/payments/payment_method_provider.dart';
import 'package:omi/pages/settings/restore_account.dart';
import 'package:omi/providers/announcement_provider.dart';
import 'package:omi/providers/appearance_provider.dart';
import 'package:omi/providers/auth_provider.dart';
import 'package:omi/providers/folder_provider.dart';
import 'package:omi/providers/messaging_channels_provider.dart';
import 'package:omi/providers/user_provider.dart';
import 'package:omi/services/auth_service.dart';
import 'package:omi/ui/ui.dart';

import '../helpers/account_sign_in_fixture.dart';
import '../helpers/known_account_auth.dart';

// Only the retained services need a policy. All descendants of the keyed
// account boundary are disposed together, including lazy and proxy providers.
const _exemptions = {
  'AuthenticationProvider': 'Owns the Firebase listener that drives the boundary.',
  'AppearanceProvider': 'Display preference saved on this phone.',
  'LocaleProvider': 'Language of the app on this phone.',
  'ConnectivityProvider': 'Device network reachability only.',
  'OnboardingProvider': 'Device discovery, pairing and OS permissions survive sign-out.',
  'ConversationsV3Provider': 'Capture dependency. Live and finish rows check the owner UID.',
  'EpisodeProvider': 'Capture dependency. Reads and publication are fenced by owner UID.',
};

class _Auth extends AccountSignInFixture {
  int retirements = 0;
  final seal = Completer<void>();
  String? retiringOwner;

  @override
  Future<void> retireUserState(BuildContext context, {Future<bool>? captureRetirement}) async {
    retirements++;
    retiringOwner = user?.uid;
    await seal.future;
  }

  void signOut() {
    user = null;
    notifyListeners();
  }
}

void main() {
  test('every app provider is account scoped, explicitly cleared or exempt with a reason', () {
    // Never allow a new sibling to bypass the audited list in MyApp.
    expect(File('lib/main.dart').readAsStringSync(),
        matches(RegExp(r'return MultiProvider\(\s*providers: appProviders\(\),')));
    final registrations = appProviders();
    expect(registrations.last, isA<AccountProviders>());
    final cleanup = File('lib/utils/auth/clear_user_state.dart')
        .readAsStringSync()
        .replaceAll(RegExp(r'//.*'), '')
        .replaceAll(RegExp(r'\s+'), '');
    final cleared =
        RegExp(r'context\.read<(\w+)>\(\)\.clearUserData\(\)').allMatches(cleanup).map((m) => m[1]!).toSet();
    // Sync must be captured before the await and cleared after the seal.
    if (cleanup.contains('finalsync=context.read<SyncProvider>();') &&
        cleanup.contains('awaitsync.clearUserDataAfterCapture(retiringCapture,ownerUid:ownerUid);')) {
      cleared.add('SyncProvider');
    }
    for (final registration in registrations.take(registrations.length - 1)) {
      expect(registration, isA<InheritedProvider>());
      // Provider's output is its last type argument, even for proxy and
      // inferred factory registrations. Unknown shapes fail closed.
      final name = RegExp(r'[< ](\w+)>$').firstMatch(registration.runtimeType.toString())?.group(1);
      expect(cleared.contains(name) || (_exemptions[name]?.trim().isNotEmpty ?? false), isTrue,
          reason: 'Move ${registration.runtimeType} into AccountProviders, clear it or explain its lifetime.');
    }
  });

  testWidgets('a late vocabulary save cannot refill the next account cache', (tester) async {
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
    final response = Completer<bool>();
    final user = UserProvider(vocabularySetter: (_) => response.future);
    final save = user.updateTranscriptionVocabulary(['old-account']);
    user.dispose();
    SharedPreferencesUtil().cachedTranscriptionVocabulary = ['next-account'];
    response.complete(true);
    expect(await save, isFalse);
    expect(SharedPreferencesUtil().cachedTranscriptionVocabulary, ['next-account']);
  });

  testWidgets('a late "being deleted" closes the app and every page on top of it', (tester) async {
    SharedPreferences.setMockInitialValues({'uid': 'known', 'onboardingCompleted': true});
    await SharedPreferencesUtil.init();
    AuthService.installLocalHarnessTokenGateway(const KnownAccountGateway('known'));
    OmiColors.active = OmiColors.forBrightness(Brightness.light);
    tester.binding.handleAppLifecycleStateChanged(AppLifecycleState.resumed);
    final auth = KnownAccountAuth('known', answer: () async => http.Response('', 503));
    final providers = appProviders();
    final index = providers.indexWhere((p) => p is InheritedProvider<AuthenticationProvider>);
    providers[index] = ChangeNotifierProvider<AuthenticationProvider>.value(value: auth);
    await tester.pumpWidget(MultiProvider(
      providers: providers,
      builder: (context, _) => MaterialApp(
        navigatorKey: globalNavigatorKey,
        theme: buildOmiTheme(brightness: Brightness.light),
        localizationsDelegates: AppLocalizations.localizationsDelegates,
        supportedLocales: AppLocalizations.supportedLocales,
        home: AccountDeletionGate(
          check: auth.checkAccountDeletion,
          productBuilder: (_) => const Text('Home'),
          onFinished: () {},
          onRestored: () {},
        ),
      ),
    ));
    await tester.pumpAndSettle();
    globalNavigatorKey.currentState!.push(MaterialPageRoute<void>(builder: (_) => const Text('Private detail')));
    await tester.pumpAndSettle();
    expect(find.text('Private detail'), findsOneWidget);

    auth.answer = () async => http.Response('{"pending_deletion": true}', 200);
    await tester.pump(const Duration(seconds: 36));
    await tester.pumpAndSettle();
    expect(find.text('Private detail'), findsNothing);
    expect(find.text('Home', skipOffstage: false), findsNothing);
    expect(find.text('Restore my account'), findsOneWidget);
    await tester.pumpWidget(const SizedBox());
    auth.dispose();
  });

  for (final transition in ['sign-out', 'switch', 'same-account re-login']) {
    testWidgets('$transition replaces account providers and drops pushed routes', (tester) async {
      SharedPreferences.setMockInitialValues({});
      await SharedPreferencesUtil.init();
      final prefs = SharedPreferencesUtil()..uid = AccountSignInFixture.uid;
      prefs.cachedTranscriptionVocabulary = ['private-word'];
      final auth = _Auth();
      final providers = appProviders();
      final index = providers.indexWhere((p) => p is InheritedProvider<AuthenticationProvider>);
      providers[index] = ChangeNotifierProvider<AuthenticationProvider>.value(value: auth);
      await tester.pumpWidget(MultiProvider(
        providers: providers,
        builder: (context, _) => MaterialApp(
          navigatorKey: globalNavigatorKey,
          home: const Text('Home'),
        ),
      ));
      BuildContext root() => globalNavigatorKey.currentContext!;
      final appearance = root().read<AppearanceProvider>();
      final folder = root().read<FolderProvider>()..selectFolder('private-folder');
      final payment = root().read<PaymentMethodProvider>()..updateSearchQuery('private-query');
      final draft = root().read<AddAppProvider>()..appNameController.text = 'private-draft';
      final announcements = root().read<AnnouncementProvider>();
      final channels = root().read<MessagingChannelsProvider>();
      globalNavigatorKey.currentState!.push(MaterialPageRoute<void>(builder: (_) => const Text('Private detail')));
      await tester.pumpAndSettle();

      auth.updateUser(AccountSignInFixture.uid, ['google.com']);
      await tester.pump();
      expect(root().read<FolderProvider>(), same(folder));
      expect(find.text('Private detail'), findsOneWidget);

      if (transition == 'switch') {
        await prefs.saveString('goals_tracker_local_goals', '[{"title":"private"}]');
        await prefs.saveStringList('pendingMemories', ['private-memory']);
        prefs.uid = 'second-owner';
        auth.updateUser('second-owner', ['apple.com']);
        expect(prefs.uid, 'second-owner');
        prefs.scopeLegacyUserDataForCurrentUser();
        expect(prefs.getString('goals_tracker_local_goals:second-owner'), isEmpty);
        expect(prefs.getStringList('pendingMemories:second-owner'), isEmpty);
        expect(prefs.getString('goals_tracker_local_goals:${AccountSignInFixture.uid}'), '[{"title":"private"}]');
        expect(prefs.getStringList('pendingMemories:${AccountSignInFixture.uid}'), ['private-memory']);
      } else {
        auth.signOut();
        if (transition == 'same-account re-login') auth.updateUser(AccountSignInFixture.uid, ['apple.com']);
      }
      await tester.pump();
      expect(auth.retiringOwner, AccountSignInFixture.uid);
      expect(find.text('Private detail'), findsNothing);
      expect(globalNavigatorKey.currentContext, isNull, reason: 'sync is still sealing the outgoing account');
      auth.seal.complete();
      await tester.pumpAndSettle();

      expect(auth.retirements, 1);
      expect(prefs.cachedTranscriptionVocabulary, isEmpty);
      expect(find.text('Private detail'), findsNothing);
      expect(root().read<AppearanceProvider>(), same(appearance));
      expect(root().read<FolderProvider>(), isNot(same(folder)));
      expect(root().read<FolderProvider>().selectedFolderId, isNull);
      expect(root().read<PaymentMethodProvider>(), isNot(same(payment)));
      expect(root().read<PaymentMethodProvider>().searchQuery, isEmpty);
      expect(root().read<AddAppProvider>(), isNot(same(draft)));
      expect(root().read<AddAppProvider>().appNameController.text, isEmpty);
      expect(root().read<AnnouncementProvider>(), isNot(same(announcements)));
      expect(root().read<MessagingChannelsProvider>(), isNot(same(channels)));
      expect(() => folder.addListener(() {}), throwsFlutterError);
      await tester.pumpWidget(const SizedBox());
      auth.dispose();
    });
  }
}
