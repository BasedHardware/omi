import 'package:flutter/material.dart';
import 'package:flutter/rendering.dart';
import 'package:flutter_test/flutter_test.dart';

import 'package:package_info_plus/package_info_plus.dart';
import 'package:provider/provider.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/models/custom_stt_config.dart';
import 'package:omi/models/stt_provider.dart';
import 'package:omi/models/subscription.dart';
import 'package:omi/models/transcription_allowance.dart';
import 'package:omi/pages/conversations/home/home_prompt_slot.dart';
import 'package:omi/pages/home/widgets/plan_choice_row.dart';
import 'package:omi/providers/usage_provider.dart';
import 'package:omi/services/capture/phone_transcription_choice.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/platform/platform_manager.dart';

import '../../helpers/real_fonts.dart';

// A free account that ran out of cloud minutes used to learn it from a sheet shown once a month.
// Dismissed, nothing on Home said why recordings stopped turning into conversations. Home now
// keeps one row until the reader chooses Omi Pro or this phone, also while a credit pays for the
// cloud, and says so once when the phone has taken over on its own.

const _limit = 300 * 60;

const _spent =
    TranscriptionAllowanceSnapshot(mode: 'on_device', reason: 'plan_allowance_exhausted', remainingSeconds: 0);
const _credit = TranscriptionAllowanceSnapshot(mode: 'managed', reason: 'support_credit', remainingSeconds: 90000);
const _within = TranscriptionAllowanceSnapshot(mode: 'managed', reason: 'plan_within_allowance', remainingSeconds: 60);
const _lookupFailed =
    TranscriptionAllowanceSnapshot(mode: 'on_device', reason: 'allowance_unavailable', remainingSeconds: 0);

UserSubscriptionResponse _response({
  TranscriptionAllowanceSnapshot? allowance = _spent,
  PlanType plan = PlanType.basic,
  PaymentIssue? paymentIssue,
  bool showSubscriptionUi = true,
  int limit = _limit,
}) =>
    UserSubscriptionResponse(
      subscription: Subscription(plan: plan, status: SubscriptionStatus.active),
      transcriptionSecondsUsed: limit,
      transcriptionSecondsLimit: limit,
      wordsTranscribedUsed: 0,
      insightsGainedUsed: 0,
      showSubscriptionUi: showSubscriptionUi,
      transcriptionAllowance: allowance,
      paymentIssue: paymentIssue,
    );

UsageProvider _usage(UserSubscriptionResponse response) {
  final usage = UsageProvider()..debugSetSubscription(response);
  addTearDown(usage.dispose);
  return usage;
}

PlanChoice? _choice(UserSubscriptionResponse response) => PlanChoice.of(_usage(response));

const _declinedTrial = PaymentIssue(
  status: 'past_due',
  plan: PlanType.unlimited,
  kind: PaymentIssue.trialChargeDeclined,
);

/// The phone choice as the cap makes it: the on-device config, pinned.
Future<void> _pinPhone() => PhoneTranscriptionChoice.adopt(
      const CustomSttConfig(provider: SttProvider.onDeviceWhisper, language: 'en'),
      SharedPreferencesUtil(),
    );

final _row = find.byKey(const ValueKey('plan_choice_row'));

