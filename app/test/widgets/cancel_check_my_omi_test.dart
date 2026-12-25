import 'package:flutter/material.dart';
import 'package:flutter/rendering.dart';
import 'package:flutter/services.dart';
import 'package:connectivity_plus_platform_interface/connectivity_plus_platform_interface.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:package_info_plus/package_info_plus.dart';
import 'package:provider/provider.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/pages/settings/widgets/cancel_subscription_sheet.dart';
import 'package:omi/providers/device_provider.dart';
import 'package:omi/providers/usage_provider.dart';
import 'package:omi/services/services.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/analytics/analytics_manager.dart';
import 'package:omi/utils/platform/platform_manager.dart';

import '../helpers/sfpro_font_fixtures.dart';
import '../spine/c7_registry_test.dart' show RecordingAdapter;
import '../support/surface_render.dart';

// Check My Omi on the cancel feedback step: only for the two reasons a device check can fix and only
// with a connected or remembered Omi; opens the device page, comes back with the typed text, and never
// adds a step to cancelling.

class _Usage extends UsageProvider {
  _Usage() : super(deviceTimeZone: () async => 'UTC');

  @override
  Future<void> fetchSubscription({bool fresh = false}) async {}
}

class _NoConnectivity extends ConnectivityPlatform {
  @override
  Future<List<ConnectivityResult>> checkConnectivity() async => [ConnectivityResult.none];
  @override
  Stream<List<ConnectivityResult>> get onConnectivityChanged => const Stream.empty();
}

/// The real provider, so the gate reads its own capability-normalized identity; no BLE is touched.
DeviceProvider _device({BtDevice? connected, BtDevice? paired}) => DeviceProvider(
      deviceInfoConnectionLoader: (_) async => null,
      chargingConnectionLoader: (_) async => null,
    )
      ..connectedDevice = connected
      ..pairedDevice = paired;

final _omi = BtDevice(name: 'Omi', id: 'AA:BB', type: DeviceType.omi, rssi: 0);
final _plaud = BtDevice(name: 'Plaud', id: 'CC:DD', type: DeviceType.plaud, rssi: 0);
final _forgotten = BtDevice(name: '', id: '', type: DeviceType.omi, rssi: 0);
// One OmiGlass: advertised as Omi, resolved as OpenGlass once the provider read its capabilities.
final _glassAdvertisedAsOmi = BtDevice(name: 'Omi', id: 'EE:FF', type: DeviceType.omi, rssi: 0);
final _glassResolved = BtDevice(name: 'Omi', id: 'EE:FF', type: DeviceType.openglass, rssi: 0);

const _devicePageText = 'device page';
final _link = find.byKey(const ValueKey('cancel_check_my_omi'));

Finder _button(String label) => find.widgetWithText(OmiButton, label);

/// [saved] is the pairing the app persisted; [device] the provider, null when not mounted yet.
Future<AppLocalizations> _pumpFlow(
  WidgetTester tester, {
  double textScale = 1.0,
  BtDevice? saved,
  bool savedOmi = true,
  DeviceProvider? device,
  Size size = const Size(402, 874),
  FakeViewPadding padding = const FakeViewPadding(top: 62, bottom: 34),
  double keyboard = 0,
  Locale locale = const Locale('en'),
}) async {
  tester.view.physicalSize = size;
  tester.view.devicePixelRatio = 1;
  tester.view.padding = padding;
  tester.view.viewInsets = FakeViewPadding(bottom: keyboard);
  tester.platformDispatcher.textScaleFactorTestValue = textScale;
  addTearDown(tester.view.reset);
  addTearDown(tester.platformDispatcher.clearTextScaleFactorTestValue);
  final pairing = saved ?? (savedOmi ? _omi : null);
  if (pairing != null) SharedPreferencesUtil().btDevice = pairing;
  Widget app = MaterialApp(
    locale: locale,
    localizationsDelegates: AppLocalizations.localizationsDelegates,
    supportedLocales: AppLocalizations.supportedLocales,
    theme: buildOmiTheme(brightness: Brightness.light),
    home: CancelSubscriptionFlow(
      loadOffer: () async => null,
      devicePage: () => const Scaffold(appBar: _DeviceBar(), body: Text(_devicePageText)),
    ),
  );
  if (device != null) app = ChangeNotifierProvider<DeviceProvider>.value(value: device, child: app);
  await tester.pumpWidget(ChangeNotifierProvider<UsageProvider>.value(value: _Usage(), child: app));
  await tester.pumpAndSettle();
  return AppLocalizations.of(tester.element(find.byType(CancelSubscriptionFlow)));
}

