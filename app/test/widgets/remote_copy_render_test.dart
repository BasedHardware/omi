import 'package:flutter/material.dart';
import 'package:flutter_localizations/flutter_localizations.dart';
import 'package:flutter_test/flutter_test.dart';

import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/l10n/remote_copy_overrides.g.dart';
import 'package:omi/pages/conversations/widgets/empty_conversations.dart';
import 'package:omi/services/remote_copy/remote_copy.dart';
import 'package:omi/services/remote_copy/remote_copy_store.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/l10n_extensions.dart';

import '../helpers/render_shells.dart';

/// The app's localization seam: `context.l10n` call sites, untouched, read the remote copy first.
/// `--dart-define=OMI_RENDER_OUTPUT=<dir>` writes the Home empty state with one overridden string
/// (the title) and one that fell back to the built-in text (the date line).
void main() {
  setUpAll(loadFonts);
  tearDown(() => RemoteCopy.active = null);

  RemoteCopy copy(Map<String, Object?> payload) => RemoteCopy.parse(payload, uid: 'user-a', catalog: remoteCopyCatalog);

  Future<void> pump(WidgetTester tester, Widget home, {Locale locale = const Locale('en')}) async {
    tester.view.physicalSize = defaultRenderViewport;
    tester.view.devicePixelRatio = 1;
    addTearDown(tester.view.reset);
    final previous = OmiColors.active;
    OmiColors.active = OmiPalette.light;
    addTearDown(() => OmiColors.active = previous);
    await tester.pumpWidget(
      RepaintBoundary(
        key: const ValueKey('omi_render_boundary'),
        child: MaterialApp(
          debugShowCheckedModeBanner: false,
          locale: locale,
          theme: renderEvidenceTheme(brightness: Brightness.light),
          // The delegates the app itself installs (lib/main.dart).
          localizationsDelegates: const [
            RemoteCopyLocalizationsDelegate(),
            GlobalMaterialLocalizations.delegate,
            GlobalWidgetsLocalizations.delegate,
            GlobalCupertinoLocalizations.delegate,
          ],
          supportedLocales: AppLocalizations.supportedLocales,
          home: Scaffold(backgroundColor: OmiPalette.light.surface0, body: home),
        ),
      ),
    );
    await tester.pump();
  }

  testWidgets('Home empty state: the overridden title shows, the refused line keeps its built-in text', (tester) async {
    RemoteCopy.active = copy({
      'noConversationsYet': {'en': 'Wear your Omi and talk. Your first conversation lands here.'},
      // Refused: the built-in message takes {date} and this text does not.
      'noConversationsOnDate': {'en': 'Nothing was recorded that day'},
    });
    expect(RemoteCopy.active!.rejections, {RemoteCopyRejection.placeholderMismatch: 1});

    await pump(
      tester,
      const Column(
        mainAxisAlignment: MainAxisAlignment.center,
        children: [
          NoConversationsHero(),
          EmptyConversationsWidget(dateFilterLabel: 'Dec 21'),
        ],
      ),
    );
    expect(find.text('Wear your Omi and talk. Your first conversation lands here.'), findsOneWidget);
    expect(find.text('No conversations yet'), findsNothing);
    expect(find.text('No conversations on Dec 21'), findsOneWidget);
    await captureRenderFrame(tester, 'remote_copy_home_empty');
  });

  testWidgets('with no payload every screen reads the built-in text', (tester) async {
    await pump(tester, const NoConversationsHero());
    expect(find.text('No conversations yet'), findsOneWidget);
    await captureRenderFrame(tester, 'remote_copy_home_empty_builtin');
  });

  testWidgets('the reader language picks its own text, then en, then the built-in translation', (tester) async {
    RemoteCopy.active = copy({
      'noConversationsYet': {'en': 'English override', 'es': 'Texto remoto'},
    });
    late BuildContext context;
    Widget probe() => Builder(builder: (c) {
          context = c;
          return Text(c.l10n.noConversationsYet);
        });
    await pump(tester, probe(), locale: const Locale('es'));
    expect(find.text('Texto remoto'), findsOneWidget);
    expect(context.l10n.noConversationsOnDate('hoy'), 'No hay conversaciones el hoy');

    await pump(tester, probe(), locale: const Locale('ja'));
    expect(find.text('English override'), findsOneWidget);

    RemoteCopy.active = copy({
      'noConversationsOnDate': {'es': 'Nada el {date}'},
    });
    await pump(tester, probe(), locale: const Locale('es'));
    expect(find.text('Aún no hay conversaciones'), findsOneWidget);
    expect(context.l10n.noConversationsOnDate('lunes'), 'Nada el lunes');
  });

  test('every supported language is wrapped and unchanged while no payload is active', () {
    for (final locale in AppLocalizations.supportedLocales) {
      final wrapped = lookupRemoteCopyLocalizations(locale);
      final builtIn = lookupAppLocalizations(locale);
      expect(wrapped, isA<RemoteCopyOverrides>(), reason: '$locale');
      expect(wrapped.localeName, builtIn.localeName);
      expect(wrapped.noConversationsYet, builtIn.noConversationsYet);
      expect(wrapped.noConversationsOnDate('x'), builtIn.noConversationsOnDate('x'));
    }
  });

  test('the catalog covers the screens copy tests are for', () {
    const keys = [
      'noConversationsYet', 'homeListeningHintMessage', 'quietPayerTitle', 'quietPayerMessage', //
      'getOmiForMac', 'pendantStopQuestionTitle', 'lowBatteryAlertTitle', 'noConversationsOnDate',
    ];
    for (final key in keys) {
      expect(remoteCopyCatalog.placeholdersOf(key), isNotNull, reason: key);
    }
    // A plural message keeps its built-in text: a flat {name} template cannot say it.
    expect(remoteCopyCatalog.placeholdersOf('homeUnresolvedTasks'), isNull);
    expect(remoteCopyCatalog.excluded, contains('homeUnresolvedTasks'));
    expect(remoteCopyCatalog.plain.intersection(remoteCopyCatalog.excluded), isEmpty);
    expect(remoteCopyCatalog.placeholders.keys.toSet().intersection(remoteCopyCatalog.excluded), isEmpty);
  });
}
