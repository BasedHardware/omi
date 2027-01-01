// What a persona owner is asked, when, and what each answer does. The same tests write PNGs of the
// real pages when run with --dart-define=OMI_RENDER_OUTPUT=<dir>.
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:provider/provider.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/app.dart';
import 'package:omi/backend/schema/gen/apps_wire.g.dart';
import 'package:omi/env/env.dart';
import 'package:omi/pages/apps/app_detail/app_detail.dart';
import 'package:omi/pages/apps/providers/add_app_provider.dart';
import 'package:omi/pages/apps/widgets/persona_sources_sheet.dart';
import 'package:omi/pages/settings/settings_groups.dart';
import 'package:omi/providers/app_provider.dart';
import 'package:omi/utils/platform/platform_manager.dart';

import '../../../integration_test/visual_audit/fakes.dart' show primeNetworkImages;
import '../../helpers/render_shells.dart';

class _Env implements EnvFields {
  const _Env();

  @override
  String? get apiBaseUrl => 'http://127.0.0.1:9/';

  @override
  dynamic noSuchMethod(Invocation invocation) => null;
}

GeneratedPersonaSources _persona({
  String id = 'p',
  bool private = false,
  String? sources,
  bool answered = false,
}) =>
    GeneratedPersonaSources(
      id: id,
      name: 'Mira Quillby',
      private: private,
      privateSources: sources,
      answered: answered,
      rebuilding: false,
    );

App _app(Set<String> capabilities) => App(
      id: 'p',
      uid: 'owner',
      name: 'Mira Quillby',
      author: 'Mira Quillby',
      description: 'Mira writes programs for machines that do not exist yet.',
      image: '',
      capabilities: capabilities,
      status: 'approved',
      category: 'personality-emulation',
      approved: true,
      private: true,
      ratingCount: 0,
      enabled: true,
      deleted: false,
      isPaid: false,
      isUserPaid: false,
    );

class _Apps extends AppProvider {
  _Apps(this.app) {
    isAppOwner = true;
  }

  final App app;
  final changes = <(bool, String?)>[];

  @override
  Future<App?> getAppDetails(String id) async => app;

  @override
  Future<void> toggleAppPublic(String appId, bool value, {String? privateSources}) async =>
      changes.add((value, privateSources));
}

const _publicOnly = ValueKey('persona_sources_public_only');
const _allow = ValueKey('persona_sources_allow');
const _notNow = ValueKey('persona_sources_not_now');