Future<List<BuildContext>> _pump(WidgetTester tester, UserSubscriptionResponse response) async {
  final opened = <BuildContext>[];
  final usage = _usage(response);
  tester.binding.handleAppLifecycleStateChanged(AppLifecycleState.resumed);
  await tester.pumpWidget(
    ChangeNotifierProvider<UsageProvider>.value(
      value: usage,
      child: MaterialApp(
        theme: buildOmiTheme(brightness: Brightness.light),
        localizationsDelegates: AppLocalizations.localizationsDelegates,
        supportedLocales: AppLocalizations.supportedLocales,
        home: Scaffold(
          body: Builder(builder: (context) {
            final choice = context.select<UsageProvider?, PlanChoice?>(PlanChoice.of);
            return StatefulBuilder(
              builder: (context, setState) => choice == null || PlanChoice.of(usage) == null
                  ? const SizedBox.shrink()
                  : PlanChoiceRow(
                      choice: PlanChoice.of(usage)!,
                      onAnswered: () => setState(() {}),
                      openChoice: (context) async => opened.add(context),
                    ),
            );
          }),
        ),
      ),
    ),
  );
  await tester.pump();
  return opened;
}

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  setUpAll(loadFonts);

  setUp(() async {
    SharedPreferences.setMockInitialValues({'uid': 'free-owner'});
    PackageInfo.setMockInitialValues(
      appName: 'Omi Test',
      packageName: 'com.omi.test',
      version: '1.0.0',
      buildNumber: '1',
      buildSignature: '',
    );
    await SharedPreferencesUtil.init();
    PlatformManager.initializeForLocalHarness();
  });

  group('who is asked', () {
    test('a free account out of cloud minutes, also while a credit pays for the cloud', () {
      expect(_choice(_response()), const PlanChoice(kind: PlanChoiceKind.choose));
      expect(_choice(_response(allowance: _credit)), const PlanChoice(kind: PlanChoiceKind.choose));
      // A free plan with no cloud minutes at all still asks.
      expect(_choice(_response(limit: 0)), const PlanChoice(kind: PlanChoiceKind.choose));
    });

    test('not with minutes left, a failed lookup, a paid or unknown plan, or hidden subscription UI', () {
      expect(_choice(_response(allowance: _within)), isNull);
      expect(_choice(_response(allowance: _lookupFailed)), isNull);
      expect(_choice(_response(allowance: null)), isNull);
      expect(_choice(_response(plan: PlanType.unlimited)), isNull);
      expect(_choice(_response(showSubscriptionUi: false)), isNull);
      expect(PlanChoice.of(null), isNull);
    });

    test('a declined trial charge is carried, so the question can come before the card row', () {
      final choice = _choice(_response(allowance: _credit, paymentIssue: _declinedTrial));
      expect(choice?.trialChargeDeclined, isTrue);
      expect(choice?.kind, PlanChoiceKind.choose);
    });

    test('a Custom STT the reader set up answers it; the phone taking over turns it into a notice', () async {
      await SharedPreferencesUtil().saveCustomSttConfig(
        const CustomSttConfig(provider: SttProvider.deepgram, apiKey: 'key', language: 'en'),
      );
      expect(_choice(_response()), isNull);
      await _pinPhone();
      expect(_choice(_response())?.kind, PlanChoiceKind.onPhone);
    });

    test('an answer is kept for the account', () async {
      await PlanChoice.markMade();
      expect(_choice(_response()), isNull);
      expect(_choice(_response(allowance: _credit)), isNull);
    });
  });

  group('the one prompt', () {
    HomePrompt? prompt({bool payment = false, bool choice = false, bool first = false, bool voice = false}) =>
        homePrompt(
          paymentIssue: payment,
          planChoice: choice,
          planChoiceFirst: first,
          voiceProfileMissing: voice,
          freeMinutesWarning: true,
          lockedToday: true,
          reviewWaiting: true,
        );

    test('the plan choice comes after a declined renewal and before setup, minutes and Review', () {
      expect(prompt(choice: true, voice: true), HomePrompt.planChoice);
      expect(prompt(payment: true, choice: true), HomePrompt.payment);
      expect(prompt(voice: true), HomePrompt.voiceProfile);
    });

    test('with a declined trial charge the choice comes first', () {
      expect(prompt(payment: true, choice: true, first: true), HomePrompt.planChoice);
      expect(prompt(payment: true, first: true), HomePrompt.payment);
    });
  });

  group('the row', () {
    testWidgets('asks with the limit sheet\'s own words, opens the choice, and cannot be swiped away', (tester) async {
      final opened = await _pump(tester, _response(allowance: _credit));
      expect(find.text('Omi is still recording'), findsNothing);
      expect(find.text('Omi Pro or on this phone'), findsOneWidget);
      expect(find.text('Choose how to keep transcribing'), findsOneWidget);
      await tester.drag(_row, const Offset(-600, 0));
      await tester.pumpAndSettle();
      expect(_row, findsOneWidget);
      await tester.tap(_row);
      await tester.pumpAndSettle();
      expect(opened, hasLength(1));
      // Looking is not choosing: the question stays.
      expect(_row, findsOneWidget);
    });

    testWidgets('the full choice and both options fit at AX5', (tester) async {
      tester.view.physicalSize = const Size(402, 874);
      tester.view.devicePixelRatio = 1;
      tester.platformDispatcher.textScaleFactorTestValue = 53 / 17;
      addTearDown(tester.view.resetPhysicalSize);
      addTearDown(tester.view.resetDevicePixelRatio);
      addTearDown(tester.platformDispatcher.clearTextScaleFactorTestValue);
      await _pump(tester, _response());
      for (final text in ['Choose how to keep transcribing', 'Omi Pro or on this phone']) {
        final paragraph = tester.renderObject<RenderParagraph>(find.text(text));
        expect(paragraph.didExceedMaxLines, isFalse, reason: text);
        expect(paragraph.maxLines, isNull);
      }
      const title = 'Choose how to keep transcribing';
      final paragraph = tester.renderObject<RenderParagraph>(find.text(title));
      final word = TextSelection(baseOffset: title.indexOf('transcribing'), extentOffset: title.length);
      expect(paragraph.getBoxesForSelection(word), hasLength(1));
      final cardRect = tester.getRect(find.descendant(of: _row, matching: find.byType(Material)).first);
      final titleRect = tester.getRect(find.text(title));
      expect(titleRect.left - cardRect.left, 14.0, reason: 'hiding the tile leaves symmetric 14pt left padding');
      expect(titleRect.top - cardRect.top, 14.0);
      expect(find.byIcon(Icons.chevron_right_rounded), findsOneWidget);
      expect(tester.takeException(), isNull);
    });

    testWidgets('the on-phone notice hides the tile and keeps Transcribing whole at AX5', (tester) async {
      tester.view.physicalSize = const Size(402, 874);
      tester.view.devicePixelRatio = 1;
      tester.platformDispatcher.textScaleFactorTestValue = 53 / 17;
      addTearDown(tester.view.resetPhysicalSize);
      addTearDown(tester.view.resetDevicePixelRatio);
      addTearDown(tester.platformDispatcher.clearTextScaleFactorTestValue);
      await _pinPhone();
      await _pump(tester, _response());
      const title = 'Transcribing on this phone';
      final paragraph = tester.renderObject<RenderParagraph>(find.text(title));
      expect(paragraph.didExceedMaxLines, isFalse);
      const word = TextSelection(baseOffset: 0, extentOffset: 'Transcribing'.length);
      expect(paragraph.getBoxesForSelection(word), hasLength(1));
      final cardRect = tester.getRect(find.descendant(of: _row, matching: find.byType(Material)).first);
      final titleRect = tester.getRect(find.text(title));
      expect(titleRect.left - cardRect.left, 14.0);
      expect(find.byIcon(Icons.phone_iphone_rounded), findsNothing);
      expect(tester.takeException(), isNull);
    });

    testWidgets('says the phone took over, and leaves once that is seen', (tester) async {
      await _pinPhone();
      await _pump(tester, _response());
      expect(find.text('Transcribing on this phone'), findsOneWidget);
      expect(find.text('Free. Stays on until you switch back.'), findsOneWidget);
      await tester.drag(_row, const Offset(-600, 0));
      await tester.pumpAndSettle();
      expect(_row, findsNothing);
      expect(_choice(_response()), isNull);
    });

    testWidgets('opening the choice from the notice acknowledges it', (tester) async {
      await _pinPhone();
      final opened = await _pump(tester, _response());
      await tester.tap(_row);
      await tester.pumpAndSettle();
      expect(opened, hasLength(1));
      expect(_row, findsNothing);
    });
  });
}
