// A sensitive memory the server returns to its signed-in owner alone: the Memories page asks for it,
// marks it, and still searches, edits and deletes it. Everything else keeps the old request.
// Pictures: flutter test --dart-define=OMI_RENDER_OUTPUT=<dir> test/pages/memories/owner_only_memories_test.dart
import 'dart:convert';

import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:provider/provider.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/http/api/memories.dart';
import 'package:omi/backend/http/read_retry.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/memory.dart';
import 'package:omi/env/env.dart';
import 'package:omi/pages/memories/page.dart';
import 'package:omi/pages/memories/widgets/memory_edit_sheet.dart';
import 'package:omi/pages/memories/widgets/memory_item.dart';
import 'package:omi/providers/memories_provider.dart';
import 'package:omi/utils/platform/platform_manager.dart';

import '../../helpers/render_shells.dart';

const _mark = 'Only you can see this';
const _allergy = 'Allergic to penicillin';
const _rent = 'Rent is 1,450 a month';
const _operation = "Mum's operation is on 12 March";
const _friend = 'Sam has started treatment for depression';
const _ordinary = [
  'Prefers morning meetings and keeps Fridays free',
  'Is training for a half marathon in March',
  'Learning Portuguese with a tutor on Tuesdays',
  'Likes window seats on long flights',
];

class _Env extends Fake implements EnvFields {
  @override
  String get apiBaseUrl => 'https://example.test/';
}

Map<String, dynamic> _row(String content, {bool ownerOnly = false, bool ledger = false, String? id}) => {
      'id': id ?? content,
      'uid': 'owner',
      'content': content,
      'category': 'system',
      'created_at': '2026-10-01T12:00:00Z',
      'updated_at': '2026-10-01T12:00:00Z',
      'visibility': 'private',
      'layer': 'long_term',
      if (ownerOnly) 'owner_only': true,
      if (ledger) ...{
        'ledger_schema_version': 'knowledge_ledger.v1',
        'kind': 'fact',
        'intent_backed': true,
      },
    };

List<Memory> _rows(List<String> ownerOnly, List<String> ordinary) {
  final rows = <Memory>[];
  for (var i = 0; i < ownerOnly.length || i < ordinary.length; i++) {
    if (i < ordinary.length) rows.add(Memory.fromJson(_row(ordinary[i])));
    if (i < ownerOnly.length) rows.add(Memory.fromJson(_row(ownerOnly[i], ownerOnly: true)));
  }
  return rows;
}

List<Memory> get _mixed => _rows(const [_allergy, _rent, _operation, _friend], _ordinary);

MemoriesProvider _provider(
  List<Memory> rows, {
  Future<EditMemoryResult> Function(String, String)? edit,
  Future<bool> Function(String)? delete,
}) {
  final provider = MemoriesProvider(
    fetchMemoriesRequest: ({int limit = 100, int offset = 0, bool thisDeviceOnly = false}) async =>
        GetMemoriesResult(List.of(rows), true),
    editMemoryRequest: edit,
    deleteMemoryRequest: delete,
  );
  addTearDown(provider.dispose);
  return provider;
}

/// Sends the provider's own request to a fake server instead of the network.
class _ServerRetry extends ReadRetry {
  _ServerRetry(this.server);
  final http.Response Function() server;

  @override
  Future<http.Response?> run(
    Future<http.Response?> Function(Duration) send, {
    required Future<void> Function(http.Response) onRetry,
    DateTime? deadline,
  }) async =>
      server();
}

Future<void> _pumpList(
  WidgetTester tester,
  MemoriesProvider provider, {
  Brightness brightness = Brightness.dark,
  Size viewport = defaultRenderViewport,
}) async {
  await provider.loadMemories();
  await pumpRenderApp(
    tester,
    const MemoriesPage(showMindMap: false),
    brightness: brightness,
    viewport: viewport,
    providers: [ChangeNotifierProvider<MemoriesProvider>.value(value: provider)],
  );
}