void main() {
  setUpAll(() async {
    Env.init(const _Env());
    PlatformManager.initializeForLocalHarness();
    await loadFonts();
  });

  setUp(() async {
    SharedPreferences.setMockInitialValues({'uid': 'owner'});
    await SharedPreferencesUtil.init();
    SharedPreferencesUtil().uid = 'owner';
  });

  Future<void> tap(WidgetTester tester, Key key) async {
    await tester.ensureVisible(find.byKey(key));
    await tester.tap(find.byKey(key));
    await settleRenderFrames(tester, frames: 8);
  }

  group('Home', () {
    Future<List<(String, String)>> ask(
      WidgetTester tester,
      PersonaSourcesAsk gate,
      GeneratedPersonaSources persona, {
      Brightness brightness = Brightness.dark,
      bool saves = true,
    }) async {
      final saved = <(String, String)>[];
      await pumpSheetOnShell(
        tester,
        (context) => gate.show(context, persona, save: (id, sources) async {
          saved.add((id, sources));
          return saves;
        }),
        brightness: brightness,
      );
      return saved;
    }

    for (final brightness in Brightness.values) {
      testWidgets('asks the owner of a public persona, ${brightness.name}', (tester) async {
        final gate = PersonaSourcesAsk(load: () async => [_persona()]);
        final saved = await ask(tester, gate, (await gate.check())!, brightness: brightness);
        expect(find.text('Let Your Persona Use Private Data?'), findsOneWidget);
        expect(find.textContaining('Right now that can include'), findsOneWidget);
        expect(find.textContaining('Nothing changes until you choose.'), findsOneWidget);
        await captureRenderFrame(tester, '1-home-ask-${brightness.name}');
        await tap(tester, _publicOnly);
        expect(saved, [('p', 'public_only')]);
        expect(find.text('Saved. Omi is rewriting your persona.'), findsOneWidget);
        await captureRenderFrame(tester, '2-home-saved-${brightness.name}');
        await tester.pump(const Duration(seconds: 10));
      });
    }

    testWidgets('allowing private data is saved', (tester) async {
      final saved = await ask(tester, PersonaSourcesAsk(), _persona());
      await tap(tester, _allow);
      expect(saved, [('p', 'allowed')]);
      expect(find.text('Saved. Your persona can use private data.'), findsOneWidget);
      await tester.pump(const Duration(seconds: 10));
    });

    testWidgets('a choice that did not save says so and stays unanswered', (tester) async {
      final gate = PersonaSourcesAsk();
      final saved = await ask(tester, gate, _persona(), saves: false);
      await tap(tester, _publicOnly);
      expect(find.text("Couldn't save that change."), findsOneWidget);
      expect(find.text('Saved. Omi is rewriting your persona.'), findsNothing);
      expect(gate.isDone, isFalse);
      await tester.tap(find.text('Try Again'));
      await settleRenderFrames(tester);
      expect(saved, hasLength(2));
      await tester.pump(const Duration(seconds: 10));
    });

    testWidgets('Not Now ends the ask, a swipe or tap outside does not', (tester) async {
      final gate = PersonaSourcesAsk();
      final saved = await ask(tester, gate, _persona());
      await tester.tapAt(const Offset(200, 30));
      await settleRenderFrames(tester, frames: 8);
      expect(find.byKey(_notNow), findsNothing);
      expect(gate.isDone, isFalse);
      gate.show(tester.element(find.byType(Scaffold).first), _persona(), save: (_, __) async => true);
      await settleRenderFrames(tester, frames: 8);
      await tap(tester, _notNow);
      expect(gate.isDone, isTrue);
      expect(saved, isEmpty);
      await tester.pump(const Duration(seconds: 10));
    });

    testWidgets('fits a small phone with large text', (tester) async {
      tester.platformDispatcher.textScaleFactorTestValue = 2;
      addTearDown(tester.platformDispatcher.clearTextScaleFactorTestValue);
      await pumpSheetOnShell(
        tester,
        (context) => showPersonaSourcesSheet(context, name: 'Mira Quillby', usesPrivateNow: true),
        background: const Scaffold(),
        viewport: const Size(320, 568),
      );
      await captureRenderFrame(tester, '7-large-text-top');
      await tester.ensureVisible(find.byKey(_notNow));
      await settleRenderFrames(tester);
      await captureRenderFrame(tester, '7-large-text-bottom');
      await tester.pump(const Duration(seconds: 10));
    });
  });

  group('the once-only check', () {
    test('skips private and answered personas, and never asks this account again', () async {
      var loads = 0;
      final gate = PersonaSourcesAsk(load: () async {
        loads++;
        return [_persona(private: true), _persona(sources: 'allowed', answered: true)];
      });
      expect(await gate.check(), isNull);
      expect(await gate.check(), isNull);
      expect(loads, 1);
    });

    test('a failed load asks again later', () async {
      List<GeneratedPersonaSources>? answer;
      final gate = PersonaSourcesAsk(load: () async => answer);
      expect(await gate.check(), isNull);
      answer = [_persona()];
      expect((await gate.check())?.id, 'p');
    });

    test('a persona an older app published still gets the question', () async {
      final gate = PersonaSourcesAsk(load: () async => [_persona(sources: 'public_only')]);
      expect(await gate.check(), isNotNull);
    });
  });

  group('making a persona public', () {
    Future<_Apps> open(WidgetTester tester, App app, {Brightness brightness = Brightness.dark}) async {
      final apps = _Apps(app);
      await primeNetworkImages(tester, [app.getImageUrl()]);
      await pumpRenderApp(
        tester,
        AppDetailPage(app: app, preventAutoOpenHomePage: true, appDetailsLoader: (_) async => null),
        brightness: brightness,
        providers: [
          ChangeNotifierProvider<AppProvider>.value(value: apps),
          ChangeNotifierProvider<AddAppProvider>(create: (_) => AddAppProvider()),
        ],
      );
      apps.isAppOwner = true;
      apps.notifyListeners();
      await settleRenderFrames(tester);
      await tester.tap(find.byTooltip('App options'));
      await settleRenderFrames(tester);
      await tester.tap(find.text('Keep App Public'));
      await settleRenderFrames(tester);
      return apps;
    }

    for (final brightness in Brightness.values) {
      testWidgets('asks first and publishes with the answer, ${brightness.name}', (tester) async {
        final apps = await open(tester, _app({'persona'}), brightness: brightness);
        expect(find.text('Make Your Persona Public?'), findsOneWidget);
        expect(apps.changes, isEmpty);
        await captureRenderFrame(tester, '3-publish-ask-${brightness.name}');
        await tap(tester, _publicOnly);
        expect(apps.changes, [(true, 'public_only')]);
        await tester.pump(const Duration(seconds: 10));
      });
    }

    testWidgets('Cancel leaves it private', (tester) async {
      final apps = await open(tester, _app({'persona'}));
      expect(find.text('Not Now'), findsNothing);
      await tap(tester, _notNow);
      expect(apps.changes, isEmpty);
      await tester.pump(const Duration(seconds: 10));
    });

    testWidgets('an ordinary app keeps the usual confirmation', (tester) async {
      await open(tester, _app({'chat'}));
      expect(find.text('Make Your Persona Public?'), findsNothing);
      expect(find.text('Make App Public?'), findsOneWidget);
      await tester.pump(const Duration(seconds: 10));
    });
  });

  group('Settings', () {
    Future<void> open(WidgetTester tester, PersonaSourcesGroup group, {Brightness brightness = Brightness.dark}) =>
        pumpRenderApp(tester, PrivacyDataGroupPage(personaSources: group), brightness: brightness);

    for (final brightness in Brightness.values) {
      testWidgets('shows the state and changes it, ${brightness.name}', (tester) async {
        var persona = _persona();
        await open(
          tester,
          PersonaSourcesGroup(
            load: () async => [persona, _persona(id: 'hidden', private: true)],
            save: (_, sources) async {
              persona = _persona(sources: sources, answered: true);
              return true;
            },
          ),
          brightness: brightness,
        );
        expect(find.text('Mira Quillby'), findsOneWidget);
        expect(find.text('Not chosen yet. Can use recent conversations'), findsOneWidget);
        await captureRenderFrame(tester, '4-settings-unanswered-${brightness.name}');
        await tap(tester, const ValueKey('persona_sources_p'));
        expect(find.text('Cancel'), findsOneWidget);
        expect(find.textContaining('You can answer or change this'), findsNothing);
        await tap(tester, _publicOnly);
        expect(find.text('Uses public memories and X posts only'), findsOneWidget);
        await tester.pump(const Duration(seconds: 10));
        await captureRenderFrame(tester, '5-settings-public-only-${brightness.name}');
        await tap(tester, const ValueKey('persona_sources_p'));
        expect(find.textContaining('Right now that can include'), findsNothing);
        expect(find.text('Cancel'), findsOneWidget);
        await captureRenderFrame(tester, '6-settings-change-${brightness.name}');
        await tap(tester, _allow);
        expect(find.text('Can use private memories and conversations'), findsOneWidget);
        await tester.pump(const Duration(seconds: 10));
      });
    }

    testWidgets('shows nothing to people without a public persona', (tester) async {
      await open(tester, PersonaSourcesGroup(load: () async => []));
      expect(find.text('Public Persona'), findsNothing);
    });
  });
}
