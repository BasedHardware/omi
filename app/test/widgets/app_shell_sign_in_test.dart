// The app shell opens before anyone signs in. The account's data must still load once they do.
import 'dart:async';

// The pinned app_links plugin provides its platform interface for tests.
// ignore: depend_on_referenced_packages
import 'package:app_links_platform_interface/app_links_platform_interface.dart';
import 'package:firebase_core/firebase_core.dart';
import 'package:firebase_core_platform_interface/test.dart';
import 'package:firebase_messaging_platform_interface/firebase_messaging_platform_interface.dart';
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:provider/provider.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/http/api/account_deletion.dart';
import 'package:omi/backend/http/api_result.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/app.dart';
import 'package:omi/core/app_shell.dart';
import 'package:omi/env/env.dart';
import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/providers/app_provider.dart';
import 'package:omi/providers/auth_provider.dart';
import 'package:omi/providers/device_provider.dart';
import 'package:omi/providers/home_provider.dart';
import 'package:omi/providers/integration_provider.dart';
import 'package:omi/providers/message_provider.dart';
import 'package:omi/providers/people_provider.dart';
import 'package:omi/providers/task_integration_provider.dart';
import 'package:omi/providers/usage_provider.dart';
import 'package:omi/providers/user_provider.dart';
import 'package:omi/services/account_cutover/account_cutover_control_client.dart';
import 'package:omi/services/account_cutover/account_cutover_runtime.dart';
import 'package:omi/services/auth/auth_token_result.dart';
import 'package:omi/services/auth/put_off_deletion.dart';
import 'package:omi/services/auth_service.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/platform/platform_manager.dart';

