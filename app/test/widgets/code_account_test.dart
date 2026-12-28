// A code belongs to the account that sent it. Firebase signs the next account in before the app clears what the last
// one left, and may do so while a request is on its way: until then nothing but the uid tells the two apart.
import 'dart:async';
import 'dart:convert';
import 'dart:io';

import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:provider/provider.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/http/api/payment.dart';
import 'package:omi/backend/http/api_result.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/env/env.dart';
import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/models/subscription.dart';
import 'package:omi/pages/paywall/code_check_page.dart';
import 'package:omi/pages/settings/settings_destinations.dart';
import 'package:omi/pages/settings/settings_search_index.dart';
import 'package:omi/pages/settings/usage_page.dart';
import 'package:omi/pages/settings/widgets/plans/contextual_plans.dart';
import 'package:omi/pages/settings/widgets/plans/prepaid_code_sheet.dart';
import 'package:omi/pages/settings/widgets/plans_sheet.dart';
import 'package:omi/providers/usage_provider.dart';
import 'package:omi/services/auth/auth_token_result.dart';
import 'package:omi/services/auth_service.dart';
import 'package:omi/utils/analytics/analytics_manager.dart';
import 'package:omi/utils/platform/platform_manager.dart';
import 'package:omi/widgets/freemium_switch_dialog.dart';

import '../support/recording_analytics.dart';

typedef _Answer = ApiResult<PrepaidCodeRedemption>;

const _code = 'OMI-TEST-CODE';
const _shopifyCode = 'OMS-TEST-CODE';
const _lost = ApiFailure<PrepaidCodeRedemption>(ApiProblem(ApiProblemKind.transport));
const _invalid =
    ApiFailure<PrepaidCodeRedemption>(ApiProblem(ApiProblemKind.rejected, statusCode: 400, detail: 'invalid_code'));
final _accepted = ApiSuccess(PrepaidCodeRedemption(plan: 'Omi Pro', endsAt: DateTime(2027, 12, 27), months: 12));

UserSubscriptionResponse _plan({bool pro = false, bool trialEligible = false}) => UserSubscriptionResponse(
      trialEligible: trialEligible,
      subscription: Subscription(plan: pro ? PlanType.unlimited : PlanType.basic, status: SubscriptionStatus.active),
      transcriptionSecondsUsed: 0,
      transcriptionSecondsLimit: 18000,
      wordsTranscribedUsed: 0,
      insightsGainedUsed: 0,
      showSubscriptionUi: true,
      prepaidCodeRedeem: true,
    );

const _catalog = {
  'plans': [
    {
      'id': 'price_year',
      'plan_id': 'unlimited_v2',
      'title': 'Omi Pro',
      'interval': 'year',
      'unit_amount': 26991,
      'price_string': r'$269.91/yr',
    },
  ]
};

String _token(String account, {String mark = 'saved', Duration life = const Duration(hours: 1)}) {
  final exp = DateTime.now().add(life).millisecondsSinceEpoch ~/ 1000;
  final payload = base64Url.encode(utf8.encode(jsonEncode({'sub': account, 'exp': exp, 'mark': mark})));
  return 'header.$payload.signature';
}

String _signer(String? header) {
  final claims = jsonDecode(utf8.decode(base64Url.decode(base64Url.normalize(header!.split('.')[1])))) as Map;
  return '${claims['sub']}/${claims['mark']}';
}

/// Firebase: null when signed out.
final class _Firebase implements AuthTokenGateway {
  String? uid = 'first';
  void Function()? duringRefresh;

  @override
  AuthUserSnapshot? get currentUser => uid == null ? null : AuthUserSnapshot(uid: uid!);

  @override
  Future<RefreshedAuthToken?> forceRefresh() async {
    final account = uid!;
    duringRefresh?.call();
    return RefreshedAuthToken(
      token: _token(account, mark: 'fresh'),
      expirationTime: DateTime.now().add(const Duration(hours: 1)),
    );
  }

  @override
  Future<void> signOut() async {}
}

class _LocalServer implements EnvFields {
  @override
  String apiBaseUrl = '';

