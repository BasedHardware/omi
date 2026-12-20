// A failed recording the owner can retry lights Home's gear and the Activity log row until Activity
// log has shown it. Holds, waits, pauses, backups and files no retry can help stay quiet.

import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:provider/provider.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/http/api_result.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/backend/schema/pending_work.dart';
import 'package:omi/backend/schema/review.dart';
import 'package:omi/env/env.dart';
import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/models/sync_state.dart';
import 'package:omi/pages/activity/activity_log_page.dart';
import 'package:omi/pages/settings/settings_attention.dart';
import 'package:omi/providers/sync_provider.dart';
import 'package:omi/services/app_update/app_update_notice.dart';
import 'package:omi/services/pending_work/pending_work_store.dart';
import 'package:omi/services/wals/wal.dart';
import 'package:omi/services/wals/wal_derived_sync_views.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/widgets/header_circle_button.dart';

import '../helpers/home_fixture_env.dart';

class _Sync extends ChangeNotifier with WalDerivedSyncViews implements SyncProvider {
  _Sync(this.allWals);

  @override
  List<Wal> allWals;
  @override
  SyncState get syncState => const SyncState();

  void replace(List<Wal> wals) {
    allWals = wals;
    notifyListeners();
  }

  void tick() => notifyListeners();

  @override
  dynamic noSuchMethod(Invocation invocation) => super.noSuchMethod(invocation);
}

int _start = 1766000000;

Wal _wal({
  String? owner = 'owner-a',
  int tries = walMaxAutoRetries,
  WalStatus status = WalStatus.miss,
  bool hold = false,
  bool phoneOnly = false,
  bool playback = false,
  String? conversationId,
}) =>
    Wal(
      timerStart: _start += 600,
      codec: BleAudioCodec.opus,
      seconds: 60,
      status: status,
      storage: WalStorage.disk,
      device: 'omi',
      filePath: 'audio_$_start.bin',
      ownerUid: owner,
      retryCount: tries,
      holdForUser: hold,
      onDeviceOnly: phoneOnly,
      playbackCopy: playback,
      conversationId: conversationId,
    );

PendingWorkStore _store() => PendingWorkStore(
      loadPending: () async => const ApiSuccess(PendingWorkSnapshot.disabled),
      loadAttention: () async => const ApiSuccess(AttentionItemsPage.disabled),
    );