const _active = ApiSuccess(AccountDeletionStatus());
const _turnedAway = ApiFailure<AccountDeletionStatus>(ApiProblem(ApiProblemKind.authTerminal));

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  late _Auth auth;

  setUpAll(() async {
    Env.init(_Env());
    PlatformManager.initializeForLocalHarness();
    setupFirebaseCoreMocks();
    await Firebase.initializeApp();
    FirebaseMessagingPlatform.instance = _Messaging();
  });

  setUp(() async {
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
    AuthService.installLocalHarnessTokenGateway(_NoUser());
    OmiColors.active = OmiColors.forBrightness(Brightness.light);
    // The app behind the gates is not what this checks: hold it at the cutover page.
    unawaited(AccountCutoverRuntime.instance.bindAuthenticatedOwner('someone-else', client: _NeverAnswers()));
    unawaited(AccountCutoverRuntime.instance.bindAuthenticatedOwner('new-user', client: _NeverAnswers()));
    auth = _Auth();
  });
  tearDown(() async {
    auth.dispose();
    await AccountCutoverRuntime.instance.bindAuthenticatedOwner(null);
  });

  final navigator = GlobalKey<NavigatorState>();

  /// Account data is rebuilt on sign-in while the navigator, and the shell in it, stays.
  Future<_Calls> show(WidgetTester tester, int generation) async {
    final calls = <String, int>{};
    await tester.pumpWidget(MultiProvider(
      key: ValueKey(generation),
      providers: [
        ChangeNotifierProvider<AuthenticationProvider>.value(value: auth),
        ChangeNotifierProvider<HomeProvider>(create: (_) => _Home(calls)),
        ChangeNotifierProvider<UserProvider>(create: (_) => _User(calls)),
        ChangeNotifierProvider<PeopleProvider>(create: (_) => _People(calls)),
        ChangeNotifierProvider<MessageProvider>(create: (_) => _Messages(calls)),
        ChangeNotifierProvider<AppProvider>(create: (_) => _Apps(calls)),
        ChangeNotifierProvider<UsageProvider>(create: (_) => _Usage(calls)),
        ChangeNotifierProvider<TaskIntegrationProvider>(create: (_) => _Tasks(calls)),
        ChangeNotifierProvider<IntegrationProvider>(create: (_) => _Integrations(calls)),
        ChangeNotifierProvider<DeviceProvider>(create: (_) => _Device(calls)),
      ],
      child: MaterialApp(
        navigatorKey: navigator,
        theme: buildOmiTheme(brightness: Brightness.light),
        localizationsDelegates: AppLocalizations.localizationsDelegates,
        supportedLocales: AppLocalizations.supportedLocales,
        home: const AppShell(),
      ),
    ));
    return calls;
  }

  Future<void> steps(WidgetTester tester) async {
    for (var i = 0; i < 20; i++) {
      await tester.pump(const Duration(milliseconds: 20));
    }
  }

  const loadedOnce = {
    'HomeProvider.setupHasSpeakerProfile': 1,
    'HomeProvider.loadLanguagesThenSetupPrimary': 1,
    'UserProvider.initialize': 1,
    'PeopleProvider.initialize': 1,
    'MessageProvider.setMessagesFromCache': 1,
    'MessageProvider.refreshMessages': 1,
    'AppProvider.setAppsFromCache': 1,
    'UsageProvider.fetchSubscription': 1,
    'TaskIntegrationProvider.loadFromBackend': 1,
    'IntegrationProvider.loadFromBackend': 1,
  };

  testWidgets('signing in after the shell opened loads the account once', (tester) async {
    final before = await show(tester, 0);
    await steps(tester);
    auth.signIn(Future.delayed(const Duration(milliseconds: 60), () => _active));
    final after = await show(tester, 1);
    await steps(tester);
    auth.answer(Future.value(_active));
    await steps(tester);
    expect(before, isEmpty);
    expect(after, loadedOnce);
  });

  testWidgets('it also loads once when the first check failed and the newer one let the person in', (tester) async {
    await show(tester, 0);
    await steps(tester);
    auth.signIn(Future.value(_turnedAway));
    final after = await show(tester, 1);
    await steps(tester);
    expect(after, isEmpty);
    auth.answer(Future.value(_active));
    await steps(tester);
    expect(after, loadedOnce);
  });

  testWidgets('an account being deleted loads nothing', (tester) async {
    await show(tester, 0);
    await steps(tester);
    auth.signIn(Future.value(const ApiSuccess(AccountDeletionStatus(pendingDeletion: true))));
    final after = await show(tester, 1);
    await steps(tester);
    expect(find.text('Restore my account'), findsOneWidget);
    expect(after, isEmpty);
  });

  for (final standing in [AccountStanding.deleting, AccountStanding.onHold, AccountStanding.unknown]) {
    testWidgets('${standing.name} while a deletion waits here: nothing loads', (tester) async {
      await show(tester, 0);
      await steps(tester);
      auth.signIn(Future.value(ApiSuccess(AccountDeletionStatus(standing: standing))));
      await putOffDeletion('new-user', '', DateTime.utc(2027));
      final after = await show(tester, 1);
      await steps(tester);
      expect(after, isEmpty);
      await tester.pumpWidget(const SizedBox());
      await tester.pump(const Duration(minutes: 2));
    });
  }

  for (final signedIn in [true, false]) {
    testWidgets('a cold-start app link ${signedIn ? 'opens once' : 'opens nothing while signed out'}', (tester) async {
      final previous = AppLinksPlatform.instance;
      addTearDown(() => AppLinksPlatform.instance = previous);
      final links = _Links(Uri.parse('https://h.omi.me/apps/abc'));
      AppLinksPlatform.instance = links;
      if (signedIn) auth.signIn(Future.value(_active));
      final calls = await show(tester, 0);
      await steps(tester);
      expect(calls['AppProvider.getAppFromId'], signedIn ? 1 : null);
    });
  }

  testWidgets('a launch already signed in still loads once', (tester) async {
    auth.signIn(Future.value(_active));
    final calls = await show(tester, 0);
    await steps(tester);
    expect(calls, loadedOnce);
  });
}

