import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:plugin_platform_interface/plugin_platform_interface.dart';
import 'package:shared_preferences/shared_preferences.dart';
import 'package:url_launcher_platform_interface/link.dart';
import 'package:url_launcher_platform_interface/url_launcher_platform_interface.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/pages/onboarding/without_pendant/ai_proof_step.dart';
import 'package:omi/pages/onboarding/without_pendant/setup_choice_step.dart';
import 'package:omi/pages/settings/connect_agent/ai_saves_page.dart';
import 'package:omi/services/agent_connect/ai_saves.dart';
import 'package:omi/ui/ui.dart';

import '../../../helpers/render_shells.dart';

/// The screens for using Omi as an AI's memory, over an in-memory server. With
/// `--dart-define=OMI_RENDER_OUTPUT=<dir>` it also writes each one as a PNG in light and dark.
class _FakeServer extends AiSavesService {
  _FakeServer({this.saves = const [], this.connected = const [_claude]});

  static const _claude = AiConnection(id: 'c1', ai: AiIdentity('claude'), canRead: true, canSave: false);

  List<AiSave> saves;
  List<AiConnection> connected;
  bool failing = false;
  final calls = <String>[];

  void _reach(String call) {
    if (failing) throw Exception('offline');
    calls.add(call);
  }

  AiSave _set(AiSave save, AiSaveState state, {String? text}) {
    final changed = AiSave(
      id: save.id,
      memoryId: 'm-${save.id}',
      ai: save.ai,
      text: text ?? save.text,
      quote: save.quote,
      state: state,
      createdAt: save.createdAt,
    );
    saves = [for (final row in saves) row.id == save.id ? changed : row];
    return changed;
  }

  @override
  Future<({List<AiSave> saves, String? next})> load({String? cursor}) async {
    if (failing) throw Exception('offline');
    return (saves: saves, next: null);
  }

  @override
  Future<List<AiConnection>> connections() async {
    if (failing) throw Exception('offline');
    return connected;
  }

  @override
  Future<AiSave> undo(AiSave save) async {
    _reach('undo ${save.id}');
    return _set(save, AiSaveState.undone);
  }

  @override
  Future<AiSave> restore(AiSave save) async {
    _reach('restore ${save.id}');
    return _set(save, AiSaveState.saved);
  }

  @override
  Future<AiSave> keep(AiSave save, {String? text}) async {
    _reach('keep ${save.id} $text');
    return _set(save, AiSaveState.saved, text: text);
  }

  @override
  Future<void> edit(AiSave save, String text) async {
    _reach('edit ${save.id} $text');
    _set(save, AiSaveState.saved, text: text);
  }

  @override
  Future<List<AiConnection>> setCanSave(String connectionId, bool canSave) async {
    _reach('canSave $connectionId $canSave');
    return connected = [
      for (final row in connected)
        AiConnection(
          id: row.id,
          ai: row.ai,
          canRead: row.canRead,
          canSave: row.id == connectionId ? canSave : row.canSave,
          lastRead: row.lastRead,
        ),
    ];
  }

  @override
  Future<void> remember(String text) async => _reach('remember $text');

  void aiReads() => connected = [
        for (final row in connected)
          AiConnection(id: row.id, ai: row.ai, canRead: true, canSave: row.canSave, lastRead: DateTime(2026, 12, 20)),
      ];
}

class _Launcher extends UrlLauncherPlatform with MockPlatformInterfaceMixin {
  final opened = <Uri>[];

  @override
  LinkDelegate? get linkDelegate => null;

  @override
  Future<bool> launchUrl(String url, LaunchOptions options) async {
    opened.add(Uri.parse(url));
    return true;
  }
}

final _saves = [
  AiSave(
    id: 'w1',
    ai: const AiIdentity('chatgpt'),
    text: 'Nora prefers the Acme insurance plan.',
    quote: 'Remember that Nora prefers the Acme plan',
    state: AiSaveState.waiting,
    createdAt: DateTime(2026, 12, 20, 16, 5),
  ),
  AiSave(
    id: 's1',
    memoryId: 'm-s1',
    ai: const AiIdentity('claude'),
    text: 'Nora decided to charge 40 euros for the Saturday class.',
    quote: 'Let us go with 40 for Saturdays',
    topic: 'Pottery class prices',
    state: AiSaveState.saved,
    createdAt: DateTime(2026, 12, 19, 10, 30),
  ),
  AiSave(
    id: 's2',
    memoryId: 'm-s2',
    ai: const AiIdentity('claude'),
    text: 'The studio opens at nine on weekdays.',
    state: AiSaveState.saved,
    canChange: false,
    createdAt: DateTime(2026, 12, 18, 9),
  ),
  AiSave(
    id: 'u1',
    memoryId: 'm-u1',
    ai: const AiIdentity('chatgpt'),
    text: 'Nora wants to sell the second kiln.',
    state: AiSaveState.undone,
    createdAt: DateTime(2026, 12, 17, 14),
  ),
];

