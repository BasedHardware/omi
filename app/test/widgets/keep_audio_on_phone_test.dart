import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:provider/provider.dart';
import 'package:shared_preferences/shared_preferences.dart';
import 'package:shared_preferences_platform_interface/shared_preferences_platform_interface.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/pages/conversations/local_storage_page.dart';
import 'package:omi/providers/sync_provider.dart';
import 'package:omi/services/wals/wal.dart';
import 'package:omi/services/wals/wal_derived_sync_views.dart';

import 'package:omi/services/experiments/orphan_audio_reclaim.dart';
import 'package:omi/services/wals/local_audio_retention.dart';
import 'package:omi/utils/analytics/adapters/posthog_adapter.dart';
import 'package:omi/utils/analytics/analytics_manager.dart';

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

class _Flags extends PostHogAnalyticsAdapter {
  _Flags(Future<Map<String, OmiFlag>?> Function() fetch) : super(apiKey: 'test', omiFlags: fetch);

  bool _ready = false;

  @override
  bool get isInitialized => _ready;

  @override
  Future<void> init() async => _ready = true;

  @override
  Future<String> settleIdentity(String? identity, {required bool reset}) async {
    // The shipped account change, which drops the answers of the one before.
    if (identity != null) identify(userId: identity);
    return identity ?? 'anonymous';
  }

  @override
  void registerSuperProperties(Map<String, Object> properties) {}
}

class _RejectAlways extends InMemorySharedPreferencesStore {
  _RejectAlways(super.data) : super.withData();

  @override
  Future<bool> setValue(String type, String key, Object value) async {
    if (key == 'flutter.unlimitedLocalStorageEnabled' || key == 'flutter.autoRemoveSyncedCopies') return false;
    return super.setValue(type, key, value);
  }
}

