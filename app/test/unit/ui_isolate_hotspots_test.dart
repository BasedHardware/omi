// Wave 4A: O(1) lookups behind transcript search rows and Offline Sync history membership.
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/backend/schema/transcript_segment.dart';
import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/providers/synced_history_pager.dart';
import 'package:omi/services/wals/wal.dart';
import 'package:omi/services/wals/wal_cold_history.dart';
import 'package:omi/widgets/transcript.dart';

class _Cold implements WalColdHistory {
  _Cold(this.rows, {this.revision = 1});
  final List<Wal> rows;
  final int revision;
  @override
  bool get hasColdHistory => true;
  @override
  int get coldHistoryRevision => revision;
  @override
  Future<WalColdPage> coldHistoryPage({WalColdCursor? after, int limit = walColdHistoryPageSize}) async {
    final start = after == null ? 0 : rows.indexWhere((w) => w.filePath == after.rowKey) + 1;
    final page = rows.skip(start).take(limit).toList();
    final more = start + page.length < rows.length;
    return WalColdPage(page, next: more ? (timerStart: page.last.timerStart, rowKey: page.last.filePath!) : null);
  }

  @override
  Future<T> coldHistorySummary<T>(T Function(List<Wal> rows) summarize) async => summarize(rows);
}

Wal _wal(int i) => Wal(
      timerStart: 1800000000 - i * 60,
      codec: BleAudioCodec.opus,
      seconds: 60,
      status: WalStatus.synced,
      storage: WalStorage.disk,
      filePath: 'f$i.bin',
    );

void main() {
  test('cumulative transcript match offsets equal a full rescan on 1,000 segments', () {
    final texts = [for (var i = 0; i < 1000; i++) 'Line $i: ${'ab ' * (i % 7)}AB done ${i.isEven ? 'aB' : ''}'];
    final offsets = transcriptMatchOffsets(texts, 'Ab');
    expect(offsets, hasLength(1001));
    final pattern = RegExp('ab', caseSensitive: false);
    for (var i = 0; i <= 1000; i++) {
      final rescan = texts.take(i).fold<int>(0, (n, t) => n + pattern.allMatches(t).length);
      expect(offsets[i], rescan, reason: 'segment $i');
    }
    expect(transcriptMatchOffsets(texts, ''), everyElement(0));
    expect(transcriptMatchOffsets(['a.b', 'axb'], '.'), [0, 1, 1], reason: 'the query is literal');
  });

  testWidgets('a line edited in place during a search moves the result offsets and keeps keys distinct',
      (tester) async {
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
    TranscriptSegment line(String id, String text) => TranscriptSegment(
        id: id, text: text, speaker: 'SPEAKER_00', isUser: false, personId: null, start: 0, end: 1, translations: []);
    // The conversation page keeps the list and its identity-hash version across an optimistic edit.
    final segments = [line('a', 'plain words'), line('b', 'the needle is here')];
    Future<void> pump() => tester.pumpWidget(MaterialApp(
          localizationsDelegates: AppLocalizations.localizationsDelegates,
          supportedLocales: AppLocalizations.supportedLocales,
          home: Scaffold(
            body: TranscriptWidget(
              segments: segments,
              contentVersion: identityHashCode(segments),
              searchQuery: 'needle',
              currentResultIndex: 0,
              bottomMargin: 0,
            ),
          ),
        ));
    Set<Key?> highlightKeys() => {
          for (final text in tester.widgetList<Text>(find.text('needle')))
            tester
                .widget<Container>(find.ancestor(of: find.byWidget(text), matching: find.byType(Container)).first)
                .key,
        };

    await pump();
    await tester.pumpAndSettle();
    expect(find.text('needle'), findsOneWidget);

    segments[0].text = 'a needle edited in';
    await pump();
    await tester.pumpAndSettle();
    expect(tester.takeException(), isNull, reason: 'no duplicate GlobalKey');
    expect(find.text('needle'), findsNWidgets(2));
    final keys = highlightKeys();
    expect(keys, hasLength(2), reason: 'each result has its own key');
    expect(keys.whereType<GlobalKey>(), hasLength(2));

    segments[0].text = 'plain words'; // the rollback of a failed save
    await pump();
    await tester.pumpAndSettle();
    expect(tester.takeException(), isNull);
    expect(find.text('needle'), findsOneWidget);
    expect(highlightKeys().single, isA<GlobalKey>());
  });

  testWidgets('clearing search, editing a segment in place, and reopening the same query avoids duplicate GlobalKeys',
      (tester) async {
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
    TranscriptSegment line(String id, String text) => TranscriptSegment(
        id: id, text: text, speaker: 'SPEAKER_00', isUser: false, personId: null, start: 0, end: 1, translations: []);
    final segments = [line('s0', 'plain words'), line('s1', 'has needle here')];
    Future<void> pump(String query) => tester.pumpWidget(MaterialApp(
          localizationsDelegates: AppLocalizations.localizationsDelegates,
          supportedLocales: AppLocalizations.supportedLocales,
          home: Scaffold(
            body: TranscriptWidget(
              segments: segments,
              contentVersion: identityHashCode(segments),
              searchQuery: query,
              currentResultIndex: 0,
              bottomMargin: 0,
            ),
          ),
        ));
    Set<Key?> highlightKeys() => {
          for (final text in tester.widgetList<Text>(find.text('needle')))
            tester
                .widget<Container>(find.ancestor(of: find.byWidget(text), matching: find.byType(Container)).first)
                .key,
        };

    await pump('needle');
    await tester.pumpAndSettle();
    expect(find.text('needle'), findsOneWidget);

    // Clear search, edit segment 0 in place, then reopen the exact same query.
    await pump('');
    await tester.pumpAndSettle();
    segments[0].text = 'edited needle into first row';
    await pump('needle');
    await tester.pumpAndSettle();

    expect(tester.takeException(), isNull, reason: 'reopening search after clear + in-place edit must not collide');
    expect(find.text('needle'), findsNWidgets(2));
    final keys = highlightKeys();
    expect(keys, hasLength(2));
    expect(keys.whereType<GlobalKey>(), hasLength(2));
  });

  test('SyncedHistoryPager.holds is identity membership, kept across append and reset', () async {
    final rows = [for (var i = 0; i < 250; i++) _wal(i)];
    final pager = SyncedHistoryPager(() {})..observe(_Cold(rows));
    expect(pager.holds(rows.first), isFalse);
    await pager.loadMore();
    expect(pager.holds(rows[0]), isTrue);
    expect(pager.holds(rows[99]), isTrue);
    expect(pager.holds(rows[100]), isFalse, reason: 'not loaded yet');
    expect(pager.holds(_wal(0)), isFalse, reason: 'an equal copy is not the loaded row');
    await pager.loadMore();
    await pager.loadMore();
    expect(rows.every(pager.holds), isTrue, reason: 'every appended page');

    pager.observe(_Cold(rows, revision: 2));
    expect(pager.older, isEmpty);
    expect(rows.any(pager.holds), isFalse, reason: 'a changed cold set drops what was loaded');
    await pager.loadMore();
    expect(pager.holds(rows[0]), isTrue);
    expect(pager.holds(rows[150]), isFalse);
  });
}