const _both = [
  AiConnection(id: 'c1', ai: AiIdentity('claude'), canRead: true, canSave: true),
  AiConnection(id: 'c2', ai: AiIdentity('chatgpt'), canRead: true, canSave: false),
];

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  late _Launcher launcher;
  setUpAll(loadFonts);
  setUp(() async {
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
    UrlLauncherPlatform.instance = launcher = _Launcher();
  });

  Future<_FakeServer> pumpSaves(WidgetTester tester, {Brightness brightness = Brightness.dark}) async {
    final server = _FakeServer(saves: _saves, connected: _both);
    await pumpRenderApp(tester, AiSavesPage(service: server), brightness: brightness, includeDefaultProviders: false);
    return server;
  }

  Future<({_FakeServer server, List<String> left})> pumpProof(
    WidgetTester tester, {
    Brightness brightness = Brightness.dark,
    List<AiConnection> connected = const [_FakeServer._claude],
  }) async {
    final server = _FakeServer(connected: connected);
    final left = <String>[];
    await pumpOnboardingShell(
      tester,
      AiProofStep(service: server, onDone: () => left.add('done'), onPickAi: () => left.add('pick')),
      brightness: brightness,
    );
    return (server: server, left: left);
  }

  Future<void> tap(WidgetTester tester, Finder finder) async {
    await tester.ensureVisible(finder);
    await tester.tap(finder);
    await settleRenderFrames(tester);
  }

  Finder key(String value) => find.byKey(ValueKey(value));

  group('What Your AI Saved', () {
    testWidgets('undo takes a save out at once and Undo brings it back', (tester) async {
      final server = await pumpSaves(tester);
      await tap(tester, key('ai_save_s1'));
      expect(find.textContaining('Let us go with 40'), findsOneWidget);
      await tap(tester, key('ai_save_undo'));
      expect(server.calls, ['undo s1']);
      await tester.tap(find.text('Undo'));
      await settleRenderFrames(tester);
      expect(server.calls, ['undo s1', 'restore s1']);
      await tester.pump(const Duration(seconds: 6));
    });

    testWidgets('an edit is sent and shown', (tester) async {
      final server = await pumpSaves(tester);
      await tap(tester, key('ai_save_s1'));
      await tester.enterText(key('ai_save_text'), 'The Saturday class is 45 euros.');
      await tester.pump();
      await tap(tester, key('ai_save_submit'));
      expect(server.calls, ['edit s1 The Saturday class is 45 euros.']);
      expect(find.text('The Saturday class is 45 euros.'), findsOneWidget);
    });

    testWidgets('a waiting save is kept or discarded where it is shown', (tester) async {
      final server = await pumpSaves(tester);
      await tap(tester, key('ai_save_keep_w1'));
      expect(server.calls, ['keep w1 null']);
      expect(find.text('Waiting for Your OK'), findsNothing);
    });

    testWidgets('what Omi knew before cannot be undone here', (tester) async {
      await pumpSaves(tester);
      await tap(tester, key('ai_save_s2'));
      expect(key('ai_save_undo'), findsNothing);
      expect(find.textContaining('Omi knew this already'), findsOneWidget);
    });

    testWidgets('a change that fails says so and changes nothing', (tester) async {
      final server = await pumpSaves(tester);
      server.failing = true;
      await tap(tester, key('ai_save_keep_w1'));
      expect(find.text('Something went wrong. Try again.'), findsOneWidget);
      expect(find.text('Waiting for Your OK'), findsOneWidget);
      await tester.pump(const Duration(seconds: 9));
    });

    testWidgets('a switch allows one AI only', (tester) async {
      final server = await pumpSaves(tester);
      await tester.drag(find.byType(ListView), const Offset(0, -900));
      await settleRenderFrames(tester);
      await tap(tester, key('ai_may_save_c2'));
      expect(server.calls, ['canSave c2 true']);
    });
  });

  group('See It Work', () {
    testWidgets('one tap saves the words and opens the AI with the question', (tester) async {
      final (:server, :left) = await pumpProof(tester);
      await tester.enterText(find.byKey(const Key('ai_proof_text')), 'I am training for a 10K in May');
      await tester.pump();
      await tap(tester, find.byKey(const Key('ai_proof_ask')));
      expect(server.calls, ['remember I am training for a 10K in May']);
      expect(launcher.opened.single.host, 'claude.ai');
      expect(launcher.opened.single.queryParameters['q'], contains('newest thing'));
      expect(find.text('Claude just read your Omi'), findsNothing);

      server.aiReads();
      await tester.pump(AiProofStep.pollEvery);
      await settleRenderFrames(tester);
      expect(find.text('Claude just read your Omi'), findsOneWidget);
      await tap(tester, find.byKey(const Key('ai_proof_let_save')));
      expect(server.calls.last, 'canSave c1 true');
      await tap(tester, find.byKey(const Key('ai_proof_done')));
      expect(left, ['done']);
    });

    testWidgets('a read from before this page opened is not proof', (tester) async {
      await pumpProof(tester, connected: [
        AiConnection(
          id: 'c1',
          ai: const AiIdentity('claude'),
          canRead: true,
          canSave: false,
          lastRead: DateTime(2026, 12, 19),
        ),
      ]);
      await tester.pump(AiProofStep.pollEvery);
      await tester.pump();
      expect(find.text('Claude just read your Omi'), findsNothing);
    });

    testWidgets('words that were not saved are kept and the AI is not opened', (tester) async {
      final (:server, left: _) = await pumpProof(tester);
      await tester.enterText(find.byKey(const Key('ai_proof_text')), 'I am training for a 10K in May');
      await tester.pump();
      server.failing = true;
      await tap(tester, find.byKey(const Key('ai_proof_ask')));
      expect(launcher.opened, isEmpty);
      final field = tester.widget<TextField>(find.byKey(const Key('ai_proof_text')));
      expect(field.controller!.text, 'I am training for a 10K in May');
      expect(find.text("Couldn't save that. Try again."), findsOneWidget);
      await tester.pump(const Duration(seconds: 9));
    });

    testWidgets('coming back without connecting leads to the list again', (tester) async {
      final (server: _, :left) = await pumpProof(tester, connected: const []);
      await tap(tester, find.byKey(const Key('ai_proof_pick')));
      expect(left, ['pick']);
    });
  });

  for (final brightness in Brightness.values) {
    final mode = brightness.name;
    testWidgets('renders in $mode', (tester) async {
      await pumpOnboardingShell(tester, SetupChoiceStep(onPendant: () {}, onAi: () {}), brightness: brightness);
      await captureRenderFrame(tester, '1-setup-choice-$mode');

      final (:server, left: _) = await pumpProof(tester, brightness: brightness);
      await tester.enterText(find.byKey(const Key('ai_proof_text')), 'I am training for a 10K in May');
      await tester.pump();
      await captureRenderFrame(tester, '2-proof-ask-$mode');
      await tap(tester, find.byKey(const Key('ai_proof_ask')));
      await captureRenderFrame(tester, '3-proof-waiting-$mode');
      server.aiReads();
      await tester.pump(AiProofStep.pollEvery);
      await settleRenderFrames(tester);
      await captureRenderFrame(tester, '4-proof-read-$mode');
      await tester.pumpWidget(const SizedBox());

      await pumpProof(tester, brightness: brightness, connected: const []);
      await captureRenderFrame(tester, '5-proof-not-connected-$mode');
      await tester.pumpWidget(const SizedBox());

      await pumpSaves(tester, brightness: brightness);
      await captureRenderFrame(tester, '6-saves-$mode');
      await tester.drag(find.byType(ListView), const Offset(0, -900));
      await settleRenderFrames(tester);
      await captureRenderFrame(tester, '7-saves-permission-$mode');
      await tester.drag(find.byType(ListView), const Offset(0, 900));
      await settleRenderFrames(tester);
      await tap(tester, key('ai_save_s1'));
      await captureRenderFrame(tester, '8-save-edit-$mode');
      await tester.pumpWidget(const SizedBox());

      await pumpRenderApp(tester, AiSavesPage(service: _FakeServer()),
          brightness: brightness, includeDefaultProviders: false);
      await captureRenderFrame(tester, '9-saves-empty-$mode');
    });
  }
}
