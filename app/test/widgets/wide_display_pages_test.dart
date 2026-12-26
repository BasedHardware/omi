import 'dart:io';
import 'dart:ui' as ui;

import 'package:flutter/material.dart';
import 'package:flutter/rendering.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:provider/provider.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/phone_call.dart';
import 'package:omi/backend/schema/transcript_segment.dart';
import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/models/announcement.dart';
import 'package:omi/models/audio_route.dart';
import 'package:omi/pages/announcements/feature_screen.dart';
import 'package:omi/pages/onboarding/interactive_device_onboarding/interactive_device_onboarding_wrapper.dart';
import 'package:omi/pages/onboarding/widgets/onboarding_card.dart';
import 'package:omi/pages/onboarding/widgets/onboarding_step_layout.dart';
import 'package:omi/pages/paywall/outline_paywall_page.dart';
import 'package:omi/pages/paywall/paywall_checkout.dart';
import 'package:omi/pages/paywall/trial_paywall_page.dart';
import 'package:omi/pages/phone_calls/active_call_page.dart';
import 'package:omi/providers/capture_provider.dart';
import 'package:omi/providers/device_onboarding_provider.dart';
import 'package:omi/providers/device_provider.dart';
import 'package:omi/providers/message_provider.dart';
import 'package:omi/providers/phone_call_provider.dart';
import 'package:omi/providers/usage_provider.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/platform/platform_manager.dart';

import '../helpers/real_fonts.dart';

// Pages that cover the whole window, on iPhone Duo (951 by 669 unfolded, 466 by 678 closed, with the
// clock in a column on the right) and on a small phone. With `--dart-define=WIDE_PAGES_OUTPUT=<dir>` each is written there as a PNG.

const _output = String.fromEnvironment('WIDE_PAGES_OUTPUT');

const _offer = PaywallOffer(
  tierId: 'unlimited_v2',
  monthly: PaywallPrice(priceId: 'price_month', interval: 'month', amountMinor: 2999, currency: 'usd'),
  yearly: PaywallPrice(priceId: 'price_year', interval: 'year', amountMinor: 26991, currency: 'usd'),
);

class _Messages extends ChangeNotifier implements MessageProvider {
  @override
  dynamic noSuchMethod(Invocation invocation) => super.noSuchMethod(invocation);
}

class _Capture extends ChangeNotifier implements CaptureProvider {
  @override
  DeviceOnboardingProvider? deviceOnboardingProvider;

  @override
  bool get isPaused => false;

  @override
  Future<void> suspendBatchModeForOnboarding() async {}

  @override
  Future<void> restoreBatchModeAfterOnboarding() async {}

  @override
  void cancelTutorialOwnedVoiceSession() {}

  @override
  dynamic noSuchMethod(Invocation invocation) => super.noSuchMethod(invocation);
}

/// A call in progress, with a line from each side.
class _Call extends ChangeNotifier implements PhoneCallProvider {
  @override
  PhoneCallState get callState => PhoneCallState.active;

  @override
  String? get contactName => 'Invented Person';

  @override
  String? get remoteNumber => '+12025550100';

  @override
  bool get isMuted => false;

  @override
  bool get isSpeakerOn => false;

  @override
  Duration get callDuration => const Duration(seconds: 42);

  @override
  TranscriptionStatus get transcriptionStatus => TranscriptionStatus.active;

  @override
  List<AudioRoute> get availableRoutes => const [];

  @override
  AudioRoute? get selectedRoute => null;

  @override
  String? get error => null;

  @override
  PhoneCallError? get lastError => null;

  @override
  String getSpeakerLabel(TranscriptSegment segment) => segment.isUser ? 'You' : 'Invented Person';

  @override
  List<TranscriptSegment> get transcriptSegments => [
        for (final isUser in [true, false])
          TranscriptSegment(
            id: 's$isUser',
            text: 'An invented sentence that is long enough to need more than one line of a bubble on any phone.',
            speaker: isUser ? 'SPEAKER_00' : 'SPEAKER_01',
            isUser: isUser,
            personId: null,
            start: 0,
            end: 5,
            translations: const [],
          ),
      ];

  @override
  dynamic noSuchMethod(Invocation invocation) => super.noSuchMethod(invocation);
}

class _Device extends ChangeNotifier implements DeviceProvider {
  @override
  bool get isConnected => true;

  @override
  dynamic noSuchMethod(Invocation invocation) => super.noSuchMethod(invocation);
}

Future<List<int>> _pixels(WidgetTester tester, GlobalKey boundary, List<Offset> at) async =>
    (await tester.runAsync(() async {
      final render = boundary.currentContext!.findRenderObject()! as RenderRepaintBoundary;
      final image = await render.toImage();
      final bytes = (await image.toByteData())!;
      return [for (final p in at) bytes.getUint32((p.dy.toInt() * image.width + p.dx.toInt()) * 4)];
    }))!;

Future<void> _write(WidgetTester tester, GlobalKey boundary, String name) async {
  for (final image in find.byType(Image).evaluate()) {
    await tester.runAsync(() => precacheImage((image.widget as Image).image, image));
  }
  for (final artwork in find.byType(OnboardingBackground).evaluate()) {
    final path = (artwork.widget as OnboardingBackground).assetPath;
    await tester.runAsync(() => precacheImage(AssetImage(path), artwork));
  }
  await tester.pump(const Duration(milliseconds: 100));
  await tester.runAsync(() async {
    final render = boundary.currentContext!.findRenderObject()! as RenderRepaintBoundary;
    final bytes = await (await render.toImage()).toByteData(format: ui.ImageByteFormat.png);
    await File('$_output/${name.replaceAll(' ', '-')}.png').writeAsBytes(bytes!.buffer.asUint8List());
  });
}

