import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:provider/provider.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/pages/conversations/local_storage_page.dart';
import 'package:omi/providers/sync_provider.dart';
import 'package:omi/services/wals/wal.dart';
import 'package:omi/services/wals/wal_derived_sync_views.dart';

class _Sync extends ChangeNotifier with WalDerivedSyncViews implements SyncProvider {
  int retentionPasses = 0;
  @override
  List<Wal> get allWals => const [];
  @override
  Future<void> refreshWals() async {}
  @override
  Future<void> applySyncedCopyRetention() async => retentionPasses++;
  @override
  dynamic noSuchMethod(Invocation invocation) => super.noSuchMethod(invocation);
}

void main() {
  Future<_Sync> pump(WidgetTester tester, Map<String, Object> prefs) async {
    SharedPreferences.setMockInitialValues(prefs);
    await SharedPreferencesUtil.init();
    final sync = _Sync();
    await tester.pumpWidget(ChangeNotifierProvider<SyncProvider>.value(
      value: sync,
      child: const MaterialApp(
        localizationsDelegates: AppLocalizations.localizationsDelegates,
        supportedLocales: AppLocalizations.supportedLocales,
        home: LocalStoragePage(),
      ),
    ));
    await tester.pump();
    return sync;
  }

  Finder checkOn(String key) => find.descendant(of: find.byKey(Key(key)), matching: find.byIcon(Icons.check));

  test('legacy removal only applies without a newer choice', () async {
    for (final (prefs, expected) in [
      (<String, Object>{}, true),
      ({'unlimitedLocalStorageEnabled': true}, false),
      ({'localAudioRetention': 'recent'}, false),
    ]) {
      SharedPreferences.setMockInitialValues(prefs);
      await SharedPreferencesUtil.init();
      expect(usesLegacyAudioRemoval, expected);
    }
    final en = lookupAppLocalizations(const Locale('en'));
    expect(en.autoRemoveSyncedCopiesDays(1), 'Synced copies may be removed after 1 day.');
    expect(en.autoRemoveSyncedCopiesDays(30), 'Synced copies may be removed after 30 days.');
  });

  testWidgets('a new install shows Last 7 days chosen', (tester) async {
    await pump(tester, {'localAudioRetention': 'recent'});
    expect(find.text('Keep audio on phone'), findsOneWidget);
    expect(checkOn('keep_audio_recent'), findsOneWidget);
    expect(checkOn('keep_audio_always'), findsNothing);
  });

  testWidgets('an upgraded install shows what it keeps today, never Off', (tester) async {
    await pump(tester, {'autoRemoveSyncedCopies': true, 'autoRemoveSyncedCopiesDays': 30});
    expect(find.descendant(of: find.byKey(const Key('keep_audio_current')), matching: find.text('30 days')),
        findsOneWidget);
    expect(checkOn('keep_audio_current'), findsOneWidget);
    expect(checkOn('keep_audio_recent'), findsNothing);
    expect(checkOn('keep_audio_always'), findsNothing);
    expect(find.text('Off'), findsNothing);
    await tester.pumpWidget(const SizedBox.shrink());
    await pump(tester, {'autoRemoveSyncedCopies': false});
    expect(find.text('Until you delete it'), findsOneWidget);
  });

  testWidgets('Last 7 days asks first: cancel keeps everything, confirm applies the policy', (tester) async {
    final sync = await pump(tester, {'autoRemoveSyncedCopies': false});
    await tester.tap(find.byKey(const Key('keep_audio_recent')));
    await tester.pumpAndSettle();
    expect(find.text('Switch to Last 7 days?'), findsOneWidget);
    expect(find.textContaining('Omi may remove some audio now.'), findsOneWidget);
    await tester.tap(find.text('Cancel'));
    await tester.pumpAndSettle();
    expect(SharedPreferencesUtil().localAudioRetention, '');
    expect(sync.retentionPasses, 0);
    await tester.tap(find.byKey(const Key('keep_audio_recent')));
    await tester.pumpAndSettle();
    await tester.tap(find.text('Switch to Last 7 days'));
    await tester.pumpAndSettle();
    expect(SharedPreferencesUtil().localAudioRetention, SharedPreferencesUtil.localAudioRecent);
    expect(sync.retentionPasses, 1, reason: 'confirmed, it applies at once');
    expect(find.byKey(const Key('keep_audio_current')), findsNothing);
  });

  test('the settings row never reads Off for an install that keeps audio', () async {
    for (final (prefs, value) in [
      (<String, Object>{'localAudioRetention': 'recent'}, 'Last 7 days'),
      (<String, Object>{'unlimitedLocalStorageEnabled': true}, 'Always'),
      (<String, Object>{'autoRemoveSyncedCopies': true, 'autoRemoveSyncedCopiesDays': 30}, '30 days'),
      (<String, Object>{'autoRemoveSyncedCopies': false}, 'Until you delete it'),
    ]) {
      SharedPreferences.setMockInitialValues(prefs);
      await SharedPreferencesUtil.init();
      expect(keepAudioOnPhoneValue(lookupAppLocalizations(const Locale('en'))), value, reason: '$prefs');
    }
  });

  testWidgets('Always asks first, then keeps everything', (tester) async {
    await pump(tester, {'localAudioRetention': 'recent'});
    await tester.tap(find.byKey(const Key('keep_audio_always')));
    await tester.pumpAndSettle();
    expect(SharedPreferencesUtil().unlimitedLocalStorageEnabled, isFalse, reason: 'the privacy notice is open');
    await tester.tap(find.text('Enable'));
    await tester.pumpAndSettle();
    expect(SharedPreferencesUtil().unlimitedLocalStorageEnabled, isTrue);
    expect(SharedPreferencesUtil().localAudioRecentPolicy, isFalse);
  });
}
