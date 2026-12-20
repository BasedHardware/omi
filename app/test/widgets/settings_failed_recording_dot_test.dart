// A failed recording the owner can retry lights Home's gear and the Activity log row until Activity
// log has shown it. Holds, waits, pauses, backups and files no retry can help stay quiet.

import 'dart:async';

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
import 'package:omi/services/auth/auth_token_result.dart';
import 'package:omi/services/auth_service.dart';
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

class _Auth implements AuthTokenGateway {
  @override
  AuthUserSnapshot? currentUser;
  @override
  Future<RefreshedAuthToken?> forceRefresh() async => null;
  @override
  Future<void> signOut() async => currentUser = null;
}

final _auth = _Auth();

/// What AuthenticationProvider does with a Firebase auth event: the real session change, which resets
/// [PendingWorkStore.instance], then the cached uid, which a null user leaves alone.
void _authEvent(String? uid, {bool anonymous = false, bool hydrate = true}) {
  _auth.currentUser = uid == null ? null : AuthUserSnapshot(uid: uid, isAnonymous: anonymous);
  AuthService.instance.handleAuthUserChanged(uid);
  if (uid != null && hydrate) SharedPreferencesUtil().uid = uid;
}

int _start = 1766000000;

Wal _wal({
  String? owner = 'owner-a',
  int? start,
  String? path = '',
  int tries = walMaxAutoRetries,
  WalStatus status = WalStatus.miss,
  bool hold = false,
  bool phoneOnly = false,
  bool playback = false,
  String? conversationId,
}) =>
    Wal(
      timerStart: start ?? (_start += 600),
      codec: BleAudioCodec.opus,
      seconds: 60,
      status: status,
      storage: WalStorage.disk,
      device: 'omi',
      filePath: path == '' ? 'audio_$_start.bin' : path,
      ownerUid: owner,
      retryCount: tries,
      holdForUser: hold,
      onDeviceOnly: phoneOnly,
      playbackCopy: playback,
      conversationId: conversationId,
    );

/// [above] server rows sit over the recordings row in Activity log, which pushes it off screen.
PendingWorkStore _store({int above = 0, Future<void>? loaded}) => PendingWorkStore.instance = PendingWorkStore(
      loadPending: () async => const ApiSuccess(PendingWorkSnapshot.disabled),
      loadAttention: () async {
        await loaded;
        return ApiSuccess(AttentionItemsPage(enabled: true, unseenCount: 0, items: [
          for (var i = 0; i < above; i++)
            AttentionItem(
              id: 'server-$i',
              kind: 'conversation_summary_failed',
              title: 'Server $i',
              retryable: false,
              seen: true,
              retryState: AttentionRetryState.none,
            ),
        ]));
      },
    );