class _Auth extends AuthenticationProvider {
  _Auth() : super(initializeListeners: false);
  bool _signedIn = false;
  Future<ApiResult<AccountDeletionStatus>>? _latest;

  void signIn(Future<ApiResult<AccountDeletionStatus>> check) {
    SharedPreferencesUtil().uid = 'new-user';
    _signedIn = true;
    answer(check);
  }

  void answer(Future<ApiResult<AccountDeletionStatus>> check) {
    _latest = check;
    notifyListeners();
  }

  @override
  bool isSignedIn() => _signedIn;
  @override
  bool get requiresReauthentication => false;
  @override
  Future<ApiResult<AccountDeletionStatus>> checkAccountDeletion({bool refresh = false}) => _latest!;
}

class _NoUser implements AuthTokenGateway {
  @override
  AuthUserSnapshot? get currentUser => null;
  @override
  Future<RefreshedAuthToken?> forceRefresh() async => null;
  @override
  Future<void> signOut() async {}
}

class _Env implements EnvFields {
  @override
  dynamic noSuchMethod(Invocation invocation) => null;
}

class _Messaging extends FirebaseMessagingPlatform {
  @override
  FirebaseMessagingPlatform delegateFor({required FirebaseApp app}) => this;
  @override
  FirebaseMessagingPlatform setInitialValues({bool? isAutoInitEnabled}) => this;
  @override
  Stream<String> get onTokenRefresh => const Stream.empty();
}

class _NeverAnswers implements AccountCutoverControlClient {
  @override
  dynamic noSuchMethod(Invocation invocation) => Completer<AccountCutoverFetchResult>().future;
}

typedef _Calls = Map<String, int>;

/// Counts the calls the shell makes on one provider.
abstract class _Counting extends ChangeNotifier {
  _Counting(this.calls);
  final _Calls calls;
  String get name;

  @override
  dynamic noSuchMethod(Invocation invocation) {
    final member = invocation.memberName.toString().split('"')[1];
    if (invocation.isMethod) calls.update('$name.$member', (n) => n + 1, ifAbsent: () => 1);
    return Future<void>.value();
  }
}

class _Home extends _Counting implements HomeProvider {
  _Home(super.calls);
  @override
  String get name => 'HomeProvider';
}

class _User extends _Counting implements UserProvider {
  _User(super.calls);
  @override
  String get name => 'UserProvider';
}

class _People extends _Counting implements PeopleProvider {
  _People(super.calls);
  @override
  String get name => 'PeopleProvider';
}

class _Messages extends _Counting implements MessageProvider {
  _Messages(super.calls);
  @override
  String get name => 'MessageProvider';
}

class _Apps extends _Counting implements AppProvider {
  _Apps(super.calls);
  @override
  String get name => 'AppProvider';
  @override
  Future<App?> getAppFromId(String id) async {
    calls.update('$name.getAppFromId', (n) => n + 1, ifAbsent: () => 1);
    return null;
  }
}

/// A cold start by [link]: the platform answers it and repeats it as the stream's first event.
class _Links extends AppLinksPlatform {
  _Links(this.link);
  final Uri link;

  @override
  Future<Uri?> getInitialLink() async => link;

  @override
  Stream<Uri> get uriLinkStream => Stream.value(link);
}

class _Usage extends _Counting implements UsageProvider {
  _Usage(super.calls);
  @override
  String get name => 'UsageProvider';
}

class _Tasks extends _Counting implements TaskIntegrationProvider {
  _Tasks(super.calls);
  @override
  String get name => 'TaskIntegrationProvider';
}

class _Integrations extends _Counting implements IntegrationProvider {
  _Integrations(super.calls);
  @override
  String get name => 'IntegrationProvider';
}

class _Device extends _Counting implements DeviceProvider {
  _Device(super.calls);
  @override
  String get name => 'DeviceProvider';
}
