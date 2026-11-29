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

  testWidgets('a new install shows Last 7 days chosen', (tester) async {
    await pump(tester, {'localAudioRetention': 'recent'});
    expect(find.text('Keep audio on phone'), findsOneWidget);
    expect(checkOn('keep_audio_recent'), findsOneWidget);
    expect(checkOn('keep_audio_always'), findsNothing);
  });

  testWidgets('an upgraded install has chosen neither until it picks one', (tester) async {
    final sync = await pump(tester, {});
    expect(checkOn('keep_audio_recent'), findsNothing);
    expect(checkOn('keep_audio_always'), findsNothing);
    await tester.tap(find.byKey(const Key('keep_audio_recent')));
    await tester.pumpAndSettle();
    expect(SharedPreferencesUtil().localAudioRetention, SharedPreferencesUtil.localAudioRecent);
    expect(sync.retentionPasses, 1, reason: 'choosing applies at once');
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