  @override
  dynamic noSuchMethod(Invocation invocation) => null;
}

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  late _Firebase firebase;
  late UsageProvider usage;
  late List<String> requests;
  late RecordingAnalytics analytics;
  bool? pro;
  Completer<void>? planHeld;
  final local = _LocalServer();

  setUpAll(() => Env.init(local));

  setUp(() async {
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
    PlatformManager.initializeForLocalHarness();
    AnalyticsManager.resetForTesting();
    analytics = RecordingAnalytics();
    AnalyticsManager.configure(analytics.adapter);
    await AnalyticsManager.init();
    firebase = _Firebase();
    AuthService.installLocalHarnessTokenGateway(firebase);
    requests = [];
    pro = false;
    planHeld = null;
    usage = UsageProvider(subscriptionRequest: () async {
      requests.add('plan');
      await planHeld?.future;
      return pro == null ? null : _plan(pro: pro!);
    })
      ..debugSetSubscription(_plan())
      ..debugSetAvailablePlans(_catalog);
  });

  tearDown(() {
    AnalyticsManager.resetForTesting();
    prepaidCodeRedeemer = redeemOrClaimCode;
  });

  /// Another account signs in, before the app has cleared anything of the first one.
  void switchAccount() {
    firebase.uid = 'second';
    SharedPreferencesUtil().authToken = _token('second');
  }

  void answerWith(FutureOr<_Answer> Function(String code) answer) => prepaidCodeRedeemer = (code) async {
        requests.add('${firebase.uid} $code');
        return answer(code);
      };

  group('the request', () {
    late HttpServer server;
    final signers = <String>[];
    void Function()? onArrival;
    var refuseFirst = false;

    setUp(() async {
      HttpOverrides.global = null;
      AuthService.instance.markAuthenticatedUser('first');
      SharedPreferencesUtil().authToken = _token('first');
      signers.clear();
      onArrival = null;
      refuseFirst = false;
      server = await HttpServer.bind(InternetAddress.loopbackIPv4, 0);
      server.listen((request) async {
        await request.drain<void>();
        signers.add('${_signer(request.headers.value('authorization'))} ${request.uri.path.split('/').last}');
        onArrival?.call();
        if (refuseFirst && signers.length == 1) {
          request.response.statusCode = HttpStatus.unauthorized;
        } else {
          final claim = request.uri.path.endsWith('claim');
          request.response.headers.contentType = ContentType.json;
          request.response.write(jsonEncode({
            'status': claim ? 'claimed' : 'redeemed',
            'plan': 'Omi Pro',
            'ends_at': 1830000000,
            'months': 12,
          }));
        }
        await request.response.close();
      });
      local.apiBaseUrl = 'http://${server.address.host}:${server.port}/';
    });

    tearDown(() => server.close(force: true));

    void expectNothingForTheSecond(_Answer answer) {
      expect(answer, isA<ApiFailure<PrepaidCodeRedemption>>());
      expect(usage.codeAccepted, isFalse);
      expect(usage.codePending, isFalse);
      expect(usage.pendingCodes, isEmpty);
    }

    for (final (code, path) in [(_code, 'redeem'), (_shopifyCode, 'claim')]) {
      test('$path is sent and repeated for the account that typed the code', () async {
        refuseFirst = true;
        expect(await sendPrepaidCode(usage, ' $code\n'), isA<ApiSuccess<PrepaidCodeRedemption>>());
        expect(signers, ['first/saved $path', 'first/fresh $path']);
        expect(usage.codeAccepted, isTrue);
        expect(usage.pendingCodes, [code]);
      });

      test('$path is not repeated once another account is signed in', () async {
        refuseFirst = true;
        onArrival = switchAccount;
        final answer = await sendPrepaidCode(usage, code);
        expect(signers, ['first/saved $path']);
        expectNothingForTheSecond(answer);
      });

      test('$path is not repeated when the account changes during the token refresh', () async {
        refuseFirst = true;
        firebase.duringRefresh = switchAccount;
        final answer = await sendPrepaidCode(usage, code);
        expect(signers, ['first/saved $path']);
        expectNothingForTheSecond(answer);
      });

      test('$path is not sent when the account changes while its token is fetched', () async {
        SharedPreferencesUtil().authToken = '';
        firebase.duringRefresh = switchAccount;
        final answer = await sendPrepaidCode(usage, code);
        expect(signers, isEmpty);
        expectNothingForTheSecond(answer);
      });

      test('$path is not sent after a sign-out while its token is fetched', () async {
        SharedPreferencesUtil().authToken = '';
        firebase.duringRefresh = () => firebase.uid = null;
        final answer = await sendPrepaidCode(usage, code);
        expect(signers, isEmpty);
        expectNothingForTheSecond(answer);
      });

      test('a yes to $path that arrives after the switch is not the second account\'s', () async {
        onArrival = switchAccount;
        final answer = await sendPrepaidCode(usage, code);
        expect(signers, ['first/saved $path']);
        expectNothingForTheSecond(answer);
      });
    }

    test('a claim link gets the same guard', () async {
      refuseFirst = true;
      onArrival = switchAccount;
      expect(await claimShopifyGrant('grant-token'), isA<ApiFailure<PrepaidCodeRedemption>>());
      expect(signers, ['first/saved claim']);
    });
  });

  group('a code without an answer', () {
    setUp(() async {
      answerWith((_) => _lost);
      await sendPrepaidCode(usage, _code);
      requests.clear();
    });

    test('is not the next account\'s, although nothing was cleared yet', () async {
      expect(usage.codePending, isTrue);
      firebase.uid = 'second';
      expect(usage.codePending, isFalse);
      expect(usage.pendingCodes, isEmpty);
      await recheckPendingCodes(usage);
      expect(requests, ['plan']);
    });

    test('is nobody\'s after a sign-out, and its own account\'s again after a sign-in', () async {
      firebase.uid = null;
      expect(usage.codePending, isFalse);
      await recheckPendingCodes(usage);
      expect(requests, ['plan']);
      firebase.uid = 'first';
      expect(usage.codePending, isTrue);
    });

    test('is forgotten once the next account sends its own', () async {
      firebase.uid = 'second';
      await sendPrepaidCode(usage, 'OMI-SECOND');
      expect(usage.pendingCodes, ['OMI-SECOND']);
      firebase.uid = 'first';
      expect(usage.pendingCodes, isEmpty);
    });

    test('is not sent once the account changes while the plan is read', () async {
      planHeld = Completer();
      final check = recheckPendingCodes(usage);
      firebase.uid = 'second';
      planHeld!.complete();
      expect(await check, isNull);
      expect(requests, ['plan']);
    });

    test('is not sent once the account changes during the code before it', () async {
      await sendPrepaidCode(usage, 'OMI-NEXT');
      requests.clear();
      answerWith((_) {
        firebase.uid = 'second';
        return _invalid;
      });
      expect(await recheckPendingCodes(usage), isNull, reason: 'the refusal is not the second account\'s to read');
      expect(requests, ['plan', 'first $_code']);
    });

    test('is not sent once the account changes while the plan is read after a yes to the code before it', () async {
      await sendPrepaidCode(usage, 'OMI-NEXT');
      requests.clear();
      answerWith((_) {
        planHeld = Completer();
        return _accepted;
      });
      final check = recheckPendingCodes(usage);
      await pumpEventQueue();
      expect(requests, ['plan', 'first $_code', 'plan']);
      firebase.uid = 'second';
      planHeld!.complete();
      await check;
      expect(requests, ['plan', 'first $_code', 'plan']);
    });

    test('typed again with a space or a line break is the same code', () async {
      answerWith((_) => _invalid);
      await sendPrepaidCode(usage, ' $_code\n');
      expect(requests, ['first $_code']);
      expect(usage.codePending, isFalse);
    });
  });

  test('a yes is not the next account\'s', () async {
    answerWith((_) => _accepted);
    await sendPrepaidCode(usage, _code);
    expect(usage.codeAccepted, isTrue);
    firebase.uid = 'second';
    expect(usage.codeAccepted, isFalse);
  });

  late BuildContext home;
  Future<void> pump(WidgetTester tester, {Widget? child}) => tester.pumpWidget(ChangeNotifierProvider.value(
        value: usage,
        child: MaterialApp(
          localizationsDelegates: AppLocalizations.localizationsDelegates,
          supportedLocales: AppLocalizations.supportedLocales,
          home: child ??
              Builder(builder: (context) {
                home = context;
                return const Scaffold(body: Text('home'));
              }),
        ),
      ));

  Future<void> settle(WidgetTester tester) async {
    for (var i = 0; i < 6; i++) {
      await tester.pump(const Duration(milliseconds: 200));
    }
  }

  final page = find.byKey(const ValueKey('code_check'));
  final retry = find.byKey(const ValueKey('code_check_retry'));
  final leave = find.byKey(const ValueKey('code_check_leave'));

  group('the check', () {
    CodeCheckResult? result;

    Future<void> open(WidgetTester tester) async {
      result = null;
      await pump(tester);
      requests.clear();
      unawaited(CodeCheckPage.open(home, usage).then((value) => result = value));
    }

    testWidgets('a plan that turned Pro before it asked is Pro, not a refusal', (tester) async {
      answerWith((_) => _lost);
      await sendPrepaidCode(usage, _code);
      await open(tester);
      usage.debugSetSubscription(_plan(pro: true));
      await settle(tester);
      expect(result, CodeCheckResult.pro);
      expect(requests, isEmpty);
    });

    testWidgets('an accepted code is Pro at once, also when the plan cannot be read', (tester) async {
      answerWith((_) => _accepted);
      await sendPrepaidCode(usage, _code);
      pro = null;
      answerWith((_) => _lost);
      await open(tester);
      await settle(tester);
      expect(result, CodeCheckResult.pro);
      expect(requests, isEmpty);
    });

    testWidgets('one code\'s yes outweighs the refusal of another', (tester) async {
      answerWith((_) => _lost);
      await sendPrepaidCode(usage, _code);
      await sendPrepaidCode(usage, 'OMI-WRONG');
      answerWith((code) => code == _code ? _accepted : _invalid);
      await open(tester);
      await settle(tester);
      expect(result, CodeCheckResult.pro);
      await tester.pump(const Duration(seconds: 10));
    });

    testWidgets('another account ends it: no answer, no offer and no request on that account', (tester) async {
      answerWith((_) => _lost);
      await sendPrepaidCode(usage, _code);
      planHeld = Completer();
      await open(tester);
      await settle(tester);
      expect(page, findsOneWidget);
      firebase.uid = 'second';
      planHeld!.complete();
      await settle(tester);
      expect(result, CodeCheckResult.left);
      expect(requests, ['plan']);
    });

    testWidgets('nor is a switch during the code request a refusal, which would open the offer', (tester) async {
      answerWith((_) => _lost);
      await sendPrepaidCode(usage, _code);
      final held = Completer<_Answer>();
      answerWith((_) => held.future);
      await open(tester);
      await settle(tester);
      firebase.uid = 'second';
      held.complete(_lost);
      await settle(tester);
      expect(result, CodeCheckResult.left);
      expect(page, findsNothing);
    });

    testWidgets('nor does a tap on Try again ask for the next account', (tester) async {
      answerWith((_) => _lost);
      await sendPrepaidCode(usage, _code);
      await open(tester);
      await settle(tester);
      requests.clear();
      firebase.uid = 'second';
      await tester.tap(retry);
      await settle(tester);
      expect(result, CodeCheckResult.left);
      expect(requests, isEmpty);
    });
  });

  group('no price while a code is pending:', () {
    final openers = <String, Future<Object?> Function()>{
      'the plans sheet outside Settings': () => showPlansSheetPrompt(home, source: 'home'),
      'the plans a limit opens': () => openContextualPlans(home, source: 'held_audio', trigger: 'usage_budget'),
      'Upgrade in Settings': () => openSettingsDestination(home, SettingsDestination.upgrade),
    };

    for (final MapEntry(key: name, value: opener) in openers.entries) {
      testWidgets('$name is the check, and leaving that opens nothing', (tester) async {
        answerWith((_) => _lost);
        await sendPrepaidCode(usage, _code);
        await pump(tester);
        analytics.names.clear();
        unawaited(opener());
        await settle(tester);
        expect(page, findsOneWidget);
        expect(find.byType(PlansSheet), findsNothing);
        expect(find.byType(UsagePage), findsNothing);
        await tester.tap(leave);
        await settle(tester);
        expect(find.text('home'), findsOneWidget);
        expect(find.byType(PlansSheet), findsNothing);
        expect(find.byType(UsagePage), findsNothing);
        expect(analytics.names, isNot(contains('Paywall Opened')));
      });
    }

    for (final pending in [true, false]) {
      testWidgets('the plans sheet of the usage page ${pending ? 'waits for the check' : 'opens without a code'}',
          (tester) async {
        await tester.binding.setSurfaceSize(const Size(430, 2400));
        addTearDown(() => tester.binding.setSurfaceSize(null));
        answerWith((_) => _lost);
        if (pending) await sendPrepaidCode(usage, _code);
        await pump(tester, child: const UsagePage(showUpgradeDialog: true, forceNativePaywall: true));
        await settle(tester);
        await settle(tester);
        expect(page, pending ? findsOneWidget : findsNothing);
        expect(find.byType(PlansSheet), pending ? findsNothing : findsOneWidget);
        await tester.pumpWidget(const SizedBox());
        for (var i = 0; i < 10; i++) {
          await tester.pump(const Duration(seconds: 40)); // The page's own requests run out of time and tries.
        }
      });
    }
  });
}