void main() {
  final pages = <String, (Widget, String)>{
    'trial paywall': (
      TrialPaywallPage(source: 'onboarding', offer: _offer, now: DateTime(2026, 10, 18)),
      r'Try for US$0.00',
    ),
    'outline paywall': (
      OutlinePaywallPage(
        source: 'usage_page',
        offer: _offer,
        checkout: (_, __, ___) async => PaywallCheckoutOutcome.cancelled,
      ),
      '',
    ),
    'feature': (
      FeatureScreen(
        feature: Announcement(
          id: 'f',
          type: AnnouncementType.feature,
          createdAt: DateTime(2026, 12, 20),
          content: {
            'title': 'An invented feature',
            'steps': [
              for (final step in ['First', 'Second'])
                {'title': '$step invented step', 'description': 'What it does, in a sentence or two. ' * 3},
            ],
          },
        ),
      ),
      '',
    ),
    'active call': (const ActiveCallPage(), ''),
    'first run': (
      OnboardingStepShell(
        child: OnboardingStep(
          card: OnboardingCard(
            content: [
              Builder(builder: (_) => Text('An invented question that takes up a line or two?', style: OmiType.title1)),
            ],
            footer: [OmiButton(label: 'Continue', expand: true, onPressed: () {})],
          ),
        ),
      ),
      'Continue',
    ),
    'tutorial': (const InteractiveDeviceOnboardingWrapper(allowExit: true), 'Get Started'),
  };

  setUpAll(loadFonts);

  for (final MapEntry(key: name, value: (page, action)) in pages.entries) {
    for (final (size, safe) in const [
      (Size(951, 669), EdgeInsets.fromLTRB(0, 20, 84, 20)),
      (Size(466, 678), EdgeInsets.fromLTRB(0, 0, 84, 34)),
      (Size(669, 951), EdgeInsets.fromLTRB(0, 20, 84, 20)),
      (Size(375, 667), EdgeInsets.only(top: 20)),
    ]) {
      testWidgets('$name fits ${size.width.toInt()} by ${size.height.toInt()}', (tester) async {
        SharedPreferences.setMockInitialValues({});
        OmiColors.active = OmiColors.forBrightness(Brightness.dark);
        await SharedPreferencesUtil.init();
        PlatformManager.initializeForLocalHarness();
        tester.view.devicePixelRatio = 1;
        tester.view.physicalSize = size;
        tester.view.padding =
            tester.view.viewPadding = FakeViewPadding(top: safe.top, right: safe.right, bottom: safe.bottom);
        addTearDown(tester.view.reset);
        final boundary = GlobalKey();
        final panes = OmiPanesController();
        await tester.pumpWidget(MultiProvider(
          providers: [
            ChangeNotifierProvider(create: (_) => UsageProvider()),
            ChangeNotifierProvider<CaptureProvider>(create: (_) => _Capture()),
            ChangeNotifierProvider<PhoneCallProvider>(create: (_) => _Call()),
            ChangeNotifierProvider<DeviceProvider>(create: (_) => _Device()),
            ChangeNotifierProvider<MessageProvider>(create: (_) => _Messages()),
          ],
          child: RepaintBoundary(
            key: boundary,
            child: MaterialApp(
              debugShowCheckedModeBanner: false,
              theme: buildOmiTheme(brightness: Brightness.dark),
              localizationsDelegates: AppLocalizations.localizationsDelegates,
              supportedLocales: AppLocalizations.supportedLocales,
              navigatorObservers: [panes],
              builder: (_, child) => OmiPanes(controller: panes, child: child!),
              onGenerateRoute: (_) => omiPageRoute<void>(fullWindow: true, builder: (_) => page),
            ),
          ),
        ));

        // The pages keep quiet animations running, so `pumpAndSettle` would not return.
        Future<void> expectFits(String step) async {
          for (var i = 0; i < 10; i++) {
            await tester.pump(const Duration(milliseconds: 100));
          }
          if (_output.isNotEmpty) await _write(tester, boundary, '$name$step-${size.width.toInt()}');
          expect(tester.takeException(), isNull, reason: 'no overflow');
          for (final button in find.bySubtype<ButtonStyleButton>().evaluate()) {
            expect((button.renderObject! as RenderBox).size.width, lessThanOrEqualTo(OmiReadableWidth.page));
          }
          for (final text in find.byType(RichText).hitTestable().evaluate()) {
            final box = text.renderObject! as RenderBox;
            expect(box.localToGlobal(Offset(box.size.width, 0)).dx, lessThanOrEqualTo(size.width - safe.right));
          }
          // The page's own background carries on under the clock.
          if (safe.right > 0) {
            final y = size.height.toInt() - 2;
            final [page, column] = await _pixels(tester, boundary, [
              Offset(size.width - safe.right - 2, y.toDouble()),
              Offset(size.width - 2, y.toDouble()),
            ]);
            expect(column, page);
          }
        }

        await expectFits('');
        if (action.isNotEmpty) expect(find.text(action).hitTestable(), findsOneWidget);
        if (name == 'tutorial') {
          await tester.tap(find.text(action));
          await expectFits(' question');
          expect(find.text('Press the button on your Omi'), findsOneWidget);
        }
        await tester.pumpWidget(const SizedBox());
        await tester.pump(const Duration(seconds: 5));
      });
    }
  }
}