void main() {
  setUpAll(() => Env.init(HomeFixtureEnv()));
  setUp(() async {
    SharedPreferences.setMockInitialValues({'uid': 'owner-a'});
    await SharedPreferencesUtil.init();
    AppUpdateNotice.instance.clear();
  });
  tearDown(AppUpdateNotice.instance.clear);

  var builds = 0;

  Future<void> pump(WidgetTester tester, _Sync sync, PendingWorkStore store) async {
    builds = 0;
    await tester.pumpWidget(ChangeNotifierProvider<SyncProvider>.value(
      value: sync,
      child: MaterialApp(
        localizationsDelegates: AppLocalizations.localizationsDelegates,
        supportedLocales: AppLocalizations.supportedLocales,
        home: Builder(
          builder: (context) => Scaffold(
            appBar: AppBar(actions: [
              SettingsGearButton(
                store: store,
                onTap: () => Navigator.of(context).push(MaterialPageRoute<void>(
                  builder: (_) => ActivityLogPage(
                    pendingWork: store,
                    probeDreamReport: () async => false,
                    loadChanges: ({cursor}) async => const ApiSuccess(ReviewChangesPage(changes: [])),
                  ),
                )),
              ),
            ]),
            body: SettingsAttentionBuilder(
              store: store,
              builder: (_, __, activity) {
                builds++;
                return Text('activity ${activity.failedUnseen}');
              },
            ),
          ),
        ),
      ),
    ));
    await tester.pump();
  }

  Finder dot() => find.descendant(of: find.byType(SettingsGearButton), matching: find.byType(HeaderDot));

  void expectLit(WidgetTester tester, {required bool lit, String? reason}) {
    expect(dot(), lit ? findsOneWidget : findsNothing, reason: reason);
    expect(find.text('activity $lit'), findsOneWidget, reason: reason);
    expect(find.bySemanticsLabel(lit ? 'Settings, Needs attention' : 'Settings'), findsOneWidget, reason: reason);
  }

  Future<void> inspect(WidgetTester tester) async {
    await tester.tap(find.byType(SettingsGearButton));
    await tester.pumpAndSettle();
    expect(find.byKey(const Key('activity_attention_recordings')), findsOneWidget);
    await tester.pageBack();
    await tester.pumpAndSettle();
  }

  testWidgets('a retryable failure lights both dots, orange, over an update', (tester) async {
    AppUpdateNotice.instance.offer('9.9.9', openStore: () {});
    await pump(tester, _Sync([_wal()]), _store());
    expectLit(tester, lit: true);
    expect(tester.widget<HeaderDot>(dot()).color, OmiColors.warning);
  });

  testWidgets('holds, waits, pauses, backups and unretryable files stay quiet', (tester) async {
    final quiet = <String, Wal>{
      'waiting': _wal(tries: 0),
      'paused between tries': _wal(tries: walMaxAutoRetries - 1),
      'held for the owner': _wal(hold: true),
      'kept on this phone': _wal(phoneOnly: true),
      'backup of a saved conversation': _wal(conversationId: 'c1'),
      'playback copy': _wal(playback: true),
      'on the server': _wal(status: WalStatus.uploaded),
      'synced': _wal(status: WalStatus.synced),
      'unreadable': _wal(status: WalStatus.corrupted),
      'too old': _wal(status: WalStatus.outsideRecoveryWindow),
      'unsupported': _wal(status: WalStatus.unsupportedAudio),
      'refused by the server': _wal(status: WalStatus.uploadRejected),
      'too large': _wal()..uploadRejectionReason = WalUploadRejection.tooLarge,
      'another account': _wal(owner: 'owner-b'),
    };
    final sync = _Sync([]);
    await pump(tester, sync, _store());
    for (final MapEntry(key: name, value: wal) in quiet.entries) {
      sync.replace([wal]);
      await tester.pump();
      expectLit(tester, lit: false, reason: name);
    }
    sync.replace([...quiet.values, _wal()]);
    await tester.pump();
    expectLit(tester, lit: true, reason: 'one retryable failure among them');
  });

  testWidgets('Activity log clears it, also after a relaunch, and a new failure lights it again', (tester) async {
    final sync = _Sync([_wal(), _wal()]);
    await pump(tester, sync, _store());
    await inspect(tester);
    expectLit(tester, lit: false);

    final relaunched = _store();
    await tester.pumpWidget(const SizedBox());
    await pump(tester, sync, relaunched);
    expectLit(tester, lit: false, reason: 'inspected before the relaunch');

    // A cold start re-arms spent retries; the same files then fail again.
    for (final wal in sync.allWals) {
      wal.prepareManualRetry();
    }
    sync.tick();
    await tester.pump();
    for (final wal in sync.allWals) {
      wal.retryCount = walMaxAutoRetries;
    }
    sync.tick();
    await tester.pump();
    expectLit(tester, lit: false, reason: 'the same recording failed again');

    sync.replace([...sync.allWals, _wal()]);
    await tester.pump();
    expectLit(tester, lit: true, reason: 'a new failure');
  });

  testWidgets('a retry or a successful upload clears it without a visit', (tester) async {
    final wal = _wal();
    final sync = _Sync([wal]);
    await pump(tester, sync, _store());
    expectLit(tester, lit: true);
    wal.prepareManualRetry();
    sync.tick();
    await tester.pump();
    expectLit(tester, lit: false);
  });

  testWidgets('a hold or a saved conversation on the same file is read at once', (tester) async {
    final wal = _wal();
    final sync = _Sync([wal]);
    await pump(tester, sync, _store());
    wal.holdForUser = true;
    sync.tick();
    await tester.pump();
    expectLit(tester, lit: false);
    wal.holdForUser = false;
    sync.tick();
    await tester.pump();
    expectLit(tester, lit: true);
  });

  testWidgets('what one account inspected says nothing about the next', (tester) async {
    final store = _store();
    final legacy = _wal(owner: null);
    final sync = _Sync([legacy]);
    await pump(tester, sync, store);
    await inspect(tester);
    expectLit(tester, lit: false);

    SharedPreferencesUtil().uid = 'owner-b';
    store.reset();
    sync.tick();
    await tester.pump();
    expectLit(tester, lit: true);

    SharedPreferencesUtil().uid = 'owner-a';
    store.reset();
    sync.tick();
    await tester.pump();
    expectLit(tester, lit: false);
  });

  testWidgets('sync ticks with the same failures do not rebuild the dot', (tester) async {
    final moving = _wal(tries: 0);
    final sync = _Sync([_wal(), moving]);
    await pump(tester, sync, _store());
    final before = builds;
    for (var i = 1; i <= 5; i++) {
      moving.syncSpeedKBps = i.toDouble();
      sync.tick();
      await tester.pump();
    }
    expect(builds, before);
  });

  test('every listed failure is kept past the cap, so a long list stays seen after a relaunch', () {
    final listed = [for (var i = 0; i < 800; i++) 'new-$i'];
    final store = _store()
      ..markFailedRecordingsSeen([for (var i = 0; i < 800; i++) 'old-$i'])
      ..markFailedRecordingsSeen(listed);
    expect(store.hasUnseenFailedRecording(listed), isFalse);
    final relaunched = _store();
    expect(relaunched.hasUnseenFailedRecording(listed), isFalse);
    expect(relaunched.hasUnseenFailedRecording(['old-799']), isFalse);
    expect(relaunched.hasUnseenFailedRecording(['old-0']), isTrue, reason: 'older ids are capped');
  });
}