class _DeviceBar extends StatelessWidget implements PreferredSizeWidget {
  const _DeviceBar();
  @override
  Size get preferredSize => const Size.fromHeight(kToolbarHeight);
  @override
  Widget build(BuildContext context) => AppBar(leading: const OmiBackButton());
}

Future<void> _pickReason(WidgetTester tester, String label, AppLocalizations l10n) async {
  final reason = find.text(label);
  await tester.ensureVisible(reason);
  await tester.pumpAndSettle();
  await tester.tap(reason);
  await tester.pumpAndSettle();
  await tester.tap(_button(l10n.continueButton));
  await tester.pumpAndSettle();
}

/// Real SF Pro metrics (as on iPhone) instead of the square test glyphs, so wrapping and heights at
/// the largest text size are the ones readers get. Fonts load per test isolate: this file only.
Future<void> _loadSfPro() async {
  for (final family in [
    '.SF UI Text',
    '.SF Pro Text',
    'SF Pro Display',
    'CupertinoSystemText',
    'FlutterTest',
    'Roboto'
  ]) {
    final loader = FontLoader(family);
    for (final weight in ['REGULAR', 'MEDIUM', 'BOLD']) {
      loader.addFont(sfProFont('SFPRODISPLAY$weight.OTF'));
    }
    await loader.load();
  }
}