void main() {
  tearDown(AnalyticsManager.resetForTesting);

  test('day labels preserve counts in every language', () {
    for (final locale in AppLocalizations.supportedLocales) {
      final l = lookupAppLocalizations(locale);
      for (final n in [1, 2, 3, 7, 11, 21, 22, 30]) {
        expect(l.localAudioKeepDays(n), contains('$n'), reason: '$locale $n');
        expect(l.autoRemoveSyncedCopiesDays(n), contains('$n'), reason: '$locale $n');
      }
    }
    expect(lookupAppLocalizations(const Locale('ro')).autoRemoveSyncedCopiesDays(30), contains('30 de zile'));
    expect(lookupAppLocalizations(const Locale('tl')).localAudioKeepDays(30), '30 araw');
    expect(lookupAppLocalizations(const Locale('ru')).autoRemoveSyncedCopiesDays(2), contains('2 дня'));
    expect(lookupAppLocalizations(const Locale('ar')).localAudioKeepDays(30), '30 يومًا');
    expect(lookupAppLocalizations(const Locale('cs')).localAudioKeepDays(30), '30 dní');
  });

  Future<_Sync> pump(WidgetTester tester, Map<String, Object> prefs, {bool reject = false}) async {
    SharedPreferences.setMockInitialValues(prefs);
    if (reject) {
      SharedPreferencesStorePlatform.instance =
          _RejectAlways({for (final e in prefs.entries) 'flutter.${e.key}': e.value});
    }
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

  for (final enabled in [false, true]) {
    testWidgets('rejected Auto-Remove keeps the confirmed label, enabled=$enabled', (tester) async {
      final sync = await pump(tester, {'autoRemoveSyncedCopies': enabled}, reject: true);
      final prefs = SharedPreferencesUtil();
      final l10n = AppLocalizations.of(tester.element(find.byType(LocalStoragePage)));
      final label = keepAudioOnPhoneValue(l10n);
      final write = prefs.setAutoRemoveSyncedCopies(!enabled);
      expect(keepAudioOnPhoneValue(l10n), label);
      expect(await write, isFalse);
      expect(prefs.retentionWriteRejected, isTrue);
      expect(keepAudioOnPhoneValue(l10n), label);
      expect(sync.retentionPasses, 0);
      await SharedPreferencesUtil.reload();
      expect(prefs.autoRemoveSyncedCopies, enabled);
    });
  }

  for (final always in [false, true]) {
    testWidgets('a refused write preserves the saved choice, Always=$always', (tester) async {
      final sync = await pump(
          tester, always ? {'unlimitedLocalStorageEnabled': true} : {'localAudioRetention': 'recent'},
          reject: true);
      await tester.tap(find.byKey(Key(always ? 'keep_audio_recent' : 'keep_audio_always')));
      await tester.pumpAndSettle();
      await tester.tap(find.text(always ? 'Switch to Last 7 days' : 'Enable'));
      await tester.pumpAndSettle();
      expect(checkOn(always ? 'keep_audio_always' : 'keep_audio_recent'), findsOneWidget);
      expect(sync.retentionPasses, 0);
      await SharedPreferencesUtil.reload();
      expect(SharedPreferencesUtil().unlimitedLocalStorageEnabled, always);
      expect(SharedPreferencesUtil().localAudioRetention, always ? '' : 'recent');
    });
  }

  testWidgets('upgrade refresh keeps confirmation-based cleanup separate from Last 7 days', (tester) async {
    final flags = <String, OmiFlag>{};
    final sync = await pump(tester, {'autoRemoveSyncedCopies': false});
    AnalyticsManager.configure(_Flags(() async => flags));
    await tester.runAsync(() async {
      await AnalyticsManager.init();
      AnalyticsManager().bindIdentity('test');
      await pumpEventQueue();
    });
    await tester.pump();
    expect(find.text('Until you delete it'), findsOneWidget);
    flags[ExistingSyncedAudioRetention.killSwitchFlag] = (enabled: false, variant: null, payloadJson: null);
    expect(await tester.runAsync(() => AnalyticsManager().reloadFeatureFlags()), isTrue);
    await tester.pump();
    expect(find.text('Until you delete it'), findsOneWidget);
    expect(find.text('7 days'), findsNothing);
    SharedPreferencesUtil().autoRemoveSyncedCopies = true;
    expect(await tester.runAsync(() => AnalyticsManager().reloadFeatureFlags()), isTrue);
    await tester.pump();
    expect(find.text('Until you delete it'), findsNothing);
    expect(find.text('7 days'), findsOneWidget);
    expect(checkOn('keep_audio_current'), findsOneWidget);
    expect(checkOn('keep_audio_recent'), findsNothing);
    await tester.tap(find.text('7 days'));
    await tester.pumpAndSettle();
    expect(find.text('Switch to Last 7 days?'), findsNothing);
    expect(SharedPreferencesUtil().localAudioRetention, isEmpty);
    expect(sync.retentionPasses, 0);
    SharedPreferencesUtil().localAudioRetention = 'recent';
    flags[LocalAudioRetention.killSwitchFlag] = (enabled: true, variant: null, payloadJson: null);
    await tester.runAsync(() => AnalyticsManager().reloadFeatureFlags());
    await tester.pump();
    expect(find.text('30 days'), findsNothing);
    expect(find.text('Last 7 days'), findsOneWidget);
    expect(checkOn('keep_audio_recent'), findsOneWidget);

    // The rollback must not sell a durable 30-day choice to someone on Always.
    SharedPreferencesUtil().unlimitedLocalStorageEnabled = true;
    await tester.runAsync(() => AnalyticsManager().reloadFeatureFlags());
    await tester.pump();
    await tester.tap(find.text('Last 7 days'));
    await tester.pumpAndSettle();
    expect(find.text('Switch to Last 7 days?'), findsOneWidget);
    await tester.tap(find.text('Switch to Last 7 days'));
    await tester.pumpAndSettle();
    flags.clear();
    await tester.runAsync(() => AnalyticsManager().reloadFeatureFlags());
    await (await SharedPreferences.getInstance()).reload();
    await tester.pump();
    expect(checkOn('keep_audio_recent'), findsOneWidget);
    expect(find.text('Last 7 days'), findsOneWidget);
    expect(sync.retentionPasses, 1);
  });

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
    expect(find.textContaining('Audio without a confirmed cloud copy may stay longer.'), findsOneWidget);
    expect(find.text('Omi may remove audio sooner if space runs low.'), findsOneWidget);
    expect(find.text('Saved recordings won’t be removed automatically.'), findsOneWidget);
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