void main() {
  setUpAll(() {
    Env.init(HomeFixtureEnv());
    AuthService.installLocalHarnessTokenGateway(_auth);
  });
  setUp(() async {
    SharedPreferences.setMockInitialValues({'uid': 'owner-a'});
    await SharedPreferencesUtil.init();
    AppUpdateNotice.instance.clear();
    _auth.currentUser = const AuthUserSnapshot(uid: 'owner-a');
    AuthService.instance.markAuthenticatedUser('owner-a');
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

    _authEvent('owner-b');
    sync.tick();
    await tester.pump();
    expectLit(tester, lit: true);

    _authEvent('owner-a');
    sync.tick();
    await tester.pump();
    expectLit(tester, lit: false);
  });

  List<String>? saved(String uid) => SharedPreferencesUtil().getStringList('seenFailedRecordings.$uid');

  final row = find.byKey(const Key('activity_attention_recordings'), skipOffstage: false);

  testWidgets('only a live session of the cached account lights the dot, with no sync tick', (tester) async {
    final dark = <String, void Function()>{
      'signed out, the cached uid stays': () => _authEvent(null),
      'sign-out sent, Firebase still answers': () => AuthService.instance.handleAuthUserChanged(null),
      'signed out and cleared': () {
        _authEvent(null);
        SharedPreferencesUtil().uid = '';
      },
      'another account': () => _authEvent('owner-b'),
      'another account, the cached uid not written yet': () => _authEvent('owner-b', hydrate: false),
      'anonymous': () => _authEvent('anon', anonymous: true),
      'anonymous with the cached uid': () {
        _authEvent(null);
        _authEvent('owner-a', anonymous: true);
      },
      'expired, the uid written back': () {
        unawaited(AuthService.instance.expireSession(
          const AuthSessionExpiredEvent(reason: AuthSessionExpirationReason.missingToken),
        ));
        SharedPreferencesUtil().uid = 'owner-a';
        _auth.currentUser = const AuthUserSnapshot(uid: 'owner-a');
      },
    };
    await pump(tester, _Sync([_wal()]), _store());
    for (final MapEntry(key: name, value: leave) in dark.entries) {
      expectLit(tester, lit: true, reason: 'before: $name');
      leave();
      await tester.pumpAndSettle();
      expectLit(tester, lit: false, reason: name);
      _authEvent(null);
      _authEvent('owner-a');
      AuthService.instance.markAuthenticatedUser('owner-a');
      await tester.pumpAndSettle();
    }
    expectLit(tester, lit: true, reason: 'signed in again');
  });

  testWidgets('the dot comes back when the cached uid is written after the session, with no sync tick', (tester) async {
    await pump(tester, _Sync([_wal(owner: 'owner-b')]), _store());
    expectLit(tester, lit: false);
    _authEvent('owner-b', hydrate: false);
    await tester.pump();
    expectLit(tester, lit: false);
    SharedPreferencesUtil().uid = 'owner-b';
    await tester.pump();
    await tester.pump();
    expectLit(tester, lit: true);
  });

  testWidgets('signed out, a file without an owner is nobody\'s failure', (tester) async {
    _authEvent(null);
    await pump(tester, _Sync([_wal(owner: null), _wal(owner: 'legacy')]), _store());
    expectLit(tester, lit: false);
  });

  testWidgets('Activity log left open by a sign-out marks nothing seen until the owner is back', (tester) async {
    for (final back in <Future<void> Function()>[
      () async => _authEvent('owner-a'),
      () async {
        _authEvent('owner-a', hydrate: false);
        await tester.pumpAndSettle();
      },
      () async {
        SharedPreferencesUtil().uid = '';
        _authEvent('owner-a', hydrate: false);
        await tester.pumpAndSettle();
        expect(saved('owner-a'), isEmpty, reason: 'the cached uid is not written yet');
        SharedPreferencesUtil().uid = 'owner-a';
      },
    ]) {
      await SharedPreferencesUtil().remove('seenFailedRecordings.owner-a');
      await tester.pumpWidget(const SizedBox());
      final store = _store(above: 25);
      await pump(tester, _Sync([_wal(), _wal(owner: null)]), store);
      await tester.tap(find.byType(SettingsGearButton));
      await tester.pumpAndSettle();
      expect(tester.getTopLeft(row).dy, greaterThan(600));

      // The reset clears the server rows: the recording moves up into view of a signed-out reader.
      _authEvent(null);
      await tester.pumpAndSettle();
      expect(store.attention, isEmpty);
      expect(tester.getBottomLeft(row).dy, lessThan(600));
      await tester.drag(find.byType(ListView), const Offset(0, -50));
      await tester.pumpAndSettle();
      expect(saved('owner-a'), isEmpty);

      await back();
      await tester.pumpAndSettle();
      expect(saved('owner-a'), hasLength(2), reason: 'the owner sees the row');
      await tester.pageBack();
      await tester.pumpAndSettle();
      expectLit(tester, lit: false);
    }
  });

  testWidgets('a session change between the frame and the acknowledgment drops it', (tester) async {
    for (final (name, change, seenAfter) in <(String, void Function(), int)>[
      ('cached uid replaced', () => SharedPreferencesUtil().uid = 'owner-b', 0),
      ('signed out', () => _authEvent(null), 0),
      ('another account', () => _authEvent('owner-b'), 0),
      ('Firebase signed out, no event yet', () => _auth.currentUser = null, 0),
      (
        'signed out and in again',
        () {
          _authEvent(null);
          _authEvent('owner-a');
        },
        1
      ),
    ]) {
      _authEvent(null);
      _authEvent('owner-a');
      final loaded = Completer<void>();
      await tester.pumpWidget(const SizedBox());
      await pump(tester, _Sync([_wal()]), _store(loaded: loaded.future));
      await tester.tap(find.byType(SettingsGearButton));
      await tester.pump();
      await tester.pump(const Duration(seconds: 1));
      expect(saved('owner-a'), isEmpty, reason: 'still loading');
      // Runs in the frame that first draws the row, ahead of the acknowledgment that frame queues.
      loaded.complete();
      await tester.idle();
      WidgetsBinding.instance.addPostFrameCallback((_) => change());
      await tester.pump();
      expect(row, findsOneWidget);
      expect([...?saved('owner-a'), ...?saved('owner-b')], isEmpty, reason: name);
      await tester.pumpAndSettle();
      expect(saved('owner-a'), hasLength(seenAfter), reason: name);
      expect(saved('owner-b'), isEmpty, reason: name);
    }
  });

  testWidgets('a second file of the same device and second is its own failure, also after a relaunch', (tester) async {
    for (final (first, second) in [('audio_one.bin', 'audio_two.bin'), ('audio_one.bin', null)]) {
      SharedPreferences.setMockInitialValues({'uid': 'owner-a'});
      await SharedPreferencesUtil.init();
      final seen = _wal(start: 1767000000, path: first);
      final other = _wal(start: 1767000000, path: second, tries: 0);
      expect(seen.id, other.id);
      final sync = _Sync([seen, other]);
      await tester.pumpWidget(const SizedBox());
      await pump(tester, sync, _store());
      await inspect(tester);
      expectLit(tester, lit: false);

      seen.status = WalStatus.synced;
      other.retryCount = walMaxAutoRetries;
      sync.tick();
      await tester.pump();
      expectLit(tester, lit: true, reason: 'the second file, $second');

      await inspect(tester);
      // The same file read back from the ledger, as a relaunch does.
      final reread = _Sync([for (final w in sync.allWals) Wal.fromJson(w.toJson())..retryCount = w.retryCount]);
      await tester.pumpWidget(const SizedBox());
      await pump(tester, reread, _store());
      expectLit(tester, lit: false, reason: 'relaunch, $second');
      expect(saved('owner-a'), everyElement(isNot(anyOf(contains('audio'), contains('1767000000')))));
    }
  });

  testWidgets('a recording below the fold stays unseen until it is scrolled into view', (tester) async {
    await pump(tester, _Sync([_wal()]), _store(above: 25));
    await tester.tap(find.byType(SettingsGearButton));
    await tester.pumpAndSettle();
    expect(tester.getTopLeft(row).dy, greaterThan(600));
    await tester.drag(find.byType(ListView), const Offset(0, -300));
    await tester.pumpAndSettle();
    await tester.pageBack();
    await tester.pumpAndSettle();
    expectLit(tester, lit: true, reason: 'never on screen');

    await tester.tap(find.byType(SettingsGearButton));
    await tester.pumpAndSettle();
    await tester.scrollUntilVisible(row, 300, scrollable: find.byType(Scrollable).first);
    await tester.pumpAndSettle();
    await tester.pageBack();
    await tester.pumpAndSettle();
    expectLit(tester, lit: false, reason: 'scrolled into view');
  });

  testWidgets('a failure under another page counts once Activity log is uncovered', (tester) async {
    final sync = _Sync([_wal()]);
    await pump(tester, sync, _store());
    await tester.tap(find.byType(SettingsGearButton));
    await tester.pumpAndSettle();
    final first = saved('owner-a');
    expect(first, hasLength(1));
    final navigator = tester.state<NavigatorState>(find.byType(Navigator));
    for (final (index, cover) in [
      MaterialPageRoute<void>(builder: (_) => const Scaffold(body: Text('cover'))),
      DialogRoute<void>(context: navigator.context, builder: (_) => const Text('cover')),
    ].indexed) {
      unawaited(navigator.push<void>(cover));
      await tester.pumpAndSettle();
      sync.replace([...sync.allWals, _wal()]);
      await tester.pumpAndSettle();
      expect(saved('owner-a'), hasLength(index + 1), reason: 'covered');
      navigator.pop();
      await tester.pump();
      if (cover is MaterialPageRoute) {
        await tester.pump(const Duration(milliseconds: 50));
        expect(saved('owner-a'), hasLength(index + 1), reason: 'still sliding away');
      }
      await tester.pumpAndSettle();
      expect(saved('owner-a'), hasLength(index + 2), reason: 'uncovered');
    }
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

  testWidgets('sync ticks on Activity log do not read a long seen list again', (tester) async {
    final moving = _wal(tries: 0);
    final sync = _Sync([for (var i = 0; i < 800; i++) _wal(), moving]);
    await pump(tester, sync, _store());
    await inspect(tester);
    await tester.tap(find.byType(SettingsGearButton));
    await tester.pumpAndSettle();
    expect(saved('owner-a'), hasLength(800));

    PendingWorkStore.recordingIdsCheckedForTesting = 0;
    for (var i = 1; i <= 5; i++) {
      moving.syncSpeedKBps = i.toDouble();
      sync.tick();
      await tester.pump();
    }
    // A recording that is not failed changes the inventory, not the failures.
    moving.status = WalStatus.synced;
    sync.tick();
    await tester.pump();
    expect(PendingWorkStore.recordingIdsCheckedForTesting, 0);

    sync.replace([...sync.allWals, _wal()]);
    await tester.pumpAndSettle();
    expect(saved('owner-a'), hasLength(801));
    expect(PendingWorkStore.recordingIdsCheckedForTesting, inInclusiveRange(1, 2 * 801));
  });

  test('every listed failure is kept past the cap, so a long list stays seen after a relaunch', () {
    FailedRecordings list(Iterable<String> ids, {String owner = 'owner-a'}) => FailedRecordings(owner, [...ids]);
    final old = list([for (var i = 0; i < 800; i++) 'old-$i']);
    final listed = list([for (var i = 0; i < 800; i++) 'new-$i']);
    final store = _store();
    store
      ..markFailedRecordingsSeen(old, session: store.session)
      ..markFailedRecordingsSeen(listed, session: store.session);
    expect(store.hasUnseenFailedRecording(listed), isFalse);
    final relaunched = _store();
    expect(relaunched.hasUnseenFailedRecording(listed), isFalse);
    expect(relaunched.hasUnseenFailedRecording(list(['old-799'])), isFalse);
    expect(relaunched.hasUnseenFailedRecording(list(['old-0'])), isTrue, reason: 'older ids are capped');
  });

  test('an acknowledgment from an earlier session or another account is dropped', () {
    final store = _store();
    const shown = FailedRecordings('owner-a', ['a']);
    final session = store.session;
    _authEvent(null);
    store.markFailedRecordingsSeen(shown, session: session);
    _authEvent('owner-a');
    store.markFailedRecordingsSeen(shown, session: session);
    expect(store.hasUnseenFailedRecording(shown), isTrue, reason: 'signed out and in again since');
    _authEvent('owner-b');
    store.markFailedRecordingsSeen(shown, session: store.session);
    expect([...?saved('owner-a'), ...?saved('owner-b')], isEmpty);
    _authEvent('owner-a');
    store.markFailedRecordingsSeen(shown, session: store.session);
    expect(saved('owner-a'), ['a']);
  });
}