Finder _markIn(String content) => find.descendant(
      of: find.ancestor(of: find.text(content), matching: find.byType(MemoryItem)),
      matching: find.text(_mark),
    );

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  setUpAll(() async {
    Env.init(_Env());
    if (omiRenderOutput.isNotEmpty) await loadFonts();
  });
  setUp(() async {
    SharedPreferences.setMockInitialValues({'uid': 'owner'});
    await SharedPreferencesUtil.init();
    PlatformManager.initializeForLocalHarness();
  });

  group('request', () {
    Future<List<Uri>> requestsOf(
        Future<GetMemoriesResult> Function(Future<http.Response?> Function(String, Map<String, String>) send)
            read) async {
      final sent = <Uri>[];
      await read((url, headers) async {
        sent.add(Uri.parse(url));
        return http.Response('[]', sent.length == 1 ? 400 : 200);
      });
      return sent;
    }

    test('a reader that does not ask sends exactly the old request', () async {
      final sent = await requestsOf((send) => getMemoriesResult(send: send, reportFailure: (_) async {}));
      expect(sent.single.toString(), 'https://example.test/v3/memories?limit=100&offset=0');
    });

    test('asking survives a cursor and the retry without a device filter', () async {
      final sent = await requestsOf(
        (send) => getMemoriesResult(
          cursor: 'next',
          thisDeviceOnly: true,
          includeOwnSensitive: true,
          send: send,
          reportFailure: (_) async {},
        ),
      );
      expect(sent, hasLength(2));
      expect(sent.map((url) => url.queryParameters['include_own_sensitive']), everyElement('true'));
      expect(sent.map((url) => url.queryParameters['cursor']), everyElement('next'));
    });
  });

  test('an old server answers without the mark and every row still loads', () async {
    final provider = MemoriesProvider(
      memoriesReadRetry: _ServerRetry(() => http.Response(jsonEncode([_row(_ordinary.first)]), 200)),
      fetchLedgerHistoryRequest: ({int limit = 500, int offset = 0}) async =>
          const GetLedgerHistoryResult([], supported: false),
    );
    addTearDown(provider.dispose);
    await provider.loadMemories();
    expect(provider.memories.single.content, _ordinary.first);
    expect(provider.memories.single.ownerOnly, isFalse);
  });

  test('the mark survives the on-device cache and only true counts', () {
    final marked = Memory.fromJson(_row(_allergy, ownerOnly: true));
    expect(Memory.fromJson(marked.toJson()).ownerOnly, isTrue);
    final plain = Memory.fromJson(_row(_ordinary.first));
    expect(plain.ownerOnly, isFalse);
    expect(plain.toJson().containsKey('owner_only'), isFalse);
    expect(Memory.fromJson({..._row(_allergy), 'owner_only': 'yes'}).ownerOnly, isFalse);
  });

  test('an edit that replaces the row keeps the mark', () async {
    final before = Memory.fromJson(_row(_allergy, ownerOnly: true, ledger: true, id: 'before'));
    final after = Memory.fromJson(_row('Allergic to amoxicillin', ledger: true, id: 'after'));
    final provider =
        _provider([before], edit: (_, __) async => EditMemoryResult(persisted: true, authoritativeMemory: after));
    await provider.loadMemories();
    expect(await provider.editMemory(before, 'Allergic to amoxicillin'), isTrue);
    expect(provider.memories.single.id, 'after');
    expect(provider.memories.single.ownerOnly, isTrue);
  });

  testWidgets('only owner-only rows carry the lock, and search and edit work on them', (tester) async {
    final edits = <String>[];
    final provider = _provider(_mixed, edit: (id, value) async {
      edits.add(value);
      return const EditMemoryResult(persisted: true);
    });
    await _pumpList(tester, provider);
    expect(_markIn(_allergy), findsOneWidget);
    expect(_markIn(_ordinary.first), findsNothing);

    provider.setSearchQuery('PENICILLIN');
    await settleRenderFrames(tester);
    expect(find.byType(MemoryItem), findsOneWidget);
    expect(_markIn(_allergy), findsOneWidget);

    await tester.tap(find.text(_allergy));
    await settleRenderFrames(tester);
    expect(find.descendant(of: find.byType(MemoryEditSheet), matching: find.text(_mark)), findsOneWidget);
    await tester.enterText(find.byKey(const ValueKey('memory_edit_field')), 'Allergic to penicillin and nuts');
    await tester.pump();
    await tester.tap(find.byKey(const ValueKey('memory_edit_save')));
    await settleRenderFrames(tester, frames: 12);
    expect(edits, ['Allergic to penicillin and nuts']);
    expect(_markIn('Allergic to penicillin and nuts'), findsOneWidget);
    await tester.pump(const Duration(seconds: 10));
  });

  testWidgets('a swipe deletes an owner-only row', (tester) async {
    final deleted = <String>[];
    final provider = _provider(
      _rows(const [_allergy], const []),
      delete: (id) async {
        deleted.add(id);
        return true;
      },
    );
    await _pumpList(tester, provider);
    await tester.drag(find.text(_allergy), const Offset(-380, 0));
    await tester.pumpAndSettle();
    expect(find.text(_allergy), findsNothing);
    await tester.pump(MemoriesProvider.pendingDeletionWindow + const Duration(seconds: 1));
    await tester.pumpAndSettle();
    expect(deleted, [_allergy]);
  });

  group('pictures', () {
    const small = Size(320, 568);
    final before = _rows(const [], _ordinary);
    final mostly = _rows(
      const [
        _allergy,
        _rent,
        _operation,
        _friend,
        'Takes 50 mg of sertraline each morning',
        'Paying off a car loan until 2028',
        'Dad has high blood pressure',
      ],
      _ordinary.sublist(0, 2),
    );

    void picture(
      String name,
      List<Memory> rows, {
      Brightness brightness = Brightness.dark,
      Size viewport = defaultRenderViewport,
      double textScale = 1,
      String? open,
    }) {
      testWidgets(name, (tester) async {
        tester.platformDispatcher.textScaleFactorTestValue = textScale;
        addTearDown(tester.platformDispatcher.clearTextScaleFactorTestValue);
        await _pumpList(tester, _provider(rows), brightness: brightness, viewport: viewport);
        if (open != null) {
          await tester.ensureVisible(find.text(open));
          await tester.tap(find.text(open));
          await settleRenderFrames(tester, frames: 8);
          expect(find.descendant(of: find.byType(MemoryEditSheet), matching: find.text(_mark)), findsOneWidget);
        }
        await captureRenderFrame(tester, name, pixelRatio: 2);
      });
    }

    for (final brightness in Brightness.values) {
      picture('phone-list-before-${brightness.name}', before, brightness: brightness);
      picture('phone-list-after-${brightness.name}', _mixed, brightness: brightness);
      picture('phone-edit-${brightness.name}', _mixed, brightness: brightness, open: _allergy);
      picture('phone-list-mostly-locked-${brightness.name}', mostly, brightness: brightness);
    }
    picture('phone-small-largest-text-list', _rows(const [_allergy, _operation], const []),
        viewport: small, textScale: 3.1);
    picture('phone-small-largest-text-edit', _rows(const [_allergy], const []),
        viewport: small, textScale: 3.1, open: _allergy);
  });
}