void main() {
  late RecordingAdapter analytics;
  setUpAll(() async {
    await _loadSfPro();
    // The real DeviceProvider subscribes to the device service (as in device_provider_test.dart).
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
    ConnectivityPlatform.instance = _NoConnectivity();
    try {
      await ServiceManager.init();
    } catch (_) {}
  });
  setUp(() async {
    AnalyticsManager.resetForTesting();
    SharedPreferences.setMockInitialValues({'uid': 'reader-1'});
    PackageInfo.setMockInitialValues(
      appName: 'Omi Test',
      packageName: 'com.omi.test',
      version: '1.0.0',
      buildNumber: '1',
      buildSignature: '',
    );
    await SharedPreferencesUtil.init();
    PlatformManager.initializeForLocalHarness();
    analytics = RecordingAdapter();
    AnalyticsManager.configure(analytics);
    await AnalyticsManager.init();
  });
  tearDown(AnalyticsManager.resetForTesting);

  Future<List<(String, Map<String, Object>)>> events(WidgetTester tester) async {
    await tester.runAsync(() => AnalyticsManager.flushPending(force: true));
    return analytics.events;
  }

  final reasons = <String, String Function(AppLocalizations)>{
    'too_expensive': (l) => l.cancelReasonTooExpensive,
    'not_using_enough': (l) => l.cancelReasonNotUsing,
    'missing_features': (l) => l.cancelReasonMissingFeatures,
    'audio_quality': (l) => l.cancelReasonAudioQuality,
    'battery_drain': (l) => l.cancelReasonBatteryDrain,
    'found_alternative': (l) => l.cancelReasonFoundAlternative,
    'other': (l) => l.cancelReasonOther,
  };
  const withLink = {'not_using_enough', 'audio_quality'};

  for (final entry in reasons.entries) {
    final shows = withLink.contains(entry.key);
    testWidgets('${entry.key}: Check My Omi ${shows ? 'shows' : 'is absent'}; one action, Skip until typed',
        (tester) async {
      final l10n = await _pumpFlow(tester);
      await _pickReason(tester, entry.value(l10n), l10n);

      expect(_link, shows ? findsOneWidget : findsNothing);
      if (shows) expect(find.text('Check My Omi'), findsOneWidget);
      expect(_button(l10n.continueButton), findsNothing);
      expect(_button(l10n.skipForNow).hitTestable(), findsOneWidget);

      await tester.enterText(find.byType(TextField), '   ');
      await tester.pumpAndSettle();
      expect(_button(l10n.continueButton), findsNothing, reason: 'blank feedback still offers only Skip');
      expect(_button(l10n.skipForNow).hitTestable(), findsOneWidget);

      await tester.enterText(find.byType(TextField), 'Too many features I do not use');
      await tester.pumpAndSettle();
      expect(_button(l10n.skipForNow), findsNothing);
      expect(_button(l10n.continueButton).hitTestable(), findsOneWidget);
    });
  }

  for (final key in withLink) {
    testWidgets('$key: Check My Omi opens the device page, Back keeps the text, Continue confirms in one tap',
        (tester) async {
      final l10n = await _pumpFlow(tester);
      await _pickReason(tester, reasons[key]!(l10n), l10n);
      await tester.enterText(find.byType(TextField), 'It stopped recording');
      await tester.pumpAndSettle();

      await tester.ensureVisible(_link);
      await tester.tap(_link);
      await tester.pumpAndSettle();
      expect(find.text(_devicePageText), findsOneWidget);
      final tapped = (await events(tester)).where((e) => e.$1 == 'Subscription Cancel Help Tapped').toList();
      expect(tapped, hasLength(1));
      expect(tapped.single.$2['reason'], key);

      await tester.tap(find.byType(OmiBackButton));
      await tester.pumpAndSettle();
      expect(find.text(_devicePageText), findsNothing);
      expect(find.text('It stopped recording'), findsOneWidget);

      await tester.tap(_button(l10n.continueButton));
      await tester.pumpAndSettle();
      expect(find.text(l10n.keepSubscription), findsOneWidget);
      expect(_button(l10n.cancelSubscription).hitTestable(), findsOneWidget);
      expect(tester.takeException(), isNull);
    });
  }

  testWidgets('largest text: Skip For Now, Continue and Check My Omi stay readable and reachable', (tester) async {
    final l10n = await _pumpFlow(tester, textScale: 53 / 17);
    await _pickReason(tester, l10n.cancelReasonNotUsing, l10n);

    void expectWhole(String label) {
      final text = find.descendant(of: find.byType(OmiButton), matching: find.text(label));
      expect(tester.renderObject<RenderParagraph>(text).didExceedMaxLines, isFalse, reason: '$label is cut off');
    }

    expect(_button(l10n.skipForNow).hitTestable(), findsOneWidget);
    expectWhole(l10n.skipForNow);
    expectWhole(l10n.cancelCheckMyOmi);
    await tester.ensureVisible(_link);
    await tester.pumpAndSettle();
    expect(_link.hitTestable(), findsOneWidget);

    await tester.enterText(find.byType(TextField), 'Mic seems off');
    await tester.pumpAndSettle();
    await tester.ensureVisible(_button(l10n.continueButton));
    await tester.pumpAndSettle();
    expect(_button(l10n.continueButton).hitTestable(), findsOneWidget);
    expectWhole(l10n.continueButton);
    expect(tester.takeException(), isNull);
  });

  group('device gate', () {
    /// [render] names a review PNG per reason (SURFACE_RENDER_OUTPUT only).
    Future<void> expectLink(WidgetTester tester, bool shows,
        {DeviceProvider? device, bool savedOmi = false, BtDevice? saved, String? render}) async {
      for (final key in withLink) {
        final l10n = await _pumpFlow(tester, device: device, savedOmi: savedOmi, saved: saved);
        await _pickReason(tester, reasons[key]!(l10n), l10n);
        expect(_link, shows ? findsOneWidget : findsNothing, reason: key);
        if (render != null) await writeSurfaceRender(tester, '$render-$key');
        await tester.pumpWidget(const SizedBox());
      }
    }

    testWidgets('no device: no link, Skip For Now reaches the confirm step in one tap', (tester) async {
      await expectLink(tester, false, savedOmi: false);
      final l10n = await _pumpFlow(tester, savedOmi: false);
      await _pickReason(tester, l10n.cancelReasonAudioQuality, l10n);
      expect(_link, findsNothing);
      await tester.tap(_button(l10n.skipForNow));
      await tester.pumpAndSettle();
      expect(find.text(l10n.keepSubscription), findsOneWidget);
    });

    testWidgets('forgotten device: no link', (tester) async {
      await expectLink(tester, false, saved: _forgotten, device: _device(paired: _forgotten));
    });

    testWidgets('a remembered device that is not an Omi: no link', (tester) async {
      await expectLink(tester, false, saved: _plaud, device: _device(paired: _plaud));
    });

    testWidgets('saved Omi before the device provider hydrates it: link shows', (tester) async {
      await expectLink(tester, true, savedOmi: true, device: _device(), render: 'saved-pairing-before-hydration');
    });

    testWidgets('OmiGlass advertised as Omi, resolved as OpenGlass: no link', (tester) async {
      await expectLink(tester, false,
          saved: _glassResolved, device: _device(connected: _glassAdvertisedAsOmi, paired: _glassResolved));
    });

    testWidgets('a device change while the field is focused keeps focus and text', (tester) async {
      final device = _device(paired: _omi);
      final l10n = await _pumpFlow(tester, device: device);
      await _pickReason(tester, l10n.cancelReasonNotUsing, l10n);
      await tester.tap(find.byType(TextField));
      await tester.enterText(find.byType(TextField), 'Mic seems off');
      await tester.pumpAndSettle();
      final focus = tester.widget<EditableText>(find.byType(EditableText)).focusNode;
      expect(focus.hasFocus, isTrue);
      expect(_link, findsOneWidget);

      await SharedPreferencesUtil().btDeviceForget(_omi.id); // forgotten elsewhere: the link goes
      device.notifyListeners();
      await tester.pumpAndSettle();
      expect(_link, findsNothing);
      expect(tester.widget<EditableText>(find.byType(EditableText)).focusNode, same(focus));
      expect(focus.hasFocus, isTrue);
      expect(find.text('Mic seems off'), findsOneWidget);

      await SharedPreferencesUtil().btDeviceSet(_omi); // and comes back
      device.notifyListeners();
      await tester.pumpAndSettle();
      expect(_link, findsOneWidget);
      expect(focus.hasFocus, isTrue);
      expect(find.text('Mic seems off'), findsOneWidget);
    });

    testWidgets('remembered Omi, disconnected: link shows', (tester) async {
      await expectLink(tester, true, savedOmi: true, device: _device(paired: _omi));
    });

    testWidgets('an Omi only another account connected: no link', (tester) async {
      await SharedPreferencesUtil().saveStringList('pairedDeviceIds:last-reader', [_omi.id]);
      await expectLink(tester, false, savedOmi: true, device: _device(paired: _omi));
    });

    testWidgets('connected Omi: link shows', (tester) async {
      await expectLink(tester, true, device: _device(connected: _omi));
    });
  });

  // Largest text, keyboard open, a wrapping locale on small phones: the pinned footer would leave no room
  // for the field, so the whole step scrolls; the field and both actions stay readable and tappable.
  for (final c in [
    (size: const Size(320, 568), locale: const Locale('de'), keyboard: 270.0),
    (size: const Size(320, 568), locale: const Locale('fr'), keyboard: 270.0),
    (size: const Size(320, 568), locale: const Locale('en'), keyboard: 260.0),
    (size: const Size(375, 667), locale: const Locale('fr'), keyboard: 300.0),
    (size: const Size(375, 667), locale: const Locale('de'), keyboard: 300.0),
  ]) {
    testWidgets(
        'largest text + keyboard ${c.size.width.toInt()}x${c.size.height.toInt()} ${c.locale}: field and '
        'actions stay usable', (tester) async {
      final l10n = await _pumpFlow(tester,
          textScale: 53 / 17,
          size: c.size,
          padding: const FakeViewPadding(top: 20),
          keyboard: c.keyboard,
          locale: c.locale);
      await _pickReason(tester, l10n.cancelReasonNotUsing, l10n);
      expect(tester.takeException(), isNull, reason: 'layout overflow');
      final visibleBottom = c.size.height - c.keyboard;

      final field = find.byType(TextField);
      await tester.ensureVisible(field);
      await tester.pumpAndSettle();
      final shot = 'feedback-keyboard-${c.size.width.toInt()}x${c.size.height.toInt()}-${c.locale}';
      await writeSurfaceRender(tester, '$shot-field');
      final fieldRect = tester.getRect(field);
      expect(fieldRect.top, lessThan(visibleBottom - 40), reason: 'field not visible above the keyboard');
      expect(fieldRect.bottom, greaterThan(kToolbarHeight + 20 + 40), reason: 'field scrolled under the app bar');

      // Skip last: it ends the scroll, so the render after the loop shows the step's one action.
      for (final label in [l10n.cancelCheckMyOmi, l10n.skipForNow]) {
        final button = _button(label);
        await tester.ensureVisible(button);
        await tester.pumpAndSettle();
        final r = tester.getRect(button);
        expect(r.top, greaterThanOrEqualTo(kToolbarHeight + 20), reason: '$label under the app bar');
        expect(r.bottom, lessThanOrEqualTo(visibleBottom), reason: '$label under the keyboard');
        expect(button.hitTestable(), findsOneWidget, reason: label);
      }
      final skip = find.descendant(of: find.byType(OmiButton), matching: find.text(l10n.skipForNow));
      expect(tester.renderObject<RenderParagraph>(skip).didExceedMaxLines, isFalse);
      await writeSurfaceRender(tester, '$shot-actions');

      await tester.ensureVisible(_button(l10n.skipForNow));
      await tester.pumpAndSettle();
      expect(tester.takeException(), isNull);
      await tester.tap(_button(l10n.skipForNow));
      // The pushed confirm step takes focus from the field, so the keyboard closes.
      tester.view.viewInsets = FakeViewPadding.zero;
      await tester.pumpAndSettle();
      expect(find.text(l10n.justAMoment), findsOneWidget);
    });
  }
}
